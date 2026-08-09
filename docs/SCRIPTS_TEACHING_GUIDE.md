# Complete Scripts Flow — Teaching Guide

This is **one document** that teaches the whole pipeline like a classroom lesson:

1. The **big idea** (why these scripts exist)
2. The **complete ordered flow** (what to run, in order)
3. A **detailed explanation of every important script** (inputs, outputs, what happens inside)

If you only read one how-to for scripts, read this.

---

## 1. The big idea (start here)

A telecom **network drawing** is a PDF. On that PDF:

- Boxes and symbols are **equipment** (taps, splices, splitters, …)
- Large numbers in parcels are **house / apartment / lot numbers**
- Names like `CLIFFSIDE DR` are **streets**

Computers do **not** magically know GPS from a PDF. We must:

1. **Find** equipment in PDF coordinates `(x, y)`
2. **Find** known places on the same PDF (apartment numbers near streets)
3. **Ask the internet** (geocoding) “where is 55 Cliffside Dr, Canada?” → get `(lat, lng)`
4. **Learn a transform** from PDF → GPS using many of those known places (**control points**)
5. **Apply** that transform to every piece of equipment
6. **Export** Excel + show results on a **map**

Think of it like scanning a paper map, marking a few real addresses you can look up on Google, then stretching the paper map onto the Earth so every other mark lands in the right place.

---

## 2. Complete flow (run in this order)

### 2.1 One-picture overview

```mermaid
flowchart TD
  PDF[PDF drawing]
  PDF --> S1[1 extract_equipment.py]
  S1 --> R1[equipment_report.json PDF x y]
  S1 --> CropsLater[Crops created later in enrich / excel]

  PDF --> S2[2 mark_apartments.py]
  S2 --> R2[apartments.json lot numbers + streets]

  R2 --> S3[3 geocode_apartments.py]
  S3 --> R3[apartment_geocode.json lat lon]

  R3 --> S4[4 build_control_points.py --apartments]
  S4 --> R4[control_points.json PDF + GPS pairs]

  R1 --> S5[5 georeference.py enrich]
  R4 --> S5
  S5 --> R5[equipment_report.json now has geo lat lng]
  S5 --> Crops[tap_crops / equipment_crops images]

  R5 --> S6[6 export_excel.py]
  Crops --> S6
  S6 --> XLSX[tap_report.xlsx]

  R5 --> S7[7 plot_map.py --no-enrich]
  R4 --> S7
  S7 --> MAP[map_package/network_map.html]

  PDF --> UI[OR upload via Angular + FastAPI jobs]
  UI --> Same[Same steps 1-6 inside jobs/id/]
```

### 2.2 Commands (copy-paste lab)

Set your PDF once:

```bash
cd /path/to/hh
source .venv/bin/activate
export HH_PDF_PATH="/path/to/your/drawing.pdf"
```

Then run the **complete CLI flow**:

```bash
# STEP 1 — Find equipment on the PDF
python3 extract_equipment.py --pdf "$HH_PDF_PATH"

# STEP 2 — Find apartment/lot numbers near streets
python3 mark_apartments.py --all --show-streets

# STEP 3 — Turn those addresses into lat/lon (geocode)
python3 geocode_apartments.py --fallback-google

# STEP 4 — Build control points (PDF x,y paired with GPS)
python3 build_control_points.py --apartments

# STEP 5 — Project every equipment point to GPS (+ generate many crops)
python3 georeference.py enrich

# STEP 6 — Excel workbook with sheets + images
python3 export_excel.py

# STEP 7 — Interactive map package (optional static HTML)
python3 plot_map.py --no-enrich
```

**Same logic without typing all of that:** upload a PDF in the Angular UI (`./scripts/start-map-ui.sh`). The backend worker runs steps 1–6 in parallel where safe, into `jobs/{id}/`.

### 2.3 What each step produces (student checklist)

| Step | Script | Main outputs | You should see |
|------|--------|--------------|----------------|
| 1 | `extract_equipment.py` | `equipment_report.json` | Counts of taps, splices, … |
| 2 | `mark_apartments.py` | `output/apartment_marks/` | Cyan squares on lot numbers |
| 3 | `geocode_apartments.py` | `output/apartment_geocode/` | Excel + JSON with lat/lon |
| 4 | `build_control_points.py --apartments` | `control_points.json` | Many PDF↔GPS anchors |
| 5 | `georeference.py enrich` | report + crops + accuracy | Every item has `geo.lat/lng` |
| 6 | `export_excel.py` | `output/tap_report.xlsx` | One sheet per equipment type |
| 7 | `plot_map.py` | `map_package/` | Open `network_map.html` |

---

## 3. Teaching each script in detail

Below: for every major script — **why it exists**, **what goes in**, **what comes out**, **how it thinks**, **how to run it**, **common mistakes**.

---

### STEP 1 — `extract_equipment.py`

#### Why it exists
The PDF is full of symbols. Humans recognize “this square with 17 is a 17 dB tap.” This script does that recognition programmatically and writes a structured JSON inventory.

#### What goes in
- A plant drawing PDF (`--pdf` or `HH_PDF_PATH`)

#### What comes out
- `equipment_report.json` with lists like `taps`, `fibre_splices`, `splitters`, …
- Each item has at least: `page`, `x`, `y` (PDF coordinates), and type-specific fields (e.g. tap `value` in dB)

#### How it thinks (simple language)
1. Open each PDF page with PyMuPDF (`fitz`)
2. Read text spans and vector shapes
3. Run specialized **detectors** in `extraction/detectors/`:
   - **Taps:** number inside a symbol + nearby `2/2`, `4/4`, `8/8` (or shape fallback)
   - **Terminators:** zigzag marks near taps
   - **Fibre splices, mid-span, couplers, splitters:** legend/plant geometry + text
4. Deduplicate, attach page numbers, write JSON

It does **not** know GPS yet — only “where on the drawing page.”

#### How to run
```bash
python3 extract_equipment.py --pdf "$HH_PDF_PATH"
# quiet mode:
python3 extract_equipment.py --pdf "$HH_PDF_PATH" -q
```

#### Teacher tip
If counts look wrong, debug detectors — not geocoding. Wrong extract ⇒ wrong map forever.

#### Related code
- CLI: `extract_equipment.py`
- Brain: `extraction/pipeline.py`
- Sensors: `extraction/detectors/*.py`

---

### STEP 2 — `mark_apartments.py` (and optional `mark_streets.py`)

#### Why it exists
We need **landmarks** on the same PDF that also exist in the real world. Lot numbers next to street names are perfect: “55 Cliffside Dr” can be geocoded.

#### What goes in
- Same PDF

#### What comes out
- `output/apartment_marks/apartments.json` — validated apartment/lot candidates
- Annotated PNGs (`page1_apartments.png`, …)
- Text list `apartments.txt`

#### How it thinks
1. Find **street labels** (text containing RD, AVE, DR, CRES, …)
2. Find **standalone integers** that look like large lot glyphs (size filters)
3. Keep a number only if a left/right/above/below neighbor differs by **±1, ±2, or ±3**, and at least one neighbor is **±2** (normal even/odd street addressing)
4. Skip junk: fractions like `3/4`, long IDs, tiny legend digits

Optional sibling: **`mark_streets.py`** only marks street names (magenta squares). Apartments already need streets internally; use `mark_streets.py` when you only want street QA.

#### How to run
```bash
python3 mark_apartments.py --page 1 --show-streets
python3 mark_apartments.py --all                  # all pages
python3 mark_apartments.py --page 1 --show-rejected  # gray = failed adjacency
```

#### Teacher tip
Open the PNG. You should see cyan boxes on **55, 53, 51…** and **36, 34, 32…**, not on small tap boxes like stationing `17` on the road centerline.

---

### STEP 3 — `geocode_apartments.py`

#### Why it exists
PDF gives us “55 near Cliffside.” Geocoding asks: “Where is that address on Earth?” → latitude / longitude.

#### What goes in
- `output/apartment_marks/apartments.json`

#### What comes out
- `output/apartment_geocode/apartment_geocode.json`
- `output/apartment_geocode/apartment_geocode.xlsx`
- Cache file (re-runs are cheap): `geocode_cache.json`

#### How it thinks
1. Build a human label: `Apartment {number}, {street}, Canada`
2. For the API query, prefer civic form with region from config, e.g.  
   `55 Cliffside Dr, Scarborough, Toronto, Ontario, Canada`
3. **Cost-effective strategy:**
   - Try **Nominatim** (OpenStreetMap, free, rate-limited)
   - On miss, optionally **Google Geocoding** (`--fallback-google`)
4. Deduplicate `(number, street)` so you don’t pay twice
5. Disk **cache** so the next run is almost free

#### How to run
```bash
python3 geocode_apartments.py --fallback-google
python3 geocode_apartments.py --limit 20          # classroom smoke test
python3 geocode_apartments.py --provider google   # all Google (costs more)
```

#### Teacher tip
Geocoding is the slow/paid step. Always keep the cache. Wrong region suffix ⇒ addresses land in the wrong city.

---

### STEP 4 — `build_control_points.py --apartments`

#### Why it exists
A **control point** is a known truth: “this PDF pixel is this GPS point.” The transform needs **at least 3** good ones; dozens of apartments make it stronger.

#### What goes in
- `apartment_geocode.json` (lat/lon + pdf_x/pdf_y)

#### What comes out
- `control_points.json`
- Accuracy printout (mean/max error in metres)

#### How it thinks
1. Load OK geocodes (prefer those inside `gps_bbox` if configured)
2. Convert each to `{ name, pdf: {x,y}, gps: {lat,lng}, query }`
3. Skip street-centroid geocodes and drop collapsed GPS (many lots → one pin)
4. **Iteratively drop residual outliers** (addresses that disagree with the group)
5. Save the kept set

Other modes (older / alternate labs): `--intersections`, `--streets`, `--curated`, default house-number pairing. For this project, **`--apartments` is the recommended path** (no hardcoded pins).

#### How to run
```bash
python3 build_control_points.py --apartments
python3 build_control_points.py --apartments --max-error-m 20
```

#### Teacher tip
Aim for mean residual ≤ ~5 m. If mean error is huge, your geocodes or apartment detections are noisy — fix steps 2–3, don’t “fix” the map by guessing.

---

### STEP 5 — `georeference.py`

#### Why it exists
This is the **math engine**. It learns PDF → GPS and applies it to every equipment row. It also helps **generate crop images** when enriching.

#### What goes in
- `control_points.json`
- `equipment_report.json` (from step 1)

#### What comes out
- Updated `equipment_report.json` with `geo: { lat, lng }` on each equipment item
- `output/georef_accuracy.json`
- Crop images under `tap_crops/` and `equipment_crops/` (when enrich attaches crops)

#### How it thinks
1. Load control points as pairs `(pdf_x, pdf_y) ↔ (lon, lat)`
2. Estimate an **affine** transform (`skimage.estimate_transform`)
3. For validation: predict GPS for each control point, measure metres of error (Haversine)
4. For enrich: for every equipment PDF `(x,y)`, compute GPS and write `geo`
5. Optionally render a zoomed PNG crop around the symbol for Excel/map thumbnails

Commands:
- `validate` — only check accuracy  
- `enrich` — write GPS into the report (+ crops)

#### How to run
```bash
python3 georeference.py validate
python3 georeference.py enrich
python3 georeference.py enrich --report equipment_report.json --control control_points.json
```

#### Teacher tip
Affine = translate + rotate + scale + shear. It is stable for a flat neighborhood map. It will not fix a wildly wrong control point — drop outliers instead.

#### About “generate image crop”
Crops are **not** the main product of extract. They are created when:

- `georeference.py enrich` attaches/renders crops for taps & equipment, and/or
- `export_excel.py` calls `ensure_annotated_equipment_crops` (circled symbols for splices, splitters, …)

So in the student mental model: **extract finds objects → enrich/excel take photos of them.**

---

### STEP 6 — `export_excel.py`

#### Why it exists
Engineers want a spreadsheet: one tab per equipment type, with values, pages, lat/lng, and a crop picture.

#### What goes in
- Enriched `equipment_report.json`
- Crop folders (generates missing annotated crops if needed)

#### What comes out
- `output/tap_report.xlsx` (name is historical; includes all equipment types)

#### How it thinks
1. Read report → flatten to rows
2. Group by equipment type → one Excel sheet each
3. Ensure annotated crops exist for non-tap types
4. Embed images with openpyxl

#### How to run
```bash
python3 export_excel.py
python3 export_excel.py --page 1 --output output/page1.xlsx
```

---

### STEP 7 — `plot_map.py` (optional static map)

#### Why it exists
Produces a shareable folder: HTML map + GeoJSON + crops, without needing Angular.

#### What goes in
- Control points + enriched report (+ PDF for cable lines)

#### What comes out
- `map_package/network_map.html`
- `map_package/network.geojson`
- `map_package.zip`

#### How to run
```bash
python3 plot_map.py --no-enrich          # use GPS already in report
python3 plot_map.py                      # re-enrich then plot
python3 plot_map.py --folium              # Folium instead of Google JS HTML
```

**Avoid** `plot_map.py --geocode` in new work — it uses legacy hardcoded street anchors. Prefer apartments → `build_control_points.py --apartments`.

---

## 4. Supporting scripts (also explained)

### `run_pipeline.py`
**Shortcut student version** of extract → enrich → plot_map.  
Assumes `control_points.json` already exists. Does **not** run apartment geocode for you.

```bash
python3 run_pipeline.py --pdf "$HH_PDF_PATH"
```

### `mark_streets.py`
Finds street-name text, draws magenta squares, writes street lists. Good lab before apartments.

```bash
python3 mark_streets.py --page 1
```

### `label_utils.py` (library, not usually run alone)
Shared helpers: crop naming, `render_point_crop`, annotated equipment crops. Used by enrich/excel/map.

### `shared/paths.py`
Central “where do files live?” logic. Job UI sets `HH_*` env vars so the same scripts write into `jobs/{id}/`.

### `shared/geocode.py` / `shared/env.py`
Low-level Google/Nominatim helpers and `.env` loading.

### `calibrate_ui.py` / `calibrate_control_points.py`
Manual or assisted control-point picking when automatic apartments aren’t enough. Teaching: “human-in-the-loop georeferencing.”

```bash
python3 calibrate_ui.py --pdf "$HH_PDF_PATH"
# open http://127.0.0.1:8765
```

### `api/main.py` + `api/pipeline_worker.py`
Backend for the UI: upload PDF, run the **same** script chain in a **parallel** worker, poll status, download Excel, return map points. All `/api/*` routes are **POST**.

### Angular `web/` (`map-view`)
Front end: upload, progress bar, job dropdown, Export Excel, Populate Map on Google Maps.

---

## 5. Parallelism (how the UI is faster)

Same scripts, smarter schedule:

| Can run together | Must wait |
|------------------|-----------|
| `extract_equipment` **and** (`mark_apartments` → geocode → control points) | Enrich needs **both** report + control points |
| | Excel needs enriched report (+ crops) |

So extraction and address/control-point work overlap in time. Geocode still waits for apartment detection.

---

## 6. Classroom lab: “prove you understand”

Run steps 1→7 on a sample PDF, then answer:

1. After step 1, does any equipment have `geo.lat`? (**No** — only after enrich.)
2. Why do we need ±2 neighbors for apartments? (**Even/odd street numbering; filters junk.**)
3. What is a control point? (**A PDF location we also know in GPS.**)
4. Where do crop images come from? (**Mostly enrich + excel, not extract alone.**)
5. If the map is shifted 200 m, which steps do you re-check first? (**Geocode quality & apartment marks, then control-point residuals.**)

---

## 7. Quick reference card

```text
PDF
 ├─ extract_equipment.py          → equipment_report.json (x,y)
 ├─ mark_apartments.py            → apartments.json
 │    └─ geocode_apartments.py    → lat/lon + excel
 │         └─ build_control_points.py --apartments → control_points.json
 └─ georeference.py enrich        → geo + crops
      ├─ export_excel.py          → .xlsx
      └─ plot_map.py              → map_package/   (optional)
```

UI path: **Upload PDF** → same chain inside `jobs/{id}/` → **Export Excel** / **Populate Map**.

---

## See also

- [ARCHITECTURE.md](ARCHITECTURE.md) — system design
- [HOW_TO_RUN.md](HOW_TO_RUN.md) — env, BE/FE startup
- [FLOWS.md](FLOWS.md) — sequence diagrams
- [CODE_GUIDE.md](CODE_GUIDE.md) — short file index
