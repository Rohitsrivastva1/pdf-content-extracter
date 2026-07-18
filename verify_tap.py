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
"""

import sys
import fitz
import json
import math
import os

PDF_PATH = "/Users/rohitsrivastava/Downloads/T19C991A02_CS123878 (1).pdf"
JSON_PATH = "/Users/rohitsrivastava/Desktop/hh/equipment_report.json"
OUT_DIR = "/Users/rohitsrivastava/Desktop/hh/tap_crops"
ZOOM = 8.0
CROP_PAD = 70

RED = (0.92, 0.08, 0.08)
ORANGE = (0.95, 0.55, 0.05)
GREEN = (0.05, 0.75, 0.15)
BLUE = (0.10, 0.35, 0.95)

os.makedirs(OUT_DIR, exist_ok=True)

with open(JSON_PATH) as f:
    report = json.load(f)

taps = report["taps"]


def get_spans(page):
    spans = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                t = span["text"].strip()
                if t:
                    b = span["bbox"]
                    spans.append({
                        "text": t, "bbox": b, "size": span["size"],
                        "x": (b[0] + b[2]) / 2, "y": (b[1] + b[3]) / 2,
                    })
    return spans


def find_label_center(spans, label, near_x, near_y, radius=80):
    """Find spigot label position nearest to tap."""
    targets = []
    for slash in spans:
        if slash["text"] != "/":
            continue
        for above in spans:
            if not above["text"].isdigit():
                continue
            if abs(above["x"] - slash["x"]) > 5:
                continue
            gap = slash["y"] - above["y"]
            if gap < 0 or gap > 12:
                continue
            for below in spans:
                if not below["text"].isdigit():
                    continue
                if abs(below["x"] - slash["x"]) > 5:
                    continue
                gap2 = below["y"] - slash["y"]
                if gap2 < 0 or gap2 > 12:
                    continue
                raw = f"{above['text']}/{below['text']}"
                if raw == label or (label == "8/8" and raw == "7/8"):
                    d = math.hypot(slash["x"] - near_x, slash["y"] - near_y)
                    if d < radius:
                        targets.append((slash["x"], slash["y"], d))
    if not targets:
        return None
    targets.sort(key=lambda x: x[2])
    return targets[0][0], targets[0][1]


def draw_terminator(shape, tap):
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


def annotate_and_crop(page, tap, spans, out_path, draw_marks=False):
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
                # label coords sometimes stored via pairing distance only —
                # fall back to nearest rebuilt slash for that label text
                lbl_pos = find_label_center(spans, tap["spigot_label"], cx, cy, radius=50)
        if lbl_pos:
            shape.draw_circle(lbl_pos, 7)
            shape.finish(color=GREEN, width=1.5)

        draw_terminator(shape, tap)
        shape.commit()

    # Expand crop if terminator sits near the pad edge
    pad = CROP_PAD
    term = tap.get("terminator") or {}
    if tap.get("terminator_found") and term:
        pad = max(pad, abs(term["x"] - cx) + 20, abs(term["y"] - cy) + 20)

    rect = fitz.Rect(cx - pad, cy - pad, cx + pad, cy + pad)
    rect &= page.rect
    mat = fitz.Matrix(ZOOM, ZOOM)
    pix = page.get_pixmap(matrix=mat, clip=rect, colorspace=fitz.csRGB)
    pix.save(out_path)
    return out_path


def save_sandown_overview():
    """Save wide crop of Sandown Ln area with all taps marked."""
    doc = fitz.open(PDF_PATH)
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
    out = os.path.join(OUT_DIR, "sandown_area.png")
    page.get_pixmap(matrix=mat, clip=rect, colorspace=fitz.csRGB).save(out)
    print(f"Sandown overview → {out}")
    print(f"  Taps marked: {len(sandown_taps)}")
    for t in sorted(sandown_taps, key=lambda x: x["y"]):
        term = "Y" if t.get("terminator_found") else "N"
        print(f"    value={t['value']}  {t['type']}  label={t.get('spigot_label')}  term={term}")


args = [a for a in sys.argv[1:] if a != "--annotate"]
draw_marks = "--annotate" in sys.argv[1:]
arg = args[0] if args else "14"

if arg == "sandown":
    save_sandown_overview()
    sys.exit(0)

if arg == "all":
    tap_list = taps
else:
    val = int(arg)
    tap_list = [t for t in taps if t["value"] == val]
    if not tap_list:
        print(f"No tap with value {val} found.")
        sys.exit(1)

doc = fitz.open(PDF_PATH)

for tap in tap_list:
    page_num = tap.get("page", 1) - 1
    fresh = fitz.open(PDF_PATH)
    page = fresh[page_num]
    spans = get_spans(page)

    fname = f"tap_value_{tap['value']:02d}_p{tap['page']}_{round(tap['x'])}_{round(tap['y'])}.png"
    out_path = os.path.join(OUT_DIR, fname)
    annotate_and_crop(page, tap, spans, out_path, draw_marks=draw_marks)
    fresh.close()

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
    if draw_marks:
        print("  RED/ORANGE = tap value")
        print("  GREEN      = spigot n/n label")
        print("  BLUE T     = terminator zigzag")
    else:
        print("  Clean crop (no overlay)")

print(f"\nAll images in: {OUT_DIR}")
