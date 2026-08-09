"""
Auto-build control_points.json from PDF labels + geocoding.

Preferred (no hardcoded GPS anchors — uses apartment marks you already geocoded):
    python3 build_control_points.py --apartments

Other modes:
    python3 build_control_points.py                    # addresses (default)
    python3 build_control_points.py --intersections    # street corners
    python3 build_control_points.py --streets          # bare street names
    python3 build_control_points.py --page 1 --dry-run

Region / preferred lists live in configs/map_config.yaml → geocode:
(or HH_GEOCODE_REGION).

Set the key in .env (gitignored) or the environment:
    GOOGLE_MAPS_API_KEY=...
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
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

import yaml

try:
    from geocode_apartments import is_house_level_geocode
except ImportError:  # pragma: no cover
    def is_house_level_geocode(*_a, **_k):  # type: ignore
        return True

BASE = Path(__file__).resolve().parent
_paths = get_paths()
PDF_PATH = _paths.pdf
CONTROL_JSON = _paths.control_points
ACCURACY_JSON = _paths.output / "georef_accuracy.json"
CONFIG_YAML = BASE / "configs" / "map_config.yaml"

# Defaults — overridden by configs/map_config.yaml → geocode:
_GEOCODE_DEFAULTS = {
    "region_suffix": "",
    "region_fallbacks": [],
    "map_bbox": None,
    "gps_bbox": None,
    "preferred_streets": [],
    "preferred_address_streets": [],
    "preferred_intersections": [],
}


def load_geocode_config() -> dict:
    """Load region/street bias from YAML (drawing-specific, not hardcoded)."""
    cfg = dict(_GEOCODE_DEFAULTS)
    if CONFIG_YAML.exists():
        with CONFIG_YAML.open() as f:
            raw = yaml.safe_load(f) or {}
        section = dict(raw.get("geocode") or {})
        cfg.update({k: section[k] for k in cfg if k in section})
    # Env overrides for quick region swaps without editing YAML
    import os

    if os.environ.get("HH_GEOCODE_REGION"):
        cfg["region_suffix"] = os.environ["HH_GEOCODE_REGION"].strip()
    return cfg


GEO = load_geocode_config()

# Active map bbox (PDF units). Full-page fallback when config leaves it null.
MAP_BBOX = tuple(GEO["map_bbox"]) if GEO.get("map_bbox") else (0, 0, 10000, 10000)
GPS_BBOX = tuple(GEO["gps_bbox"]) if GEO.get("gps_bbox") else None
GEOCODE_SUFFIX = (GEO.get("region_suffix") or "").strip()
REGION_FALLBACKS = list(GEO.get("region_fallbacks") or [])
PREFERRED_STREETS = list(GEO.get("preferred_streets") or [])
PREFERRED_ADDRESS_STREETS = list(GEO.get("preferred_address_streets") or [])
PREFERRED_INTERSECTIONS = list(GEO.get("preferred_intersections") or [])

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
    """Pick street labels for --streets mode. Uses PDF streets; optional YAML bias."""
    all_labels = dedupe_by_street(extract_street_labels(page, page_num))
    if not PREFERRED_STREETS:
        return select_spread(all_labels, min(8, len(all_labels)))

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
    """
    Intersection anchors for --intersections mode.
    Uses YAML seeds when provided; otherwise pairs nearby PDF street labels.
    """
    if PREFERRED_INTERSECTIONS:
        anchors = []
        for item in PREFERRED_INTERSECTIONS:
            streets = item.get("streets") or ()
            if len(streets) < 2:
                continue
            a, b = streets[0], streets[1]
            anchors.append({
                "name": f"{a} × {b}",
                "streets": (a, b),
                "pdf_x": float(item.get("pdf_x", 0)),
                "pdf_y": float(item.get("pdf_y", 0)),
                "page": page_num,
            })
        return anchors

    # Auto: pair distinct streets whose labels are close on the PDF
    labels = dedupe_by_street(extract_street_labels(page, page_num))
    pairs = []
    for i, a in enumerate(labels):
        for b in labels[i + 1 :]:
            d = math.hypot(a["pdf_x"] - b["pdf_x"], a["pdf_y"] - b["pdf_y"])
            if 40 <= d <= 350:
                pairs.append((d, a, b))
    pairs.sort(key=lambda t: t[0])
    anchors = []
    used = set()
    for _d, a, b in pairs:
        key = tuple(sorted([a["name"].upper(), b["name"].upper()]))
        if key in used:
            continue
        used.add(key)
        anchors.append({
            "name": f"{a['name']} × {b['name']}",
            "streets": (a["name"], b["name"]),
            "pdf_x": round((a["pdf_x"] + b["pdf_x"]) / 2, 1),
            "pdf_y": round((a["pdf_y"] + b["pdf_y"]) / 2, 1),
            "page": page_num,
        })
        if len(anchors) >= 8:
            break
    return anchors


def _plausible_house_number(num: int, street: str) -> bool:
    """Generic civic-number filter (not city-specific)."""
    _ = street
    # Skip tiny legend/tap digits; keep normal house / building numbers
    return 1 <= num <= 99999 and num >= 10


def extract_embedded_addresses(page, page_num: int, bbox=None) -> list[dict]:
    """Parse full '2223 KINGSTON RD' style labels from PDF text."""
    bbox = bbox or MAP_BBOX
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

    # Score: optional preferred streets from config, else spatial/embedded only
    preferred_u = [s.upper() for s in PREFERRED_ADDRESS_STREETS]

    def score(a: dict) -> float:
        street_bonus = 0.0
        if preferred_u:
            for i, pref in enumerate(preferred_u):
                if pref in a["street"].upper():
                    street_bonus = 1000 - i * 40
                    break
        else:
            # No bias list — prefer embedded full addresses + closer street pairing
            street_bonus = 0.0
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
    if not GPS_BBOX:
        return True
    south, north, west, east = GPS_BBOX
    return south <= lat <= north and west <= lon <= east


def _geocode_queries(local: str) -> list[str]:
    """Build region-aware queries from config (works for any city)."""
    queries: list[str] = []
    if GEOCODE_SUFFIX:
        queries.append(f"{local}, {GEOCODE_SUFFIX}")
    for fb in REGION_FALLBACKS:
        fb = (fb or "").strip()
        if fb:
            queries.append(f"{local}, {fb}")
    queries.append(local)
    # de-dupe preserve order
    seen = set()
    out = []
    for q in queries:
        if q not in seen:
            seen.add(q)
            out.append(q)
    return out


def geocode_civic(house: int, street: str) -> tuple[float, float, str, str] | None:
    result = geocode_address(_geocode_queries(f"{house} {street}"))
    if not result:
        return None
    lat, lon, query, provider = result
    if not _gps_in_bbox(lat, lon):
        print(f"    ✗ outside plan bbox — skipped ({lat:.5f}, {lon:.5f})")
        return None
    return lat, lon, query, provider


def geocode_intersection(street_a: str, street_b: str) -> tuple[float, float, str, str] | None:
    queries = _geocode_queries(f"{street_a} & {street_b}")
    for q in _geocode_queries(f"{street_a} and {street_b}"):
        if q not in queries:
            queries.append(q)
    return geocode_address(queries)


def geocode_street(name: str) -> tuple[float, float, str, str] | None:
    return geocode_address(_geocode_queries(name))


def build_points_from_apartments(
    apartments_json: Path,
    *,
    prefer_in_bbox: bool = True,
    max_error_m: float = 80.0,
    max_points: int = 0,
) -> list[dict]:
    """
    Build control points from geocoded apartment marks (no hardcoded anchors).

    Expects output from geocode_apartments.py:
      output/apartment_geocode/apartment_geocode.json
    """
    if not apartments_json.exists():
        raise FileNotFoundError(
            f"Apartment geocode file not found: {apartments_json}\n"
            "Run: python3 mark_apartments.py --page 1\n"
            " then: python3 geocode_apartments.py --fallback-google"
        )

    data = json.loads(apartments_json.read_text(encoding="utf-8"))
    rows = data.get("results") or []
    ok = [
        r for r in rows
        if r.get("status") == "OK"
        and r.get("lat") is not None
        and r.get("lon") is not None
        and r.get("pdf_x") is not None
        and r.get("pdf_y") is not None
    ]
    # Prefer house-level geocodes; street centroids collapse many lots onto one pin
    house_ok = []
    street_level = 0
    for r in ok:
        if is_house_level_geocode(
            r.get("number"),
            formatted_address=r.get("formatted_address") or "",
            location_type=r.get("location_type") or "",
        ):
            house_ok.append(r)
        else:
            street_level += 1
    if len(house_ok) >= 6:
        if street_level:
            print(f"  Skipping {street_level} street-centroid geocodes "
                  f"(keeping {len(house_ok)} house-level)")
        ok = house_ok
    elif street_level:
        print(f"  Warning: only {len(house_ok)} house-level geocodes — "
              f"keeping {street_level} street-level hits as fallback")

    if prefer_in_bbox:
        in_box = [r for r in ok if (r.get("in_plan_bbox") or "").upper() == "Y"]
        if len(in_box) >= 6:
            print(f"  Preferring {len(in_box)} apartments inside plan GPS bbox "
                  f"(of {len(ok)} OK)")
            ok = in_box
        else:
            print(f"  Using all {len(ok)} OK apartments "
                  f"(only {len(in_box)} inside plan bbox)")

    # Optional spatial subsample for very large sets
    if max_points and max_points > 0 and len(ok) > max_points:
        ok = select_spread(
            [
                {
                    "name": f"{r['number']} {r.get('street') or ''}".strip(),
                    "pdf_x": float(r["pdf_x"]),
                    "pdf_y": float(r["pdf_y"]),
                    "_row": r,
                }
                for r in ok
            ],
            max_points,
        )
        ok = [s["_row"] for s in ok]
        print(f"  Spatially subsampled to {len(ok)} anchors")

    points = []
    for r in ok:
        name = f"{r['number']} {r.get('street') or ''}".strip()
        points.append({
            "name": name,
            "pdf": {"x": float(r["pdf_x"]), "y": float(r["pdf_y"])},
            "gps": {"lat": float(r["lat"]), "lng": float(r["lon"])},
            "query": r.get("query_used") or r.get("apartment") or name,
            "page": r.get("page"),
            "source": f"apartment_{r.get('provider') or 'geocode'}",
            "kind": "apartment",
        })

    print(f"  Loaded {len(points)} apartment control-point candidates")
    if len(points) >= 4:
        points = _drop_collapsed_geocodes(points)
        points = _drop_residual_outliers(points, max_error_m=max_error_m)
    return points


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
        control_points = _drop_collapsed_geocodes(control_points)
        control_points = _drop_residual_outliers(control_points, max_error_m=40.0)

    return control_points


def _drop_collapsed_geocodes(
    points: list[dict],
    *,
    tol: float = 1e-5,
) -> list[dict]:
    """
    Drop anchors that share nearly-identical GPS (street-centroid collapse).

    When Nominatim/Google returns one road pin for many house numbers, keeping
    any of them pulls the affine transform toward the wrong place.
    """
    from collections import defaultdict

    groups: dict[tuple[float, float], list[int]] = defaultdict(list)
    for i, p in enumerate(points):
        gps = p.get("gps") or {}
        lat = float(gps.get("lat", p.get("lat", 0)))
        lng = float(gps.get("lng", gps.get("lon", p.get("lon", 0))))
        key = (round(lat / tol) * tol, round(lng / tol) * tol)
        groups[key].append(i)

    drop: set[int] = set()
    collapsed_names: list[str] = []
    for idxs in groups.values():
        if len(idxs) < 2:
            continue
        for i in idxs:
            drop.add(i)
            collapsed_names.append(points[i]["name"])

    if not drop:
        return points

    kept = [p for i, p in enumerate(points) if i not in drop]
    if len(kept) < 3:
        # Prefer keeping one per collapsed group rather than emptying the set
        kept = []
        seen = set()
        for i, p in enumerate(points):
            gps = p.get("gps") or {}
            lat = float(gps.get("lat", p.get("lat", 0)))
            lng = float(gps.get("lng", gps.get("lon", p.get("lon", 0))))
            key = (round(lat / tol) * tol, round(lng / tol) * tol)
            if key in seen and key in {k for k, v in groups.items() if len(v) > 1}:
                continue
            seen.add(key)
            kept.append(p)
        print(f"\n  Collapsed GPS: kept 1 per group ({len(kept)} anchors)")
        return kept

    print(f"\n  Dropped {len(drop)} collapsed-GPS anchors "
          f"(same lat/lng for different lots):")
    for name in collapsed_names[:12]:
        print(f"    - {name}")
    if len(collapsed_names) > 12:
        print(f"    … +{len(collapsed_names) - 12} more")
    print(f"  Kept {len(kept)} after collapse filter\n")
    return kept


def _drop_residual_outliers(
    points: list[dict],
    max_error_m: float = 20.0,
    *,
    max_iters: int = 10,
    min_keep: int = 8,
    target_mean_m: float = 5.0,
) -> list[dict]:
    """
    Iteratively fit affine, drop high-residual anchors, re-fit.

    Threshold is min(max_error_m, robust MAD gate) so a few bad geocodes
    cannot inflate the cut and leave 40–70 m outliers in the final set.
    A final polish drops the worst point while mean residual stays above
    target_mean_m (when enough anchors remain).
    """
    import numpy as np
    from georeference import pdf_to_gps, _meters_between

    def _residuals(cur: list[dict]) -> tuple[object, list[float]] | tuple[None, None]:
        flat = [
            {
                "name": p["name"],
                "pdf_x": p["pdf"]["x"],
                "pdf_y": p["pdf"]["y"],
                "lat": p["gps"]["lat"],
                "lon": p["gps"]["lng"],
            }
            for p in cur
        ]
        try:
            tform = compute_affine_transform(flat)
        except Exception:
            return None, None
        errs: list[float] = []
        for f in flat:
            pred_lat, pred_lon = pdf_to_gps(tform, f["pdf_x"], f["pdf_y"])
            errs.append(_meters_between(f["lat"], f["lon"], pred_lat, pred_lon))
        return tform, errs

    cur = list(points)
    if len(cur) < 3:
        return cur

    for it in range(max_iters):
        tform, errs = _residuals(cur)
        if errs is None:
            return cur

        med = float(np.median(errs))
        mad = float(np.median([abs(e - med) for e in errs])) or 1.0
        mad_gate = med + 2.5 * 1.4826 * mad
        thr = min(float(max_error_m), max(mad_gate, 10.0))

        kept = [p for p, e in zip(cur, errs) if e <= thr]
        if len(kept) < min_keep:
            kept = [p for p, e in zip(cur, errs) if e <= max_error_m]
        if len(kept) < 3:
            return cur
        if len(kept) == len(cur):
            break

        dropped = [(p["name"], round(e, 1)) for p, e in zip(cur, errs) if e > thr]
        print(f"  Residual pass {it + 1}: {len(cur)} → {len(kept)} "
              f"(thr {thr:.1f} m, median {med:.1f} m)")
        if it == 0 and dropped:
            print("  Dropped residual outliers:")
            for name, err in sorted(dropped, key=lambda t: -t[1])[:15]:
                print(f"    - {name} ({err} m)")
            if len(dropped) > 15:
                print(f"    … +{len(dropped) - 15} more")
        cur = kept

    # Polish: peel worst outliers until mean ≤ target (or we hit min_keep)
    polished = 0
    while len(cur) > min_keep:
        tform, errs = _residuals(cur)
        if errs is None:
            break
        mean_err = float(np.mean(errs))
        max_err = float(max(errs))
        if mean_err <= target_mean_m and max_err <= max(float(max_error_m), 12.0):
            break
        worst_i = int(np.argmax(errs))
        if errs[worst_i] <= max(target_mean_m * 1.5, 8.0):
            break
        if polished == 0:
            print(f"  Polish residuals (target mean ≤ {target_mean_m} m)…")
        print(f"    drop {cur[worst_i]['name']} ({errs[worst_i]:.1f} m) "
              f"mean {mean_err:.1f} → ", end="")
        cur = [p for i, p in enumerate(cur) if i != worst_i]
        polished += 1
        _, errs2 = _residuals(cur)
        if errs2 is not None:
            print(f"{float(np.mean(errs2)):.1f} m")
        else:
            print("?")
        if polished >= 40:
            break

    print(f"  Kept {len(cur)} address anchors\n")
    return cur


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
    parser.add_argument(
        "--apartments",
        action="store_true",
        help="Use geocoded apartment marks as control points (no hardcoded anchors)",
    )
    parser.add_argument(
        "--apartments-json",
        type=Path,
        default=None,
        help="Path to apartment_geocode.json (default: output/apartment_geocode/...)",
    )
    parser.add_argument(
        "--max-error-m",
        type=float,
        default=20.0,
        help="Drop apartment anchors with residual above this (default 20)",
    )
    parser.add_argument("--warn-m", type=float, default=5.0, help="Warning threshold metres")
    parser.add_argument("--pdf", type=Path, default=None, help="Source PDF")
    args = parser.parse_args()

    get_paths.cache_clear()
    global PDF_PATH, CONTROL_JSON, ACCURACY_JSON
    global GEO, MAP_BBOX, GPS_BBOX, GEOCODE_SUFFIX, REGION_FALLBACKS
    global PREFERRED_STREETS, PREFERRED_ADDRESS_STREETS, PREFERRED_INTERSECTIONS
    paths = get_paths(args.pdf)
    PDF_PATH = paths.pdf
    CONTROL_JSON = paths.control_points
    ACCURACY_JSON = paths.output / "georef_accuracy.json"

    # Reload geocode config in case YAML / env changed
    GEO = load_geocode_config()
    MAP_BBOX = tuple(GEO["map_bbox"]) if GEO.get("map_bbox") else (0, 0, 10000, 10000)
    GPS_BBOX = tuple(GEO["gps_bbox"]) if GEO.get("gps_bbox") else None
    GEOCODE_SUFFIX = (GEO.get("region_suffix") or "").strip()
    REGION_FALLBACKS = list(GEO.get("region_fallbacks") or [])
    PREFERRED_STREETS = list(GEO.get("preferred_streets") or [])
    PREFERRED_ADDRESS_STREETS = list(GEO.get("preferred_address_streets") or [])
    PREFERRED_INTERSECTIONS = list(GEO.get("preferred_intersections") or [])

    if not GEOCODE_SUFFIX:
        print("Warning: geocode.region_suffix is empty — set it in configs/map_config.yaml")
        print('  or: export HH_GEOCODE_REGION="City, State/Province, Country"')
    else:
        print(f"Region: {GEOCODE_SUFFIX}")

    if not PDF_PATH.exists() and not args.apartments:
        print(f"PDF not found: {PDF_PATH}")
        print("Pass --pdf, set HH_PDF_PATH, or put the file in data/pdfs/.")
        return 1

    if args.apartments:
        apt_path = args.apartments_json or (paths.output / "apartment_geocode" / "apartment_geocode.json")
        print(f"Building control points from apartments → {apt_path}")
        points = build_points_from_apartments(
            apt_path,
            prefer_in_bbox=True,
            max_error_m=args.max_error_m,
            # With --apartments, default is ALL points; --count N to subsample.
            max_points=args.count if "--count" in sys.argv else 0,
        )
    else:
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
