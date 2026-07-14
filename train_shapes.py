"""
Train a YOLO detector for Circle / Square / Triangle shapes.

Usage:
    python3 train_shapes.py
    python3 train_shapes.py --epochs 40 --imgsz 320
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ultralytics import YOLO

BASE = Path(__file__).resolve().parent
DATA_YAML = BASE / "dataset_shapes" / "data.yaml"
WEIGHTS = BASE / "yolov8n.pt"
OUT_PROJECT = BASE / "runs" / "detect"
RUN_NAME = "shape_detector"


def main() -> int:
    parser = argparse.ArgumentParser(description="Train YOLO shape detector")
    parser.add_argument("--data", type=Path, default=DATA_YAML)
    parser.add_argument("--model", type=Path, default=WEIGHTS)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--imgsz", type=int, default=320)
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--device", default="mps")  # Apple Silicon
    parser.add_argument("--name", default=RUN_NAME, help="run folder name under runs/detect")
    args = parser.parse_args()

    if not args.data.exists():
        print(f"Missing {args.data}. Run: python3 prepare_shapes.py")
        return 1
    if not args.model.exists():
        print(f"Missing base weights: {args.model}")
        return 1

    model = YOLO(str(args.model))
    model.train(
        data=str(args.data),
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        project=str(OUT_PROJECT),
        name=args.name,
        exist_ok=True,
        patience=8,
        workers=4,
    )

    best = OUT_PROJECT / args.name / "weights" / "best.pt"
    print(f"\nBest weights: {best}")
    print(f"Next: python3 predict_shapes.py --model {best}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
