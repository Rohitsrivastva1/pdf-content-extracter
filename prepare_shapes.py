"""
Convert dataset-2 (Circle/Square/Triangle folders) into a YOLO detect dataset.

Each 200×200 image has one colored shape; a bbox is fit from pixels that
differ from the corner background color.

Usage:
    python3 prepare_shapes.py
    python3 prepare_shapes.py --max-per-class 2000
"""

from __future__ import annotations

import argparse
import random
import shutil
from pathlib import Path

import numpy as np
from PIL import Image

BASE = Path(__file__).resolve().parent
SRC = BASE / "dataset-2"
OUT = BASE / "dataset_shapes"
CLASSES = ["Circle", "Square", "Triangle"]
SEED = 42
VAL_FRACTION = 0.2
DEFAULT_MAX = 2500  # per class; use 10000 for full set


def shape_bbox(img: np.ndarray, diff_thresh: float = 20.0) -> tuple[float, float, float, float] | None:
    """Return YOLO xywh (normalized) from background-differing pixels."""
    h, w = img.shape[:2]
    bg = img[0, 0].astype(np.float32)
    diff = np.abs(img.astype(np.float32) - bg).sum(axis=2)
    mask = diff > diff_thresh
    if mask.mean() < 0.001:
        mask = diff > max(8.0, float(np.percentile(diff, 85)))
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    # slight pad
    pad = 2
    x0 = max(0, x0 - pad)
    y0 = max(0, y0 - pad)
    x1 = min(w - 1, x1 + pad)
    y1 = min(h - 1, y1 + pad)
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    if bw < 4 or bh < 4:
        return None
    cx = (x0 + x1) / 2.0 / w
    cy = (y0 + y1) / 2.0 / h
    return cx, cy, bw / w, bh / h


def clear_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def collect_items(max_per_class: int) -> list[tuple[int, Path]]:
    items: list[tuple[int, Path]] = []
    rng = random.Random(SEED)
    for cls_id, name in enumerate(CLASSES):
        folder = SRC / name
        files = sorted(folder.glob("*.png"))
        if not files:
            raise FileNotFoundError(f"No images in {folder}")
        if max_per_class and len(files) > max_per_class:
            files = rng.sample(files, max_per_class)
            files.sort()
        items.extend((cls_id, p) for p in files)
    rng.shuffle(items)
    return items


def write_pair(stem: str, src: Path, cls_id: int, split_dir: Path) -> bool:
    img = np.asarray(Image.open(src).convert("RGB"))
    bbox = shape_bbox(img)
    if bbox is None:
        return False
    cx, cy, bw, bh = bbox
    shutil.copy2(src, split_dir / "images" / f"{stem}.png")
    (split_dir / "labels" / f"{stem}.txt").write_text(
        f"{cls_id} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}\n"
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare YOLO dataset from dataset-2 shapes")
    parser.add_argument("--max-per-class", type=int, default=DEFAULT_MAX)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    if not SRC.exists():
        print(f"Missing source: {SRC}")
        return 1

    train_dir = args.out / "train"
    val_dir = args.out / "val"
    clear_dir(train_dir / "images")
    clear_dir(train_dir / "labels")
    clear_dir(val_dir / "images")
    clear_dir(val_dir / "labels")

    items = collect_items(args.max_per_class)
    n_val = max(1, int(round(len(items) * VAL_FRACTION)))
    val_set = set(range(n_val))

    written = {"train": 0, "val": 0, "skip": 0}
    for i, (cls_id, src) in enumerate(items):
        split = "val" if i in val_set else "train"
        split_dir = val_dir if split == "val" else train_dir
        stem = f"{CLASSES[cls_id].lower()}_{src.stem}"
        if write_pair(stem, src, cls_id, split_dir):
            written[split] += 1
        else:
            written["skip"] += 1

    names_block = "\n".join(f"  {i}: {n}" for i, n in enumerate(CLASSES))
    yaml_path = args.out / "data.yaml"
    yaml_path.write_text(
        f"path: {args.out.resolve()}\n"
        f"train: train/images\n"
        f"val: val/images\n"
        f"nc: {len(CLASSES)}\n"
        f"names:\n{names_block}\n"
    )

    print(f"Classes      : {CLASSES}")
    print(f"Train images : {written['train']}")
    print(f"Val images   : {written['val']}")
    print(f"Skipped      : {written['skip']}")
    print(f"data.yaml    : {yaml_path}")
    print("\nNext: python3 train_shapes.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
