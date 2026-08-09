# How we improved map results

This note explains the accuracy and map-overlay improvements in the pipeline.
It is drawing-agnostic: set `geocode.region_suffix` / control points per project; do not commit client PDFs or generated site packages.

## Georeferencing accuracy

### Problem

Apartment/lot geocodes were treated as ground truth even when the provider returned a **street centroid** (same lat/lng for many different house numbers). A single loose residual cut (≈80 m, one pass) left many bad anchors in the affine fit.

Typical symptom: mean residual well above the 5 m warning (e.g. ~15 m mean, ~70 m max) and a “recalibrate” warning.

### Fixes

1. **House-level geocode gate** (`geocode_apartments.py`)
   - Accept hits that look like a civic address (house number in the display address, Google `ROOFTOP` / `RANGE_INTERPOLATED`, Nominatim house details).
   - Reject street-only hits; with `--fallback-google`, retry those with Google instead of caching the centroid as OK.

2. **Collapsed-GPS filter** (`build_control_points.py`)
   - Drop groups where many different lots share nearly the same lat/lng (street pin collapse).

3. **Iterative residual filter** (`build_control_points.py`)
   - Fit affine → drop outliers using `min(max_error_m, MAD gate)` → re-fit.
   - Default `--max-error-m` tightened to **20 m**.
   - Optional polish toward mean residual ≤ ~5 m when enough anchors remain.

4. **Prefer in-plan GPS bbox** (existing) plus house-level preference before residual trimming.

### Expected outcome

On a well-marked plan with good apartment geocodes, control-point residuals should land near:

| Metric | Before (noisy anchors) | After (filtered anchors) |
|--------|------------------------|---------------------------|
| Mean error | often ≫ 5 m | typically ≤ ~5 m |
| Max error | tens of metres | roughly ≤ ~10 m |
| Warning | recalibrate | within tolerance |

Exact numbers depend on the drawing and geocoder. Always check `output/georef_accuracy.json` after:

```bash
python3 build_control_points.py --apartments
python3 georeference.py validate
```

## Cable / plan line overlay

### Problem

PDF plant drawings contain many vector strokes (trunks, construction lines). Extraction returned **0** segments because:

- PyMuPDF line items are `('l', p1, p2)` but code only read one point.
- Filters required stroke width ≥ 1.2, while many plans use width ≈ 0 black vectors.
- The Google Maps HTML viewer did not draw polylines.

### Fixes

1. **Robust trunk extraction** (`plot_map.py` → `extract_trunk_lines`)
   - Read both endpoints; keep dark strokes inside `geocode.map_bbox`.
   - Chain nearby segments into longer polylines; optional thin filled bars as centerlines.
   - Default to **page 1** only (same sheet the affine is fit to).

2. **Flag-based drawing** (opt-in)
   - Config: `cables.draw_lines: false` by default.
   - CLI: `--draw-lines` / `--no-lines`.
   - Static HTML: checkbox when lines were baked in.
   - Angular: Layers → **Draw lines** (calls `POST /api/jobs/map/lines` only when enabled).

```bash
# markers only
python3 plot_map.py --no-enrich --no-zip

# markers + traced lines
python3 plot_map.py --no-enrich --no-zip --draw-lines
```

## What stays local (do not commit)

Keep client / site artifacts out of git:

- Source PDFs (`*.pdf`, `data/pdfs/`)
- `equipment_report.json`, `output/`, `jobs/`, `map_package/`
- Crop folders, Excel exports
- `.env` (API keys)

Regenerate control points and maps per drawing on each machine or job workspace.

## Quick verification checklist

1. `python3 build_control_points.py --apartments` → mean error ≤ warn threshold.
2. `python3 georeference.py enrich` → equipment gets `geo`.
3. `python3 plot_map.py --no-enrich --no-zip` → map without lines.
4. `python3 plot_map.py --no-enrich --no-zip --draw-lines` → lines appear; toggle works in HTML.
5. UI: completed job → Populate Map → optional **Draw lines**.
