"""Shared PDF text-span helpers used by extraction and verification tools."""

from __future__ import annotations

import math


def get_spans(page) -> list[dict]:
    """Extract non-empty text spans with center, bbox, and font size."""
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


# Alias used by the original extractor
extract_text_spans = get_spans


def find_label_center(
    spans: list[dict],
    label: str,
    near_x: float,
    near_y: float,
    radius: float = 80,
) -> tuple[float, float] | None:
    """Find vertical n/n spigot label nearest to (near_x, near_y)."""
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
