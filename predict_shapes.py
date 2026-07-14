"""
Detect Circle / Square / Triangle on PDF page snapshots (tiled for large pages).

Usage:
    python3 predict_shapes.py
    python3 predict_shapes.py --source page_overviews/page1.png
    python3 predict_shapes.py --conf 0.35 --tile 1280
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

BASE = Path(__file__).resolve().parent
DEFAULT_MODEL = BASE / "runs" / "detect" / "shape_detector" / "weights" / "best.pt"
DEFAULT_SOURCE = BASE / "page_overviews"
OUT_DIR = BASE / "output" / "shape_preds"
CLASSES = ["Circle", "Square", "Triangle"]
COLORS = {
    "Circle": (40, 90, 220),
    "Square": (40, 180, 60),
    "Triangle": (220, 90, 40),
}


def list_images(source: Path) -> list[Path]:
    if source.is_file():
        return [source]
    # Prefer clean page snapshots over annotated overlays
    pages = sorted(source.glob("page[0-9].png")) + sorted(source.glob("page[0-9][0-9].png"))
    if pages:
        return pages
    return sorted(
        p for p in source.iterdir() if p.suffix.lower() in {".png", ".jpg", ".jpeg"}
    )


def tile_boxes(
    model: YOLO,
    image: np.ndarray,
    tile: int,
    overlap: float,
    conf: float,
    imgsz: int,
) -> list[dict]:
    h, w = image.shape[:2]
    stride = max(1, int(tile * (1.0 - overlap)))
    dets: list[dict] = []

    y0s = list(range(0, max(1, h - tile + 1), stride))
    x0s = list(range(0, max(1, w - tile + 1), stride))
    if not y0s or y0s[-1] + tile < h:
        y0s.append(max(0, h - tile))
    if not x0s or x0s[-1] + tile < w:
        x0s.append(max(0, w - tile))

    for y0 in y0s:
        for x0 in x0s:
            x1, y1 = min(w, x0 + tile), min(h, y0 + tile)
            crop = image[y0:y1, x0:x1]
            if crop.size == 0:
                continue
            results = model.predict(crop, conf=conf, imgsz=imgsz, verbose=False)
            for r in results:
                if r.boxes is None:
                    continue
                for box in r.boxes:
                    xyxy = box.xyxy[0].cpu().numpy()
                    cls_id = int(box.cls[0])
                    score = float(box.conf[0])
                    name = CLASSES[cls_id] if 0 <= cls_id < len(CLASSES) else str(cls_id)
                    dets.append(
                        {
                            "class": name,
                            "class_id": cls_id,
                            "conf": round(score, 4),
                            "x1": float(xyxy[0] + x0),
                            "y1": float(xyxy[1] + y0),
                            "x2": float(xyxy[2] + x0),
                            "y2": float(xyxy[3] + y0),
                        }
                    )
    return nms(dets, iou_thresh=0.45)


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


def nms(dets: list[dict], iou_thresh: float = 0.45) -> list[dict]:
    kept: list[dict] = []
    for d in sorted(dets, key=lambda x: x["conf"], reverse=True):
        if all(iou(d, k) < iou_thresh or d["class"] != k["class"] for k in kept):
            kept.append(d)
    return kept


def draw(image: np.ndarray, dets: list[dict]) -> np.ndarray:
    out = image.copy()
    for d in dets:
        color = COLORS.get(d["class"], (0, 0, 255))
        pt1 = (int(d["x1"]), int(d["y1"]))
        pt2 = (int(d["x2"]), int(d["y2"]))
        cv2.rectangle(out, pt1, pt2, color, 2)
        label = f"{d['class']} {d['conf']:.2f}"
        cv2.putText(
            out, label, (pt1[0], max(18, pt1[1] - 6)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA,
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Detect shapes on page snapshots")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--conf", type=float, default=0.35)
    parser.add_argument("--tile", type=int, default=1280)
    parser.add_argument("--overlap", type=float, default=0.2)
    parser.add_argument("--imgsz", type=int, default=640)
    args = parser.parse_args()

    if not args.model.exists():
        print(f"Model not found: {args.model}")
        print("Train first: python3 prepare_shapes.py && python3 train_shapes.py")
        return 1

    images = list_images(args.source)
    if not images:
        print(f"No images under {args.source}")
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    model = YOLO(str(args.model))
    summary = []

    for img_path in images:
        bgr = cv2.imread(str(img_path))
        if bgr is None:
            print(f"  skip unreadable: {img_path.name}")
            continue
        dets = tile_boxes(
            model, bgr, tile=args.tile, overlap=args.overlap,
            conf=args.conf, imgsz=args.imgsz,
        )
        vis = draw(bgr, dets)
        out_img = args.out / f"{img_path.stem}_shapes.png"
        out_json = args.out / f"{img_path.stem}_shapes.json"
        cv2.imwrite(str(out_img), vis)
        payload = {
            "source": str(img_path),
            "count": len(dets),
            "by_class": {
                c: sum(1 for d in dets if d["class"] == c) for c in CLASSES
            },
            "detections": dets,
        }
        out_json.write_text(json.dumps(payload, indent=2))
        summary.append((img_path.name, len(dets), payload["by_class"]))
        print(
            f"  {img_path.name}: {len(dets)} shapes "
            f"(C={payload['by_class']['Circle']} "
            f"S={payload['by_class']['Square']} "
            f"T={payload['by_class']['Triangle']}) → {out_img.name}"
        )

    print(f"\nSaved under {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
