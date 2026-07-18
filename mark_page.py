"""
Mark all detected taps on a single full-page PDF image.

Renders the whole page and draws:
  - RED circle      = tap value (n/n-paired)
  - ORANGE circle   = tap value (shape-inferred, no n/n)
  - GREEN circle    = spigot label (4/4, 8/8, …)
  - BLUE diamond    = TERMINATOR zigzag found near that tap
  - MAGENTA bowtie  = FIBRE SPLICE (includes legend symbols for validation)
  - CYAN circle+MT  = MID-SPAN TAP (includes legend symbols for validation)
  - BROWN circle+DC = DIRECTIONAL COUPLER (includes legend for validation)
  - label text      = value + type

Usage:
    python3 mark_page.py              # page 1
    python3 mark_page.py 1
    python3 mark_page.py 2
    python3 mark_page.py --all        # pages 1..N from report
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import fitz

import extract_equipment as ex
from label_utils import JSON_PATH, PDF_PATH, find_label_center, get_spans, load_report

OUT_DIR = Path(__file__).resolve().parent / "page_overviews"
PAGE_ZOOM = 2.0

# Distinct colors for review
RED = (0.92, 0.08, 0.08)       # tap with n/n
ORANGE = (0.95, 0.55, 0.05)    # tap shape-only
GREEN = (0.05, 0.75, 0.15)     # n/n spigot label
BLUE = (0.10, 0.35, 0.95)      # terminator
MAGENTA = (0.75, 0.05, 0.65)   # fibre splice
CYAN = (0.05, 0.70, 0.75)      # mid-span tap
BROWN = (0.55, 0.28, 0.08)     # directional coupler
WHITE = (1.0, 1.0, 1.0)
BLACK = (0.0, 0.0, 0.0)


def draw_tap_mark(shape, spans, tap: dict) -> None:
    cx, cy = tap["x"], tap["y"]
    source = tap.get("type_source") or "spigot_label"
    color = RED if source == "spigot_label" else ORANGE

    shape.draw_circle((cx, cy), 12)
    shape.finish(color=color, width=2.5)

    label = tap.get("spigot_label")
    if label:
        lbl_pos = find_label_center(spans, label, cx, cy)
        if lbl_pos:
            shape.draw_circle(lbl_pos, 8)
            shape.finish(color=GREEN, width=2.0)

    shape.insert_text((cx + 14, cy - 6), str(tap["value"]), fontsize=9, color=color)


def draw_terminator_mark(shape, tap: dict) -> None:
    """Mark terminator zigzag separately (blue diamond) at detected position."""
    term = tap.get("terminator") or {}
    if not tap.get("terminator_found") or not term:
        return
    tx, ty = term["x"], term["y"]
    s = 9.0
    shape.draw_polyline(
        [(tx, ty - s), (tx + s, ty), (tx, ty + s), (tx - s, ty), (tx, ty - s)]
    )
    shape.finish(color=BLUE, width=2.2)
    shape.draw_line((tap["x"], tap["y"]), (tx, ty))
    shape.finish(color=BLUE, width=0.8)
    shape.insert_text((tx + 10, ty + 3), "T", fontsize=8, color=BLUE)


def draw_splice_mark(shape, splice: dict) -> None:
    """Mark FIBRE SPLICE bowtie with a magenta diamond + S label."""
    cx, cy = splice["x"], splice["y"]
    s = 11.0
    shape.draw_polyline(
        [(cx, cy - s), (cx + s, cy), (cx, cy + s), (cx - s, cy), (cx, cy - s)]
    )
    shape.finish(color=MAGENTA, width=2.4)
    tag = "S+" if splice.get("subtype") == "PROPOSED" else "S"
    shape.insert_text((cx + 12, cy - 4), tag, fontsize=9, color=MAGENTA)


def draw_mid_span_mark(shape, mid: dict) -> None:
    """Mark MID-SPAN TAP with a cyan circle + MT label."""
    cx, cy = mid["x"], mid["y"]
    shape.draw_circle((cx, cy), 14)
    shape.finish(color=CYAN, width=2.4)
    shape.insert_text((cx + 16, cy - 4), "MT", fontsize=9, color=CYAN)


def draw_coupler_mark(shape, coupler: dict) -> None:
    """Mark DIRECTIONAL COUPLER with a brown circle + DC label."""
    cx, cy = coupler["x"], coupler["y"]
    shape.draw_circle((cx, cy), 13)
    shape.finish(color=BROWN, width=2.4)
    shape.insert_text((cx + 15, cy - 4), "DC", fontsize=9, color=BROWN)


def draw_legend(
    page,
    n_nn: int,
    n_shape: int,
    n_term: int,
    n_splice: int,
    n_mid: int,
    n_dc: int,
) -> None:
    s = page.new_shape()
    box = fitz.Rect(12, 12, 340, 136)
    s.draw_rect(box)
    s.finish(color=BLACK, fill=WHITE, width=1.0)
    s.commit()

    page.insert_textbox(
        fitz.Rect(18, 16, 334, 132),
        (
            f"RED = tap (n/n) [{n_nn}]\n"
            f"ORANGE = tap (shape only) [{n_shape}]\n"
            f"GREEN = spigot n/n label\n"
            f"BLUE diamond+T = terminator [{n_term}]\n"
            f"MAGENTA diamond+S = fibre splice [{n_splice}]\n"
            f"CYAN circle+MT = mid-span tap [{n_mid}]\n"
            f"BROWN circle+DC = directional coupler [{n_dc}]"
        ),
        fontsize=9,
        fontname="helv",
        color=BLACK,
        align=fitz.TEXT_ALIGN_LEFT,
    )


def mark_page(page_num: int) -> Path:
    report = load_report()
    taps = [t for t in report.get("taps", []) if t.get("page") == page_num]

    doc = fitz.open(PDF_PATH)
    page = doc[page_num - 1]
    spans = get_spans(page)

    # Live detect including legend so you can validate on legend symbols
    splices = ex.find_fibre_splices(page, include_legend=True)
    for s in splices:
        s["page"] = page_num
    mid_spans = ex.find_mid_span_taps(page, spans, include_legend=True)
    for m in mid_spans:
        m["page"] = page_num
    couplers = ex.find_directional_couplers(page, spans, include_legend=True)
    for c in couplers:
        c["page"] = page_num

    shape = page.new_shape()
    for tap in taps:
        draw_tap_mark(shape, spans, tap)
        draw_terminator_mark(shape, tap)
    for sp in splices:
        draw_splice_mark(shape, sp)
    for mid in mid_spans:
        draw_mid_span_mark(shape, mid)
    for dc in couplers:
        draw_coupler_mark(shape, dc)
    shape.commit()

    n_nn = sum(1 for t in taps if t.get("type_source") != "shape")
    n_shape = sum(1 for t in taps if t.get("type_source") == "shape")
    n_term = sum(1 for t in taps if t.get("terminator_found"))
    n_splice = len(splices)
    n_mid = len(mid_spans)
    n_dc = len(couplers)
    draw_legend(page, n_nn, n_shape, n_term, n_splice, n_mid, n_dc)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / f"page{page_num}_taps.png"
    mat = fitz.Matrix(PAGE_ZOOM, PAGE_ZOOM)
    pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
    pix.save(str(out_path))
    doc.close()

    n_plant_s = sum(1 for s in splices if not s.get("in_legend"))
    n_leg_s = sum(1 for s in splices if s.get("in_legend"))
    n_plant_m = sum(1 for m in mid_spans if not m.get("in_legend"))
    n_leg_m = sum(1 for m in mid_spans if m.get("in_legend"))
    n_plant_dc = sum(1 for c in couplers if not c.get("in_legend"))
    n_leg_dc = sum(1 for c in couplers if c.get("in_legend"))
    print(
        f"Page {page_num}: {len(taps)} taps "
        f"(n/n={n_nn}, shape={n_shape}, terminator={n_term}), "
        f"splices={n_splice} (plant={n_plant_s}, legend={n_leg_s}), "
        f"mid_span={n_mid} (plant={n_plant_m}, legend={n_leg_m}), "
        f"dir_coupler={n_dc} (plant={n_plant_dc}, legend={n_leg_dc})"
    )
    print(f"Saved → {out_path}")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Mark all taps on one PDF page image")
    parser.add_argument("page", nargs="?", type=int, default=1, help="page number (default 1)")
    parser.add_argument("--all", action="store_true", help="mark every page present in the report")
    args = parser.parse_args()

    if not JSON_PATH.exists():
        print(f"Missing {JSON_PATH}. Run extract_equipment.py first.")
        return 1
    if not PDF_PATH.exists():
        print(f"Missing PDF: {PDF_PATH}")
        return 1

    if args.all:
        report = load_report()
        pages = sorted({int(t["page"]) for t in report.get("taps", [])}) or [1]
        # also cover pages that only have splices / legend
        pages = sorted(set(pages) | {1, 2, 3})
        for p in pages:
            mark_page(p)
    else:
        mark_page(args.page)
    return 0


if __name__ == "__main__":
    sys.exit(main())
