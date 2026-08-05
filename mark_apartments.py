#!/usr/bin/env python3
"""
Find apartment / lot numbers near street labels and mark them with squares.

Standalone — does not modify mark_streets.py or the georef pipeline.

Logic:
  1. Detect street-name labels (same idea as mark_streets.py).
  2. Collect large standalone integers near those streets (lot text).
  3. Drop junk (decimals, n/n taps, tiny legend digits, long IDs).
  4. Keep a number only if an adjacent neighbor (L/R/U/D) differs by
     ±1, ±2, or ±3 — matches even/odd street addressing patterns.
  5. Render squares on the page PNG + write JSON/TXT lists.

Usage:
    python3 mark_apartments.py --page 1
    python3 mark_apartments.py --all
    python3 mark_apartments.py --pdf /path/to.pdf --out output/apartment_marks
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path

import fitz

from shared.paths import get_paths

PAGE_ZOOM = 2.0
PAD_PT = 2.5

# Street label square (magenta) — optional draw
STREET_COLOR = (1.0, 0.0, 0.8)
# Validated apartment numbers (cyan)
APT_COLOR = (0.0, 0.65, 0.75)
APT_TEXT = (0.0, 0.35, 0.45)
# Rejected candidates (light gray) when --show-rejected
REJECT_COLOR = (0.7, 0.7, 0.7)

STREET_SUFFIX = re.compile(
    r"\b(RD|ROAD|AVE|AVENUE|LN|LANE|DR|DRIVE|ST|STREET|CRES|CRESCENT|BLVD|WAY|CS)\b",
    re.I,
)
SKIP_STREET = re.compile(
    r"(DISTANCE|SYMBOL|LEGEND|PLAN VIEW|SCALE|COPYRIGHT|MHZ|ES PAD|"
    r"INSTALL|REMOVE EXISTING|SPLITTER|PORT TAPS|^\d+\s*-?\s*WAY$)",
    re.I,
)
# Tap / design fractions like 3/4, 5/8
FRACTION = re.compile(r"^\d{1,2}\s*/\s*\d{1,2}$")
# Long plant IDs
LONG_ID = re.compile(r"^\d{6,}$")

# Neighbor must differ by one of these absolute steps
ADJ_DELTAS = {1, 2, 3}

# How far (PDF pts) to search for L/R/U/D neighbors
NEIGHBOR_MAX_DIST = 120.0
# Axis alignment: neighbor must be mostly horizontal or vertical
AXIS_RATIO = 0.55  # |dx| or |dy| must dominate

# Candidate must be within this distance of a street label
NEAR_STREET_MAX = 280.0


def _load_map_bbox(full_page: bool) -> tuple[float, float, float, float] | None:
    if full_page:
        return None
    cfg_path = Path(__file__).resolve().parent / "configs" / "map_config.yaml"
    if cfg_path.exists():
        try:
            import yaml

            raw = yaml.safe_load(cfg_path.read_text()) or {}
            mb = (raw.get("geocode") or {}).get("map_bbox")
            if mb and len(mb) == 4:
                return tuple(float(x) for x in mb)  # type: ignore[return-value]
        except Exception:
            pass
    return (120.0, 120.0, 2150.0, 1320.0)


def extract_streets(page, page_num: int, map_bbox) -> list[dict]:
    if map_bbox:
        x0, y0, x1, y1 = map_bbox
    else:
        r = page.rect
        x0, y0, x1, y1 = r.x0, r.y0, r.x1, r.y1

    found = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            text = "".join(s["text"] for s in line["spans"]).strip()
            if len(text) < 5 or len(text) > 55:
                continue
            if SKIP_STREET.search(text) or not STREET_SUFFIX.search(text):
                continue
            b = line["bbox"]
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue
            name = re.sub(r"^T\d+\s*-\s*", "", text, flags=re.I)
            name = re.sub(r"^\d{1,5}\s+", "", name)
            name = re.sub(r"\s+", " ", name).strip().title()
            found.append({
                "name": name,
                "raw_text": text,
                "page": page_num,
                "pdf_x": round(cx, 1),
                "pdf_y": round(cy, 1),
                "bbox": [round(v, 2) for v in b],
            })
    return found


def extract_number_candidates(page, page_num: int, map_bbox) -> list[dict]:
    """Large-ish standalone integers that could be lot / apartment numbers."""
    if map_bbox:
        x0, y0, x1, y1 = map_bbox
    else:
        r = page.rect
        x0, y0, x1, y1 = r.x0, r.y0, r.x1, r.y1

    cands = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            text = "".join(s["text"] for s in line["spans"]).strip()
            if FRACTION.match(text) or LONG_ID.match(text):
                continue
            if not re.fullmatch(r"[1-9]\d{0,3}", text):
                continue
            num = int(text)
            if num < 1 or num > 9999:
                continue

            b = line["bbox"]
            w, h = b[2] - b[0], b[3] - b[1]
            area = w * h
            # Lot / apartment glyphs on these plans are typically ~11×9 PDF pts
            # (visually the large gray parcel numbers: 55/53/…, 36/34/…).
            # Rotated parcel text is ~18–19 × 11–17. Exclude near-square
            # measurement boxes (~17×19) that sit on the road centerline.
            lot_glyph = 9.5 <= w <= 12.5 and 8.0 <= h <= 10.5
            lot_rot_h = 17.0 <= w <= 20.5 and 11.0 <= h <= 17.5
            lot_rot_v = 11.0 <= w <= 17.5 and 17.0 <= h <= 20.5
            if not (lot_glyph or lot_rot_h or lot_rot_v):
                continue
            if w / max(h, 0.1) > 3.2:
                continue

            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue

            size = 0.0
            if line["spans"]:
                size = float(line["spans"][0].get("size") or 0.0)

            cands.append({
                "number": num,
                "raw_text": text,
                "page": page_num,
                "pdf_x": round(cx, 1),
                "pdf_y": round(cy, 1),
                "bbox": [round(v, 2) for v in b],
                "w": round(w, 2),
                "h": round(h, 2),
                "size": round(size, 3),
            })
    return cands


def _nearest_street(cand: dict, streets: list[dict]) -> tuple[dict | None, float]:
    best = None
    best_d = 1e18
    for s in streets:
        d = math.hypot(cand["pdf_x"] - s["pdf_x"], cand["pdf_y"] - s["pdf_y"])
        if d < best_d:
            best_d = d
            best = s
    return best, best_d


def _axis_neighbors(cand: dict, others: list[dict]) -> list[tuple[dict, str, int]]:
    """
    Find L/R/U/D neighbors. Returns (neighbor, direction, number_delta).
    """
    hits = []
    for o in others:
        if o is cand:
            continue
        dx = o["pdf_x"] - cand["pdf_x"]
        dy = o["pdf_y"] - cand["pdf_y"]
        dist = math.hypot(dx, dy)
        if dist < 8 or dist > NEIGHBOR_MAX_DIST:
            continue
        adx, ady = abs(dx), abs(dy)
        if adx >= ady and adx >= AXIS_RATIO * dist:
            direction = "right" if dx > 0 else "left"
        elif ady > adx and ady >= AXIS_RATIO * dist:
            direction = "below" if dy > 0 else "above"
        else:
            continue
        delta = o["number"] - cand["number"]
        hits.append((o, direction, delta, dist))

    # Keep closest neighbor per direction
    by_dir: dict[str, tuple] = {}
    for o, direction, delta, dist in hits:
        prev = by_dir.get(direction)
        if prev is None or dist < prev[3]:
            by_dir[direction] = (o, direction, delta, dist)
    return [(t[0], t[1], t[2]) for t in by_dir.values()]


def validate_by_adjacency(cands: list[dict]) -> tuple[list[dict], list[dict]]:
    """
    Keep candidates with an L/R/U/D neighbor whose number differs by
    ±1, ±2, or ±3 — but require at least one ±2 neighbor (even/odd
    street addressing). ±1/±3 alone are too common among tap/station marks.
    """
    kept = []
    rejected = []
    for c in cands:
        neighbors = _axis_neighbors(c, cands)
        good = []
        for n, direction, delta in neighbors:
            if abs(delta) in ADJ_DELTAS:
                good.append({
                    "number": n["number"],
                    "direction": direction,
                    "delta": delta,
                    "pdf_x": n["pdf_x"],
                    "pdf_y": n["pdf_y"],
                })
        row = dict(c)
        row["neighbors"] = good
        has_step2 = any(abs(n["delta"]) == 2 for n in good)
        if good and has_step2:
            kept.append(row)
        else:
            row["reject_reason"] = (
                "no_adjacent_pattern" if not good else "no_pm2_neighbor"
            )
            rejected.append(row)
    return kept, rejected


def filter_near_streets(
    cands: list[dict],
    streets: list[dict],
    max_dist: float = NEAR_STREET_MAX,
) -> list[dict]:
    out = []
    for c in cands:
        street, dist = _nearest_street(c, streets)
        if street is None or dist > max_dist:
            continue
        row = dict(c)
        row["street"] = street["name"]
        row["street_dist"] = round(dist, 1)
        out.append(row)
    return out


def render_marks(
    doc: fitz.Document,
    page_num: int,
    streets: list[dict],
    apartments: list[dict],
    rejected: list[dict],
    out_png: Path,
    *,
    zoom: float,
    show_streets: bool,
    show_rejected: bool,
) -> Path:
    scratch = fitz.open()
    scratch.insert_pdf(doc, from_page=page_num - 1, to_page=page_num - 1)
    page = scratch[0]
    shape = page.new_shape()

    if show_streets:
        for s in streets:
            x0, y0, x1, y1 = s["bbox"]
            rect = fitz.Rect(x0 - PAD_PT, y0 - PAD_PT, x1 + PAD_PT, y1 + PAD_PT)
            shape.draw_rect(rect)
            shape.finish(color=STREET_COLOR, width=1.0)

    if show_rejected:
        for r in rejected:
            x0, y0, x1, y1 = r["bbox"]
            rect = fitz.Rect(x0 - 1, y0 - 1, x1 + 1, y1 + 1)
            shape.draw_rect(rect)
            shape.finish(color=REJECT_COLOR, width=0.6)

    for a in apartments:
        x0, y0, x1, y1 = a["bbox"]
        rect = fitz.Rect(x0 - PAD_PT, y0 - PAD_PT, x1 + PAD_PT, y1 + PAD_PT)
        shape.draw_rect(rect)
        shape.finish(color=APT_COLOR, width=1.4)
        label = str(a["number"])
        if a.get("street"):
            label = f"{a['number']} ({a['street'][:12]})"
        shape.insert_text(
            fitz.Point(rect.x0, max(8, rect.y0 - 2)),
            label[:24],
            fontsize=6,
            color=APT_TEXT,
        )

    shape.commit()
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csRGB, alpha=False)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out_png))
    scratch.close()
    return out_png


def write_outputs(
    out_dir: Path,
    pdf_path: Path,
    apartments: list[dict],
    rejected: list[dict],
) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "apartments.json"
    payload = {
        "source_pdf": str(pdf_path),
        "rule": (
            "near street + lot-sized glyph; keep if L/R/U/D neighbor "
            "|Δnumber| in {1,2,3} with ±2 preferred"
        ),
        "total_apartments": len(apartments),
        "total_rejected": len(rejected),
        "apartments": apartments,
        "rejected_sample": rejected[:50],
    }
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    txt_path = out_dir / "apartments.txt"
    lines = [
        f"Source PDF: {pdf_path}",
        f"Apartments (pattern-validated): {len(apartments)}",
        f"Rejected candidates: {len(rejected)}",
        "",
        f"{'No.':>5}  {'Street':<22} {'PDF x':>8} {'PDF y':>8}  Neighbors",
        "-" * 72,
    ]
    for a in sorted(apartments, key=lambda x: (x.get("street") or "", x["number"])):
        nb = ", ".join(
            f"{n['direction']}:{n['number']}({n['delta']:+d})" for n in a.get("neighbors", [])
        )
        lines.append(
            f"{a['number']:5d}  {(a.get('street') or '-'):<22} "
            f"{a['pdf_x']:8.1f} {a['pdf_y']:8.1f}  {nb}"
        )
    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return txt_path, json_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Mark apartment/lot numbers near streets (adjacency ±1/±2/±3)"
    )
    parser.add_argument("--pdf", type=Path, default=None)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--zoom", type=float, default=PAGE_ZOOM)
    parser.add_argument("--full-page", action="store_true")
    parser.add_argument("--show-streets", action="store_true", help="Also draw street squares")
    parser.add_argument(
        "--show-rejected",
        action="store_true",
        help="Draw gray boxes on candidates that failed adjacency check",
    )
    parser.add_argument(
        "--near",
        type=float,
        default=NEAR_STREET_MAX,
        help="Max PDF distance from a street label (default 280)",
    )
    args = parser.parse_args()

    paths = get_paths(args.pdf)
    pdf_path = paths.pdf
    if not pdf_path.exists():
        print(f"PDF not found: {pdf_path}")
        return 1

    out_dir = args.out or (paths.output / "apartment_marks")
    map_bbox = _load_map_bbox(args.full_page)

    all_apts: list[dict] = []
    all_rej: list[dict] = []

    with fitz.open(pdf_path) as doc:
        pages = range(1, len(doc) + 1) if args.all else [args.page]
        for page_num in pages:
            if page_num < 1 or page_num > len(doc):
                continue
            page = doc[page_num - 1]
            streets = extract_streets(page, page_num, map_bbox)
            raw = extract_number_candidates(page, page_num, map_bbox)
            near = filter_near_streets(raw, streets, max_dist=args.near)
            kept, rejected = validate_by_adjacency(near)

            png = out_dir / f"page{page_num}_apartments.png"
            render_marks(
                doc,
                page_num,
                streets,
                kept,
                rejected,
                png,
                zoom=args.zoom,
                show_streets=args.show_streets,
                show_rejected=args.show_rejected,
            )
            print(
                f"Page {page_num}: streets={len(streets)}  "
                f"candidates={len(near)}  apartments={len(kept)}  "
                f"rejected={len(rejected)} → {png}"
            )
            all_apts.extend(kept)
            all_rej.extend(rejected)

    txt, js = write_outputs(out_dir, pdf_path, all_apts, all_rej)
    print(f"\nList → {txt}")
    print(f"JSON → {js}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
