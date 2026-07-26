"""Shared paths and helpers for tap extraction, crops, and page marking."""

from __future__ import annotations

import json
from pathlib import Path

import fitz

from shared.paths import BASE, get_paths
from shared.text_spans import find_label_center, get_spans

# Back-compat aliases — prefer get_paths() in new code
_paths = get_paths()
PDF_PATH = _paths.pdf
JSON_PATH = _paths.report
CROP_DIR = _paths.tap_crops
EQUIPMENT_CROP_DIR = _paths.equipment_crops

ZOOM = 4.0
CROP_PAD = 100
EQUIPMENT_CROP_PAD = 80
EQUIPMENT_CROP_ZOOM = 4.0

__all__ = [
    "BASE",
    "PDF_PATH",
    "JSON_PATH",
    "CROP_DIR",
    "EQUIPMENT_CROP_DIR",
    "ZOOM",
    "CROP_PAD",
    "EQUIPMENT_CROP_PAD",
    "EQUIPMENT_CROP_ZOOM",
    "tap_crop_name",
    "equipment_crop_name",
    "render_point_crop",
    "render_annotated_equipment_crop",
    "ensure_annotated_equipment_crops",
    "get_spans",
    "find_label_center",
    "crop_rect_for_tap",
    "load_report",
    "refresh_paths",
]


def refresh_paths(pdf: str | Path | None = None) -> None:
    """Reload module-level path aliases (e.g. after setting HH_PDF_PATH)."""
    global PDF_PATH, JSON_PATH, CROP_DIR, EQUIPMENT_CROP_DIR
    get_paths.cache_clear()
    p = get_paths(pdf)
    PDF_PATH = p.pdf
    JSON_PATH = p.report
    CROP_DIR = p.tap_crops
    EQUIPMENT_CROP_DIR = p.equipment_crops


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


def render_annotated_equipment_crop(
    src_doc,
    item: dict,
    out_path: Path,
    *,
    pad: float = EQUIPMENT_CROP_PAD,
    zoom: float = EQUIPMENT_CROP_ZOOM,
) -> Path:
    """
    Render a crop with review marks (circle / diamond + tag) for Excel / map.

    Uses a temporary page copy so the source PDF page stays clean for
    subsequent crops on the same page.
    """
    from equipment_marks import draw_equipment_mark

    pdf = item.get("pdf") or {}
    x = float(pdf.get("x", item.get("x")))
    y = float(pdf.get("y", item.get("y")))
    page_num = int(item.get("page", 1))

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    tmp = fitz.open()
    try:
        tmp.insert_pdf(src_doc, from_page=page_num - 1, to_page=page_num - 1)
        page = tmp[0]
        # Flatten item so mark helpers always see x/y
        mark_item = dict(item)
        mark_item.setdefault("x", x)
        mark_item.setdefault("y", y)
        shape = page.new_shape()
        draw_equipment_mark(shape, mark_item)
        shape.commit()
        return render_point_crop(page, x, y, out_path, pad=pad, zoom=zoom)
    finally:
        tmp.close()


def ensure_annotated_equipment_crops(
    items: list[dict],
    pdf_path: Path | None = None,
    *,
    force: bool = True,
    skip_equipment: frozenset[str] | None = None,
) -> int:
    """
    Write annotated crops for non-tap equipment into equipment_crops/.

    Returns number of crops written. Spigot taps keep existing tap_crops
    unless force is used with skip cleared.
    """
    skip = skip_equipment or frozenset({"SPIGOT TAP"})
    pdf_path = Path(pdf_path) if pdf_path else get_paths().pdf
    EQUIPMENT_CROP_DIR.mkdir(parents=True, exist_ok=True)

    targets = [
        i for i in items
        if (i.get("equipment") or "") not in skip and i.get("crop_filename")
    ]
    if not targets:
        return 0

    written = 0
    with fitz.open(pdf_path) as doc:
        for item in targets:
            name = Path(str(item["crop_filename"])).name
            out_path = EQUIPMENT_CROP_DIR / name
            if out_path.exists() and not force:
                continue
            render_annotated_equipment_crop(doc, item, out_path)
            written += 1
    return written


def crop_rect_for_tap(tap: dict, page_rect: fitz.Rect) -> fitz.Rect:
    cx, cy = tap["x"], tap["y"]
    rect = fitz.Rect(cx - CROP_PAD, cy - CROP_PAD, cx + CROP_PAD, cy + CROP_PAD)
    return rect & page_rect


def load_report(path: Path | None = None) -> dict:
    report = path or get_paths().report
    with Path(report).open() as f:
        return json.load(f)
