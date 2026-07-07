"""
Prepare approved dataset for YOLO training.

- Syncs labels from dataset/labels → dataset/approved/labels
- Splits approved images 80/20 into dataset/split/train and dataset/split/val
- Writes dataset/data.yaml

Usage:
    python3 prepare_training.py
"""

from __future__ import annotations

import random
import shutil
from pathlib import Path

from label_utils import CLASSES, DATASET_DIR, write_data_yaml

SEED = 42
VAL_FRACTION = 0.2


def sync_labels() -> int:
    src_dir = DATASET_DIR / "labels"
    dst_dir = DATASET_DIR / "approved" / "labels"
    img_dir = DATASET_DIR / "approved" / "images"
    dst_dir.mkdir(parents=True, exist_ok=True)

    copied = 0
    for img in sorted(img_dir.glob("*.png")):
        src = src_dir / f"{img.stem}.txt"
        if not src.exists():
            continue
        shutil.copy2(src, dst_dir / src.name)
        copied += 1
    return copied


def clear_split(split_dir: Path) -> None:
    if split_dir.exists():
        shutil.rmtree(split_dir)
    for sub in ("images", "labels"):
        (split_dir / sub).mkdir(parents=True, exist_ok=True)


def copy_pair(stem: str, src_images: Path, src_labels: Path, dst: Path) -> None:
    img = src_images / f"{stem}.png"
    lbl = src_labels / f"{stem}.txt"
    if not img.exists() or not lbl.exists():
        return
    shutil.copy2(img, dst / "images" / img.name)
    shutil.copy2(lbl, dst / "labels" / lbl.name)


def main() -> None:
    approved_img = DATASET_DIR / "approved" / "images"
    approved_lbl = DATASET_DIR / "approved" / "labels"

    synced = sync_labels()
    stems = sorted(
        p.stem for p in approved_img.glob("*.png") if (approved_lbl / f"{p.stem}.txt").exists()
    )
    if not stems:
        print("No approved image/label pairs. Run review_labels.py first.")
        return

    random.seed(SEED)
    random.shuffle(stems)
    val_count = max(1, int(round(len(stems) * VAL_FRACTION)))
    val_stems = set(stems[:val_count])
    train_stems = stems[val_count:]

    split_root = DATASET_DIR / "split"
    train_dir = split_root / "train"
    val_dir = split_root / "val"
    clear_split(train_dir)
    clear_split(val_dir)

    for stem in train_stems:
        copy_pair(stem, approved_img, approved_lbl, train_dir)
    for stem in val_stems:
        copy_pair(stem, approved_img, approved_lbl, val_dir)

    yaml_path = DATASET_DIR / "data.yaml"
    names_block = "\n".join(f"  {i}: {name}" for i, name in enumerate(CLASSES))
    yaml_path.write_text(
        f"path: {DATASET_DIR.resolve()}\n"
        f"train: split/train/images\n"
        f"val: split/val/images\n"
        f"nc: {len(CLASSES)}\n"
        f"names:\n{names_block}\n"
    )

    print(f"Synced labels : {synced}")
    print(f"Train images  : {len(train_stems)}")
    print(f"Val images    : {len(val_stems)}")
    print(f"data.yaml     : {yaml_path}")
    print("\nTrain with:")
    print(
        f"  yolo detect train data={yaml_path} model=yolov8n.pt epochs=80 imgsz=640"
    )


if __name__ == "__main__":
    main()
