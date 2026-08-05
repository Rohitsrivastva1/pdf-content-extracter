# Flows

## 1. UI: PDF upload → Excel + map

```mermaid
sequenceDiagram
  participant User
  participant Angular
  participant API as FastAPI
  participant Worker
  participant Disk as jobs_id

  User->>Angular: Select PDF
  Angular->>API: POST /api/jobs/upload multipart
  API->>Disk: source.pdf + status queued
  API->>Worker: enqueue_job id
  API-->>Angular: id, state
  loop every 1.5s
    Angular->>API: POST /api/jobs/status job_id
    API-->>Angular: percent, message, branches
  end
  Worker->>Disk: extract || apartments→geocode→CPs
  Worker->>Disk: enrich + excel
  Worker->>Disk: status completed
  Angular->>API: POST /api/jobs/list
  User->>Angular: Export Excel
  Angular->>API: POST /api/jobs/excel
  API-->>Angular: xlsx blob
  User->>Angular: Populate Map
  Angular->>API: POST /api/jobs/map/points
  API-->>Angular: points with lat lng
  Angular->>Angular: Google Maps markers
  Note over Angular: img src GET /media/jobs/id/...
```

### Status states

`queued` → `running` → `completed` | `failed`

While running, `branches.extract` and `branches.anchors` update independently; overall `percent` blends them until ~75%, then enrich/excel finish to 100%.

---

## 2. Worker internal steps

```mermaid
flowchart LR
  subgraph parallel [Parallel]
    E[extract_equipment.py]
    M[mark_apartments.py --all]
  end
  M --> G[geocode_apartments.py]
  G --> C[build_control_points.py --apartments]
  E --> J[join]
  C --> J
  J --> R[georeference.py enrich]
  R --> X[export_excel.py]
```

Env for each subprocess (from `shared.paths.job_env`):

- `HH_PDF_PATH` → `jobs/id/source.pdf`
- `HH_REPORT_PATH` → `jobs/id/equipment_report.json`
- `HH_CONTROL_POINTS` → `jobs/id/control_points.json`
- `HH_TAP_CROPS` / `HH_EQUIPMENT_CROPS` / `HH_OUTPUT` → under job folder

Shared geocode cache (cost control): `output/apartment_geocode/geocode_cache.json`.

---

## 3. Apartment → control point logic

```mermaid
flowchart TD
  PDF[PDF text + geometry]
  PDF --> Streets[Street labels RD AVE DR CRES...]
  PDF --> Nums[Large lot-sized integers]
  Streets --> Near[Numbers near street]
  Nums --> Near
  Near --> Adj{Neighbor L/R/U/D delta in 1 2 3 and has pm2?}
  Adj -->|yes| Keep[Apartment candidate]
  Adj -->|no| Drop[Reject]
  Keep --> Geocode[Geocode with region suffix]
  Geocode --> CP[control_points.json]
  CP --> Affine[Affine PDF to GPS]
  Affine --> Equip[Equipment geo.lat lng]
```

---

## 4. CLI-only flow (no Angular)

```mermaid
flowchart TD
  A[extract_equipment.py] --> B[mark_apartments.py]
  B --> C[geocode_apartments.py]
  C --> D[build_control_points.py --apartments]
  D --> E[georeference.py enrich]
  E --> F[export_excel.py]
  E --> G[plot_map.py --no-enrich]
```

Same algorithms as the worker; artifacts land in repo-root defaults unless `HH_*` / `--out` override.

---

## 5. Data shapes (essentials)

### `status.json` (job)

```json
{
  "id": "20260805-213928-cdf82a4f",
  "state": "completed",
  "percent": 100,
  "message": "Done",
  "branches": {
    "extract": { "state": "completed", "percent": 100 },
    "anchors": { "state": "completed", "percent": 100 }
  },
  "stats": { "equipment": 198, "control_points": 60, "mean_error_m": 16.37 }
}
```

### Control point

```json
{
  "name": "55 Cliffside Dr",
  "pdf": { "x": 1328.6, "y": 302.7 },
  "gps": { "lat": 43.70401, "lng": -79.25076 },
  "query": "55 Cliffside Dr, Scarborough, Toronto, Ontario, Canada"
}
```

### Map point (API → Angular)

```json
{
  "id": "SPIG_001_P1_1183_150",
  "lat": 43.7046,
  "lng": -79.2513,
  "equipment": "SPIGOT TAP",
  "title": "SPIGOT TAP · 2-SPIGOT (17)",
  "imageUrl": "/media/jobs/.../equipment_crops/....png",
  "page": 1,
  "color": "#1d4ed8"
}
```
