"""TERMINATOR zigzag mark detection and tap attachment."""

from __future__ import annotations

import math
import re

from extraction.geometry import line_segs
from extraction.constants import (
    TERMINATOR_MAX_DIST,
    TERMINATOR_MIN_DIST,
    TERMINATOR_PAIR_DIST,
)

def _segs_connected(segs, tol: float = 1.0) -> bool:
    for i in range(len(segs) - 1):
        a, b = segs[i], segs[i + 1]
        if min(
            math.hypot(a[2] - b[0], a[3] - b[1]),
            math.hypot(a[2] - b[2], a[3] - b[3]),
        ) > tol:
            return False
    return True


def _v_tip_and_angle(segs) -> tuple[tuple[float, float], float] | None:
    """Return tip point and opening angle for a 2-segment V, else None."""
    if len(segs) != 2:
        return None
    a, b = segs
    tip = None
    for ax, ay in ((a[0], a[1]), (a[2], a[3])):
        for bx, by in ((b[0], b[1]), (b[2], b[3])):
            if math.hypot(ax - bx, ay - by) < 0.9:
                tip = (ax, ay)
                break
        if tip:
            break
    if not tip:
        return None

    def away(seg):
        if math.hypot(seg[0] - tip[0], seg[1] - tip[1]) < 0.9:
            return (seg[2] - seg[0], seg[3] - seg[1])
        return (seg[0] - seg[2], seg[1] - seg[3])

    v1, v2 = away(a), away(b)
    n1, n2 = math.hypot(*v1), math.hypot(*v2)
    if n1 < 1.5 or n2 < 1.5:
        return None
    cos = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
    ang = math.degrees(math.acos(cos))
    if not (40.0 <= ang <= 130.0):
        return None
    return tip, ang


def _legend_like_bbox(x0, y0, x1, y1) -> bool:
    """
    Legend TERMINATOR combined size ≈ 8.1 × 13.0 (may be rotated).
    Plant taps often use a compact ~5 × 5 flush mark — also accept that.
    Reject tiny text strokes and long cable ticks.
    """
    w, h = abs(x1 - x0), abs(y1 - y0)
    short, long = sorted((w, h))
    if short < 3.0 or short > 11.5:
        return False
    if long < 4.5 or long > 18.0:
        return False
    ratio = long / max(short, 1e-6)
    return 1.0 <= ratio <= 2.5


def _piece_ok(rect, nseg: int) -> bool:
    w, h = rect.width, rect.height
    if nseg == 2:
        return 2.5 <= max(w, h) <= 9 and 1.5 <= min(w, h) <= 8
    if nseg == 3:
        # Legend ~8×6; compact plant marks ~3.5×3
        return 3.0 <= max(w, h) <= 11 and 2.2 <= min(w, h) <= 9
    return False


def find_terminator_marks(page) -> list[dict]:
    """
    Detect legend-style TERMINATOR only (sideways W / zigzag).

    Legend is two paired pieces:
      - 2-line V peak
      - 3-line chevron/stem
    combined ~8×13. Also accept two stacked V peaks with the same bbox.
    This avoids matching random CAD zigzags and letter strokes.
    """
    v2: list[dict] = []
    v3: list[dict] = []

    for d in page.get_drawings():
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        segs = line_segs(d)
        if not segs or not _segs_connected(segs):
            continue
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2

        if len(segs) == 2 and _piece_ok(r, 2):
            tip_ang = _v_tip_and_angle(segs)
            if tip_ang:
                tip, ang = tip_ang
                v2.append({
                    "x": cx, "y": cy, "tip": tip, "ang": ang,
                    "x0": r.x0, "y0": r.y0, "x1": r.x1, "y1": r.y1,
                })
        elif len(segs) == 3 and _piece_ok(r, 3):
            # 3-seg legend lower piece: must turn (not a bent cable)
            dirs = [math.atan2(y2 - y1, x2 - x1) for x1, y1, x2, y2 in segs]
            flips = 0
            for i in range(len(dirs) - 1):
                da = abs(dirs[i + 1] - dirs[i])
                while da > math.pi:
                    da -= 2 * math.pi
                if abs(da) > 0.6:
                    flips += 1
            if flips >= 1:
                v3.append({
                    "x": cx, "y": cy,
                    "x0": r.x0, "y0": r.y0, "x1": r.x1, "y1": r.y1,
                })

    marks: list[dict] = []
    used_v2: set[int] = set()
    used_v3: set[int] = set()

    # Primary: 2-seg V paired with 3-seg piece (exact legend construction)
    for i, a in enumerate(v2):
        for j, b in enumerate(v3):
            if math.hypot(a["x"] - b["x"], a["y"] - b["y"]) > TERMINATOR_PAIR_DIST:
                continue
            x0 = min(a["x0"], b["x0"])
            y0 = min(a["y0"], b["y0"])
            x1 = max(a["x1"], b["x1"])
            y1 = max(a["y1"], b["y1"])
            if not _legend_like_bbox(x0, y0, x1, y1):
                continue
            used_v2.add(i)
            used_v3.add(j)
            marks.append({
                "x": round((x0 + x1) / 2, 1),
                "y": round((y0 + y1) / 2, 1),
                "source": "legend_pair",
                "w": round(x1 - x0, 1),
                "h": round(y1 - y0, 1),
            })

    # Secondary: two V peaks stacked into a W (same size envelope)
    for i, a in enumerate(v2):
        if i in used_v2:
            continue
        for j in range(i + 1, len(v2)):
            if j in used_v2:
                continue
            b = v2[j]
            dist = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
            if not (3.5 <= dist <= 9.5):
                continue
            x0 = min(a["x0"], b["x0"])
            y0 = min(a["y0"], b["y0"])
            x1 = max(a["x1"], b["x1"])
            y1 = max(a["y1"], b["y1"])
            if not _legend_like_bbox(x0, y0, x1, y1):
                continue
            used_v2.add(i)
            used_v2.add(j)
            marks.append({
                "x": round((x0 + x1) / 2, 1),
                "y": round((y0 + y1) / 2, 1),
                "source": "v_pair",
                "w": round(x1 - x0, 1),
                "h": round(y1 - y0, 1),
            })

    # Dedupe nearly identical marks
    kept: list[dict] = []
    for m in sorted(marks, key=lambda z: (z["y"], z["x"])):
        if any(math.hypot(m["x"] - k["x"], m["y"] - k["y"]) < 6 for k in kept):
            continue
        kept.append(m)

    # Drop marks that sit on street / label text (letter outlines look like Vs)
    return _reject_marks_on_text(page, kept)


def _reject_marks_on_text(page, marks: list[dict]) -> list[dict]:
    """
    Glyph strokes (SANDOWN, R7, …) look like V-pairs — drop those marks.
    Short codes (P1, R7) only reject when the mark sits on the glyph bbox;
    longer street names also reject nearby marks (strokes sprawl).
    """
    text_hits = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                raw = span["text"].strip()
                if not raw or not re.search(r"[A-Za-z]", raw):
                    continue
                x0, y0, x1, y1 = span["bbox"]
                text_hits.append({
                    "x": (x0 + x1) / 2,
                    "y": (y0 + y1) / 2,
                    "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                    "text": raw,
                    "long": bool(re.search(r"[A-Za-z]{3,}", raw)),
                })

    cleaned = []
    for m in marks:
        on_text = False
        for th in text_hits:
            # mark center inside glyph bbox (any letter label, incl. R7 / P1)
            if (th["x0"] - 2 <= m["x"] <= th["x1"] + 2
                    and th["y0"] - 2 <= m["y"] <= th["y1"] + 2):
                on_text = True
                break
            # streets / long words: also drop nearby (glyph strokes sprawl)
            if th["long"] and math.hypot(m["x"] - th["x"], m["y"] - th["y"]) < 10:
                on_text = True
                break
        if not on_text:
            cleaned.append(m)
    return cleaned


def attach_terminator_flags(taps: list[dict], marks: list[dict]) -> int:
    """
    Set terminator_found on taps with a zigzag TERMINATOR flush nearby.
    One-to-one: each mark attaches to at most one closest tap.
    Prefer legend_pair over v_pair when distances are similar.
    """
    # Build candidate (tap_idx, mark_idx, dist, source_rank)
    cands = []
    for ti, t in enumerate(taps):
        for mi, m in enumerate(marks):
            d = math.hypot(m["x"] - t["x"], m["y"] - t["y"])
            if not (TERMINATOR_MIN_DIST <= d <= TERMINATOR_MAX_DIST):
                continue
            # legend_pair is exact V+chevron; v_pair is weaker
            rank = 0 if m.get("source") == "legend_pair" else 1
            cands.append((d, rank, ti, mi))

    cands.sort()  # nearest, then better source
    used_taps: set[int] = set()
    used_marks: set[int] = set()
    assigned: dict[int, tuple[dict, float]] = {}

    for d, _rank, ti, mi in cands:
        if ti in used_taps or mi in used_marks:
            continue
        used_taps.add(ti)
        used_marks.add(mi)
        assigned[ti] = (marks[mi], d)

    found = 0
    for ti, t in enumerate(taps):
        if ti in assigned:
            best, best_d = assigned[ti]
            t["terminator_found"] = True
            t["terminator"] = {
                "x": best["x"],
                "y": best["y"],
                "dist_px": round(best_d, 1),
                "source": best.get("source"),
                "w": best.get("w"),
                "h": best.get("h"),
            }
            found += 1
        else:
            t["terminator_found"] = False
            t["terminator"] = None
    return found

