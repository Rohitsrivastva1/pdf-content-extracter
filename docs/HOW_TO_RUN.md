# How to run

## Prerequisites

- Python 3.11+ (3.12/3.14 OK if deps install)
- Node.js 18+ and npm
- A telecom plant PDF
- Optional but recommended: `GOOGLE_MAPS_API_KEY` in repo-root `.env`
  - Enable **Maps JavaScript API** (map UI)
  - Enable **Geocoding API** (apartment geocode fallback)

```bash
# Repo root
cd /path/to/hh

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install -r api/requirements.txt

cd web && npm install && cd ..
```

### Environment

Create `.env` at repo root:

```bash
GOOGLE_MAPS_API_KEY=your_key_here
# Optional overrides:
# HH_PDF_PATH=/absolute/path/to/drawing.pdf
# HH_GEOCODE_REGION=Scarborough, Toronto, Ontario, Canada
```

Region defaults live in [`configs/map_config.yaml`](../configs/map_config.yaml) under `geocode:`.

---

## Angular + FastAPI UI (recommended)

### One-shot helper

```bash
./scripts/start-map-ui.sh
```

- API: http://127.0.0.1:8000  
- UI:  http://127.0.0.1:4200  

Script resolves repo root correctly, starts uvicorn with `--reload-dir api`, and uses **POST** `/api/health` for readiness.

### Manual (two terminals)

**Terminal 1 — backend**

```bash
cd /path/to/hh
source .venv/bin/activate
python3 -m uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir api
```

**Terminal 2 — frontend**

```bash
cd /path/to/hh/web
npm start -- --host 127.0.0.1 --port 4200
```

Open **http://127.0.0.1:4200** (not `:8000` — that is API-only).

### UI workflow

1. **Upload PDF** — creates `jobs/{id}/`, starts parallel pipeline  
2. Watch **progress** (`percent` + message)  
3. When Done, job appears in **dropdown**  
4. **Export Excel** — downloads `tap_report.xlsx`  
5. **Populate Map** — loads equipment markers on Google Maps  

If the browser says “refused to connect”, both processes are stopped — restart the two commands (or the helper script) and keep those terminals open.

---

## CLI scripts (pipeline without UI)

Set PDF once:

```bash
export HH_PDF_PATH="/path/to/drawing.pdf"
# or: --pdf on each command
```

### Full apartment-based georef (same logic as the job worker)

```bash
# 1. Equipment
python3 extract_equipment.py --pdf "$HH_PDF_PATH"

# 2. Apartment / lot marks near streets
python3 mark_apartments.py --page 1 --show-streets
# or all pages: python3 mark_apartments.py --all

# 3. Geocode (free Nominatim + Google on misses)
python3 geocode_apartments.py --fallback-google

# 4. Control points from apartments (no hardcoded anchors)
python3 build_control_points.py --apartments

# 5. Add GPS to report
python3 georeference.py enrich

# 6. Excel
python3 export_excel.py

# 7. Optional static map package
python3 plot_map.py --no-enrich
```

### Classic orchestrator (needs existing control points)

```bash
python3 run_pipeline.py --pdf "$HH_PDF_PATH"
```

Runs: extract → enrich → `plot_map.py`.

### Useful one-offs

| Command | Purpose |
|---------|---------|
| `python3 mark_streets.py --page 1` | Street-name squares + list |
| `python3 mark_apartments.py --page 1 --show-rejected` | Debug apartment filtering |
| `python3 geocode_apartments.py --limit 20` | Cheap geocode smoke test |
| `python3 georeference.py validate` | Affine residual report |
| `python3 build_control_points.py --dry-run` | Show address candidates |
| `python3 build_control_points.py --intersections` | Intersection anchors |
| `python3 calibrate_ui.py` | Manual CP UI → http://127.0.0.1:8765 |
| `pytest -q` | Unit tests |

### Outputs (CLI defaults)

| Artifact | Default path |
|----------|----------------|
| Equipment report | `equipment_report.json` |
| Control points | `control_points.json` |
| Accuracy | `output/georef_accuracy.json` |
| Apartment marks | `output/apartment_marks/` |
| Apartment geocode | `output/apartment_geocode/` |
| Excel | `output/tap_report.xlsx` |
| Map package | `map_package/` |
| Job artifacts | `jobs/{id}/` |

---

## API quick checks (all POST)

```bash
curl -s -X POST http://127.0.0.1:8000/api/health \
  -H 'Content-Type: application/json' -d '{}'

curl -s -X POST http://127.0.0.1:8000/api/jobs/list \
  -H 'Content-Type: application/json' -d '{}'

curl -s -X POST http://127.0.0.1:8000/api/jobs/status \
  -H 'Content-Type: application/json' \
  -d '{"job_id":"20260805-213928-cdf82a4f"}'
```

Upload:

```bash
curl -s -X POST http://127.0.0.1:8000/api/jobs/upload \
  -F "file=@/path/to/drawing.pdf"
```

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `127.0.0.1 refused to connect` | Start BE + FE; use port **4200** for UI |
| Map blank / `ApiTargetBlockedMapError` | Enable Maps **JavaScript** API on the key |
| Geocode misses | Set `GOOGLE_MAPS_API_KEY`; check `geocode.region_suffix` in YAML |
| Empty map after Populate | Job must be `completed`; check `equipment_report.json` has `geo` |
| Wrong city geocodes | Tighten `gps_bbox` / region in `map_config.yaml` |
| API reload storms | Use `--reload-dir api` only (not whole repo) |
