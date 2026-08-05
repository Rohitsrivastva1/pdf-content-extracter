# Code guide — file map

## Backend API

| File | Role |
|------|------|
| [`api/main.py`](../api/main.py) | FastAPI app: POST-only job/config/health/map routes; mounts `/media/jobs` |
| [`api/jobs.py`](../api/jobs.py) | Job id creation, `status.json` / index, excel path, worker lock |
| [`api/pipeline_worker.py`](../api/pipeline_worker.py) | Parallel Branch A/B, join enrich+excel, `enqueue_job` thread |
| [`api/requirements.txt`](../api/requirements.txt) | fastapi, uvicorn, pydantic, python-multipart |

---

## Shared / config

| File | Role |
|------|------|
| [`shared/paths.py`](../shared/paths.py) | Resolve PDF/report/crops; `get_job_paths`, `job_env`, `JOBS_DIR` |
| [`shared/env.py`](../shared/env.py) | Load `.env`; `get_google_maps_api_key()` |
| [`shared/geocode.py`](../shared/geocode.py) | Google + Nominatim helpers used by older CLIs |
| [`shared/text_spans.py`](../shared/text_spans.py) | PDF text span extraction helpers |
| [`configs/map_config.yaml`](../configs/map_config.yaml) | Paths, map tiles/colors, `geocode.region_suffix`, `gps_bbox`, `map_bbox` |
| [`configs/curated_anchors.py`](../configs/curated_anchors.py) | Optional curated street anchors (`--curated`) |

---

## Extraction

| File | Role |
|------|------|
| [`extract_equipment.py`](../extract_equipment.py) | CLI entry → `extraction.pipeline` |
| [`extraction/pipeline.py`](../extraction/pipeline.py) | Orchestrates all detectors → `equipment_report.json` |
| [`extraction/detectors/taps.py`](../extraction/detectors/taps.py) | Spigot taps (value + 2/2·4/4·8/8 or shape) |
| [`extraction/detectors/terminators.py`](../extraction/detectors/terminators.py) | Zigzag terminator marks near taps |
| [`extraction/detectors/fibre_splices.py`](../extraction/detectors/fibre_splices.py) | Fibre splice symbols |
| [`extraction/detectors/mid_span.py`](../extraction/detectors/mid_span.py) | Mid-span (MT) taps |
| [`extraction/detectors/directional_couplers.py`](../extraction/detectors/directional_couplers.py) | Directional couplers |
| [`extraction/detectors/splitters.py`](../extraction/detectors/splitters.py) | 2-WAY / 3-WAY splitters |
| [`extraction/detectors/cables.py`](../extraction/detectors/cables.py) | Cable id text near plant |
| [`extraction/geometry.py`](../extraction/geometry.py) | Geometry helpers for detectors |
| [`extraction/constants.py`](../extraction/constants.py) | Shared detector constants |
| [`label_utils.py`](../label_utils.py) | Crop render + annotated equipment crops for Excel |

---

## Streets, apartments, geocode, control points

| File | Role |
|------|------|
| [`mark_streets.py`](../mark_streets.py) | Detect street-name labels; magenta squares; export list |
| [`mark_apartments.py`](../mark_apartments.py) | Lot/apartment numbers near streets + adjacency ±1/2/3 |
| [`geocode_apartments.py`](../geocode_apartments.py) | Build `Apartment {n}, {street}, Canada`; Nominatim + Google fallback; Excel/JSON; disk cache |
| [`build_control_points.py`](../build_control_points.py) | Build `control_points.json`; **`--apartments`** preferred; also addresses/intersections/streets |
| [`georeference.py`](../georeference.py) | Affine PDF→GPS; `validate` / `enrich`; crop attachment into job dirs |
| [`export_excel.py`](../export_excel.py) | Multi-sheet Excel with embedded crops |

---

## Map packaging (static HTML, optional)

| File | Role |
|------|------|
| [`plot_map.py`](../plot_map.py) | Enrich optional; Folium or Google HTML package under `map_package/` |
| [`plot_google_map.py`](../plot_google_map.py) | Google Maps JS HTML builder |
| [`run_pipeline.py`](../run_pipeline.py) | CLI: extract → enrich → plot_map |

---

## Calibration / debug utilities

| File | Role |
|------|------|
| [`calibrate_ui.py`](../calibrate_ui.py) | Browser UI to pick PDF/GPS anchors |
| [`calibrate_control_points.py`](../calibrate_control_points.py) | Click/auto calibrate control points |
| [`osm_intersections.py`](../osm_intersections.py) | OSM intersection helpers |
| [`mark_page.py`](../mark_page.py) | Debug page marking |
| [`verify_tap.py`](../verify_tap.py) | Tap crop verification |
| [`snapshot_pages.py`](../snapshot_pages.py) | Page overview images |
| [`detect_shapes_cv.py`](../detect_shapes_cv.py) | CV shape experiments |

---

## Frontend (Angular)

| File | Role |
|------|------|
| [`web/src/app/app.component.ts`](../web/src/app/app.component.ts) | Shell → `<app-map-view>` |
| [`web/src/app/components/map-view/map-view.component.ts`](../web/src/app/components/map-view/map-view.component.ts) | Upload, poll, dropdown, Excel, Populate Map, markers |
| [`web/src/app/components/map-view/map-view.component.html`](../web/src/app/components/map-view/map-view.component.html) | Job toolbar + sidebar + Google Map |
| [`web/src/app/components/map-view/map-view.component.css`](../web/src/app/components/map-view/map-view.component.css) | Layout / progress bar styles |
| [`web/src/app/services/map-api.service.ts`](../web/src/app/services/map-api.service.ts) | All HTTP as **POST**; Maps JS loader |
| [`web/src/app/models/map-point.ts`](../web/src/app/models/map-point.ts) | `MapPoint`, `JobStatus`, etc. |
| [`web/proxy.conf.json`](../web/proxy.conf.json) | Proxy `/api` + `/media` → `:8000` |
| [`web/src/environments/environment.ts`](../web/src/environments/environment.ts) | `apiBaseUrl: ''` (same-origin via proxy) |

---

## Scripts & tests

| File | Role |
|------|------|
| [`scripts/start-map-ui.sh`](../scripts/start-map-ui.sh) | Start API + Angular; POST health check |
| [`tests/test_core.py`](../tests/test_core.py) | Core unit tests |

---

## Mental model for reading code

1. **Detect** in `extraction/` → PDF coords in JSON  
2. **Anchor** via `mark_apartments` + `geocode_apartments` + `build_control_points --apartments`  
3. **Transform** in `georeference.py` → `geo.lat/lng`  
4. **Serve jobs** in `api/*`  
5. **Display** in Angular `map-view`  

When changing paths, always go through `shared/paths.py` and job env so CLI and API stay consistent.
