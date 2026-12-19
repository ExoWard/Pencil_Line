"""Pencil production line simulation - backend (Flask) for the Advanced Programming project.

Stations: 1 Graphite core -> 2 Body -> 3 Eraser holder (ferrule) -> 4 Eraser -> 5 Quality control
Machine states: IDLE, RUNNING, STOPPED, FAULT
Data is written to InfluxDB (if reachable) and shown on the HMI and in Grafana.
"""
import os
import random
import threading
import time
from collections import deque

from flask import Flask, jsonify, render_template

# ---- InfluxDB (optional at runtime: the simulation also works without it) ----
INFLUX_URL = os.getenv("INFLUX_URL", "http://localhost:8086")
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN", "my-super-secret-token")
INFLUX_ORG = os.getenv("INFLUX_ORG", "srh")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET", "pencil_line")

try:
    from influxdb_client import InfluxDBClient, Point
    from influxdb_client.client.write_api import SYNCHRONOUS
    _influx = InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG, timeout=2000)
    _write_api = _influx.write_api(write_options=SYNCHRONOUS)
except Exception as exc:  # library missing
    print("InfluxDB client unavailable:", exc)
    _write_api = None

# ---- Process parameters / tolerances ----
CYCLE_TIME = 1.0            # seconds per pencil
TEMP_AMBIENT = 22.0
TEMP_WARN = 70.0
TEMP_FAULT = 85.0           # machine faults above this temperature
MAX_CONSECUTIVE_DEFECTS = 4  # machine faults after this many defects in a row

TOLERANCES = {
    "core_diameter_mm": (1.9, 2.1),     # graphite core
    "body_length_mm": (174.0, 176.0),   # wooden body
    "ferrule_crimp_n": (180.0, 220.0),  # eraser holder crimp force
    "eraser_depth_mm": (6.5, 7.5),      # eraser insertion depth
}

app = Flask(__name__)
lock = threading.Lock()

state = {
    "state": "IDLE",
    "temperature": TEMP_AMBIENT,
    "produced": 0,
    "good": 0,
    "defective": 0,
    "consecutive_defects": 0,
    "station": "-",
    "error": "",
    "last_part": None,
}
log = deque(maxlen=50)  # recent events, newest first
run_flag = threading.Event()


def write_influx(measurement, fields, tags=None):
    if _write_api is None:
        return
    try:
        p = Point(measurement)
        for k, v in (tags or {}).items():
            p = p.tag(k, v)
        for k, v in fields.items():
            p = p.field(k, v)
        _write_api.write(bucket=INFLUX_BUCKET, org=INFLUX_ORG, record=p)
    except Exception as exc:
        print("Influx write failed:", exc)


def add_log(msg):
    log.appendleft(f"{time.strftime('%H:%M:%S')}  {msg}")


def build_part():
    """Run one pencil through all stations; return (measurements, defect_reasons)."""
    reasons = []
    m = {}
    # occasional process drift makes defects more likely when hot
    drift = max(0.0, (state["temperature"] - TEMP_WARN) / 30.0)

    stations = [
        ("1 Graphite core", "core_diameter_mm", random.gauss(2.0, 0.045 + 0.05 * drift),
         "core diameter out of tolerance"),
        ("2 Body", "body_length_mm", random.gauss(175.0, 0.45 + 0.5 * drift),
         "body length out of tolerance"),
        ("3 Eraser holder", "ferrule_crimp_n", random.gauss(200.0, 8.0 + 8 * drift),
         "ferrule crimp force out of tolerance"),
        ("4 Eraser", "eraser_depth_mm", random.gauss(7.0, 0.22 + 0.2 * drift),
         "eraser insertion depth out of tolerance"),
    ]
    for name, key, value, why in stations:
        state["station"] = name
        time.sleep(CYCLE_TIME / 6)
        m[key] = round(value, 3)
        lo, hi = TOLERANCES[key]
        if not (lo <= value <= hi):
            reasons.append(f"{why} ({key}={value:.2f}, allowed {lo}-{hi})")
    state["station"] = "5 Quality control"
    time.sleep(CYCLE_TIME / 6)
    return m, reasons


def simulation_loop():
    while True:
        if not run_flag.is_set() or state["state"] != "RUNNING":
            with lock:
                # machine cools down when not running
                state["temperature"] = max(TEMP_AMBIENT, state["temperature"] - 0.8)
            write_influx("machine", {"temperature": state["temperature"],
                                     "state_code": STATE_CODES[state["state"]],
                                     "produced": state["produced"]})
            time.sleep(1)
            continue

        measurements, reasons = build_part()
        with lock:
            if state["state"] != "RUNNING":
                continue
            state["produced"] += 1
            state["temperature"] += random.uniform(0.2, 1.4)  # heating while running
            pid = state["produced"]
            if reasons:
                state["defective"] += 1
                state["consecutive_defects"] += 1
                state["last_part"] = {"id": pid, "result": "DEFECTIVE", "reason": "; ".join(reasons)}
                add_log(f"Pencil #{pid} DEFECTIVE: {'; '.join(reasons)}")
            else:
                state["good"] += 1
                state["consecutive_defects"] = 0
                state["last_part"] = {"id": pid, "result": "GOOD", "reason": ""}
                add_log(f"Pencil #{pid} good")

            # fault conditions
            if state["temperature"] >= TEMP_FAULT:
                set_fault(f"Overtemperature: {state['temperature']:.1f} C >= {TEMP_FAULT} C")
            elif state["consecutive_defects"] >= MAX_CONSECUTIVE_DEFECTS:
                set_fault(f"{MAX_CONSECUTIVE_DEFECTS} defective pencils in a row - check tooling")

        write_influx("machine", {"temperature": state["temperature"],
                                 "state_code": STATE_CODES[state["state"]],
                                 "produced": state["produced"],
                                 "good": state["good"],
                                 "defective": state["defective"]})
        write_influx("quality", {**measurements, "defective": 1 if reasons else 0},
                     tags={"result": "DEFECTIVE" if reasons else "GOOD"})
        time.sleep(CYCLE_TIME / 6)


STATE_CODES = {"IDLE": 0, "RUNNING": 1, "STOPPED": 2, "FAULT": 3}


def set_fault(message):
    state["state"] = "FAULT"
    state["error"] = message
    run_flag.clear()
    add_log(f"FAULT: {message}")


# ---- HMI routes ----
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status")
def status():
    with lock:
        return jsonify({**state, "log": list(log), "tolerances": TOLERANCES})


@app.route("/api/start", methods=["POST"])
def start():
    with lock:
        if state["state"] == "FAULT":
            return jsonify(ok=False, message="Machine faulted - press Reset first"), 409
        state["state"] = "RUNNING"
        state["error"] = ""
        run_flag.set()
        add_log("Machine started")
    return jsonify(ok=True)


@app.route("/api/stop", methods=["POST"])
def stop():
    with lock:
        if state["state"] == "RUNNING":
            state["state"] = "STOPPED"
            run_flag.clear()
            add_log("Machine stopped")
    return jsonify(ok=True)


@app.route("/api/reset", methods=["POST"])
def reset():
    with lock:
        state.update(state="IDLE", error="", produced=0, good=0, defective=0,
                     consecutive_defects=0, station="-", last_part=None)
        state["temperature"] = TEMP_AMBIENT
        run_flag.clear()
        add_log("Machine reset")
    return jsonify(ok=True)


if __name__ == "__main__":
    threading.Thread(target=simulation_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=5000)
