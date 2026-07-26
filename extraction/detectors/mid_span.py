"""MID-SPAN TAP (MT-in-circle) detection."""

from __future__ import annotations

import math
import re

from extraction.detectors.fibre_splices import _seg_len
from extraction.geometry import line_segs
from shared.text_spans import get_spans

def _is_mt_letter_strokes(segs, cx: float, cy: float, rad: float) -> bool:
    """
    MID-SPAN TAP letters are vector strokes inside the circle (often rotated).

    Scale-invariant: long strokes ≈ 0.65–1.35×radius, short T-bars ≈ 0.25–0.55×radius.
    Works for legend (~14 pt) and plant (~7 pt) sizes.
    """
    R = rad * 0.95
    inner = []
    for s in segs:
        mx, my = (s[0] + s[2]) / 2, (s[1] + s[3]) / 2
        if math.hypot(mx - cx, my - cy) > R:
            continue
        length = math.hypot(s[2] - s[0], s[3] - s[1])
        if length < rad * 0.2 or length > rad * 1.35:
            continue
        inner.append((s, length))
    if not (5 <= len(inner) <= 10):
        return False
    longs = [(s, L) for s, L in inner if L >= rad * 0.65]
    shorts = [L for _, L in inner if rad * 0.25 <= L < rad * 0.55]
    if len(longs) < 3 or len(shorts) < 1:
        return False
    # Angular diversity among long strokes (rejects parallel cable fills)
    angs = [math.atan2(s[3] - s[1], s[2] - s[0]) % math.pi for s, _ in longs]
    for i in range(len(angs)):
        for j in range(i + 1, len(angs)):
            d = abs(angs[i] - angs[j])
            d = min(d, math.pi - d)
            if d > 0.45:
                return True
    return False


def find_mid_span_taps(
    page,
    spans: list[dict] | None = None,
    include_legend: bool = False,
) -> list[dict]:
    """
    Detect MID-SPAN TAP symbols: circle containing vector (or text) "MT".

    Plant marks are small (~7 pt) circles on cables.
    Legend marks are larger (~14 pt) circles.
    Rejects manhole "RM" double-circles and ordinary 2-spigot value circles.
    """
    spans = spans or get_spans(page)
    legend_y = page.rect.height - 280
    drawings = page.get_drawings()

    all_segs: list[tuple[float, float, float, float]] = []
    circles: list[tuple[float, float, float]] = []  # cx, cy, diameter
    for d in drawings:
        all_segs.extend(line_segs(d))
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w, h = r.width, r.height
        if abs(w - h) > max(w, h) * 0.25:
            continue
        if not (5.0 <= w <= 18.0):
            continue
        items = d.get("items") or []
        if sum(1 for it in items if it[0] == "c") < 2:
            continue
        circles.append(((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, w))

    def n_concentric(cx: float, cy: float) -> int:
        return sum(1 for x, y, _ in circles if math.hypot(x - cx, y - cy) < 2.0)

    hits: list[dict] = []

    # 1) Circle + vector MT letters
    for d in drawings:
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        in_legend = r.y0 > legend_y
        if in_legend and not include_legend:
            continue
        w, h = r.width, r.height
        if abs(w - h) > max(w, h) * 0.2:
            continue
        # Plant ~7 pt; legend ~14 pt. Skip manhole-sized ~17 pt rings.
        if not ((5.5 <= w <= 9.5) or (12.0 <= w <= 15.5)):
            continue
        items = d.get("items") or []
        if sum(1 for it in items if it[0] == "c") < 2:
            continue
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        # Double concentric circles → manhole (RM), not MT
        if n_concentric(cx, cy) >= 2:
            continue
        if not _is_mt_letter_strokes(all_segs, cx, cy, w / 2):
            continue
        # Reject 2-spigot taps that have a dB value inside the circle
        has_val = any(
            re.fullmatch(r"\d{1,2}", (s.get("text") or "").strip())
            and 2 <= int(s["text"].strip()) <= 30
            and 0.16 <= float(s.get("size") or 0) <= 0.20
            and math.hypot(s["x"] - cx, s["y"] - cy) <= w * 0.55
            for s in spans
        )
        if has_val:
            continue
        # Reject RM / pole letter labels
        near_label = any(
            re.fullmatch(r"RM|R", (s.get("text") or "").strip(), re.I)
            and math.hypot(s["x"] - cx, s["y"] - cy) <= w * 0.7
            for s in spans
        )
        if near_label:
            continue
        hits.append({
            "equipment": "MID-SPAN TAP",
            "type": "MID-SPAN TAP",
            "style": "circle_mt_vector",
            "x": round(cx, 1),
            "y": round(cy, 1),
            "w": round(w, 1),
            "h": round(h, 1),
            "in_legend": in_legend,
        })

    # 2) Exact "MT" text inside/near a circle (alternate encoding)
    for sp in spans:
        text = (sp.get("text") or "").strip()
        if not re.fullmatch(r"MT", text, re.I):
            continue
        sx, sy = sp["x"], sp["y"]
        in_legend = sy > legend_y
        if in_legend and not include_legend:
            continue
        best = None
        for d in drawings:
            r = d.get("rect")
            if r is None or r.is_empty:
                continue
            w, h = r.width, r.height
            if abs(w - h) > max(w, h) * 0.25:
                continue
            if not ((5.5 <= w <= 9.5) or (12.0 <= w <= 15.5)):
                continue
            items = d.get("items") or []
            if sum(1 for it in items if it[0] == "c") < 2:
                continue
            cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
            if math.hypot(sx - cx, sy - cy) > w * 0.55:
                continue
            if n_concentric(cx, cy) >= 2:
                continue
            if best is None or w < best["w"]:
                best = {
                    "equipment": "MID-SPAN TAP",
                    "type": "MID-SPAN TAP",
                    "style": "circle_mt_text",
                    "x": round(cx, 1),
                    "y": round(cy, 1),
                    "w": round(w, 1),
                    "h": round(h, 1),
                    "in_legend": in_legend or (r.y0 > legend_y),
                }
        if best:
            hits.append(best)

    kept: list[dict] = []
    for m in sorted(hits, key=lambda z: (z["y"], z["x"])):
        if any(math.hypot(m["x"] - k["x"], m["y"] - k["y"]) < 8 for k in kept):
            continue
        kept.append(m)
    return kept



