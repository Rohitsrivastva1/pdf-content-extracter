"""
Detect Circle / Square / Triangle symbols on engineering-plan page snapshots.

Uses classical CV (Hough + contours) on black line art in Rogers-style drawings.
Requires page PNGs from snapshot_pages.py (default: page_overviews/).

Usage:
    python3 detect_shapes_cv.py
    python3 detect_shapes_cv.py --source page_overviews/page1.png
    python3 detect_shapes_cv.py --min-size 8 --max-size 48
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent
DEFAULT_SOURCE = BASE / "page_overviews"
OUT_DIR = BASE / "output" / "shape_preds"
COLORS = {
    "Circle": (40, 90, 220),
    "Square": (40, 180, 60),
    "Triangle": (220, 90, 40),
}


def list_images(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    pages = sorted(source.glob("page[0-9].png")) + sorted(source.glob("page[0-9][0-9].png"))
    return pages or sorted(
        p for p in source.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )


def iou(a: dict, b: dict) -> float:
    ax1, ay1, ax2, ay2 = a["x1"], a["y1"], a["x2"], a["y2"]
    bx1, by1, bx2, by2 = b["x1"], b["y1"], b["x2"], b["y2"]
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    return inter / (area_a + area_b - inter + 1e-9)


def nms(dets: list[dict], iou_thresh: float = 0.35) -> list[dict]:
    kept: list[dict] = []
    for d in sorted(dets, key=lambda x: x["conf"], reverse=True):
        if all(iou(d, k) < iou_thresh for k in kept):
            kept.append(d)
    return kept


def detect_circles(
    gray: np.ndarray, ox: int, oy: int, min_r: int, max_r: int
) -> list[dict]:
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    circles = cv2.HoughCircles(
        blur,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=max(14, min_r * 2),
        param1=90,
        param2=28,
        minRadius=min_r,
        maxRadius=max_r,
    )
    out: list[dict] = []
    if circles is None:
        return out
    for x, y, r in np.round(circles[0]).astype(int):
        # Reject blobs that are mostly filled solid paint (prefer ring/line symbols)
        x0, y0 = max(0, x - r), max(0, y - r)
        x1, y1 = min(gray.shape[1], x + r + 1), min(gray.shape[0], y + r + 1)
        patch = gray[y0:y1, x0:x1]
        if patch.size == 0:
            continue
        yy, xx = np.ogrid[y0:y1, x0:x1]
        mask = (xx - x) ** 2 + (yy - y) ** 2 <= (r * 0.7) ** 2
        if mask.any() and patch[mask].mean() < 80:
            # dark solid fill — skip (not typical map symbols)
            continue
        out.append(
            {
                "class": "Circle",
                "conf": 0.75,
                "x1": float(ox + x - r),
                "y1": float(oy + y - r),
                "x2": float(ox + x + r),
                "y2": float(oy + y + r),
            }
        )
    return out


def detect_polygons(
    gray: np.ndarray, ox: int, oy: int, min_size: int, max_size: int
) -> list[dict]:
    edges = cv2.Canny(gray, 60, 160)
    edges = cv2.dilate(edges, np.ones((2, 2), np.uint8), iterations=1)
    cnts, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    out: list[dict] = []
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        if w < min_size or h < min_size or w > max_size or h > max_size:
            continue
        aspect = w / float(h)
        if aspect < 0.55 or aspect > 1.8:
            continue
        area = cv2.contourArea(c)
        if area < min_size * min_size * 0.25:
            continue
        peri = cv2.arcLength(c, True)
        if peri < 1:
            continue
        approx = cv2.approxPolyDP(c, 0.045 * peri, True)
        rect_area = float(w * h)
        extent = area / rect_area if rect_area else 0
        if len(approx) == 3 and 0.25 < extent < 0.75:
            out.append(
                {
                    "class": "Triangle",
                    "conf": 0.65,
                    "x1": float(ox + x),
                    "y1": float(oy + y),
                    "x2": float(ox + x + w),
                    "y2": float(oy + y + h),
                }
            )
        elif len(approx) == 4 and 0.45 < extent < 0.95 and 0.7 < aspect < 1.35:
            # Prefer near-square symbols (pedestal / vault / manhole style)
            out.append(
                {
                    "class": "Square",
                    "conf": 0.7,
                    "x1": float(ox + x),
                    "y1": float(oy + y),
                    "x2": float(ox + x + w),
                    "y2": float(oy + y + h),
                }
            )
    return out


def detect_image(
    bgr: np.ndarray,
    tile: int,
    overlap: float,
    min_size: int,
    max_size: int,
) -> list[dict]:
    h, w = bgr.shape[:2]
    gray_full = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    stride = max(1, int(tile * (1.0 - overlap)))
    dets: list[dict] = []

    y0s = list(range(0, max(1, h - tile + 1), stride))
    x0s = list(range(0, max(1, w - tile + 1), stride))
    if not y0s or y0s[-1] + tile < h:
        y0s.append(max(0, h - tile))
    if not x0s or x0s[-1] + tile < w:
        x0s.append(max(0, w - tile))

    min_r = max(4, min_size // 2)
    max_r = max(min_r + 1, max_size // 2)

    for y0 in y0s:
        for x0 in x0s:
            x1, y1 = min(w, x0 + tile), min(h, y0 + tile)
            gray = gray_full[y0:y1, x0:x1]
            dets.extend(detect_circles(gray, x0, y0, min_r, max_r))
            dets.extend(detect_polygons(gray, x0, y0, min_size, max_size))

    return nms(dets, iou_thresh=0.35)


def draw(image: np.ndarray, dets: list[dict]) -> np.ndarray:
    out = image.copy()
    for d in dets:
        color = COLORS.get(d["class"], (0, 0, 255))
        pt1 = (int(d["x1"]), int(d["y1"]))
        pt2 = (int(d["x2"]), int(d["y2"]))
        cv2.rectangle(out, pt1, pt2, color, 2)
        label = f"{d['class']} {d['conf']:.2f}"
        cv2.putText(
            out,
            label,
            (pt1[0], max(18, pt1[1] - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            color,
            2,
            cv2.LINE_AA,
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="CV shape detection for engineering plan pages"
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--tile", type=int, default=1600)
    parser.add_argument("--overlap", type=float, default=0.15)
    parser.add_argument("--min-size", type=int, default=10)
    parser.add_argument("--max-size", type=int, default=42)
    args = parser.parse_args()

    images = list_images(args.source)
    if not images:
        print(f"No images under {args.source}")
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    for img_path in images:
        bgr = cv2.imread(str(img_path))
        if bgr is None:
            print(f"  skip unreadable: {img_path.name}")
            continue
        dets = detect_image(
            bgr,
            tile=args.tile,
            overlap=args.overlap,
            min_size=args.min_size,
            max_size=args.max_size,
        )
        by_class = {c: sum(1 for d in dets if d["class"] == c) for c in COLORS}
        out_img = args.out / f"{img_path.stem}_shapes.png"
        out_json = args.out / f"{img_path.stem}_shapes.json"
        cv2.imwrite(str(out_img), draw(bgr, dets))
        out_json.write_text(
            json.dumps(
                {
                    "source": str(img_path),
                    "method": "opencv_hough_contours",
                    "count": len(dets),
                    "by_class": by_class,
                    "detections": dets,
                },
                indent=2,
            )
        )
        print(
            f"  {img_path.name}: {len(dets)} "
            f"(C={by_class['Circle']} S={by_class['Square']} T={by_class['Triangle']}) "
            f"→ {out_img.name}"
        )

    print(f"\nSaved under {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
