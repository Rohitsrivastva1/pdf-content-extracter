"""Shared helpers for YOLO label prefill and review."""

from __future__ import annotations

import json
import math
from pathlib import Path

import fitz

BASE = Path(__file__).resolve().parent
PDF_PATH = Path("/Users/rohitsrivastava/Downloads/T19C991A02_CS123878 (1).pdf")
JSON_PATH = BASE / "equipment_report.json"
CROP_DIR = BASE / "tap_crops"
DATASET_DIR = BASE / "dataset"

ZOOM = 4.0
CROP_PAD = 100
TAP_BOX_PTS = 30.0
SPIGOT_BOX_PTS = 24.0

CLASSES = [
    "tap_4spigot",
    "tap_8spigot",
    "spigot_4_4",
    "spigot_8_8",
    "not_tap",
]

CLASS_COLORS_BGR = {
    "tap_4spigot": (60, 60, 255),
    "tap_8spigot": (0, 140, 255),
    "spigot_4_4": (80, 200, 80),
    "spigot_8_8": (255, 200, 0),
    "not_tap": (180, 180, 180),
}


def tap_crop_name(tap: dict) -> str:
    return (
        f"tap_value_{tap['value']:02d}_p{tap['page']}_"
        f"{round(tap['x'])}_{round(tap['y'])}.png"
    )


def tap_class_names(tap: dict) -> tuple[str, str]:
    if "8" in tap["type"]:
        return "tap_8spigot", "spigot_8_8"
    if "2" in tap["type"]:
        return "tap_4spigot", "spigot_4_4"
    return "tap_4spigot", "spigot_4_4"


def class_id(name: str) -> int:
    return CLASSES.index(name)


def get_spans(page) -> list[dict]:
    spans = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                text = span["text"].strip()
                if not text:
                    continue
                bbox = span["bbox"]
                spans.append(
                    {
                        "text": text,
                        "bbox": bbox,
                        "size": span["size"],
                        "x": (bbox[0] + bbox[2]) / 2,
                        "y": (bbox[1] + bbox[3]) / 2,
                    }
                )
    return spans


def find_label_center(
    spans: list[dict], label: str, near_x: float, near_y: float, radius: float = 80
) -> tuple[float, float] | None:
    targets = []
    for slash in spans:
        if slash["text"] != "/":
            continue
        for above in spans:
            if not above["text"].isdigit():
                continue
            if abs(above["x"] - slash["x"]) > 5:
                continue
            gap = slash["y"] - above["y"]
            if gap < 0 or gap > 12:
                continue
            for below in spans:
                if not below["text"].isdigit():
                    continue
                if abs(below["x"] - slash["x"]) > 5:
                    continue
                gap2 = below["y"] - slash["y"]
                if gap2 < 0 or gap2 > 12:
                    continue
                raw = f"{above['text']}/{below['text']}"
                if raw == label or (label in ("8/8", "7/8") and raw in ("8/8", "7/8")):
                    dist = math.hypot(slash["x"] - near_x, slash["y"] - near_y)
                    if dist < radius:
                        targets.append((slash["x"], slash["y"], dist))
    if not targets:
        return None
    targets.sort(key=lambda item: item[2])
    return targets[0][0], targets[0][1]


def crop_rect_for_tap(tap: dict, page_rect: fitz.Rect) -> fitz.Rect:
    cx, cy = tap["x"], tap["y"]
    rect = fitz.Rect(cx - CROP_PAD, cy - CROP_PAD, cx + CROP_PAD, cy + CROP_PAD)
    return rect & page_rect


def pdf_to_pixel(
    pdf_x: float, pdf_y: float, rect: fitz.Rect, zoom: float = ZOOM
) -> tuple[float, float]:
    return (pdf_x - rect.x0) * zoom, (pdf_y - rect.y0) * zoom


def pixel_box(
    center_x: float,
    center_y: float,
    width_pts: float,
    height_pts: float,
    rect: fitz.Rect,
    zoom: float = ZOOM,
) -> tuple[float, float, float, float]:
    px, py = pdf_to_pixel(center_x, center_y, rect, zoom)
    w = width_pts * zoom
    h = height_pts * zoom
    return px, py, w, h


def to_yolo_line(
    class_name: str, cx: float, cy: float, w: float, h: float, img_w: int, img_h: int
) -> str:
    xn = max(0.0, min(1.0, cx / img_w))
    yn = max(0.0, min(1.0, cy / img_h))
    wn = max(0.0, min(1.0, w / img_w))
    hn = max(0.0, min(1.0, h / img_h))
    return f"{class_id(class_name)} {xn:.6f} {yn:.6f} {wn:.6f} {hn:.6f}"


def from_yolo_line(line: str, img_w: int, img_h: int) -> dict:
    parts = line.strip().split()
    if len(parts) != 5:
        raise ValueError(f"bad yolo line: {line!r}")
    cid = int(parts[0])
    xn, yn, wn, hn = map(float, parts[1:])
    w = wn * img_w
    h = hn * img_h
    cx = xn * img_w
    cy = yn * img_h
    return {
        "class_id": cid,
        "class_name": CLASSES[cid],
        "pixel": [cx, cy, w, h],
        "yolo": line.strip(),
    }


def load_report() -> dict:
    with JSON_PATH.open() as f:
        return json.load(f)


def write_data_yaml(path: Path) -> None:
    names_block = "\n".join(f"  {i}: {name}" for i, name in enumerate(CLASSES))
    content = (
        f"path: {DATASET_DIR.resolve()}\n"
        f"train: approved/images\n"
        f"val: approved/images\n"
        f"nc: {len(CLASSES)}\n"
        f"names:\n{names_block}\n"
    )
    path.write_text(content)
