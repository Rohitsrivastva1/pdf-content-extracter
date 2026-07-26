"""FIBRE SPLICE bowtie detection."""

from __future__ import annotations

import math
import re

from extraction.geometry import line_segs
from shared.text_spans import get_spans

def _seg_len(s) -> float:
    return math.hypot(s[2] - s[0], s[3] - s[1])


def _seg_dir(s) -> float:
    return math.atan2(s[3] - s[1], s[2] - s[0])


def _ang_diff(a: float, b: float) -> float:
    d = abs(a - b) % math.pi
    return min(d, math.pi - d)


def _seg_mid(s) -> tuple[float, float]:
    return ((s[0] + s[2]) / 2, (s[1] + s[3]) / 2)


def _is_fibre_splice_bowtie(segs, w: float, h: float) -> bool:
    """
    Legend FIBRE SPLICE inner mark: 4-line bowtie / hourglass.
    Two parallel end-caps + two crossing diagonals (X). Rotation-invariant.
    """
    if len(segs) != 4:
        return False
    short, long = sorted((w, h))
    # Legend sizes ≈ 9.6×4.8 (existing) and 12.2×6.1 (proposed)
    if not (3.8 <= short <= 9.5 and 7.5 <= long <= 16.5):
        return False
    if not (1.55 <= long / max(short, 1e-6) <= 2.9):
        return False

    items = sorted(
        [(_seg_len(s), _seg_dir(s), s) for s in segs],
        key=lambda z: z[0],
    )
    ends, diags = items[:2], items[2:]
    if abs(ends[0][0] - ends[1][0]) > 2.5:
        return False
    if _ang_diff(ends[0][1], ends[1][1]) > 0.4:
        return False
    if abs(diags[0][0] - diags[1][0]) > 4.0:
        return False
    if _ang_diff(diags[0][1], diags[1][1]) < 0.4:
        return False
    m1, m2 = _seg_mid(diags[0][2]), _seg_mid(diags[1][2])
    if math.hypot(m1[0] - m2[0], m1[1] - m2[1]) > 2.5:
        return False
    e1, e2 = _seg_mid(ends[0][2]), _seg_mid(ends[1][2])
    if math.hypot(e1[0] - e2[0], e1[1] - e2[1]) < short * 0.75:
        return False
    return True


def _poly_points_from_segs(segs) -> list[tuple[float, float]]:
    if not segs:
        return []
    pts = [(segs[0][0], segs[0][1])]
    for s in segs:
        pts.append((s[2], s[3]))
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 0.3:
        pts = pts[:-1]
    return pts


def _reflex_vertex_count(pts: list[tuple[float, float]]) -> int:
    """Count concave (reflex) corners of a simple polygon."""
    n = len(pts)
    if n < 3:
        return 0
    crosses = []
    for i in range(n):
        p0 = pts[(i - 1) % n]
        p1 = pts[i]
        p2 = pts[(i + 1) % n]
        v1 = (p0[0] - p1[0], p0[1] - p1[1])
        v2 = (p2[0] - p1[0], p2[1] - p1[1])
        crosses.append(v1[0] * v2[1] - v1[1] * v2[0])
    pos = sum(1 for c in crosses if c > 0)
    neg = sum(1 for c in crosses if c < 0)
    if pos >= neg:
        return sum(1 for c in crosses if c < -1e-4)
    return sum(1 for c in crosses if c > 1e-4)


def _is_solid_fibre_splice_bowtie(drawing) -> bool:
    """
    Plant FIBRE SPLICE: solid black filled bowtie / hourglass polygon.
    Two triangles joined at a waist (concave), ~5–9 pts across.
    Distinct from thin filled parallelograms used in cable rendering.
    """
    fill = drawing.get("fill")
    if fill is None:
        return False
    if isinstance(fill, (list, tuple)) and len(fill) >= 3:
        if sum(fill[:3]) / 3 > 0.35:
            return False

    r = drawing.get("rect")
    if r is None or r.is_empty:
        return False
    w, h = float(r.width), float(r.height)
    short, long = sorted((w, h))
    # Observed plant splices ≈ 5–8 × 5–8 (not thin cable fills ~3×6)
    if not (4.8 <= short <= 8.5 and 5.5 <= long <= 9.5):
        return False
    if long / max(short, 1e-6) > 1.65:
        return False

    segs = line_segs(drawing)
    if not (5 <= len(segs) <= 8):
        return False
    pts = _poly_points_from_segs(segs)
    if len(pts) < 5:
        return False
    # Bowtie waist → 2–3 reflex corners
    if not (2 <= _reflex_vertex_count(pts) <= 3):
        return False
    return True


def find_fibre_splices(
    page,
    spans: list[dict] | None = None,
    include_legend: bool = False,
) -> list[dict]:
    """
    Detect FIBRE SPLICE symbols.

    Plant marks are solid filled black bowties on cables.
    Legend marks are 4-line outline bowties (optionally in an oval):
      - PROPOSED = bowtie inside thick oval, often near "NEW RENS#"
      - EXISTING = bowtie inside thinner oval, near "RENS#"

    By default skips the bottom title/legend band. Set include_legend=True
    for mark_page visual validation against the legend symbols.
    """
    spans = spans or get_spans(page)
    # Title block + legend sit in the bottom ~280 pts of these sheets
    legend_y = page.rect.height - 280
    splices: list[dict] = []

    ovals = []
    for d in page.get_drawings():
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        if not include_legend and r.y0 > legend_y:
            continue
        w, h = r.width, r.height
        if abs(w - h) > max(w, h) * 0.4:
            continue
        if not (10.0 <= w <= 30.0):
            continue
        items = d.get("items") or []
        n_c = sum(1 for it in items if it[0] == "c")
        n_l = sum(1 for it in items if it[0] == "l")
        if n_c < 1 and n_l < 10:
            continue
        ovals.append({
            "x": (r.x0 + r.x1) / 2,
            "y": (r.y0 + r.y1) / 2,
            "r": w / 2,
            "stroke": float(d.get("width") or 1.0),
        })

    drawings = page.get_drawings()

    # 1) Legend-style outline bowties (4-line X)
    for d in drawings:
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        in_legend = r.y0 > legend_y
        if in_legend and not include_legend:
            continue
        segs = line_segs(d)
        if not _is_fibre_splice_bowtie(segs, r.width, r.height):
            continue
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2

        enclosing = None
        for ov in ovals:
            if math.hypot(ov["x"] - cx, ov["y"] - cy) <= ov["r"] * 0.55:
                if enclosing is None or ov["r"] < enclosing["r"]:
                    enclosing = ov

        near_new = any(
            re.search(r"NEW", s["text"], re.I)
            and math.hypot(s["x"] - cx, s["y"] - cy) < 40
            for s in spans
        )
        kind = "EXISTING FIBRE SPLICE"
        if near_new or (enclosing and enclosing["stroke"] >= 1.5):
            kind = "PROPOSED FIBRE SPLICE"

        splices.append({
            "equipment": "FIBRE SPLICE",
            "subtype": "PROPOSED" if kind.startswith("PROPOSED") else "EXISTING",
            "type": kind,
            "style": "outline",
            "x": round(cx, 1),
            "y": round(cy, 1),
            "w": round(r.width, 1),
            "h": round(r.height, 1),
            "in_oval": enclosing is not None,
            "in_legend": in_legend,
        })

    # 2) Plant solid filled bowties
    for d in drawings:
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        in_legend = r.y0 > legend_y
        if in_legend and not include_legend:
            continue
        if not _is_solid_fibre_splice_bowtie(d):
            continue
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2

        enclosing = None
        for ov in ovals:
            if math.hypot(ov["x"] - cx, ov["y"] - cy) <= ov["r"] * 0.55:
                if enclosing is None or ov["r"] < enclosing["r"]:
                    enclosing = ov

        near_new = any(
            re.search(r"NEW", s["text"], re.I)
            and math.hypot(s["x"] - cx, s["y"] - cy) < 40
            for s in spans
        )
        kind = "EXISTING FIBRE SPLICE"
        if near_new or (enclosing and enclosing["stroke"] >= 1.5):
            kind = "PROPOSED FIBRE SPLICE"

        splices.append({
            "equipment": "FIBRE SPLICE",
            "subtype": "PROPOSED" if kind.startswith("PROPOSED") else "EXISTING",
            "type": kind,
            "style": "solid",
            "x": round(cx, 1),
            "y": round(cy, 1),
            "w": round(r.width, 1),
            "h": round(r.height, 1),
            "in_oval": enclosing is not None,
            "in_legend": in_legend,
        })

    kept: list[dict] = []
    for s in sorted(splices, key=lambda z: (z["y"], z["x"])):
        if any(math.hypot(s["x"] - k["x"], s["y"] - k["y"]) < 8 for k in kept):
            continue
        kept.append(s)
    return kept



