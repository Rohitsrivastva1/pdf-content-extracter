"""
Mark all detected taps on a single full-page PDF image.

Renders the whole page and draws:
  - RED circle   = tap value position
  - GREEN circle = spigot label (4/4, 8/8)
  - label text   = value + type

Usage:
    python3 mark_page.py              # page 1, all rule-based taps
    python3 mark_page.py 1            # page 1
    python3 mark_page.py 1 --yolo     # verified (red) + rejected (orange), with legend
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import fitz

from label_utils import (
    CLASSES,
    CROP_DIR,
    JSON_PATH,
    PDF_PATH,
    ZOOM,
    crop_rect_for_tap,
    find_label_center,
    get_spans,
    load_report,
    tap_crop_name,
)

OUT_DIR = Path(__file__).resolve().parent / "page_overviews"
PAGE_ZOOM = 2.0
# Verified tap
RED = (0.92, 0.08, 0.08)
GREEN = (0.05, 0.75, 0.15)
# Rejected tap — high contrast vs red/green
ORANGE = (0.95, 0.45, 0.0)
WHITE = (1.0, 1.0, 1.0)
BLACK = (0.0, 0.0, 0.0)
TAP_CLASS_IDS = {0, 1}  # tap_4spigot, tap_8spigot
DEFAULT_MODEL = Path(__file__).resolve().parent / "runs/detect/runs/tap_detector/weights/best.pt"


def render_annotated_crop_file(page_num: int, tap: dict) -> Path:
    """Save annotated crop to a temp file (YOLO predicts reliably from paths)."""
    existing = CROP_DIR / tap_crop_name(tap)
    if existing.exists():
        return existing

    doc = fitz.open(PDF_PATH)
    page = doc[page_num - 1]
    spans = get_spans(page)
    cx, cy = tap["x"], tap["y"]
    shape = page.new_shape()
    shape.draw_circle((cx, cy), 14)
    shape.finish(color=RED, width=2.0)
    lbl_pos = find_label_center(spans, tap["spigot_label"], cx, cy)
    if lbl_pos:
        shape.draw_circle(lbl_pos, 12)
        shape.finish(color=GREEN, width=1.5)
    shape.commit()

    rect = crop_rect_for_tap(tap, page.rect)
    mat = fitz.Matrix(ZOOM, ZOOM)
    pix = page.get_pixmap(matrix=mat, clip=rect, colorspace=fitz.csRGB)
    doc.close()

    tmp = Path(tempfile.gettempdir()) / f"yolo_crop_{tap_crop_name(tap)}"
    pix.save(str(tmp))
    return tmp


def draw_verified_mark(shape, spans, tap: dict, yolo_conf: float | None) -> None:
    cx, cy = tap["x"], tap["y"]
    shape.draw_circle((cx, cy), 12)
    shape.finish(color=RED, width=2.5)
    lbl_pos = find_label_center(spans, tap["spigot_label"], cx, cy)
    if lbl_pos:
        shape.draw_circle(lbl_pos, 8)
        shape.finish(color=GREEN, width=2.0)
    tag = str(tap["value"])
    shape.insert_text((cx + 14, cy - 6), tag, fontsize=9, color=RED)


def draw_rejected_mark(shape, tap: dict) -> None:
    cx, cy = tap["x"], tap["y"]
    # Orange square — clearly different from red circles
    half = 11
    shape.draw_rect(fitz.Rect(cx - half, cy - half, cx + half, cy + half))
    shape.finish(color=ORANGE, width=2.5)
    d = 9
    shape.draw_line((cx - d, cy - d), (cx + d, cy + d))
    shape.finish(color=ORANGE, width=2.5)
    shape.draw_line((cx - d, cy + d), (cx + d, cy - d))
    shape.finish(color=ORANGE, width=2.5)
    shape.insert_text((cx + 14, cy - 6), f"X{tap['value']}", fontsize=9, color=ORANGE)


def draw_legend(page, verified: int, rejected: int, show_rejected: bool) -> None:
    box = fitz.Rect(12, 12, 248, 98 if show_rejected else 72)
    page.draw_rect(box, color=BLACK, fill=WHITE, width=1.0)
    lines = [
        "YOLO TAP LEGEND",
        f"  RED circle + GREEN = VERIFIED ({verified})",
    ]
    if show_rejected:
        lines.append(f"  ORANGE square + X  = REJECTED ({rejected})")
    page.insert_textbox(
        box + (8, 6, -8, -6),
        "\n".join(lines),
        fontsize=9,
        color=BLACK,
        align=fitz.TEXT_ALIGN_LEFT,
    )
    # Sample marks inside legend
    lx, ly = 28, 78 if show_rejected else 54
    s = page.new_shape()
    s.draw_circle((lx, ly), 5)
    s.finish(color=RED, width=1.5)
    s.draw_circle((lx + 14, ly), 3)
    s.finish(color=GREEN, width=1.0)
    if show_rejected:
        s.draw_rect(fitz.Rect(lx + 50, ly - 5, lx + 62, ly + 5))
        s.finish(color=ORANGE, width=1.5)
    s.commit()


def yolo_verify(model, crop_path: Path, conf_thresh: float = 0.7) -> tuple[bool, float, str | None]:
    results = model.predict(str(crop_path), conf=0.4, verbose=False)
    best_conf = 0.0
    best_cls = None
    for result in results:
        if result.boxes is None:
            continue
        for box in result.boxes:
            cls_id = int(box.cls)
            conf = float(box.conf)
            if cls_id in TAP_CLASS_IDS and conf >= conf_thresh and conf > best_conf:
                best_conf = conf
                best_cls = CLASSES[cls_id]
    return best_conf > 0, best_conf, best_cls


def mark_page(
    page_num: int,
    use_yolo: bool = False,
    show_rejected: bool = False,
    conf_thresh: float = 0.7,
    model_path: Path = DEFAULT_MODEL,
) -> Path:
    report = load_report()
    taps = [t for t in report["taps"] if t.get("page") == page_num]

    doc = fitz.open(PDF_PATH)
    page = doc[page_num - 1]
    spans = get_spans(page)

    model = None
    if use_yolo:
        if not model_path.exists():
            raise FileNotFoundError(f"YOLO model not found: {model_path}")
        from ultralytics import YOLO

        model = YOLO(str(model_path))

    shape = page.new_shape()
    verified = []
    rejected = []

    for tap in taps:
        ok = True
        yolo_conf = None
        if use_yolo:
            crop_path = render_annotated_crop_file(page_num, tap)
            ok, yolo_conf, _ = yolo_verify(model, crop_path, conf_thresh)
            if ok:
                verified.append(tap)
            else:
                rejected.append(tap)
                if not show_rejected:
                    continue

        cx, cy = tap["x"], tap["y"]
        if ok:
            draw_verified_mark(shape, spans, tap, yolo_conf)
        elif show_rejected:
            draw_rejected_mark(shape, tap)

    shape.commit()

    if use_yolo:
        draw_legend(page, len(verified), len(rejected), show_rejected)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    suffix = "_yolo" if use_yolo else ""
    out_path = OUT_DIR / f"page{page_num}_taps{suffix}.png"
    mat = fitz.Matrix(PAGE_ZOOM, PAGE_ZOOM)
    pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
    pix.save(str(out_path))
    doc.close()

    print(f"Page {page_num}: {len(taps)} rule-based taps")
    if use_yolo:
        print(f"  YOLO verified : {len(verified)}  (red circle + green)")
        print(f"  YOLO rejected : {len(rejected)}  (orange square + X)")
    print(f"Saved → {out_path}")
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Mark all taps on one PDF page image")
    parser.add_argument("page", nargs="?", type=int, default=1, help="page number (default 1)")
    parser.add_argument("--yolo", action="store_true", help="only mark YOLO-verified taps")
    parser.add_argument(
        "--show-rejected",
        action="store_true",
        default=None,
        help="show rejected taps as orange X (default: on with --yolo)",
    )
    parser.add_argument("--conf", type=float, default=0.7, help="YOLO confidence threshold")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    args = parser.parse_args()

    if not JSON_PATH.exists():
        print(f"Missing {JSON_PATH}. Run extract_equipment.py first.")
        return 1
    if not PDF_PATH.exists():
        print(f"Missing PDF: {PDF_PATH}")
        return 1

    show_rejected = args.show_rejected
    if show_rejected is None:
        show_rejected = args.yolo

    mark_page(
        args.page,
        use_yolo=args.yolo,
        show_rejected=show_rejected,
        conf_thresh=args.conf,
        model_path=args.model,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
