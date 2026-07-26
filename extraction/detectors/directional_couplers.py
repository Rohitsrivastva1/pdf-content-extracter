"""DIRECTIONAL COUPLER (hatched half-circle) detection."""

from __future__ import annotations

import math
import re

from extraction.detectors.fibre_splices import _seg_len
from extraction.geometry import line_segs
from shared.text_spans import get_spans

def _dc_hatch_fans(segs) -> list[dict]:
    """
    DIRECTIONAL COUPLER fill is many parallel hatch strokes tapering into a
    half-disk against a diameter chord.
    """
    cands = []
    for s in segs:
        length = math.hypot(s[2] - s[0], s[3] - s[1])
        if not (2.0 <= length <= 18.0):
            continue
        mx, my = (s[0] + s[2]) / 2, (s[1] + s[3]) / 2
        ang = math.atan2(s[3] - s[1], s[2] - s[0]) % math.pi
        cands.append((s, ang, length, mx, my))

    used: set[int] = set()
    fans: list[dict] = []
    for i, (s, ang, length, mx, my) in enumerate(sorted(cands, key=lambda z: -z[2])):
        if length < 7.0:
            break
        if i in used:
            continue
        cluster = []
        for j, (s2, a2, L2, mx2, my2) in enumerate(cands):
            if min(abs(a2 - ang), math.pi - abs(a2 - ang)) > 0.18:
                continue
            if math.hypot(mx2 - mx, my2 - my) > 12:
                continue
            cluster.append((j, s2, L2, mx2, my2))
        if len(cluster) < 20:
            continue
        for j, _, _, _, _ in cluster:
            used.add(j)
        lengths = sorted(t[2] for t in cluster)
        if lengths[-1] - lengths[len(lengths) // 4] < 2.0:
            continue
        longest = max(cluster, key=lambda t: t[2])
        ds = longest[1]
        dx, dy = ds[2] - ds[0], ds[3] - ds[1]
        dcx, dcy = (ds[0] + ds[2]) / 2, (ds[1] + ds[3]) / 2
        sides = []
        for _, _, L2, mx2, my2 in cluster:
            if L2 >= lengths[-1] * 0.85:
                continue
            sides.append(dx * (my2 - dcy) - dy * (mx2 - dcx))
        pos = sum(1 for c in sides if c > 0.2)
        neg = sum(1 for c in sides if c < -0.2)
        if max(pos, neg) < 15:
            continue
        if min(pos, neg) > max(pos, neg) * 0.3:
            continue
        sign = 1 if pos >= neg else -1
        hyp = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / hyp * sign, dx / hyp * sign
        off = lengths[-1] * 0.22
        fans.append({
            "x": dcx + nx * off,
            "y": dcy + ny * off,
            "dcx": dcx,
            "dcy": dcy,
            "d": lengths[-1],
            "n": len(cluster),
        })

    kept: list[dict] = []
    for f in sorted(fans, key=lambda z: (-z["n"], z["y"], z["x"])):
        if any(math.hypot(f["x"] - k["x"], f["y"] - k["y"]) < 12 for k in kept):
            continue
        kept.append(f)
    return kept


def find_directional_couplers(
    page,
    spans: list[dict] | None = None,
    include_legend: bool = False,
) -> list[dict]:
    """
    Detect DIRECTIONAL COUPLER: circle (or semicircle) with one half hatched.

    Plant marks are ~8–10 pt circles with dense parallel hatching on one side.
    Legend is larger (~16 pt) and often only has a semicircle + hatch fan.
    """
    spans = spans or get_spans(page)
    legend_y = page.rect.height - 280
    drawings = page.get_drawings()

    all_segs: list[tuple[float, float, float, float]] = []
    circles: list[tuple[float, float, float]] = []
    semis: list[tuple[float, float, float, float]] = []
    for d in drawings:
        all_segs.extend(line_segs(d))
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w, h = float(r.width), float(r.height)
        items = d.get("items") or []
        n_c = sum(1 for it in items if it[0] == "c")
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        if n_c >= 2 and abs(w - h) <= max(w, h) * 0.3 and 6.5 <= w <= 20.0:
            circles.append((cx, cy, w))
        if n_c >= 1 and 5.0 <= max(w, h) <= 20.0:
            ratio = max(w, h) / max(min(w, h), 0.1)
            if 1.5 <= ratio <= 2.5:
                semis.append((cx, cy, w, h))

    hits: list[dict] = []
    for fan in _dc_hatch_fans(all_segs):
        in_legend = fan["y"] > legend_y or fan["dcy"] > legend_y
        if in_legend and not include_legend:
            continue

        circ = None
        for cx, cy, w in circles:
            if math.hypot(cx - fan["x"], cy - fan["y"]) <= max(w, fan["d"]) * 0.55:
                if 0.65 * fan["d"] <= w <= 1.45 * fan["d"] or (
                    in_legend and 12.0 <= w <= 18.0
                ):
                    if circ is None or abs(w - fan["d"]) < abs(circ[2] - fan["d"]):
                        circ = (cx, cy, w)
        semi = None
        for cx, cy, w, h in semis:
            if math.hypot(cx - fan["dcx"], cy - fan["dcy"]) <= max(w, h, fan["d"]) * 0.7:
                if 0.5 * fan["d"] <= max(w, h) <= 1.4 * fan["d"]:
                    semi = (cx, cy, w, h)
                    break

        # Plant prefers a full circle; legend often only has a semicircle.
        if circ is None and semi is None:
            continue
        if circ is None and not in_legend and fan["n"] < 100:
            # weak plant hit without circle outline — skip
            continue

        if circ is not None:
            cx, cy, diam = circ
        else:
            cx, cy, diam = fan["x"], fan["y"], fan["d"]

        in_legend = cy > legend_y
        if in_legend and not include_legend:
            continue

        # Reject ordinary 2-spigot value circles
        has_val = any(
            re.fullmatch(r"\d{1,2}", (s.get("text") or "").strip())
            and 2 <= int(s["text"].strip()) <= 30
            and 0.16 <= float(s.get("size") or 0) <= 0.20
            and math.hypot(s["x"] - cx, s["y"] - cy) <= diam * 0.55
            for s in spans
        )
        if has_val:
            continue
        # Reject CATV pole "R" / manhole "RM"
        near_label = any(
            re.fullmatch(r"R|RM", (s.get("text") or "").strip(), re.I)
            and math.hypot(s["x"] - cx, s["y"] - cy) <= diam * 0.7
            for s in spans
        )
        if near_label:
            continue

        hits.append({
            "equipment": "DIRECTIONAL COUPLER",
            "type": "DIRECTIONAL COUPLER",
            "style": "hatched_half_circle",
            "x": round(cx, 1),
            "y": round(cy, 1),
            "w": round(diam, 1),
            "h": round(diam, 1),
            "n_hatch": fan["n"],
            "in_legend": in_legend,
        })

    kept: list[dict] = []
    for h in sorted(hits, key=lambda z: (z["y"], z["x"])):
        if any(math.hypot(h["x"] - k["x"], h["y"] - k["y"]) < 10 for k in kept):
            continue
        kept.append(h)
    return kept



