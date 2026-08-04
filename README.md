# Telecom plant PDF → GIS map pipeline

Extract telecom network drawing equipment (spigot taps, terminators,
fibre splices, mid-span taps, directional couplers), georeference PDF
coordinates to GPS, and package an interactive Folium map.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt   # pytest
```

Place your drawing PDF at `data/pdfs/drawing.pdf`, **or** set an env var:

```bash
export HH_PDF_PATH="/path/to/your/drawing.pdf"
```

You can also set `paths.pdf` in `configs/map_config.yaml`, or pass `--pdf` to any CLI.

## Pipeline (one command)

```bash
python3 run_pipeline.py --pdf data/pdfs/drawing.pdf
```

## Pipeline (step by step)

```bash
# 1. Extract equipment → equipment_report.json
python3 extract_equipment.py --pdf data/pdfs/drawing.pdf

# 2. Validate / enrich with GPS from control_points.json
python3 georeference.py validate
python3 georeference.py enrich

# 3. Build shareable map package
python3 plot_map.py --no-enrich

# Optional: calibrate control points in the browser
python3 calibrate_ui.py --pdf data/pdfs/drawing.pdf
# open http://127.0.0.1:8765
```

Output: `map_package/network_map.html` (and `map_package.zip`).

## Angular + FastAPI Google Map

Live map UI that loads lat/lng JSON from FastAPI (and can POST custom points):

```bash
pip install -r api/requirements.txt
uvicorn api.main:app --reload --port 8000   # http://127.0.0.1:8000/docs

cd web && npm install && npm start          # http://localhost:4200
```

See `web/README.md`. Set `GOOGLE_MAPS_API_KEY` in `.env` (enable **Maps JavaScript API**).

## Layout

| Path | Role |
|------|------|
| `extraction/` | Detectors + pipeline orchestration |
| `shared/` | Path resolution + text-span helpers |
| `configs/map_config.yaml` | Map tiles, colors, paths |
| `control_points.json` | PDF↔GPS anchors |
| `calibrate_web/` | Calibration UI assets |
| `tests/` | pytest suite |

## Tests

```bash
pytest -q
```
