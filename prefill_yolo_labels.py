"""
Auto-generate YOLO label files from equipment_report.json + crop geometry.

Matches verify_tap.py crop settings (ZOOM=4, CROP_PAD=100).

Usage:
    python3 prefill_yolo_labels.py           # build dataset from tap_crops/
    python3 prefill_yolo_labels.py --force   # overwrite existing labels
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys

import fitz

from label_utils import (
    CROP_DIR,
    DATASET_DIR,
    JSON_PATH,
    PDF_PATH,
    ZOOM,
    crop_rect_for_tap,
    find_label_center,
    get_spans,
    load_report,
    pixel_box,
    tap_class_names,
    tap_crop_name,
    to_yolo_line,
    write_data_yaml,
)


def build_labels_for_tap(page, spans, tap: dict) -> tuple[list[str], dict] | None:
    crop_name = tap_crop_name(tap)
    src = CROP_DIR / crop_name
    if not src.exists():
        return None

    rect = crop_rect_for_tap(tap, page.rect)
    img_w = int(round(rect.width * ZOOM))
    img_h = int(round(rect.height * ZOOM))
    if img_w <= 0 or img_h <= 0:
        return None

    tap_cls, spigot_cls = tap_class_names(tap)
    lines: list[str] = []
    boxes: list[dict] = []

    tcx, tcy, tw, th = pixel_box(tap["x"], tap["y"], 30, 30, rect)
    tap_line = to_yolo_line(tap_cls, tcx, tcy, tw, th, img_w, img_h)
    lines.append(tap_line)
    boxes.append(
        {
            "class_name": tap_cls,
            "class_id": int(tap_line.split()[0]),
            "pixel": [tcx, tcy, tw, th],
            "yolo": tap_line,
        }
    )

    lbl = find_label_center(spans, tap["spigot_label"], tap["x"], tap["y"])
    if lbl:
        lx, ly = lbl
        scx, scy, sw, sh = pixel_box(lx, ly, 24, 24, rect)
        sp_line = to_yolo_line(spigot_cls, scx, scy, sw, sh, img_w, img_h)
        lines.append(sp_line)
        boxes.append(
            {
                "class_name": spigot_cls,
                "class_id": int(sp_line.split()[0]),
                "pixel": [scx, scy, sw, sh],
                "yolo": sp_line,
            }
        )

    meta = {
        "image": crop_name,
        "tap": tap,
        "image_size": [img_w, img_h],
        "crop_rect": [rect.x0, rect.y0, rect.x1, rect.y1],
        "zoom": ZOOM,
        "boxes": boxes,
    }
    return lines, meta


def main() -> int:
    parser = argparse.ArgumentParser(description="Prefill YOLO labels from tap JSON")
    parser.add_argument(
        "--force", action="store_true", help="overwrite existing label files"
    )
    args = parser.parse_args()

    if not JSON_PATH.exists():
        print(f"Missing {JSON_PATH}. Run extract_equipment.py first.")
        return 1
    if not CROP_DIR.exists():
        print(f"Missing {CROP_DIR}. Run: python3 verify_tap.py all")
        return 1
    if not PDF_PATH.exists():
        print(f"Missing PDF: {PDF_PATH}")
        return 1

    images_dir = DATASET_DIR / "images"
    labels_dir = DATASET_DIR / "labels"
    meta_dir = DATASET_DIR / "meta"
    approved_images = DATASET_DIR / "approved" / "images"
    approved_labels = DATASET_DIR / "approved" / "labels"
    for path in (images_dir, labels_dir, meta_dir, approved_images, approved_labels):
        path.mkdir(parents=True, exist_ok=True)

    report = load_report()
    taps = report["taps"]

    doc = fitz.open(PDF_PATH)
    page_cache: dict[int, tuple] = {}

    written = 0
    skipped_no_crop = 0
    skipped_exists = 0

    for tap in taps:
        crop_name = tap_crop_name(tap)
        src = CROP_DIR / crop_name
        if not src.exists():
            skipped_no_crop += 1
            continue

        label_path = labels_dir / crop_name.replace(".png", ".txt")
        if label_path.exists() and not args.force:
            skipped_exists += 1
            continue

        page_num = tap.get("page", 1) - 1
        if page_num not in page_cache:
            page = doc[page_num]
            page_cache[page_num] = (page, get_spans(page))
        page, spans = page_cache[page_num]

        result = build_labels_for_tap(page, spans, tap)
        if result is None:
            skipped_no_crop += 1
            continue

        lines, meta = result
        dst_img = images_dir / crop_name
        if not dst_img.exists() or args.force:
            shutil.copy2(src, dst_img)

        label_path.write_text("\n".join(lines) + "\n")
        meta_path = meta_dir / crop_name.replace(".png", ".json")
        meta_path.write_text(json.dumps(meta, indent=2) + "\n")
        written += 1

    doc.close()
    write_data_yaml(DATASET_DIR / "data.yaml")

    state_path = DATASET_DIR / "review_state.json"
    if not state_path.exists():
        all_images = sorted(p.name for p in images_dir.glob("*.png"))
        state_path.write_text(
            json.dumps(
                {"approved": [], "rejected": [], "pending": all_images}, indent=2
            )
            + "\n"
        )

    print(f"Dataset root : {DATASET_DIR}")
    print(f"Labels written: {written}")
    print(f"Skipped (no crop): {skipped_no_crop}")
    if skipped_exists:
        print(f"Skipped (exists, use --force): {skipped_exists}")
    print(f"Images in dataset/images: {len(list(images_dir.glob('*.png')))}")
    print("\nNext: python3 review_labels.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
