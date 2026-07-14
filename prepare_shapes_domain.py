"""
Build a domain-adapted YOLO dataset: black outline Circle/Square/Triangle
pasted onto real engineering-plan background tiles from page_overviews.

Usage:
    python3 prepare_shapes_domain.py
    python3 prepare_shapes_domain.py --per-class 1500
"""

from __future__ import annotations

import argparse
import math
import random
import shutil
from pathlib import Path

import cv2
import numpy as np

BASE = Path(__file__).resolve().parent
PAGES = BASE / "page_overviews"
OUT = BASE / "dataset_shapes_plan"
CLASSES = ["Circle", "Square", "Triangle"]
SEED = 7
VAL_FRAC = 0.15


def list_page_images() -> list[Path]:
    return sorted(PAGES.glob("page[0-9].png"))[:3]  # map pages only


def sample_background(pages: list[np.ndarray], rng: random.Random, size: int = 320) -> np.ndarray:
    img = pages[rng.randrange(len(pages))]
    h, w = img.shape[:2]
    # Prefer plan area (skip legend / title block)
    x0 = rng.randint(int(w * 0.02), max(int(w * 0.02), int(w * 0.75) - size))
    y0 = rng.randint(int(h * 0.04), max(int(h * 0.04), int(h * 0.68) - size))
    tile = img[y0 : y0 + size, x0 : x0 + size].copy()
    if tile.shape[0] != size or tile.shape[1] != size:
        tile = cv2.resize(tile, (size, size))
    return tile


def draw_shape(
    canvas: np.ndarray, cls: int, rng: random.Random
) -> tuple[float, float, float, float]:
    """Draw one black outline shape; return YOLO xywh normalized."""
    h, w = canvas.shape[:2]
    color = (15, 15, 15)
    thickness = rng.choice([2, 2, 3])
    cx = rng.randint(int(w * 0.25), int(w * 0.75))
    cy = rng.randint(int(h * 0.25), int(h * 0.75))
    radius = rng.randint(10, 28)

    if cls == 0:  # Circle
        cv2.circle(canvas, (cx, cy), radius, color, thickness, lineType=cv2.LINE_AA)
        # occasional small filled center dot (pole style)
        if rng.random() < 0.35:
            cv2.circle(canvas, (cx, cy), max(1, radius // 5), color, -1, lineType=cv2.LINE_AA)
        x1, y1, x2, y2 = cx - radius, cy - radius, cx + radius, cy + radius
    elif cls == 1:  # Square / diamond
        half = radius
        angle = rng.choice([0, 15, 30, 45])
        box = cv2.boxPoints(((cx, cy), (half * 2, half * 2), angle))
        box = np.int32(box)
        cv2.polylines(canvas, [box], True, color, thickness, lineType=cv2.LINE_AA)
        xs, ys = box[:, 0], box[:, 1]
        x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())
    else:  # Triangle
        ang = math.radians(rng.uniform(0, 360))
        pts = []
        for k in range(3):
            a = ang + k * 2 * math.pi / 3
            pts.append((int(cx + radius * math.cos(a)), int(cy + radius * math.sin(a))))
        pts_arr = np.array(pts, dtype=np.int32)
        cv2.polylines(canvas, [pts_arr], True, color, thickness, lineType=cv2.LINE_AA)
        xs, ys = pts_arr[:, 0], pts_arr[:, 1]
        x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())

    pad = 2
    x1, y1 = max(0, x1 - pad), max(0, y1 - pad)
    x2, y2 = min(w - 1, x2 + pad), min(h - 1, y2 + pad)
    bw, bh = x2 - x1 + 1, y2 - y1 + 1
    return ((x1 + x2) / 2 / w, (y1 + y2) / 2 / h, bw / w, bh / h)


def write_split(split: str, items: list[tuple[int, np.ndarray, tuple]], out: Path) -> None:
    img_dir = out / split / "images"
    lbl_dir = out / split / "labels"
    img_dir.mkdir(parents=True, exist_ok=True)
    lbl_dir.mkdir(parents=True, exist_ok=True)
    for i, (cls, img, bbox) in enumerate(items):
        stem = f"{CLASSES[cls].lower()}_{i:05d}"
        cv2.imwrite(str(img_dir / f"{stem}.png"), img)
        cx, cy, bw, bh = bbox
        (lbl_dir / f"{stem}.txt").write_text(f"{cls} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--per-class", type=int, default=1200)
    parser.add_argument("--size", type=int, default=320)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    paths = list_page_images()
    if not paths:
        print(f"No page snapshots in {PAGES}. Run snapshot_pages.py first.")
        return 1

    pages = [cv2.imread(str(p)) for p in paths]
    pages = [p for p in pages if p is not None]
    rng = random.Random(SEED)

    if args.out.exists():
        shutil.rmtree(args.out)

    items: list[tuple[int, np.ndarray, tuple]] = []
    for cls in range(3):
        for _ in range(args.per_class):
            bg = sample_background(pages, rng, args.size)
            # light noise / blur occasionally to match scan look
            if rng.random() < 0.2:
                bg = cv2.GaussianBlur(bg, (3, 3), 0)
            bbox = draw_shape(bg, cls, rng)
            # 25% negatives with no extra shape get skipped; we always draw one
            items.append((cls, bg, bbox))

    rng.shuffle(items)
    n_val = max(1, int(len(items) * VAL_FRAC))
    write_split("val", items[:n_val], args.out)
    write_split("train", items[n_val:], args.out)

    names = "\n".join(f"  {i}: {n}" for i, n in enumerate(CLASSES))
    (args.out / "data.yaml").write_text(
        f"path: {args.out.resolve()}\n"
        f"train: train/images\n"
        f"val: val/images\n"
        f"nc: 3\n"
        f"names:\n{names}\n"
    )
    print(f"Train: {len(items) - n_val}  Val: {n_val}")
    print(f"Wrote {args.out / 'data.yaml'}")
    print("Next: python3 train_shapes.py --data dataset_shapes_plan/data.yaml --name shape_detector_plan --epochs 25")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
