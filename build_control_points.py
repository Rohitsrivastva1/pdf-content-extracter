"""
Auto-build control_points.json from PDF labels + geocoding.

Default mode: house / apartment numbers + nearest street → Google civic
address geocode (much tighter than street-name or intersection-only).

Usage:
    python3 build_control_points.py                    # addresses (default)
    python3 build_control_points.py --intersections    # street corners
    python3 build_control_points.py --streets          # bare street names
    python3 build_control_points.py --page 1 --dry-run

Set the key in .env (gitignored) or the environment:
    GOOGLE_MAPS_API_KEY=...
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

import fitz

from georeference import (
    compute_affine_transform,
    load_control_points,
    save_control_points,
    validate_transform,
)
from shared.env import load_dotenv
from shared.geocode import geocode_address, geocode_provider_label
from shared.paths import get_paths

BASE = Path(__file__).resolve().parent
_paths = get_paths()
PDF_PATH = _paths.pdf
CONTROL_JSON = _paths.control_points
ACCURACY_JSON = _paths.output / "georef_accuracy.json"

# Main map area on page 1 (exclude title block / legend margins)
MAP_BBOX = (120, 120, 2150, 1320)

# Reject geocodes outside this Scarborough plan envelope (Birchcliffe–Cliffside)
GPS_BBOX = (43.7010, 43.7075, -79.2555, -79.2470)  # south, north, west, east


STREET_SUFFIX = re.compile(
    r"\b(RD|ROAD|AVE|AVENUE|LN|LANE|DR|DRIVE|ST|STREET|CRES|CRESCENT|BLVD|WAY|CS)\b",
    re.I,
)

SKIP_PATTERNS = re.compile(
    r"(^\d+\s*-?\s*WAY$|DISTANCE|SYMBOL|LEGEND|PLAN VIEW|SCALE|"
    r"COPYRIGHT|HORIZONTAL|VERTICAL|^[0-9]+$|MHZ|ES PAD)",
    re.I,
)

# Embedded "2201 KINGSTON RD" / "22 EAST HAVEN DR"
EMBEDDED_ADDR = re.compile(
    r"(?<!\d)(\d{1,5})\s+"
    r"([A-Za-z][A-Za-z0-9'.\-]*(?:\s+[A-Za-z][A-Za-z0-9'.\-]*){0,4}\s+"
    r"(?:RD|ROAD|AVE|AVENUE|LN|LANE|DR|DRIVE|ST|STREET|CRES|CRESCENT|BLVD|WAY))\b",
    re.I,
)

GEOCODE_SUFFIX = "Scarborough, Toronto, Ontario, Canada"

PREFERRED_STREETS = [
    "Sandown Lane",
    "Kingston Rd",
    "Cliffside Dr",
    "Danforth Ave",
    "Aylesford Dr",
    "Highview Ave",
    "Pinegrove Ave",
    "Kingston Rd",
]

PREFERRED_INTERSECTIONS = [
    {"streets": ("Kingston Rd", "Cliffside Dr"), "pdf_x": 885.0, "pdf_y": 430.0},
    {"streets": ("Kingston Rd", "Highview Ave"), "pdf_x": 695.0, "pdf_y": 650.0},
    {"streets": ("Claremore Ave", "Sandown Lane"), "pdf_x": 725.0, "pdf_y": 365.0},
    {"streets": ("Margate Cres", "Cliffside Dr"), "pdf_x": 1420.0, "pdf_y": 470.0},
    {"streets": ("Cliffside Dr", "Aylesford Dr"), "pdf_x": 1180.0, "pdf_y": 700.0},
    {"streets": ("Danforth Ave", "Highview Ave"), "pdf_x": 520.0, "pdf_y": 900.0},
]

# Prefer addresses on these streets for well-spread anchors
# (Highview omitted — Google often geocodes the wrong Highview corridor)
PREFERRED_ADDRESS_STREETS = (
    "Cliffside Dr",
    "Margate Cres",
    "Kingston Rd",
    "Sandown Lane",
    "Claremore Ave",
    "Aylesford Dr",
    "East Haven Dr",
    "Danforth Ave",
)


def extract_street_labels(page, page_num: int, bbox=MAP_BBOX) -> list[dict]:
    """Find street-name text spans inside the map bounding box."""
    x0, y0, x1, y1 = bbox
    found = []

    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            text = "".join(s["text"] for s in line["spans"]).strip()
            if len(text) < 5 or len(text) > 45:
                continue
            if SKIP_PATTERNS.search(text):
                continue
            if re.search(r"T\d{5,}|^\d{4}\s", text) and not EMBEDDED_ADDR.search(text):
                continue
            if not STREET_SUFFIX.search(text):
                continue

            b = line["bbox"]
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue

            found.append({
                "name": _street_name_only(text),
                "raw_text": text,
                "pdf_x": round(cx, 1),
                "pdf_y": round(cy, 1),
                "page": page_num,
            })

    return found


def _clean_street_name(text: str) -> str:
    t = re.sub(r"\s+", " ", text.strip())
    return t.title()


def _street_name_only(text: str) -> str:
    """Strip work-order / house prefixes → 'Kingston Rd'."""
    t = re.sub(r"^T\d+\s*-\s*", "", text.strip(), flags=re.I)
    m = EMBEDDED_ADDR.search(t)
    if m:
        return _clean_street_name(m.group(2))
    t = re.sub(r"^\d{1,5}\s+", "", t)
    return _clean_street_name(t)


def dedupe_by_street(labels: list[dict]) -> list[dict]:
    cx_map = (MAP_BBOX[0] + MAP_BBOX[2]) / 2
    cy_map = (MAP_BBOX[1] + MAP_BBOX[3]) / 2
    groups: dict[str, list[dict]] = {}
    for lbl in labels:
        groups.setdefault(lbl["name"].upper(), []).append(lbl)
    out = []
    for items in groups.values():
        best = min(
            items,
            key=lambda p: math.hypot(p["pdf_x"] - cx_map, p["pdf_y"] - cy_map),
        )
        out.append(best)
    return out


def find_preferred_anchors(page, page_num: int) -> list[dict]:
    all_labels = dedupe_by_street(extract_street_labels(page, page_num))
    by_key = {lbl["name"].upper(): lbl for lbl in all_labels}
    selected = []
    used_positions = []
    for target in PREFERRED_STREETS:
        t = target.upper()
        lbl = None
        for key, candidate in by_key.items():
            if t.split()[0] in key:
                too_close = any(
                    math.hypot(candidate["pdf_x"] - p[0], candidate["pdf_y"] - p[1]) < 120
                    for p in used_positions
                )
                if not too_close:
                    lbl = candidate
                    break
        if lbl:
            selected.append(lbl)
            used_positions.append((lbl["pdf_x"], lbl["pdf_y"]))
    if len(selected) < 4:
        return select_spread(all_labels, min(8, len(all_labels)))
    return selected


def select_spread(candidates: list[dict], count: int) -> list[dict]:
    if len(candidates) <= count:
        return candidates
    remaining = list(candidates)
    selected = [min(remaining, key=lambda p: p["pdf_x"] + p["pdf_y"])]
    remaining.remove(selected[0])
    while len(selected) < count and remaining:
        best = None
        best_score = -1
        for cand in remaining:
            score = min(
                math.hypot(cand["pdf_x"] - s["pdf_x"], cand["pdf_y"] - s["pdf_y"])
                for s in selected
            )
            if score > best_score:
                best_score = score
                best = cand
        selected.append(best)
        remaining.remove(best)
    return selected


def find_intersection_anchors(page, page_num: int) -> list[dict]:
    _ = (page, page_num)
    anchors = []
    for item in PREFERRED_INTERSECTIONS:
        a, b = item["streets"]
        anchors.append({
            "name": f"{a} × {b}",
            "streets": (a, b),
            "pdf_x": item["pdf_x"],
            "pdf_y": item["pdf_y"],
            "page": page_num,
        })
    return anchors


def _plausible_house_number(num: int, street: str) -> bool:
    """Filter tap/legend digits from real civic numbers for this neighbourhood."""
    s = street.upper()
    if "HIGHVIEW" in s:
        # Google often resolves Highview Ave to the wrong corridor — skip for now
        return False
    if "KINGSTON" in s:
        return 2000 <= num <= 2600
    if "DANFORTH" in s:
        return (1 <= num <= 400) or (2000 <= num <= 3600)
    # Typical residential lots on this sheet
    return 10 <= num <= 300


def extract_embedded_addresses(page, page_num: int, bbox=MAP_BBOX) -> list[dict]:
    """Parse full '2223 KINGSTON RD' style labels from PDF text."""
    x0, y0, x1, y1 = bbox
    found = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            text = "".join(s["text"] for s in line["spans"]).strip()
            b = line["bbox"]
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue
            for m in EMBEDDED_ADDR.finditer(text):
                num = int(m.group(1))
                street = _clean_street_name(m.group(2))
                if not _plausible_house_number(num, street):
                    continue
                # Work-order "2201 Kingston Rd" also appears far south of Kingston —
                # keep only labels near the Kingston corridor on this sheet.
                if "KINGSTON" in street.upper() and not (250 <= cy <= 560):
                    continue
                found.append({
                    "name": f"{num} {street}",
                    "house": num,
                    "street": street,
                    "pdf_x": round(cx, 1),
                    "pdf_y": round(cy, 1),
                    "page": page_num,
                    "kind": "embedded",
                    "dist": 0.0,
                })
    by_key: dict[tuple, dict] = {}
    for a in found:
        key = (a["house"], a["street"].upper())
        by_key[key] = a
    return list(by_key.values())


def extract_house_number_labels(page, page_num: int, bbox=MAP_BBOX) -> list[dict]:
    """
    Standalone lot/house numbers near street labels.
    Uses bbox size to prefer lot text over tiny legend / tap digits.
    """
    x0, y0, x1, y1 = bbox
    streets = extract_street_labels(page, page_num, bbox)
    houses = []

    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            text = "".join(s["text"] for s in line["spans"]).strip()
            if not re.fullmatch(r"[1-9]\d{0,3}", text):
                continue
            b = line["bbox"]
            w, h = b[2] - b[0], b[3] - b[1]
            # Lot labels on this sheet are typically ~11–22 wide, ~9–16 tall
            if not (9.0 <= w <= 26.0 and 8.0 <= h <= 18.0):
                continue
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue
            num = int(text)
            houses.append({"house": num, "pdf_x": round(cx, 1), "pdf_y": round(cy, 1)})

    paired = []
    for h in houses:
        best = None
        best_d = 1e9
        for s in streets:
            d = math.hypot(h["pdf_x"] - s["pdf_x"], h["pdf_y"] - s["pdf_y"])
            if d < best_d:
                best_d = d
                best = s
        if not best or best_d > 160:
            continue
        street = best["name"]
        if not _plausible_house_number(h["house"], street):
            continue
        paired.append({
            "name": f"{h['house']} {street}",
            "house": h["house"],
            "street": street,
            "pdf_x": h["pdf_x"],
            "pdf_y": h["pdf_y"],
            "page": page_num,
            "kind": "paired",
            "dist": round(best_d, 1),
        })

    by_key: dict[tuple, dict] = {}
    for a in paired:
        key = (a["house"], a["street"].upper())
        if key not in by_key or a["dist"] < by_key[key]["dist"]:
            by_key[key] = a
    return list(by_key.values())


def find_address_anchors(page, page_num: int, count: int = 12) -> list[dict]:
    """
    Build a well-spread set of civic address anchors from the PDF.
    Prefers embedded full addresses, then house# + nearest street.
    """
    embedded = extract_embedded_addresses(page, page_num)
    paired = extract_house_number_labels(page, page_num)

    # Prefer preferred streets; keep embedded first
    pool: list[dict] = []
    seen: set[tuple] = set()
    for src in (embedded, paired):
        for a in src:
            key = (a["house"], a["street"].upper())
            if key in seen:
                continue
            seen.add(key)
            pool.append(a)

    if not pool:
        return []

    # Score: preferred street + closer to street label + spatial spread later
    preferred_u = [s.upper() for s in PREFERRED_ADDRESS_STREETS]

    def score(a: dict) -> float:
        street_bonus = 0.0
        for i, pref in enumerate(preferred_u):
            if pref in a["street"].upper():
                street_bonus = 1000 - i * 40
                break
        kind_bonus = 200 if a.get("kind") == "embedded" else 0
        return street_bonus + kind_bonus - float(a.get("dist") or 0)

    pool.sort(key=score, reverse=True)

    # Greedy: take top candidates but enforce spatial spread + street diversity
    selected: list[dict] = []
    street_counts: dict[str, int] = {}
    for cand in pool:
        if len(selected) >= count:
            break
        skey = cand["street"].upper()
        if street_counts.get(skey, 0) >= 3:
            continue
        too_close = any(
            math.hypot(cand["pdf_x"] - s["pdf_x"], cand["pdf_y"] - s["pdf_y"]) < 90
            for s in selected
        )
        if too_close and len(selected) >= 3:
            continue
        selected.append(cand)
        street_counts[skey] = street_counts.get(skey, 0) + 1

    if len(selected) < min(4, count):
        # Fallback: pure spatial spread from pool
        selected = select_spread(pool, min(count, len(pool)))

    return selected


def _gps_in_bbox(lat: float, lon: float) -> bool:
    south, north, west, east = GPS_BBOX
    return south <= lat <= north and west <= lon <= east


def geocode_civic(house: int, street: str) -> tuple[float, float, str, str] | None:
    queries = [
        f"{house} {street}, {GEOCODE_SUFFIX}",
        f"{house} {street}, Scarborough, ON, Canada",
        f"{house} {street}, Toronto, Ontario, Canada",
    ]
    result = geocode_address(queries)
    if not result:
        return None
    lat, lon, query, provider = result
    if not _gps_in_bbox(lat, lon):
        print(f"    ✗ outside plan bbox — skipped ({lat:.5f}, {lon:.5f})")
        return None
    return lat, lon, query, provider


def geocode_intersection(street_a: str, street_b: str) -> tuple[float, float, str, str] | None:
    queries = [
        f"{street_a} & {street_b}, {GEOCODE_SUFFIX}",
        f"{street_a} and {street_b}, {GEOCODE_SUFFIX}",
        f"{street_a} & {street_b}, Toronto, Ontario, Canada",
    ]
    return geocode_address(queries)


def geocode_street(name: str) -> tuple[float, float, str, str] | None:
    queries = [
        f"{name}, {GEOCODE_SUFFIX}",
        f"{name}, Toronto, Ontario, Canada",
    ]
    return geocode_address(queries)


def build_points(
    page_num: int = 1,
    count: int = 12,
    dry_run: bool = False,
    curated: bool = False,
    mode: str = "addresses",
) -> list[dict]:
    with fitz.open(PDF_PATH) as doc:
        page = doc[page_num - 1]

        if curated:
            from configs.curated_anchors import CURATED_ANCHORS

            spread = [
                {
                    "name": a["name"],
                    "pdf_x": a["pdf_x"],
                    "pdf_y": a["pdf_y"],
                    "page": page_num,
                }
                for a in CURATED_ANCHORS
            ]
            raw, unique = [], []
            mode = "curated_streets"
        elif mode == "addresses":
            raw = extract_street_labels(page, page_num)
            unique = dedupe_by_street(raw)
            spread = find_address_anchors(page, page_num, count=count)
            emb = sum(1 for s in spread if s.get("kind") == "embedded")
            print(f"\nPage {page_num}: address candidates selected")
            print(f"  Street labels: {len(raw)} ({len(unique)} unique)")
            print(f"  Mode: addresses (embedded={emb}, paired={len(spread) - emb})")
            print(f"  Selected anchors: {len(spread)}\n")
        elif mode == "intersections":
            raw = extract_street_labels(page, page_num)
            unique = dedupe_by_street(raw)
            spread = find_intersection_anchors(page, page_num)
            print(f"\nPage {page_num}: {len(raw)} street labels in map area")
            print(f"  Unique streets: {len(unique)}")
            print(f"  Mode: intersections")
            print(f"  Selected anchors: {len(spread)}\n")
        else:
            raw = extract_street_labels(page, page_num)
            unique = dedupe_by_street(raw)
            spread = find_preferred_anchors(page, page_num)
            if len(spread) < 4:
                spread = select_spread(unique, count)
            print(f"\nPage {page_num}: {len(raw)} street labels in map area")
            print(f"  Unique streets: {len(unique)}")
            print(f"  Mode: streets")
            print(f"  Selected anchors: {len(spread)}\n")

        if dry_run:
            print(f"{'PDF x':>8} {'PDF y':>8}  Anchor")
            print("-" * 60)
            for s in spread:
                extra = f"  [{s.get('kind')}]" if s.get("kind") else ""
                print(f"{s['pdf_x']:8.1f} {s['pdf_y']:8.1f}  {s['name']}{extra}")
            return []

        selected = list(spread)

    print(f"  Provider: {geocode_provider_label()}\n")

    control_points = []
    for s in selected:
        print(f"  Geocoding: {s['name'][:50]}")
        if s.get("house") is not None and s.get("street"):
            result = geocode_civic(int(s["house"]), s["street"])
        elif s.get("streets"):
            result = geocode_intersection(s["streets"][0], s["streets"][1])
        else:
            result = geocode_street(s["name"])
        if not result:
            print("    ✗ failed — skipped")
            continue
        lat, lon, query, provider = result
        control_points.append({
            "name": s["name"],
            "pdf": {"x": s["pdf_x"], "y": s["pdf_y"]},
            "gps": {"lat": lat, "lng": lon},
            "query": query,
            "page": page_num,
            "source": f"auto_{mode}_{provider}",
            "kind": s.get("kind") or mode,
        })
        print(f"    ✓ PDF ({s['pdf_x']}, {s['pdf_y']}) → {lat:.6f}, {lon:.6f}")

    if mode == "addresses" and len(control_points) >= 4:
        control_points = _drop_residual_outliers(control_points, max_error_m=120.0)

    return control_points


def _drop_residual_outliers(points: list[dict], max_error_m: float = 120.0) -> list[dict]:
    """Fit affine, drop anchors with large residuals, keep consistent set."""
    from georeference import pdf_to_gps, _meters_between

    flat = [
        {
            "name": p["name"],
            "pdf_x": p["pdf"]["x"],
            "pdf_y": p["pdf"]["y"],
            "lat": p["gps"]["lat"],
            "lon": p["gps"]["lng"],
        }
        for p in points
    ]
    try:
        tform = compute_affine_transform(flat)
    except Exception:
        return points

    kept = []
    dropped = []
    for p, f in zip(points, flat):
        pred_lat, pred_lon = pdf_to_gps(tform, f["pdf_x"], f["pdf_y"])
        err = _meters_between(f["lat"], f["lon"], pred_lat, pred_lon)
        if err <= max_error_m:
            kept.append(p)
        else:
            dropped.append((p["name"], round(err, 1)))

    if len(kept) < 3:
        return points
    if dropped:
        print("\n  Dropped residual outliers:")
        for name, err in dropped:
            print(f"    - {name} ({err} m)")
        print(f"  Kept {len(kept)} address anchors\n")
    return kept


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Auto-build control points from PDF")
    parser.add_argument("--page", type=int, default=1, help="PDF page (default 1)")
    parser.add_argument("--count", type=int, default=12, help="Number of address anchors")
    parser.add_argument("--dry-run", action="store_true", help="Show candidates, no geocode")
    parser.add_argument("--curated", action="store_true", help="Use curated major-road anchors")
    parser.add_argument(
        "--intersections",
        action="store_true",
        help="Use street-intersection anchors instead of house numbers",
    )
    parser.add_argument(
        "--streets",
        action="store_true",
        help="Geocode bare street names (least accurate)",
    )
    parser.add_argument("--warn-m", type=float, default=5.0, help="Warning threshold metres")
    parser.add_argument("--pdf", type=Path, default=None, help="Source PDF")
    args = parser.parse_args()

    get_paths.cache_clear()
    global PDF_PATH, CONTROL_JSON, ACCURACY_JSON
    paths = get_paths(args.pdf)
    PDF_PATH = paths.pdf
    CONTROL_JSON = paths.control_points
    ACCURACY_JSON = paths.output / "georef_accuracy.json"

    if not PDF_PATH.exists():
        print(f"PDF not found: {PDF_PATH}")
        print("Pass --pdf, set HH_PDF_PATH, or put the file in data/pdfs/.")
        return 1

    if args.curated:
        mode = "curated"
    elif args.streets:
        mode = "streets"
    elif args.intersections:
        mode = "intersections"
    else:
        mode = "addresses"

    points = build_points(
        page_num=args.page,
        count=args.count,
        dry_run=args.dry_run,
        curated=args.curated,
        mode=mode,
    )
    if args.dry_run:
        return 0

    if len(points) < 3:
        print(f"\nOnly {len(points)} points geocoded — need at least 3.")
        return 1

    save_control_points(points, CONTROL_JSON)
    print(f"\nSaved {len(points)} control points → {CONTROL_JSON}")

    loaded = load_control_points(CONTROL_JSON)
    tform = compute_affine_transform(loaded)
    accuracy = validate_transform(loaded, tform, args.warn_m)

    ACCURACY_JSON.parent.mkdir(parents=True, exist_ok=True)
    ACCURACY_JSON.write_text(json.dumps(accuracy, indent=2) + "\n")

    print(f"\n{'='*50}")
    print("  GEOREF ACCURACY")
    print(f"{'='*50}")
    print(f"  Mean error : {accuracy['mean_error_m']} m")
    print(f"  Max error  : {accuracy['max_error_m']} m")
    print(f"  RMSE       : {accuracy['rmse_m']} m")
    if accuracy["warning"]:
        print(f"\n  ⚠️  {accuracy['warning_message']}")
        print("  Tip: inspect per_point errors in the accuracy report.")
    else:
        print("\n  ✓ Within tolerance — run: python3 plot_map.py")

    print(f"\n  Report → {ACCURACY_JSON}")
    print("\nNext:")
    print("  python3 georeference.py enrich")
    print("  python3 plot_map.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
