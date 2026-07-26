#!/usr/bin/env python3
"""
Tap Verifier — renders a crop around a SPIGOT TAP symbol.

Default crops are CLEAN (no overlay). Use --annotate to draw review marks:
  - RED circle    = tap value (n/n-paired)
  - ORANGE circle = tap value (shape-inferred, no n/n)
  - GREEN circle  = spigot label (2/2, 4/4, 8/8, …)
  - BLUE diamond+T = TERMINATOR zigzag near the tap

Usage:
    python3 verify_tap.py              → tap value 14 (default), clean crop
    python3 verify_tap.py 14           → find tap with value 14
    python3 verify_tap.py sandown      → crop Sandown Ln area (user example)
    python3 verify_tap.py all            → save clean crops for every tap
    python3 verify_tap.py all --annotate → save annotated review crops
    python3 verify_tap.py --pdf /path/to/drawing.pdf 14
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import fitz

from shared.paths import get_paths
from shared.text_spans import find_label_center, get_spans

ZOOM = 8.0
CROP_PAD = 70

RED = (0.92, 0.08, 0.08)
ORANGE = (0.95, 0.55, 0.05)
GREEN = (0.05, 0.75, 0.15)
BLUE = (0.10, 0.35, 0.95)


def draw_terminator(shape, tap: dict) -> None:
    term = tap.get("terminator") or {}
    if not tap.get("terminator_found") or not term:
        return
    tx, ty = term["x"], term["y"]
    s = 5.0
    shape.draw_polyline(
        [(tx, ty - s), (tx + s, ty), (tx, ty + s), (tx - s, ty), (tx, ty - s)]
    )
    shape.finish(color=BLUE, width=1.8)
    shape.draw_line((tap["x"], tap["y"]), (tx, ty))
    shape.finish(color=BLUE, width=0.7)


def annotate_and_crop(page, tap: dict, spans: list[dict], out_path: Path, draw_marks: bool = False) -> Path:
    """Crop around tap. draw_marks=True adds review marks for human inspection."""
    cx, cy = tap["x"], tap["y"]

    if draw_marks:
        shape = page.new_shape()
        color = RED if tap.get("type_source") == "spigot_label" else ORANGE
        shape.draw_circle((cx, cy), 10)
        shape.finish(color=color, width=1.8)

        lbl_pos = None
        if tap.get("spigot_label"):
            lbl_pos = find_label_center(spans, tap["spigot_label"], cx, cy)
            if not lbl_pos:
                lbl_pos = find_label_center(spans, tap["spigot_label"], cx, cy, radius=50)
        if lbl_pos:
            shape.draw_circle(lbl_pos, 7)
            shape.finish(color=GREEN, width=1.5)

        draw_terminator(shape, tap)
        shape.commit()

    pad = CROP_PAD
    term = tap.get("terminator") or {}
    if tap.get("terminator_found") and term:
        pad = max(pad, abs(term["x"] - cx) + 20, abs(term["y"] - cy) + 20)

    rect = fitz.Rect(cx - pad, cy - pad, cx + pad, cy + pad)
    rect &= page.rect
    mat = fitz.Matrix(ZOOM, ZOOM)
    pix = page.get_pixmap(matrix=mat, clip=rect, colorspace=fitz.csRGB)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out_path))
    return out_path


def save_sandown_overview(doc, taps: list[dict], out_dir: Path) -> None:
    """Save wide crop of Sandown Ln area with all taps marked."""
    page = doc[0]
    spans = get_spans(page)

    sandown_taps = [
        t for t in taps
        if t.get("page") == 1 and 580 < t["x"] < 820 and 150 < t["y"] < 520
    ]

    shape = page.new_shape()
    for tap in sandown_taps:
        cx, cy = tap["x"], tap["y"]
        color = RED if tap.get("type_source") == "spigot_label" else ORANGE
        shape.draw_circle((cx, cy), 14)
        shape.finish(color=color, width=2.0)
        if tap.get("spigot_label"):
            lbl = find_label_center(spans, tap["spigot_label"], cx, cy)
            if lbl:
                shape.draw_circle(lbl, 12)
                shape.finish(color=GREEN, width=1.5)
        draw_terminator(shape, tap)
    shape.commit()

    rect = fitz.Rect(560, 140, 820, 530)
    mat = fitz.Matrix(3.0, 3.0)
    out = out_dir / "sandown_area.png"
    page.get_pixmap(matrix=mat, clip=rect, colorspace=fitz.csRGB).save(str(out))
    print(f"Sandown overview → {out}")
    print(f"  Taps marked: {len(sandown_taps)}")
    for t in sorted(sandown_taps, key=lambda x: x["y"]):
        term = "Y" if t.get("terminator_found") else "N"
        print(f"    value={t['value']}  {t['type']}  label={t.get('spigot_label')}  term={term}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify tap crops from equipment_report.json")
    parser.add_argument(
        "target",
        nargs="?",
        default="14",
        help="tap value, 'all', or 'sandown'",
    )
    parser.add_argument("--annotate", action="store_true", help="Draw review marks on crops")
    parser.add_argument("--pdf", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    get_paths.cache_clear()
    paths = get_paths(args.pdf)
    pdf_path = paths.pdf
    report_path = args.report or paths.report
    out_dir = args.out_dir or paths.tap_crops
    out_dir.mkdir(parents=True, exist_ok=True)

    if not report_path.exists():
        print(f"ERROR: Report not found: {report_path}", file=sys.stderr)
        print("Run extract_equipment.py first.", file=sys.stderr)
        return 1
    if not pdf_path.exists():
        print(f"ERROR: PDF not found: {pdf_path}", file=sys.stderr)
        return 1

    with report_path.open() as f:
        report = json.load(f)
    taps = report.get("taps") or []

    if args.target == "sandown":
        with fitz.open(pdf_path) as doc:
            save_sandown_overview(doc, taps, out_dir)
        return 0

    if args.target == "all":
        tap_list = taps
    else:
        try:
            val = int(args.target)
        except ValueError:
            print(f"Unknown target: {args.target}", file=sys.stderr)
            return 1
        tap_list = [t for t in taps if t["value"] == val]
        if not tap_list:
            print(f"No tap with value {val} found.")
            return 1

    with fitz.open(pdf_path) as doc:
        for tap in tap_list:
            page_num = tap.get("page", 1) - 1
            page = doc[page_num]
            spans = get_spans(page)
            fname = (
                f"tap_value_{tap['value']:02d}_p{tap['page']}_"
                f"{round(tap['x'])}_{round(tap['y'])}.png"
            )
            out_path = out_dir / fname
            annotate_and_crop(page, tap, spans, out_path, draw_marks=args.annotate)

            term = "Y" if tap.get("terminator_found") else "N"
            print(f"\n{'=' * 55}")
            print(f"  Tap VALUE : {tap['value']}")
            print(f"  Type      : {tap['type']}")
            print(f"  Label     : {tap.get('spigot_label')}")
            print(f"  Source    : {tap.get('type_source')}")
            print(f"  Terminator: {term}")
            print(f"  Page      : {tap.get('page', 1)}")
            print(f"  Position  : ({tap['x']}, {tap['y']})")
            print(f"  Saved     : {out_path}")
            print(f"{'=' * 55}")
            if args.annotate:
                print("  RED/ORANGE = tap value")
                print("  GREEN      = spigot n/n label")
                print("  BLUE T     = terminator zigzag")
            else:
                print("  Clean crop (no overlay)")

    print(f"\nAll images in: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
