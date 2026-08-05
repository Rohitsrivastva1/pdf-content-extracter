# Architecture

## Purpose

Turn a telecom network **PDF drawing** into:

1. Detected **equipment** (taps, splices, splitters, …) with PDF `(x, y)`
2. **GPS** `(lat, lng)` via affine transform from apartment/lot control points
3. **Excel** report with crop images
4. An interactive **Google Map** (Angular) driven by **POST-only** FastAPI job APIs

No hardcoded map pins are required for the job UI path: apartment numbers on the plan are geocoded and become control points.

---

## High-level layers

```mermaid
flowchart TB
  subgraph ui [Frontend - Angular]
    Upload[Upload PDF]
    Progress[Job progress]
    ExcelBtn[Export Excel]
    MapBtn[Populate Map]
    GMap[Google Maps JS]
  end

  subgraph api [Backend - FastAPI]
    JobsAPI["POST /api/jobs/*"]
    Worker[pipeline_worker parallel]
    Media["/media/jobs/id/..."]
  end

  subgraph core [Python pipeline CLIs]
    Extract[extract_equipment]
    Apts[mark_apartments]
    Geo[geocode_apartments]
    CPs[build_control_points --apartments]
    Enrich[georeference enrich]
    Xlsx[export_excel]
  end

  subgraph disk [Job folder jobs/id]
    PDF[source.pdf]
    Report[equipment_report.json]
    Control[control_points.json]
    Crops[tap_crops / equipment_crops]
    XlsxFile[tap_report.xlsx]
    Status[status.json]
  end

  Upload --> JobsAPI
  JobsAPI --> Worker
  Worker --> Extract
  Worker --> Apts
  Apts --> Geo --> CPs
  Extract --> Enrich
  CPs --> Enrich
  Enrich --> Xlsx
  Worker --> disk
  Progress --> JobsAPI
  ExcelBtn --> JobsAPI
  MapBtn --> JobsAPI
  MapBtn --> GMap
  GMap --> Media
```

---

## Parallel job pipeline

Inside one job, two branches run at once, then join:

```mermaid
flowchart TD
  pdf[source.pdf]
  pdf --> A[Branch A: extract_equipment]
  pdf --> B1[Branch B: mark_apartments]
  B1 --> B2[geocode_apartments]
  B2 --> B3[build_control_points --apartments]
  A --> join[Join]
  B3 --> join
  join --> enrich[georeference enrich]
  enrich --> excel[export_excel]
```

| Branch | Work | Why parallel |
|--------|------|----------------|
| A | Detect equipment + write report | Independent of addresses |
| B | Streets/lots → geocode → control points | Independent of equipment |
| Join | Affine enrich + Excel | Needs **both** report and control points |

Only **one job runs at a time** (queue). Steps inside a job are parallel as above.

Geocoding: **Nominatim first** (free), **Google only on misses**, shared cache at `output/apartment_geocode/geocode_cache.json`.

---

## Georeferencing model

1. **Control points** = known pairs `{ pdf: {x,y}, gps: {lat,lng} }`
2. Prefer apartment/lot numbers near street labels, validated by neighbor Δ ∈ {±1,±2,±3} with ±2 required
3. `skimage.transform.estimate_transform('affine')` maps PDF → lon/lat
4. Every equipment PDF `(x,y)` → `geo.lat` / `geo.lng`
5. Accuracy = Haversine residual of control points (`output/georef_accuracy.json` per job)

Region bias (city/country) comes from `configs/map_config.yaml` → `geocode.region_suffix`, not hardcoded streets.

---

## Job storage layout

```
jobs/{YYYYMMDD-HHMMSS-xxxxxxxx}/
  source.pdf
  status.json              # progress for UI polling
  equipment_report.json    # extract + enriched geo
  control_points.json
  tap_crops/
  equipment_crops/
  apartment_marks/
  apartment_geocode/
  output/georef_accuracy.json
  tap_report.xlsx
```

Path isolation uses env vars (`HH_PDF_PATH`, `HH_REPORT_PATH`, `HH_CONTROL_POINTS`, `HH_TAP_CROPS`, …) so CLIs write only into the job folder. See `shared/paths.py` → `get_job_paths()` / `job_env()`.

---

## API surface (POST only under `/api`)

| Route | Body | Role |
|-------|------|------|
| `POST /api/health` | `{}` | Liveness |
| `POST /api/config` | `{}` | Google Maps JS key |
| `POST /api/jobs/upload` | multipart `file` | Create job + start worker |
| `POST /api/jobs/list` | `{}` | Dropdown list |
| `POST /api/jobs/status` | `{ job_id }` | Progress poll |
| `POST /api/jobs/detail` | `{ job_id }` | Full status |
| `POST /api/jobs/excel` | `{ job_id }` | Download `.xlsx` blob |
| `POST /api/jobs/map/points` | `{ job_id, equipment?, page? }` | Equipment markers |
| `POST /api/jobs/map/control-points` | `{ job_id }` | Control markers |
| `POST /api/map/points` | `{ points: [...] }` | Echo client overlay markers |

Crop images for `<img src>` use static GET `/media/jobs/{id}/…` (file serve, not `/api`).

---

## Frontend responsibilities

[`web/`](../web/) Angular app (`MapViewComponent`):

- Upload PDF → poll `status` every ~1.5s
- Job dropdown → enable Export Excel / Populate Map when `state === completed`
- Populate Map loads job points into `@angular/google-maps`
- Proxy `/api` and `/media` → `:8000` via `web/proxy.conf.json`

---

## Legacy / alternate paths

Still available for CLI/debug:

- `run_pipeline.py` — extract → enrich → Folium/Google HTML package (expects existing `control_points.json`)
- `plot_map.py` — static `map_package/network_map.html`
- `calibrate_ui.py` — manual control-point calibration
- `build_control_points.py` without `--apartments` — address/intersection modes

The **job UI** is the primary product path and does not rely on `plot_map.py --geocode` hardcoded anchors.
