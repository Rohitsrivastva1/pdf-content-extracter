"""
Run trained YOLO tap detector on crop images.

Usage:
    python3 predict_taps.py                          # all tap_crops
    python3 predict_taps.py dataset/split/val/images   # validation set
    python3 predict_taps.py tap_crops/tap_value_15_p2_234_678.png
"""

from __future__ import annotations

import sys
from pathlib import Path

from ultralytics import YOLO

BASE = Path(__file__).resolve().parent
DEFAULT_MODEL = BASE / "runs/detect/runs/tap_detector/weights/best.pt"
DEFAULT_SOURCE = BASE / "tap_crops"
OUT_DIR = BASE / "runs/predict"


def main() -> int:
    source = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_SOURCE
    model_path = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_MODEL

    if not model_path.exists():
        print(f"Model not found: {model_path}")
        print("Train first: python3 prepare_training.py && yolo detect train ...")
        return 1
    if not source.exists():
        print(f"Source not found: {source}")
        return 1

    model = YOLO(str(model_path))
    results = model.predict(
        source=str(source),
        save=True,
        conf=0.5,
        project=str(OUT_DIR),
        name="taps",
        exist_ok=True,
    )

    print(f"\nModel : {model_path}")
    print(f"Source: {source}")
    print(f"Saved : {OUT_DIR / 'taps'}")
    print(f"Images: {len(results)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
