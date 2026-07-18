"""
Rogers Telecom Network Drawing — SPIGOT TAP Extractor

CORRECT tap symbols (per drawing legend):
  - Small SQUARE with a number inside  → tap VALUE (e.g. 11, 14, 15, 20 dB)
  - Small CIRCLE nearby labelled 2/2, 4/4, or 8/8  → tap TYPE
      2/2  → 2-SPIGOT TAP
      4/4  → 4-SPIGOT TAP
      8/8  → 8-SPIGOT TAP
  - Fallback when n/n is missing: infer type from the value's enclosing
    vector shape (circle / square / octagon per legend).

NOT taps: large data tables with many decimal dB readings (those are amps/nodes).
"""

import fitz
import re
import json
import math
from collections import defaultdict

PDF_PATH = "/Users/rohitsrivastava/Downloads/T19C991A02_CS123878 (1).pdf"
OUT_JSON = "/Users/rohitsrivastava/Desktop/hh/equipment_report.json"

# Tap value text inside the square symbol (PDF font size).
# Real tap values cluster ~0.177; ~0.199 are usually other labels (poles, ports).
TAP_VALUE_SIZE_MIN = 0.17
TAP_VALUE_SIZE_MAX = 0.185

# Max distance (PDF points) from tap value to spigot label circle
SPIGOT_MAX_DIST = 50
# Merge only near-identical detections (same glyph / same symbol).
# Parallel dual-cable taps are often ~10–15 pts apart with the same dB —
# those must NOT be merged.
DEDUPE_SAME_POINT = 6.0
DEDUPE_SAME_VALUE_DIST = 8.0
# Skip shape recovery only when already covered by a spigot-paired tap
SHAPE_SKIP_IF_NEAR = 8.0
# Group nearby labels/values before pairing (dense junctions)
CLUSTER_RADIUS = 85
# Value must sit inside/near this shape to count as shape-inferred tap
SHAPE_CENTER_MAX_DIST = 12
# Zigzag TERMINATOR (legend): sideways W ≈ 8×13 pts from paired V pieces.
# Plant drawings often use a compact ~5×5 version flush on the tap (~7 pts).
# Keep attachment tight — far matches are usually glyph strokes / neighbor taps.
TERMINATOR_MIN_DIST = 4.0
TERMINATOR_MAX_DIST = 12.0
TERMINATOR_PAIR_DIST = 9.0

TYPE_FROM_LABEL = {
    "2/2": "2-SPIGOT TAP",
    "1/2": "2-SPIGOT TAP",
    "4/4": "4-SPIGOT TAP",
    "1/4": "4-SPIGOT TAP",
    "2/4": "4-SPIGOT TAP",
    "3/4": "4-SPIGOT TAP",
    "8/8": "8-SPIGOT TAP",
    "1/8": "8-SPIGOT TAP",
    "2/8": "8-SPIGOT TAP",
    "3/8": "8-SPIGOT TAP",
    "4/8": "8-SPIGOT TAP",
    "5/8": "8-SPIGOT TAP",
    "6/8": "8-SPIGOT TAP",
    "7/8": "8-SPIGOT TAP",
}

TYPE_FROM_SHAPE = {
    "circle": "2-SPIGOT TAP",
    "square": "4-SPIGOT TAP",
    "octagon": "8-SPIGOT TAP",
}


def extract_text_spans(page):
    spans = []
    for block in page.get_text("dict")["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                text = span["text"].strip()
                if not text:
                    continue
                x0, y0, x1, y1 = span["bbox"]
                spans.append({
                    "text": text,
                    "x": (x0 + x1) / 2,
                    "y": (y0 + y1) / 2,
                    "bbox": span["bbox"],
                    "size": span["size"],
                })
    return spans


def find_spigot_labels(spans):
    """
    Find 2/2, 4/4, 8/8 labels (digit / digit with matching digits).
    Returns list of dicts: {label, type, x, y}
    """
    labels = []
    seen = set()

    for slash in spans:
        if slash["text"] != "/":
            continue

        candidates = []

        # Horizontal: 4 / 4
        for left in spans:
            if left["text"] not in ("2", "4", "7", "8"):
                continue
            if abs(left["y"] - slash["y"]) > 5:
                continue
            gap = slash["bbox"][0] - left["bbox"][2]
            if gap < 0 or gap > 12:
                continue
            for right in spans:
                if right["text"] != left["text"] and not (
                    left["text"] == "7" and right["text"] == "8"
                ):
                    continue
                if abs(right["y"] - slash["y"]) > 5:
                    continue
                gap2 = right["bbox"][0] - slash["bbox"][2]
                if gap2 < 0 or gap2 > 12:
                    continue
                raw = f"{left['text']}/{right['text']}"
                candidates.append((raw, (left["x"] + right["x"]) / 2, slash["y"]))

        # Vertical: 4 over 4
        for above in spans:
            if above["text"] not in ("2", "4", "7", "8"):
                continue
            if abs(above["x"] - slash["x"]) > 5:
                continue
            gap = slash["y"] - above["y"]
            if gap < 0 or gap > 12:
                continue
            for below in spans:
                if below["text"] != above["text"] and not (
                    above["text"] == "7" and below["text"] == "8"
                ):
                    continue
                if abs(below["x"] - slash["x"]) > 5:
                    continue
                gap2 = below["y"] - slash["y"]
                if gap2 < 0 or gap2 > 12:
                    continue
                raw = f"{above['text']}/{below['text']}"
                candidates.append((raw, slash["x"], slash["y"]))

        for raw, fx, fy in candidates:
            tap_type = TYPE_FROM_LABEL.get(raw)
            if not tap_type:
                continue
            key = (raw, round(fx), round(fy))
            if key in seen:
                continue
            seen.add(key)
            labels.append({
                "label": raw,
                "type": tap_type,
                "x": fx,
                "y": fy,
            })

    return labels


def find_tap_value_candidates(spans):
    """Tap VALUE numbers inside square/hexagon symbols."""
    candidates = []
    for s in spans:
        t = s["text"]
        if not re.match(r"^\d{1,2}$", t):
            continue
        val = int(t)
        if val < 2 or val > 30:
            continue
        if not (TAP_VALUE_SIZE_MIN <= s["size"] <= TAP_VALUE_SIZE_MAX):
            continue
        candidates.append({
            "value": val,
            "x": s["x"],
            "y": s["y"],
            "size": s["size"],
        })
    return candidates


def pairing_cost(cand, lbl, all_candidates):
    """Distance with penalties for unlikely tap positions."""
    d = math.hypot(cand["x"] - lbl["x"], cand["y"] - lbl["y"])
    # Spigot label usually sits below the tap on the cable drop
    if cand["y"] > lbl["y"] + 8:
        d += 12
    # Penalize values sandwiched between another candidate and the label
    for other in all_candidates:
        if other is cand:
            continue
        y_lo, y_hi = sorted((other["y"], cand["y"]))
        if y_lo < lbl["y"] < y_hi and abs(other["x"] - lbl["x"]) < 35:
            d += 18
            break
    return d


def pair_one_to_one(candidates, labels, max_dist=SPIGOT_MAX_DIST):
    """One-to-one assignment per cluster using pairing_cost heuristics."""
    label_options = {}
    for li, lbl in enumerate(labels):
        opts = []
        for vi, cand in enumerate(candidates):
            d = math.hypot(cand["x"] - lbl["x"], cand["y"] - lbl["y"])
            if d <= max_dist:
                opts.append((vi, cand, d))
        label_options[li] = opts

    # Resolve contested labels first (e.g. 17 vs 18 both near 8/8)
    label_order = sorted(
        range(len(labels)),
        key=lambda li: -len(label_options.get(li, [])),
    )

    used_values = set()
    matches = []

    for li in label_order:
        opts = [
            (vi, cand, d)
            for vi, cand, d in label_options.get(li, [])
            if vi not in used_values
        ]
        if not opts:
            continue

        # Values stacked above label → topmost on cable is usually the tap
        above = [(vi, cand, d) for vi, cand, d in opts if cand["y"] < labels[li]["y"] + 5]
        if len(above) >= 2:
            vi, cand, _ = min(above, key=lambda item: item[1]["y"])
            dist = math.hypot(cand["x"] - labels[li]["x"], cand["y"] - labels[li]["y"])
            used_values.add(vi)
            matches.append((vi, li, dist))
            continue

        vi, cand, _ = min(
            opts,
            key=lambda item: pairing_cost(item[1], labels[li], candidates),
        )
        dist = math.hypot(cand["x"] - labels[li]["x"], cand["y"] - labels[li]["y"])
        used_values.add(vi)
        matches.append((vi, li, dist))

    return matches


def _cluster_indices(points, radius):
    """Group indices whose (x,y) points fall within `radius` of any member."""
    n = len(points)
    if n == 0:
        return []

    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(n):
        for j in range(i + 1, n):
            d = math.hypot(points[i][0] - points[j][0], points[i][1] - points[j][1])
            if d <= radius:
                union(i, j)

    groups = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)
    return list(groups.values())


def find_spigot_taps(spans, spigot_labels):
    """
    Find tap VALUE numbers paired with spigot labels using one-to-one matching.
    Dense junctions (e.g. 18+8/8 next to 4/4+8/8) are handled per spatial cluster.
    """
    candidates = find_tap_value_candidates(spans)
    if not candidates or not spigot_labels:
        return []

    # Build spatial clusters from labels + values so pairing stays local
    points = [(lbl["x"], lbl["y"]) for lbl in spigot_labels]
    points += [(c["x"], c["y"]) for c in candidates]
    n_labels = len(spigot_labels)
    groups = _cluster_indices(points, CLUSTER_RADIUS)

    taps = []
    seen_pairs = set()

    for gi, group in enumerate(groups):
        label_ids = [i for i in group if i < n_labels]
        value_ids = [i - n_labels for i in group if i >= n_labels]
        if not label_ids or not value_ids:
            continue

        sub_labels = [spigot_labels[i] for i in label_ids]
        sub_candidates = [candidates[i] for i in value_ids]
        matches = pair_one_to_one(sub_candidates, sub_labels)

        for vi, li, dist in matches:
            cand = sub_candidates[vi]
            lbl = sub_labels[li]
            key = (round(cand["x"]), round(cand["y"]), lbl["label"])
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            taps.append({
                "value": cand["value"],
                "type": lbl["type"],
                "spigot_label": lbl["label"],
                "x": round(cand["x"], 1),
                "y": round(cand["y"], 1),
                "label_dist_px": round(dist, 1),
            })

    return taps


def _tap_rank(tap: dict) -> tuple:
    """Prefer spigot-paired taps, then tighter geometry."""
    source_rank = 0 if tap.get("type_source") == "spigot_label" else 1
    return (source_rank, tap.get("label_dist_px", 99.0))


def dedupe_taps(taps):
    """Drop near-identical duplicates; keep parallel same-value taps separate."""
    kept = []
    for t in sorted(taps, key=_tap_rank):
        reject = False
        for k in kept:
            dist = math.hypot(t["x"] - k["x"], t["y"] - k["y"])
            # Same point / double-read of one symbol
            if dist < DEDUPE_SAME_POINT:
                reject = True
                break
            # Same dB only if nearly coincident (not dual-cable neighbors)
            if t["value"] == k["value"] and dist < DEDUPE_SAME_VALUE_DIST:
                reject = True
                break
        if not reject:
            kept.append(t)
    return kept


def classify_value_shape(page, x: float, y: float):
    """
    Infer tap type from the PDF vector shape enclosing the value.
    Legend: circle=2-spigot, square=4-spigot, octagon=8-spigot.
    """
    best = None
    best_score = 1e9
    for d in page.get_drawings():
        r = d.get("rect")
        if r is None or r.is_empty:
            continue
        w, h = r.width, r.height
        if w < 4 or h < 4 or w > 22 or h > 22:
            continue
        aspect = w / h if h else 99
        if aspect < 0.7 or aspect > 1.4:
            continue
        cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
        dist = math.hypot(cx - x, cy - y)
        if dist > SHAPE_CENTER_MAX_DIST:
            continue

        kinds = [it[0] for it in (d.get("items") or [])]
        n_l, n_c = kinds.count("l"), kinds.count("c")
        shape = None
        if n_c >= 4 and n_l == 0 and 5 <= w <= 14:
            shape = "circle"
        elif n_l == 4 and n_c == 0 and 5 <= w <= 16:
            shape = "square"
        elif 7 <= n_l <= 10 and n_c == 0 and 7 <= w <= 16:
            shape = "octagon"
        if not shape:
            continue

        contains = r.x0 - 1 <= x <= r.x1 + 1 and r.y0 - 1 <= y <= r.y1 + 1
        if not contains:
            continue
        score = dist + abs(w - h)
        if score < best_score:
            best_score = score
            best = shape
    return best


def find_shape_only_taps(page, spans, existing_taps):
    """
    Recover taps that have a value + legend shape but no nearby n/n label.
    """
    candidates = find_tap_value_candidates(spans)
    if not candidates:
        return []

    recovered = []
    for cand in candidates:
        if any(
            math.hypot(cand["x"] - t["x"], cand["y"] - t["y"]) < SHAPE_SKIP_IF_NEAR
            for t in existing_taps
        ):
            continue
        shape = classify_value_shape(page, cand["x"], cand["y"])
        if not shape:
            continue
        recovered.append({
            "value": cand["value"],
            "type": TYPE_FROM_SHAPE[shape],
            "spigot_label": None,
            "shape": shape,
            "type_source": "shape",
            "x": round(cand["x"], 1),
            "y": round(cand["y"], 1),
            "label_dist_px": 0.0,
        })
    return recovered


def _line_segs(drawing) -> list[tuple[float, float, float, float]]:
    segs = []
    for it in drawing.get("items") or []:
        if it[0] == "l":
            p1, p2 = it[1], it[2]
            segs.append((p1.x, p1.y, p2.x, p2.y))
    return segs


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
        segs = _line_segs(d)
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


def find_cables(spans):
    cables = []
    patterns = [r"PIR\d+", r"FC-\d+F", r"SPE\d+"]
    for span in spans:
        for pat in patterns:
            if re.match(pat, span["text"]):
                nearby = [
                    s["text"] for s in spans
                    if abs(s["y"] - span["y"]) < 30
                    and abs(s["x"] - span["x"]) < 300
                ]
                cables.append({
                    "cable_id": span["text"],
                    "nearby": " ".join(nearby),
                    "x": span["x"],
                    "y": span["y"],
                })
                break
    return cables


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

    segs = _line_segs(drawing)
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
    spans = spans or extract_text_spans(page)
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
        segs = _line_segs(d)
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
    Rejects Rogers Manhole "RM" double-circles and ordinary 2-spigot value circles.
    """
    spans = spans or extract_text_spans(page)
    legend_y = page.rect.height - 280
    drawings = page.get_drawings()

    all_segs: list[tuple[float, float, float, float]] = []
    circles: list[tuple[float, float, float]] = []  # cx, cy, diameter
    for d in drawings:
        all_segs.extend(_line_segs(d))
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
        # Double concentric circles → Rogers Manhole (RM), not MT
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
    spans = spans or extract_text_spans(page)
    legend_y = page.rect.height - 280
    drawings = page.get_drawings()

    all_segs: list[tuple[float, float, float, float]] = []
    circles: list[tuple[float, float, float]] = []
    semis: list[tuple[float, float, float, float]] = []
    for d in drawings:
        all_segs.extend(_line_segs(d))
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


def main():
    doc = fitz.open(PDF_PATH)
    print(f"\n{'='*65}")
    print("  Rogers Network Drawing — SPIGOT TAP Extraction")
    print(f"  File: {PDF_PATH}")
    print(f"  Pages: {len(doc)} (full PDF)")
    print(f"{'='*65}\n")

    all_taps = []
    all_labels = []
    all_splices = []
    all_mid_span = []
    all_couplers = []

    for page_num in range(len(doc)):
        page = doc[page_num]
        spans = extract_text_spans(page)
        labels = find_spigot_labels(spans)
        taps = find_spigot_taps(spans, labels)
        for t in taps:
            t["page"] = page_num + 1
            t["type_source"] = "spigot_label"
            t.setdefault("shape", None)

        shape_taps = find_shape_only_taps(page, spans, taps)
        for t in shape_taps:
            t["page"] = page_num + 1

        page_taps = dedupe_taps(taps + shape_taps)
        term_marks = find_terminator_marks(page)
        n_term = attach_terminator_flags(page_taps, term_marks)

        page_splices = find_fibre_splices(page, spans, include_legend=False)
        for s in page_splices:
            s["page"] = page_num + 1
        all_splices.extend(page_splices)

        page_mid = find_mid_span_taps(page, spans, include_legend=False)
        for m in page_mid:
            m["page"] = page_num + 1
        all_mid_span.extend(page_mid)

        page_dc = find_directional_couplers(page, spans, include_legend=False)
        for c in page_dc:
            c["page"] = page_num + 1
        all_couplers.extend(page_dc)

        all_taps.extend(page_taps)
        all_labels.extend(labels)

        n_label = sum(1 for t in page_taps if t.get("type_source") == "spigot_label")
        n_shape = sum(1 for t in page_taps if t.get("type_source") == "shape")
        print(
            f"Page {page_num + 1}: {len(labels)} spigot labels, "
            f"{len(page_taps)} taps ({n_label} via n/n, {n_shape} via shape), "
            f"terminator_found={n_term}, fibre_splices={len(page_splices)}, "
            f"mid_span={len(page_mid)}, dir_couplers={len(page_dc)}"
        )

    all_taps = dedupe_taps(all_taps)

    type_counts = defaultdict(int)
    source_counts = defaultdict(int)
    value_by_type = defaultdict(list)
    n_terminators = 0
    for t in all_taps:
        type_counts[t["type"]] += 1
        source_counts[t.get("type_source", "spigot_label")] += 1
        value_by_type[t["type"]].append(t["value"])
        if t.get("terminator_found"):
            n_terminators += 1

    print(f"\n{'='*65}")
    print("  SPIGOT TAP SUMMARY")
    print(f"{'='*65}")
    print(f"\n  {'Type':<20} {'Count':>6}")
    print(f"  {'-'*26}")
    for tp in ["2-SPIGOT TAP", "4-SPIGOT TAP", "8-SPIGOT TAP"]:
        print(f"  {tp:<20} {type_counts[tp]:>6}")
    print(f"\n  Total taps: {len(all_taps)}")
    print(
        f"  Sources: n/n={source_counts['spigot_label']}  "
        f"shape={source_counts['shape']}"
    )
    print(f"  terminator_found: {n_terminators}")
    print(f"  fibre_splices (plant): {len(all_splices)}")
    if all_splices:
        for s in all_splices:
            print(
                f"    {s['type']}  page={s['page']}  "
                f"({s['x']}, {s['y']})  oval={s['in_oval']}"
            )
    else:
        print("    (none on plant — check legend via mark_page.py)")
    print(f"  mid_span_taps (plant): {len(all_mid_span)}")
    if all_mid_span:
        for m in all_mid_span:
            print(
                f"    {m['type']}  page={m['page']}  "
                f"({m['x']}, {m['y']})  style={m.get('style')}"
            )
    else:
        print("    (none on plant — check legend via mark_page.py)")
    print(f"  directional_couplers (plant): {len(all_couplers)}")
    if all_couplers:
        for c in all_couplers:
            print(
                f"    {c['type']}  page={c['page']}  "
                f"({c['x']}, {c['y']})  hatch={c.get('n_hatch')}"
            )
    else:
        print("    (none on plant — check legend via mark_page.py)")

    print(f"\n  All taps (value | type | source | term | label | page | position)")
    print(f"  {'-'*65}")
    for t in sorted(all_taps, key=lambda x: (x["page"], x["y"], x["x"])):
        label = t.get("spigot_label") or (t.get("shape") or "-")
        term = "Y" if t.get("terminator_found") else "N"
        print(
            f"  value={t['value']:<3}  {t['type']:<15}  "
            f"{t.get('type_source', '?'):<13}  "
            f"term={term}  "
            f"label={label:<8}  page={t['page']}  "
            f"({t['x']}, {t['y']})"
        )

    cables = []
    for pn in range(len(doc)):
        cables.extend(find_cables(extract_text_spans(doc[pn])))

    output = {
        "source_pdf": PDF_PATH,
        "note": (
            "Tap VALUE = number inside symbol (dB rating). "
            "Primary TYPE = nearby spigot label 2/2, 4/4, or 8/8. "
            "Fallback TYPE = enclosing PDF shape (circle/square/octagon) "
            "when n/n is missing. "
            "terminator_found = zigzag TERMINATOR symbol (legend) near the tap. "
            "fibre_splices = solid plant bowtie + legend outline FIBRE SPLICE "
            "(proposed/existing). "
            "mid_span_taps = circle containing MT (legend / plant). "
            "directional_couplers = half-hatched circle."
        ),
        "total_spigot_taps": len(all_taps),
        "tap_type_counts": dict(type_counts),
        "tap_source_counts": dict(source_counts),
        "terminator_found_count": n_terminators,
        "total_fibre_splices": len(all_splices),
        "total_mid_span_taps": len(all_mid_span),
        "total_directional_couplers": len(all_couplers),
        "taps": sorted(all_taps, key=lambda x: (x["page"], x["y"], x["x"])),
        "fibre_splices": sorted(
            all_splices, key=lambda x: (x["page"], x["y"], x["x"])
        ),
        "mid_span_taps": sorted(
            all_mid_span, key=lambda x: (x["page"], x["y"], x["x"])
        ),
        "directional_couplers": sorted(
            all_couplers, key=lambda x: (x["page"], x["y"], x["x"])
        ),
        "cables": [
            {"id": c["cable_id"], "context": c["nearby"]}
            for c in cables
        ],
    }

    with open(OUT_JSON, "w") as f:
        json.dump(output, f, indent=2)

    print(f"\nJSON saved → {OUT_JSON}")
    print("Done!")


if __name__ == "__main__":
    main()
