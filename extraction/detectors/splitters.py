"""2-WAY / 3-WAY SPLITTER detection from plant PDF drawings.

Legend symbols:
  2-WAY — empty circle with two parallel exit stubs on one side.
  3-WAY — same exits, plus internal T / digit \"2\" / rim node.

Plant symbols (often differ from the legend):
  2-WAY — empty circle at a thick-cable fork (dual roughly-parallel
          output cables + input at another angle), or the common
          low-spread glyph: circle + capacitor arcs on a thin input
          + two parallel thick outs. Gaps between cables and the
          circle are normal.
  3-WAY — circle with a small digit \"2\" inside, often with a solid
          rim/terminal node, sitting on thick cables.
"""

from __future__ import annotations

import math
import re

from extraction.geometry import line_segs
from shared.text_spans import get_spans


def _is_horiz(seg, tol: float = 0.35) -> bool:
    dx, dy = abs(seg[2] - seg[0]), abs(seg[3] - seg[1])
    return dy <= tol * max(dx, 0.1) and dx >= 1.2


def _is_vert(seg, tol: float = 0.35) -> bool:
    dx, dy = abs(seg[2] - seg[0]), abs(seg[3] - seg[1])
    return dx <= tol * max(dy, 0.1) and dy >= 1.2


def _circle_candidates(drawings) -> list[tuple[float, float, float, float]]:
    """Return (cx, cy, radius, diameter) for near-square multi-curve circles."""
    out = []
    for d in drawings:
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w, h = float(r.width), float(r.height)
        items = d.get("items") or []
        n_c = sum(1 for it in items if it[0] == "c")
        if n_c < 4:
            continue
        if abs(w - h) > max(w, h) * 0.3:
            continue
        # Plant ~8–11 pt; legend ~16 pt
        if not (7.0 <= w <= 20.0):
            continue
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        out.append((cx, cy, w / 2, w))
    return out


def _exit_stub_pair(
    all_segs: list[tuple[float, float, float, float]],
    cx: float,
    cy: float,
    rad: float,
    diam: float,
) -> tuple[str, float] | None:
    """
    Find two parallel exit lines on the same side of the circle (legend style).
    Returns (side, span) or None.
    """
    stubs: dict[str, list[tuple[float, float]]] = {
        "E": [],
        "W": [],
        "N": [],
        "S": [],
    }
    for s in all_segs:
        length = math.hypot(s[2] - s[0], s[3] - s[1])
        if not (1.2 <= length <= diam * 1.3):
            continue
        for (x, y), (ox, oy) in (
            ((s[0], s[1]), (s[2], s[3])),
            ((s[2], s[3]), (s[0], s[1])),
        ):
            if abs(math.hypot(x - cx, y - cy) - rad) > 2.5:
                continue
            if _is_horiz(s) and x >= cx - 0.5 and ox >= x - 0.3:
                stubs["E"].append((y, length))
            elif _is_horiz(s) and x <= cx + 0.5 and ox <= x + 0.3:
                stubs["W"].append((y, length))
            elif _is_vert(s) and y <= cy + 0.5 and oy <= y + 0.3:
                stubs["N"].append((x, length))
            elif _is_vert(s) and y >= cy - 0.5 and oy >= y - 0.3:
                stubs["S"].append((x, length))

    best: tuple[str, float] | None = None
    for side, items in stubs.items():
        if len(items) < 2:
            continue
        coords = sorted(t[0] for t in items)
        span = coords[-1] - coords[0]
        if span < rad * 1.15:
            continue
        if best is None or span > best[1]:
            best = (side, span)
    return best


def _thick_cable_fills(drawings, cx: float, cy: float, rad: float) -> list[dict]:
    """
    Plant cables are often filled black polygons. Collect nearby fills and
    their dominant stroke angles.
    """
    hits: list[dict] = []
    for d in drawings:
        if not d.get("fill"):
            continue
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w, h = float(r.width), float(r.height)
        if max(w, h) < 8:
            continue
        # Closest point on rect to circle center
        cx2 = min(max(cx, r.x0), r.x1)
        cy2 = min(max(cy, r.y0), r.y1)
        dist = math.hypot(cx2 - cx, cy2 - cy)
        if dist > rad + 8:
            continue
        segs = line_segs(d)
        if not segs:
            continue
        longest = max(segs, key=lambda s: math.hypot(s[2] - s[0], s[3] - s[1]))
        length = math.hypot(longest[2] - longest[0], longest[3] - longest[1])
        if length < 8:
            continue
        ang = math.atan2(longest[3] - longest[1], longest[2] - longest[0]) % math.pi
        hits.append({"ang": ang, "len": length, "dist": dist, "w": w, "h": h})
    return hits


def _ang_spread(angs: list[float]) -> float:
    best = 0.0
    for i in range(len(angs)):
        for j in range(i + 1, len(angs)):
            d = abs(angs[i] - angs[j])
            d = min(d, math.pi - d)
            if d > best:
                best = d
    return best


def _has_parallel_pair(angs: list[float], tol_deg: float = 18.0) -> bool:
    tol = math.radians(tol_deg)
    for i in range(len(angs)):
        for j in range(i + 1, len(angs)):
            d = abs(angs[i] - angs[j])
            d = min(d, math.pi - d)
            if d <= tol:
                return True
    return False


def _has_capacitor_arcs(drawings, cx: float, cy: float, rad: float) -> int:
    """Count small curve drawings just outside the circle (input-side arcs)."""
    n = 0
    for d in drawings:
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w, h = float(r.width), float(r.height)
        dx, dy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        dist = math.hypot(dx - cx, dy - cy)
        if not (rad * 0.55 <= dist <= rad + 16):
            continue
        items = d.get("items") or []
        n_c = sum(1 for it in items if it[0] == "c")
        if n_c >= 1 and max(w, h) <= 12 and min(w, h) <= 8:
            n += 1
    return n


def _has_digit_2(spans: list[dict], cx: float, cy: float, rad: float) -> bool:
    for s in spans:
        if s["text"].strip() != "2":
            continue
        if not (0.04 <= float(s.get("size") or 0) <= 0.22):
            continue
        if math.hypot(s["x"] - cx, s["y"] - cy) <= rad * 0.95:
            return True
    return False


def _has_internal_t(
    all_segs: list[tuple[float, float, float, float]],
    cx: float,
    cy: float,
    rad: float,
) -> tuple[bool, bool]:
    """Return (has_vertical_chord, has_horizontal_arm)."""
    has_vert = False
    has_horiz = False
    for s in all_segs:
        mx, my = (s[0] + s[2]) / 2, (s[1] + s[3]) / 2
        length = math.hypot(s[2] - s[0], s[3] - s[1])
        if _is_vert(s) and length >= rad * 0.65:
            if abs(mx - cx) < rad * 0.4 and math.hypot(mx - cx, my - cy) < rad * 0.55:
                has_vert = True
        if _is_horiz(s) and length >= rad * 0.3:
            if (
                abs(my - cy) < rad * 0.5
                and mx > cx - rad * 0.15
                and math.hypot(mx - cx, my - cy) < rad * 1.05
            ):
                has_horiz = True
    return has_vert, has_horiz


def _has_rim_node(drawings, cx: float, cy: float, rad: float) -> bool:
    """Solid / thick-stroke node sitting on the circle rim (3-WAY)."""
    for d in drawings:
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w, h = float(r.width), float(r.height)
        if max(w, h) > 5.0 or min(w, h) < 0.35:
            continue
        dx, dy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        if abs(math.hypot(dx - cx, dy - cy) - rad) > 3.5:
            continue
        stroke_w = float(d.get("width") or 0)
        if d.get("fill") or stroke_w >= 0.7:
            return True
    return False


def _is_tap_value_circle(spans: list[dict], cx: float, cy: float, rad: float) -> bool:
    """Reject ordinary spigot-tap value circles."""
    for s in spans:
        t = (s.get("text") or "").strip()
        if not re.fullmatch(r"\d{1,2}", t):
            continue
        val = int(t)
        if not (2 <= val <= 30):
            continue
        if not (0.16 <= float(s.get("size") or 0) <= 0.20):
            continue
        if math.hypot(s["x"] - cx, s["y"] - cy) <= rad * 0.65:
            return True
    return False


def _is_numbered_ring(spans: list[dict], cx: float, cy: float, rad: float) -> bool:
    """Reject manhole / pole rings labelled 1–6 around the circle."""
    n = sum(
        1
        for s in spans
        if (s.get("text") or "").strip() in list("123456")
        and rad * 0.7 <= math.hypot(s["x"] - cx, s["y"] - cy) <= rad * 2.2
        and 0.05 <= float(s.get("size") or 0) <= 0.12
    )
    return n >= 4


def _has_solid_disk(drawings, cx: float, cy: float, rad: float) -> bool:
    """Reject utility-pole icons with a solid black center disk."""
    for d in drawings:
        if not d.get("fill"):
            continue
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w, h = float(r.width), float(r.height)
        if abs(w - h) > max(w, h) * 0.35:
            continue
        if not (rad * 0.35 <= w / 2 <= rad * 1.15):
            continue
        dx, dy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        if math.hypot(dx - cx, dy - cy) <= rad * 0.45:
            return True
    return False


def _has_letter_inside(
    spans: list[dict],
    cx: float,
    cy: float,
    rad: float,
    letters: set[str],
) -> bool:
    for s in spans:
        t = (s.get("text") or "").strip()
        if t not in letters:
            continue
        if math.hypot(s["x"] - cx, s["y"] - cy) <= rad * 0.85:
            return True
    return False


def _near_pole_legend_text(spans: list[dict], cx: float, cy: float) -> bool:
    """Reject legend / structure icons labelled as poles."""
    for s in spans:
        t = re.sub(r"\s+", " ", (s.get("text") or "").upper()).strip()
        if not t:
            continue
        if math.hypot(s["x"] - cx, s["y"] - cy) > 55:
            continue
        if (
            "POLE" in t
            or t in {"H. POLE", "H POLE", "UTILITY"}
            or t.startswith("NEW UTILITY")
        ):
            return True
    return False


def _is_pole_like_circle(
    drawings,
    spans: list[dict],
    cx: float,
    cy: float,
    rad: float,
) -> bool:
    """Utility-pole legend / structure symbols that share a circle glyph."""
    if _has_solid_disk(drawings, cx, cy, rad):
        return True
    if _has_letter_inside(spans, cx, cy, rad, {"R", "X"}):
        return True
    if _near_pole_legend_text(spans, cx, cy):
        return True
    return False


def _plant_cable_fork(
    drawings,
    cx: float,
    cy: float,
    rad: float,
) -> dict | None:
    """
    Plant 2-WAY signature: empty circle at a thick-cable fork.

    Accept either:
      - wide angular fork (>=40°) with a parallel dual-out or capacitor arcs, or
      - low-spread dual thick outs with capacitor arcs on the thin input
        (common plant glyph: circle + )( arcs + two parallel black cables).
    """
    thick = _thick_cable_fills(drawings, cx, cy, rad)
    if len(thick) < 2:
        return None
    angs = [t["ang"] for t in thick]
    spread = _ang_spread(angs)
    parallel = _has_parallel_pair(angs)
    arcs = _has_capacitor_arcs(drawings, cx, cy, rad)

    wide = spread >= math.radians(40)
    # Classic TV104-style plant 2-WAY: dual parallel outs + input arcs,
    # often with almost no angular spread between the two thick fills.
    arc_dual = (
        not wide
        and parallel
        and arcs >= 1
        and len(thick) <= 3
    )
    if not wide and not arc_dual:
        return None
    if wide and not parallel and arcs < 1:
        # Corner fork without a clear dual-out pair still counts when
        # spread is near 90° (right-angle cable split).
        if spread < math.radians(70):
            return None
    return {
        "n_thick": len(thick),
        "ang_spread_deg": round(math.degrees(spread), 1),
        "parallel_pair": parallel,
        "n_arcs": arcs,
    }


def find_splitters(
    page,
    spans: list[dict] | None = None,
    include_legend: bool = False,
) -> list[dict]:
    """
    Detect 2-WAY and 3-WAY SPLITTER symbols.

    Uses legend exit-stub geometry when present, and falls back to plant
    thick-cable fork geometry for 2-WAY marks that omit the stubs.
    """
    spans = spans or get_spans(page)
    legend_y = page.rect.height - 280
    drawings = page.get_drawings()
    all_segs: list[tuple[float, float, float, float]] = []
    for d in drawings:
        all_segs.extend(line_segs(d))

    hits: list[dict] = []
    for cx, cy, rad, diam in _circle_candidates(drawings):
        in_legend = cy > legend_y
        if in_legend and not include_legend:
            continue

        if _is_tap_value_circle(spans, cx, cy, rad):
            continue
        if _is_numbered_ring(spans, cx, cy, rad):
            continue
        if _is_pole_like_circle(drawings, spans, cx, cy, rad):
            continue

        has_2 = _has_digit_2(spans, cx, cy, rad)
        has_vert, has_horiz = _has_internal_t(all_segs, cx, cy, rad)
        has_dot = _has_rim_node(drawings, cx, cy, rad)
        stubs = _exit_stub_pair(all_segs, cx, cy, rad, diam)
        # Legend band uses exit-stub glyphs only — plant-fork heuristics
        # false-match utility-pole icons (solid disk / "R" / tick halo).
        plant = None
        if stubs is None and not in_legend:
            plant = _plant_cable_fork(drawings, cx, cy, rad)

        # Need at least one recognition path
        if stubs is None and plant is None and not (has_2 and (has_dot or has_vert)):
            # Digit-2 alone on a thick-cable circle can still be a plant 3-WAY
            thick = _thick_cable_fills(drawings, cx, cy, rad)
            if in_legend or not (has_2 and len(thick) >= 2):
                continue
            plant = {
                "n_thick": len(thick),
                "ang_spread_deg": round(math.degrees(_ang_spread([t["ang"] for t in thick])), 1),
                "parallel_pair": _has_parallel_pair([t["ang"] for t in thick]),
                "n_arcs": _has_capacitor_arcs(drawings, cx, cy, rad),
            }

        is_3way = has_2 or (has_vert and (has_horiz or has_dot))
        subtype = "3-WAY" if is_3way else "2-WAY"
        style = "circle_exit_pair" if stubs is not None else "plant_cable_fork"
        side = stubs[0] if stubs else None
        span = stubs[1] if stubs else None

        rec = {
            "equipment": "SPLITTER",
            "type": f"{subtype} SPLITTER",
            "subtype": subtype,
            "style": style,
            "exit_side": side,
            "x": round(cx, 1),
            "y": round(cy, 1),
            "w": round(diam, 1),
            "h": round(diam, 1),
            "has_digit_2": has_2,
            "has_internal_t": bool(has_vert and has_horiz),
            "has_rim_node": has_dot,
            "exit_span": round(span, 1) if span is not None else None,
            "in_legend": in_legend,
        }
        if plant:
            rec["n_thick"] = plant["n_thick"]
            rec["ang_spread_deg"] = plant["ang_spread_deg"]
            rec["parallel_pair"] = plant["parallel_pair"]
            rec["n_arcs"] = plant["n_arcs"]
        hits.append(rec)

    kept: list[dict] = []
    for h in sorted(hits, key=lambda z: (z["y"], z["x"])):
        dup_idx = next(
            (
                i
                for i, k in enumerate(kept)
                if math.hypot(h["x"] - k["x"], h["y"] - k["y"]) < 8
            ),
            None,
        )
        if dup_idx is None:
            kept.append(h)
            continue
        # Prefer 3-WAY over 2-WAY; prefer legend-stub style over plant fork
        cur = kept[dup_idx]
        prefer = False
        if h["subtype"] == "3-WAY" and cur["subtype"] == "2-WAY":
            prefer = True
        elif h["subtype"] == cur["subtype"] and h["style"] == "circle_exit_pair" and cur["style"] != "circle_exit_pair":
            prefer = True
        if prefer:
            kept[dup_idx] = h
    return kept
