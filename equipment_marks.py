"""Shared equipment review marks (used by mark_page + annotated crops)."""

from __future__ import annotations

from shared.text_spans import find_label_center

# Distinct colors for review (RGB 0–1 for PyMuPDF)
RED = (0.92, 0.08, 0.08)       # tap with n/n
ORANGE = (0.95, 0.55, 0.05)    # tap shape-only
GREEN = (0.05, 0.75, 0.15)     # n/n spigot label
BLUE = (0.10, 0.35, 0.95)      # terminator
MAGENTA = (0.75, 0.05, 0.65)   # fibre splice
CYAN = (0.05, 0.70, 0.75)      # mid-span tap
BROWN = (0.55, 0.28, 0.08)     # directional coupler
SLATE = (0.35, 0.40, 0.48)     # splitter
WHITE = (1.0, 1.0, 1.0)
BLACK = (0.0, 0.0, 0.0)


def _xy(item: dict) -> tuple[float, float]:
    pdf = item.get("pdf") or {}
    if pdf.get("x") is not None and pdf.get("y") is not None:
        return float(pdf["x"]), float(pdf["y"])
    return float(item["x"]), float(item["y"])


def draw_tap_mark(shape, spans, tap: dict) -> None:
    cx, cy = _xy(tap)
    source = tap.get("type_source") or "spigot_label"
    color = RED if source == "spigot_label" else ORANGE

    shape.draw_circle((cx, cy), 12)
    shape.finish(color=color, width=2.5)

    label = tap.get("spigot_label")
    if label:
        lbl_pos = find_label_center(spans, label, cx, cy)
        if lbl_pos:
            shape.draw_circle(lbl_pos, 8)
            shape.finish(color=GREEN, width=2.0)

    value = tap.get("value")
    if value is not None:
        shape.insert_text((cx + 14, cy - 6), str(value), fontsize=9, color=color)


def draw_terminator_mark(shape, tap: dict) -> None:
    """Mark terminator zigzag separately (blue diamond) at detected position."""
    term = tap.get("terminator") or {}
    if not tap.get("terminator_found") or not term:
        return
    tx, ty = term["x"], term["y"]
    cx, cy = _xy(tap)
    s = 9.0
    shape.draw_polyline(
        [(tx, ty - s), (tx + s, ty), (tx, ty + s), (tx - s, ty), (tx, ty - s)]
    )
    shape.finish(color=BLUE, width=2.2)
    shape.draw_line((cx, cy), (tx, ty))
    shape.finish(color=BLUE, width=0.8)
    shape.insert_text((tx + 10, ty + 3), "T", fontsize=8, color=BLUE)


def draw_splice_mark(shape, splice: dict) -> None:
    """Mark FIBRE SPLICE bowtie with a magenta diamond + S label."""
    cx, cy = _xy(splice)
    s = 11.0
    shape.draw_polyline(
        [(cx, cy - s), (cx + s, cy), (cx, cy + s), (cx - s, cy), (cx, cy - s)]
    )
    shape.finish(color=MAGENTA, width=2.4)
    tag = "S+" if splice.get("subtype") == "PROPOSED" else "S"
    shape.insert_text((cx + 12, cy - 4), tag, fontsize=9, color=MAGENTA)


def draw_mid_span_mark(shape, mid: dict) -> None:
    """Mark MID-SPAN TAP with a cyan circle + MT label."""
    cx, cy = _xy(mid)
    shape.draw_circle((cx, cy), 14)
    shape.finish(color=CYAN, width=2.4)
    shape.insert_text((cx + 16, cy - 4), "MT", fontsize=9, color=CYAN)


def draw_coupler_mark(shape, coupler: dict) -> None:
    """Mark DIRECTIONAL COUPLER with a brown circle + DC label."""
    cx, cy = _xy(coupler)
    shape.draw_circle((cx, cy), 13)
    shape.finish(color=BROWN, width=2.4)
    shape.insert_text((cx + 15, cy - 4), "DC", fontsize=9, color=BROWN)


def draw_splitter_mark(shape, splitter: dict) -> None:
    """Mark 2-WAY / 3-WAY SPLITTER with a slate circle + Sp2/Sp3 label."""
    cx, cy = _xy(splitter)
    shape.draw_circle((cx, cy), 13)
    shape.finish(color=SLATE, width=2.4)
    subtype = str(splitter.get("subtype") or splitter.get("type") or "")
    tag = "Sp3" if "3-WAY" in subtype.upper() else "Sp2"
    shape.insert_text((cx + 15, cy - 4), tag, fontsize=9, color=SLATE)


def draw_equipment_mark(shape, item: dict, spans=None) -> None:
    """Dispatch review mark for any enriched / export equipment record."""
    eq = (item.get("equipment") or "").upper()
    if eq == "SPIGOT TAP":
        draw_tap_mark(shape, spans or [], item)
        draw_terminator_mark(shape, item)
    elif eq == "FIBRE SPLICE":
        draw_splice_mark(shape, item)
    elif eq == "MID-SPAN TAP":
        draw_mid_span_mark(shape, item)
    elif eq == "DIRECTIONAL COUPLER":
        draw_coupler_mark(shape, item)
    elif eq == "SPLITTER":
        draw_splitter_mark(shape, item)
    elif eq == "TERMINATOR":
        # Standalone terminator record
        fake = {
            "x": item.get("x") or (item.get("pdf") or {}).get("x"),
            "y": item.get("y") or (item.get("pdf") or {}).get("y"),
            "terminator_found": True,
            "terminator": {
                "x": item.get("x") or (item.get("pdf") or {}).get("x"),
                "y": item.get("y") or (item.get("pdf") or {}).get("y"),
            },
        }
        draw_terminator_mark(shape, fake)
