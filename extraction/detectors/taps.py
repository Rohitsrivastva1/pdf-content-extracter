"""Spigot tap detection: n/n pairing and shape fallback."""

from __future__ import annotations

import math
import re
from collections import defaultdict

from extraction.constants import (
    CLUSTER_RADIUS,
    DEDUPE_SAME_POINT,
    DEDUPE_SAME_VALUE_DIST,
    SHAPE_CENTER_MAX_DIST,
    SHAPE_SKIP_IF_NEAR,
    SPIGOT_BACKFILL_DIST,
    SPIGOT_MAX_DIST,
    TAP_VALUE_SIZE_MAX,
    TAP_VALUE_SIZE_MIN,
    TYPE_FROM_LABEL,
    TYPE_FROM_SHAPE,
)

def _is_spigot_digit_span(span: dict) -> bool:
    """Single- or two-digit span that can form an n/n spigot label."""
    t = (span.get("text") or "").strip()
    return bool(re.fullmatch(r"\d{1,2}", t))


def find_spigot_labels(spans):
    """
    Find spigot n/n labels near taps.

    Accepts every key in TYPE_FROM_LABEL (not only equal pairs like 4/4):
    1/4, 2/4, 3/4, 5/8, 6/8, 7/8, etc. Rotated plant text often has
    overlapping bboxes, so small negative gaps are allowed.
    Returns list of dicts: {label, type, x, y}
    """
    labels = []
    seen = set()
    allowed = TYPE_FROM_LABEL

    for slash in spans:
        if slash["text"] != "/":
            continue

        candidates = []

        # Horizontal / diagonal: 4 / 4  or  1 / 4  or  6 / 8
        # Require two distinct digit spans — the same glyph overlapping "/"
        # must not self-pair into a phantom n/n (e.g. real 2/4 → false 2/2).
        for left in spans:
            if not _is_spigot_digit_span(left) or left is slash:
                continue
            if abs(left["y"] - slash["y"]) > 6:
                continue
            gap = slash["bbox"][0] - left["bbox"][2]
            if gap < -8 or gap > 14:
                continue
            for right in spans:
                if not _is_spigot_digit_span(right) or right is slash or right is left:
                    continue
                if abs(right["y"] - slash["y"]) > 6:
                    continue
                gap2 = right["bbox"][0] - slash["bbox"][2]
                if gap2 < -8 or gap2 > 14:
                    continue
                raw = f"{left['text']}/{right['text']}"
                if raw not in allowed:
                    continue
                candidates.append((raw, (left["x"] + right["x"]) / 2, slash["y"]))

        # Vertical / steep diagonal: 4 over 4
        for above in spans:
            if not _is_spigot_digit_span(above) or above is slash:
                continue
            if abs(above["x"] - slash["x"]) > 6:
                continue
            gap = slash["y"] - above["y"]
            if gap < -8 or gap > 14:
                continue
            for below in spans:
                if not _is_spigot_digit_span(below) or below is slash or below is above:
                    continue
                if abs(below["x"] - slash["x"]) > 6:
                    continue
                gap2 = below["y"] - slash["y"]
                if gap2 < -8 or gap2 > 14:
                    continue
                raw = f"{above['text']}/{below['text']}"
                if raw not in allowed:
                    continue
                candidates.append((raw, slash["x"], slash["y"]))

        for raw, fx, fy in candidates:
            key = (raw, round(fx), round(fy))
            if key in seen:
                continue
            seen.add(key)
            labels.append({
                "label": raw,
                "type": allowed[raw],
                "x": fx,
                "y": fy,
            })

    return labels


# Shape-inferred type → which n/n strings are compatible for backfill.
_LABELS_FOR_TYPE = {
    "2-SPIGOT TAP": {"2/2", "1/2"},
    "4-SPIGOT TAP": {"4/4", "1/4", "2/4", "3/4"},
    "8-SPIGOT TAP": {
        "8/8", "1/8", "2/8", "3/8", "4/8", "5/8", "6/8", "7/8",
    },
}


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


def _nearest_compatible_label(
    labels: list[dict],
    x: float,
    y: float,
    tap_type: str,
    max_dist: float,
) -> tuple[dict, float] | None:
    """Closest n/n whose mapped type matches the shape-inferred tap type."""
    want = _LABELS_FOR_TYPE.get(tap_type)
    if not want:
        return None
    best: tuple[dict, float] | None = None
    for lbl in labels:
        if lbl["label"] not in want:
            continue
        d = math.hypot(x - lbl["x"], y - lbl["y"])
        if d > max_dist:
            continue
        if best is None or d < best[1]:
            best = (lbl, d)
    return best


def find_shape_only_taps(page, spans, existing_taps, spigot_labels=None):
    """
    Recover taps that have a value + legend shape but no 1:1 n/n pair.

    When a compatible n/n sits nearby (often shared by a dual-cable drop),
    attach it as spigot_label while keeping type_source=shape.
    """
    candidates = find_tap_value_candidates(spans)
    if not candidates:
        return []

    labels = spigot_labels if spigot_labels is not None else find_spigot_labels(spans)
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
        tap_type = TYPE_FROM_SHAPE[shape]
        spigot_label = None
        label_dist = 0.0
        hit = _nearest_compatible_label(
            labels, cand["x"], cand["y"], tap_type, SPIGOT_BACKFILL_DIST
        )
        if hit is not None:
            spigot_label = hit[0]["label"]
            label_dist = round(hit[1], 1)
        recovered.append({
            "value": cand["value"],
            "type": tap_type,
            "spigot_label": spigot_label,
            "shape": shape,
            "type_source": "shape",
            "x": round(cand["x"], 1),
            "y": round(cand["y"], 1),
            "label_dist_px": label_dist,
        })
    return recovered

