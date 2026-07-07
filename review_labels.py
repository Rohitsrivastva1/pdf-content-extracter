"""
Fast keyboard review for prefilled YOLO labels.

Keys:
    Y  approve image (move to dataset/approved/)
    N  reject image  (record in review_state.json)
    D  delete selected box
    J  previous box
    K  next box
    S  skip (leave pending)
    Q  quit and save

Usage:
    python3 review_labels.py
    python3 review_labels.py --resume   # only pending images
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np

from label_utils import (
    CLASS_COLORS_BGR,
    CLASSES,
    DATASET_DIR,
    from_yolo_line,
    to_yolo_line,
)


def load_state() -> dict:
    path = DATASET_DIR / "review_state.json"
    if path.exists():
        with path.open() as f:
            return json.load(f)
    return {"approved": [], "rejected": [], "pending": []}


def save_state(state: dict) -> None:
    path = DATASET_DIR / "review_state.json"
    path.write_text(json.dumps(state, indent=2) + "\n")


def list_images(state: dict, resume_only: bool) -> list[str]:
    images_dir = DATASET_DIR / "images"
    all_images = sorted(p.name for p in images_dir.glob("*.png"))
    if not resume_only:
        return all_images
    pending = set(state.get("pending", []))
    done = set(state.get("approved", [])) | set(state.get("rejected", []))
    return [name for name in all_images if name in pending and name not in done]


def read_boxes(label_path: Path, img_w: int, img_h: int) -> list[dict]:
    if not label_path.exists():
        return []
    boxes = []
    for line in label_path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        boxes.append(from_yolo_line(line, img_w, img_h))
    return boxes


def write_boxes(label_path: Path, boxes: list[dict], img_w: int, img_h: int) -> None:
    lines = []
    for box in boxes:
        cx, cy, w, h = box["pixel"]
        lines.append(
            to_yolo_line(box["class_name"], cx, cy, w, h, img_w, img_h)
        )
    if lines:
        label_path.write_text("\n".join(lines) + "\n")
    elif label_path.exists():
        label_path.unlink()


def draw_frame(
    image: np.ndarray,
    boxes: list[dict],
    selected: int,
    status: str,
    fname: str,
    index: int,
    total: int,
) -> np.ndarray:
    canvas = image.copy()
    for i, box in enumerate(boxes):
        cx, cy, w, h = box["pixel"]
        x1 = int(round(cx - w / 2))
        y1 = int(round(cy - h / 2))
        x2 = int(round(cx + w / 2))
        y2 = int(round(cy + h / 2))
        color = CLASS_COLORS_BGR.get(box["class_name"], (255, 255, 255))
        thickness = 3 if i == selected else 1
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, thickness)
        label = box["class_name"]
        if i == selected:
            label = f">{label}"
        cv2.putText(
            canvas,
            label,
            (x1, max(15, y1 - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            color,
            1,
            cv2.LINE_AA,
        )

    hud = [
        f"{index + 1}/{total}  {fname}",
        f"boxes: {len(boxes)}  selected: {selected + 1 if boxes else 0}",
        "Y approve | N reject | D delete box | J/K box | S skip | Q quit",
    ]
    for i, text in enumerate(hud):
        cv2.putText(
            canvas,
            text,
            (8, 20 + i * 18),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        cv2.putText(
            canvas,
            text,
            (8, 20 + i * 18),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (20, 20, 20),
            1,
            cv2.LINE_AA,
        )
    if status:
        cv2.putText(
            canvas,
            status,
            (8, canvas.shape[0] - 12),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (80, 255, 120),
            2,
            cv2.LINE_AA,
        )
    return canvas


def approve_image(fname: str, boxes: list[dict], img_w: int, img_h: int) -> None:
    src_img = DATASET_DIR / "images" / fname
    src_lbl = DATASET_DIR / "labels" / fname.replace(".png", ".txt")
    dst_img = DATASET_DIR / "approved" / "images" / fname
    dst_lbl = DATASET_DIR / "approved" / "labels" / fname.replace(".png", ".txt")
    dst_img.parent.mkdir(parents=True, exist_ok=True)
    dst_lbl.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_img, dst_img)
    write_boxes(dst_lbl, boxes, img_w, img_h)


def update_pending_lists(state: dict, fname: str) -> None:
    for key in ("approved", "rejected", "pending"):
        items = state.setdefault(key, [])
        if fname in items:
            items.remove(fname)
    state.setdefault("pending", [])


def main() -> int:
    parser = argparse.ArgumentParser(description="Review prefilled YOLO labels")
    parser.add_argument(
        "--all",
        action="store_true",
        help="review every image (including already approved/rejected)",
    )
    args = parser.parse_args()

    images_dir = DATASET_DIR / "images"
    labels_dir = DATASET_DIR / "labels"
    if not images_dir.exists():
        print("No dataset/images/. Run: python3 prefill_yolo_labels.py")
        return 1

    state = load_state()
    queue = list_images(state, resume_only=not args.all)
    if not queue:
        print("Nothing to review. Run prefill_yolo_labels.py first.")
        return 0

    print(f"Reviewing {len(queue)} images. Close window or press Q to quit.")
    print("Classes:", ", ".join(f"{i}={n}" for i, n in enumerate(CLASSES)))

    idx = 0
    selected = 0
    flash = ""

    while idx < len(queue):
        fname = queue[idx]
        img_path = images_dir / fname
        label_path = labels_dir / fname.replace(".png", ".txt")

        image = cv2.imread(str(img_path))
        if image is None:
            print(f"Could not read {img_path}, skipping.")
            idx += 1
            continue

        img_h, img_w = image.shape[:2]
        boxes = read_boxes(label_path, img_w, img_h)
        if selected >= len(boxes):
            selected = max(0, len(boxes) - 1)

        frame = draw_frame(image, boxes, selected, flash, fname, idx, len(queue))
        cv2.imshow("Tap Label Review", frame)
        flash = ""
        key = cv2.waitKey(0) & 0xFF

        if key in (ord("q"), ord("Q"), 27):
            break
        if key in (ord("k"), ord("K")):
            if boxes:
                selected = (selected + 1) % len(boxes)
            continue
        if key in (ord("j"), ord("J")):
            if boxes:
                selected = (selected - 1) % len(boxes)
            continue
        if key in (ord("d"), ord("D")):
            if boxes:
                removed = boxes.pop(selected)
                write_boxes(label_path, boxes, img_w, img_h)
                flash = f"deleted {removed['class_name']}"
                if boxes:
                    selected = min(selected, len(boxes) - 1)
                else:
                    selected = 0
            continue
        if key in (ord("s"), ord("S")):
            idx += 1
            selected = 0
            continue
        if key in (ord("n"), ord("N")):
            update_pending_lists(state, fname)
            if fname not in state["rejected"]:
                state["rejected"].append(fname)
            save_state(state)
            flash = "rejected"
            idx += 1
            selected = 0
            continue
        if key in (ord("y"), ord("Y")):
            update_pending_lists(state, fname)
            approve_image(fname, boxes, img_w, img_h)
            if fname not in state["approved"]:
                state["approved"].append(fname)
            save_state(state)
            flash = "approved"
            idx += 1
            selected = 0
            continue

    save_state(state)
    cv2.destroyAllWindows()

    approved = len(state.get("approved", []))
    rejected = len(state.get("rejected", []))
    print(f"\nDone. approved={approved}  rejected={rejected}")
    print(f"Approved dataset: {DATASET_DIR / 'approved'}")
    print(f"Train with: yolo detect train data={DATASET_DIR / 'data.yaml'} model=yolov8n.pt epochs=50")
    return 0


if __name__ == "__main__":
    sys.exit(main())
