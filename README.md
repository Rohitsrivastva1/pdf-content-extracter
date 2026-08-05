# Telecom plant PDF → GIS map pipeline

Extract telecom network drawing equipment (spigot taps, terminators,
fibre splices, mid-span taps, directional couplers, splitters), georeference
PDF coordinates to GPS using **apartment/lot control points** (no hardcoded
map pins required), export Excel, and view results on a **Google Map**
(Angular + FastAPI jobs UI).

## Documentation

Full docs live in [`docs/`](docs/):

| Doc | What it covers |
|-----|----------------|
| [docs/README.md](docs/README.md) | Doc index |
| [docs/SCRIPTS_TEACHING_GUIDE.md](docs/SCRIPTS_TEACHING_GUIDE.md) | **Complete scripts flow + detailed student-style explanations** |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Logic, layers, job model, georef |
| [docs/HOW_TO_RUN.md](docs/HOW_TO_RUN.md) | Setup, BE/FE, scripts, troubleshooting |
| [docs/FLOWS.md](docs/FLOWS.md) | Upload → process → Excel → map flows |
| [docs/CODE_GUIDE.md](docs/CODE_GUIDE.md) | File-by-file code explanation |

## Quick start (UI)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r api/requirements.txt
cd web && npm install && cd ..

# .env at repo root:
# GOOGLE_MAPS_API_KEY=...   # Maps JavaScript API + Geocoding API

./scripts/start-map-ui.sh
```

Open **http://127.0.0.1:4200** → Upload PDF → wait for Done → **Export Excel** / **Populate Map**.

Manual two-terminal setup: [docs/HOW_TO_RUN.md](docs/HOW_TO_RUN.md#angular--fastapi-ui-recommended).

## Setup (CLI)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-dev.txt   # pytest
```

Place PDF at `data/pdfs/drawing.pdf`, or:

```bash
export HH_PDF_PATH="/path/to/your/drawing.pdf"
```

Also: `paths.pdf` in `configs/map_config.yaml`, or `--pdf` on CLIs.

## Recommended CLI pipeline (apartments → GPS)

```bash
python3 extract_equipment.py --pdf "$HH_PDF_PATH"
python3 mark_apartments.py --all
python3 geocode_apartments.py --fallback-google
python3 build_control_points.py --apartments
python3 georeference.py enrich
python3 export_excel.py
# optional static HTML package:
python3 plot_map.py --no-enrich
```

## Classic one-command (needs control points already)

```bash
python3 run_pipeline.py --pdf data/pdfs/drawing.pdf
```

## Layout

| Path | Role |
|------|------|
| `api/` | FastAPI job APIs + parallel worker |
| `web/` | Angular Google Maps UI |
| `jobs/` | Per-upload artifacts (gitignored) |
| `extraction/` | Equipment detectors |
| `shared/` | Paths, env, geocode helpers |
| `configs/map_config.yaml` | Paths, map styling, geocode region |
| `docs/` | Architecture & how-to |
| `tests/` | pytest suite |

## Tests

```bash
pytest -q
```
