"""Shared paths and helpers for tap extraction, crops, and page marking."""

from __future__ import annotations

import json
import math
from pathlib import Path

import fitz

BASE = Path(__file__).resolve().parent
PDF_PATH = Path("/Users/rohitsrivastava/Downloads/T19C991A02_CS123878 (1).pdf")
JSON_PATH = BASE / "equipment_report.json"
CROP_DIR = BASE / "tap_crops"
EQUIPMENT_CROP_DIR = BASE / "equipment_crops"

ZOOM = 4.0
CROP_PAD = 100
EQUIPMENT_CROP_PAD = 80
EQUIPMENT_CROP_ZOOM = 4.0


def tap_crop_name(tap: dict) -> str:
    return (
        f"tap_value_{tap['value']:02d}_p{tap['page']}_"
        f"{round(tap['x'])}_{round(tap['y'])}.png"
    )


def equipment_crop_name(kind: str, page: int, x: float, y: float) -> str:
    """Stable filename for any equipment crop under equipment_crops/."""
    slug = kind.lower().replace(" ", "_").replace("-", "_")
    return f"{slug}_p{page}_{round(x)}_{round(y)}.png"


def render_point_crop(
    page,
    x: float,
    y: float,
    out_path: Path,
    pad: float = EQUIPMENT_CROP_PAD,
    zoom: float = EQUIPMENT_CROP_ZOOM,
) -> Path:
    """Render a clean PDF clip around (x, y) and save as PNG."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    clip = fitz.Rect(x - pad, y - pad, x + pad, y + pad) & page.rect
    pix = page.get_pixmap(
        matrix=fitz.Matrix(zoom, zoom),
        clip=clip,
        colorspace=fitz.csRGB,
    )
    pix.save(str(out_path))
    return out_path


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


def load_report() -> dict:
    with JSON_PATH.open() as f:
        return json.load(f)
