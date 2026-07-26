"""
Auto-build control_points.json from PDF street labels + geocoding.

Extracts street-name text positions directly from the PDF (no manual x,y),
geocodes them via Nominatim, picks well-spread anchors, and validates accuracy.

Usage:
    python3 build_control_points.py              # page 1, 8 points
    python3 build_control_points.py --page 1 --count 10
    python3 build_control_points.py --dry-run  # show candidates only
"""

from __future__ import annotations

import argparse
import math
import re
import ssl
import time
from pathlib import Path

import certifi
import fitz
from geopy.geocoders import Nominatim

from georeference import (
    compute_affine_transform,
    save_control_points,
    validate_transform,
)

from shared.paths import get_paths

BASE = Path(__file__).resolve().parent
_paths = get_paths()
PDF_PATH = _paths.pdf
CONTROL_JSON = _paths.control_points
ACCURACY_JSON = _paths.output / "georef_accuracy.json"

# Main map area on page 1 (exclude title block / legend margins)
MAP_BBOX = (120, 120, 2150, 1320)

STREET_SUFFIX = re.compile(
    r"\b(RD|ROAD|AVE|AVENUE|LN|LANE|DR|DRIVE|ST|STREET|CRES|BLVD|WAY|CS)\b",
    re.I,
)

SKIP_PATTERNS = re.compile(
    r"(^\d+\s*-?\s*WAY$|DISTANCE|SYMBOL|LEGEND|PLAN VIEW|SCALE|"
    r"COPYRIGHT|HORIZONTAL|VERTICAL|^[0-9]+$|MHZ|ES PAD)",
    re.I,
)

GEOCODE_SUFFIX = "Scarborough, Toronto, Ontario, Canada"

# Major roads on this drawing — spread across the map (PDF positions from text)
PREFERRED_STREETS = [
    "Sandown Lane",
    "Kingston Rd",
    "Cliffside Dr",
    "Danforth Ave",
    "Aylesford Dr",
    "Highview Ave",
    "Pinegrove Ave",
    "Kingston Rd",  # second instance — south section
]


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
            if re.search(r"T\d{5,}|^\d{4}\s", text):
                continue
            if not STREET_SUFFIX.search(text):
                continue

            b = line["bbox"]
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue

            found.append({
                "name": _clean_street_name(text),
                "raw_text": text,
                "pdf_x": round(cx, 1),
                "pdf_y": round(cy, 1),
                "page": page_num,
            })

    return found


def _clean_street_name(text: str) -> str:
    """Normalize street label for display and geocoding."""
    t = re.sub(r"\s+", " ", text.strip())
    # Drop leading lot numbers like "2217 KINGSTON RD" → keep full for geocode
    return t.title()


def dedupe_by_street(labels: list[dict]) -> list[dict]:
    """
    One entry per street name — pick the label closest to map centre
    (avoids title-block duplicates).
    """
    cx_map = (MAP_BBOX[0] + MAP_BBOX[2]) / 2
    cy_map = (MAP_BBOX[1] + MAP_BBOX[3]) / 2

    groups: dict[str, list[dict]] = {}
    for lbl in labels:
        key = lbl["name"].upper()
        groups.setdefault(key, []).append(lbl)

    out = []
    for _key, items in groups.items():
        best = min(
            items,
            key=lambda p: math.hypot(p["pdf_x"] - cx_map, p["pdf_y"] - cy_map),
        )
        out.append(best)
    return out


def find_preferred_anchors(page, page_num: int) -> list[dict]:
    """Pick major-road labels spread across the map (best for georef)."""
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
    """Pick `count` points spread across the PDF map area (greedy max-min)."""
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


def geocode_street(name: str, geolocator) -> tuple[float, float] | None:
    """Geocode street name; try full address then street only."""
    queries = [
        f"{name}, {GEOCODE_SUFFIX}",
        f"{name}, Toronto, Ontario, Canada",
    ]
    for query in queries:
        time.sleep(1.1)
        try:
            loc = geolocator.geocode(query)
        except Exception as exc:
            print(f"  Geocode error: {exc}")
            continue
        if loc:
            return loc.latitude, loc.longitude
    return None


def build_points(
    page_num: int = 1,
    count: int = 8,
    dry_run: bool = False,
    curated: bool = False,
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
        else:
            raw = extract_street_labels(page, page_num)
            unique = dedupe_by_street(raw)
            spread = find_preferred_anchors(page, page_num)
            if len(spread) < 4:
                spread = select_spread(unique, count)

        print(f"\nPage {page_num}: {len(raw) if raw else len(spread)} street labels in map area")
        print(f"  Unique streets: {len(unique) if unique else len(spread)}")
        print(f"  Selected anchors: {len(spread)}\n")

        if dry_run:
            print(f"{'PDF x':>8} {'PDF y':>8}  Street")
            print("-" * 50)
            for s in spread:
                print(f"{s['pdf_x']:8.1f} {s['pdf_y']:8.1f}  {s['name']}")
            return []

        # Snapshot spread before closing PDF
        selected = list(spread)

    ctx = ssl.create_default_context(cafile=certifi.where())
    geolocator = Nominatim(user_agent="hh-telecom-gis-control-points-v1", ssl_context=ctx)

    control_points = []
    for s in selected:
        print(f"  Geocoding: {s['name'][:40]}")
        result = geocode_street(s["name"], geolocator)
        if not result:
            print(f"    ✗ failed — skipped")
            continue
        lat, lon = result
        query = f"{s['name']}, {GEOCODE_SUFFIX}"
        control_points.append({
            "name": s["name"],
            "pdf": {"x": s["pdf_x"], "y": s["pdf_y"]},
            "gps": {"lat": lat, "lng": lon},
            "query": query,
            "page": page_num,
            "source": "auto_pdf_text",
        })
        print(f"    ✓ PDF ({s['pdf_x']}, {s['pdf_y']}) → {lat:.6f}, {lon:.6f}")

    return control_points


def main() -> int:
    parser = argparse.ArgumentParser(description="Auto-build control points from PDF")
    parser.add_argument("--page", type=int, default=1, help="PDF page (default 1)")
    parser.add_argument("--count", type=int, default=8, help="Number of anchors (default 8)")
    parser.add_argument("--dry-run", action="store_true", help="Show candidates, no geocode")
    parser.add_argument("--curated", action="store_true", help="Use curated major-road anchors")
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

    points = build_points(
        page_num=args.page,
        count=args.count,
        dry_run=args.dry_run,
        curated=args.curated,
    )
    if args.dry_run:
        return 0

    if len(points) < 3:
        print(f"\nOnly {len(points)} points geocoded — need at least 3.")
        return 1

    save_control_points(points, CONTROL_JSON)
    print(f"\nSaved {len(points)} control points → {CONTROL_JSON}")

    from georeference import load_control_points

    loaded = load_control_points(CONTROL_JSON)
    tform = compute_affine_transform(loaded)
    accuracy = validate_transform(loaded, tform, args.warn_m)

    ACCURACY_JSON.parent.mkdir(parents=True, exist_ok=True)
    ACCURACY_JSON.write_text(
        __import__("json").dumps(accuracy, indent=2) + "\n"
    )

    print(f"\n{'='*50}")
    print("  GEOREF ACCURACY")
    print(f"{'='*50}")
    print(f"  Mean error : {accuracy['mean_error_m']} m")
    print(f"  Max error  : {accuracy['max_error_m']} m")
    print(f"  RMSE       : {accuracy['rmse_m']} m")
    if accuracy["warning"]:
        print(f"\n  ⚠️  {accuracy['warning_message']}")
        print("  Tip: some streets may geocode to wrong location.")
        print("  Edit control_points.json to fix individual GPS values.")
    else:
        print("\n  ✓ Within tolerance — run: python3 plot_map.py")

    print(f"\n  Report → {ACCURACY_JSON}")
    print("\nNext:")
    print("  python3 georeference.py enrich")
    print("  python3 plot_map.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
