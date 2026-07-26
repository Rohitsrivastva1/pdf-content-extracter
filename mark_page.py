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

from extraction.detectors.directional_couplers import find_directional_couplers
from extraction.detectors.fibre_splices import find_fibre_splices
from extraction.detectors.mid_span import find_mid_span_taps
from extraction.detectors.splitters import find_splitters
from shared.paths import get_paths
from shared.text_spans import get_spans
from label_utils import load_report
from equipment_marks import (
    BLACK,
    BLUE,
    BROWN,
    CYAN,
    GREEN,
    MAGENTA,
    ORANGE,
    RED,
    SLATE,
    WHITE,
    draw_coupler_mark,
    draw_mid_span_mark,
    draw_splice_mark,
    draw_splitter_mark,
    draw_tap_mark,
    draw_terminator_mark,
)

OUT_DIR = Path(__file__).resolve().parent / "page_overviews"
PAGE_ZOOM = 2.0


def draw_legend(
    page,
    n_nn: int,
    n_shape: int,
    n_term: int,
    n_splice: int,
    n_mid: int,
    n_dc: int,
    n_splitter: int = 0,
) -> None:
    s = page.new_shape()
    box = fitz.Rect(12, 12, 360, 152)
    s.draw_rect(box)
    s.finish(color=BLACK, fill=WHITE, width=1.0)
    s.commit()

    page.insert_textbox(
        fitz.Rect(18, 16, 354, 148),
        (
            f"RED = tap (n/n) [{n_nn}]\n"
            f"ORANGE = tap (shape only) [{n_shape}]\n"
            f"GREEN = spigot n/n label\n"
            f"BLUE diamond+T = terminator [{n_term}]\n"
            f"MAGENTA diamond+S = fibre splice [{n_splice}]\n"
            f"CYAN circle+MT = mid-span tap [{n_mid}]\n"
            f"BROWN circle+DC = directional coupler [{n_dc}]\n"
            f"SLATE circle+Sp = splitter [{n_splitter}]"
        ),
        fontsize=9,
        fontname="helv",
        color=BLACK,
        align=fitz.TEXT_ALIGN_LEFT,
    )


def mark_page(page_num: int, pdf_path: Path | None = None) -> Path:
    paths = get_paths(pdf_path)
    report = load_report(paths.report)
    taps = [t for t in report.get("taps", []) if t.get("page") == page_num]

    with fitz.open(paths.pdf) as doc:
        page = doc[page_num - 1]
        spans = get_spans(page)

        # Live detect including legend so you can validate on legend symbols
        splices = find_fibre_splices(page, include_legend=True)
        for s in splices:
            s["page"] = page_num
        mid_spans = find_mid_span_taps(page, spans, include_legend=True)
        for m in mid_spans:
            m["page"] = page_num
        couplers = find_directional_couplers(page, spans, include_legend=True)
        for c in couplers:
            c["page"] = page_num
        splitters = find_splitters(page, spans, include_legend=True)
        for sp in splitters:
            sp["page"] = page_num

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
        for sp in splitters:
            draw_splitter_mark(shape, sp)
        shape.commit()

        n_nn = sum(1 for t in taps if t.get("type_source") != "shape")
        n_shape = sum(1 for t in taps if t.get("type_source") == "shape")
        n_term = sum(1 for t in taps if t.get("terminator_found"))
        n_splice = len(splices)
        n_mid = len(mid_spans)
        n_dc = len(couplers)
        n_splitter = len(splitters)
        draw_legend(page, n_nn, n_shape, n_term, n_splice, n_mid, n_dc, n_splitter)

        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out = OUT_DIR / f"page{page_num}_taps.png"
        mat = fitz.Matrix(PAGE_ZOOM, PAGE_ZOOM)
        page.get_pixmap(matrix=mat, colorspace=fitz.csRGB).save(str(out))

        n_plant_s = sum(1 for s in splices if not s.get("in_legend"))
        n_leg_s = sum(1 for s in splices if s.get("in_legend"))
        n_plant_m = sum(1 for m in mid_spans if not m.get("in_legend"))
        n_leg_m = sum(1 for m in mid_spans if m.get("in_legend"))
        n_plant_dc = sum(1 for c in couplers if not c.get("in_legend"))
        n_leg_dc = sum(1 for c in couplers if c.get("in_legend"))
        n_plant_sp = sum(1 for s in splitters if not s.get("in_legend"))
        n_leg_sp = sum(1 for s in splitters if s.get("in_legend"))
        print(
            f"Page {page_num}: {len(taps)} taps "
            f"(n/n={n_nn}, shape={n_shape}, terminator={n_term}), "
            f"splices={n_splice} (plant={n_plant_s}, legend={n_leg_s}), "
            f"mid_span={n_mid} (plant={n_plant_m}, legend={n_leg_m}), "
            f"dir_coupler={n_dc} (plant={n_plant_dc}, legend={n_leg_dc}), "
            f"splitters={n_splitter} (plant={n_plant_sp}, legend={n_leg_sp})"
        )
        print(f"Saved → {out}")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Mark all taps on one PDF page image")
    parser.add_argument("page", nargs="?", type=int, default=1, help="page number (default 1)")
    parser.add_argument("--all", action="store_true", help="mark every page present in the report")
    parser.add_argument("--pdf", type=Path, default=None)
    args = parser.parse_args()

    get_paths.cache_clear()
    paths = get_paths(args.pdf)

    if not paths.report.exists():
        print(f"Missing {paths.report}. Run extract_equipment.py first.")
        return 1
    if not paths.pdf.exists():
        print(f"Missing PDF: {paths.pdf}")
        return 1

    if args.all:
        report = load_report(paths.report)
        pages = sorted({int(t["page"]) for t in report.get("taps", [])}) or [1]
        # also cover pages that only have splices / legend
        pages = sorted(set(pages) | {1, 2, 3})
        for p in pages:
            mark_page(p, paths.pdf)
    else:
        mark_page(args.page, paths.pdf)
    return 0


if __name__ == "__main__":
    sys.exit(main())
