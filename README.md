# Pencil Production Line Simulation

Advanced Programming Project (SRH). Python backend + web HMI + InfluxDB + Grafana, all in Docker.

## Run
```
docker compose up --build
```
- HMI: http://localhost:5000 (Start / Stop / Reset)
- Grafana: http://localhost:3000 (admin / admin) -> dashboard "Pencil Production Line"
- InfluxDB: http://localhost:8086 (admin / adminadmin123)

Without Docker: `pip install -r requirements.txt && python app.py` (works without InfluxDB, data is just not stored).

## Stations
1 Graphite core, 2 Body, 3 Eraser holder, 4 Eraser, 5 Quality control.
A pencil is DEFECTIVE if a measurement leaves its tolerance; the reason is logged. The machine FAULTs at 85 °C or after 4 defects in a row; press Reset to recover.

## Publish the website
Push the repo to GitHub, then Settings -> Pages -> Source: `main` branch, folder `/docs`.
