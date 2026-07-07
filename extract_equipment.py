"""
Rogers Telecom Network Drawing — SPIGOT TAP Extractor

CORRECT tap symbols (per drawing legend):
  - Small SQUARE with a number inside  → tap VALUE (e.g. 11, 14, 15, 20 dB)
  - Small CIRCLE nearby labelled 2/2, 4/4, or 8/8  → tap TYPE
      2/2  → 2-SPIGOT TAP
      4/4  → 4-SPIGOT TAP
      8/8  → 8-SPIGOT TAP

NOT taps: large data tables with many decimal dB readings (those are amps/nodes).
"""

import fitz
import re
import json
import math
from collections import defaultdict
from pathlib import Path

PDF_PATH = "/Users/rohitsrivastava/Downloads/T19C991A02_CS123878 (1).pdf"
OUT_JSON = "/Users/rohitsrivastava/Desktop/hh/equipment_report.json"

# Tap value text inside the square symbol (PDF font size)
TAP_VALUE_SIZE_MIN = 0.17
TAP_VALUE_SIZE_MAX = 0.20

# Max distance (PDF points) from tap value to spigot label circle
SPIGOT_MAX_DIST = 70
# Merge duplicate detections closer than this (PDF points)
DEDUPE_MIN_DIST = 15
# Same value within this distance → keep best pairing only
DEDUPE_SAME_VALUE_DIST = 28
# Group nearby labels/values before pairing (dense junctions)
CLUSTER_RADIUS = 85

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


def pair_one_to_one(candidates, labels, max_dist=SPIGOT_MAX_DIST, page_num=None, model=None):
    """
    One-to-one assignment per cluster.
    Ambiguous labels (multiple nearby values) are resolved first using YOLO
    when a model is available, otherwise pairing_cost heuristics.
    """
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

        if len(opts) > 1 and model is not None and page_num is not None:
            best = _yolo_pick(opts, labels[li], page_num, model)
            if best is not None:
                vi, dist = best
                used_values.add(vi)
                matches.append((vi, li, dist))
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


def _yolo_pick(options, label, page_num, model):
    """Pick candidate with highest YOLO tap confidence."""
    best_vi = None
    best_conf = 0.0
    best_dist = 0.0

    for vi, cand, d in options:
        tap = {
            "value": cand["value"],
            "x": cand["x"],
            "y": cand["y"],
            "spigot_label": label["label"],
            "page": page_num,
        }
        conf = _yolo_tap_confidence(tap, model)
        if conf > best_conf:
            best_conf = conf
            best_vi = vi
            best_dist = d

    if best_conf >= 0.5:
        return best_vi, best_dist
    return None


def _yolo_tap_confidence(tap, model):
    """Return YOLO confidence for tap_4spigot / tap_8spigot on annotated crop."""
    import tempfile
    from pathlib import Path

    from label_utils import (
        CROP_DIR,
        PDF_PATH,
        ZOOM,
        crop_rect_for_tap,
        find_label_center,
        get_spans,
        tap_crop_name,
    )

    existing = CROP_DIR / tap_crop_name(tap)
    if existing.exists():
        crop_path = existing
    else:
        doc = fitz.open(PDF_PATH)
        page = doc[tap["page"] - 1]
        spans = get_spans(page)
        cx, cy = tap["x"], tap["y"]
        shape = page.new_shape()
        shape.draw_circle((cx, cy), 14)
        shape.finish(color=(0.9, 0.1, 0.1), width=2.0)
        lbl_pos = find_label_center(spans, tap["spigot_label"], cx, cy)
        if lbl_pos:
            shape.draw_circle(lbl_pos, 12)
            shape.finish(color=(0.1, 0.7, 0.2), width=1.5)
        shape.commit()
        rect = crop_rect_for_tap(tap, page.rect)
        pix = page.get_pixmap(matrix=fitz.Matrix(ZOOM, ZOOM), clip=rect, colorspace=fitz.csRGB)
        crop_path = Path(tempfile.gettempdir()) / f"yolo_{tap_crop_name(tap)}"
        pix.save(str(crop_path))
        doc.close()

    results = model.predict(str(crop_path), conf=0.4, verbose=False)
    best = 0.0
    for result in results:
        if result.boxes is None:
            continue
        for box in result.boxes:
            if int(box.cls) in (0, 1):
                best = max(best, float(box.conf))
    return best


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


def find_spigot_taps(spans, spigot_labels, page_num=None, model=None):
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
        matches = pair_one_to_one(
            sub_candidates, sub_labels, page_num=page_num, model=model
        )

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


def dedupe_taps(taps):
    """Drop near-duplicate taps; keep the tightest label pairing."""
    kept = []
    for t in sorted(taps, key=lambda item: item["label_dist_px"]):
        reject = False
        for k in kept:
            dist = math.hypot(t["x"] - k["x"], t["y"] - k["y"])
            if dist < DEDUPE_MIN_DIST:
                reject = True
                break
            if t["value"] == k["value"] and dist < DEDUPE_SAME_VALUE_DIST:
                reject = True
                break
        if not reject:
            kept.append(t)
    return kept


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


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Extract SPIGOT TAPs from PDF")
    parser.add_argument(
        "--yolo",
        action="store_true",
        help="use YOLO to resolve ambiguous value/label pairs in clusters",
    )
    args = parser.parse_args()

    model = None
    if args.yolo:
        model_path = Path(__file__).resolve().parent / "runs/detect/runs/tap_detector/weights/best.pt"
        if model_path.exists():
            from ultralytics import YOLO

            model = YOLO(str(model_path))
            print("YOLO disambiguation: ON")
        else:
            print(f"YOLO model not found at {model_path}, using heuristics only")

    doc = fitz.open(PDF_PATH)
    print(f"\n{'='*65}")
    print("  Rogers Network Drawing — SPIGOT TAP Extraction")
    print(f"  File: T19C991A02_CS123878 (1).pdf")
    print(f"{'='*65}\n")

    all_taps = []
    all_labels = []

    for page_num in range(min(3, len(doc))):
        page = doc[page_num]
        spans = extract_text_spans(page)
        labels = find_spigot_labels(spans)
        taps = find_spigot_taps(spans, labels, page_num=page_num + 1, model=model)

        for t in taps:
            t["page"] = page_num + 1
        all_taps.extend(taps)
        all_labels.extend(labels)

        print(f"Page {page_num + 1}: {len(labels)} spigot labels, {len(taps)} taps detected")

    all_taps = dedupe_taps(all_taps)

    type_counts = defaultdict(int)
    value_by_type = defaultdict(list)
    for t in all_taps:
        type_counts[t["type"]] += 1
        value_by_type[t["type"]].append(t["value"])

    print(f"\n{'='*65}")
    print("  SPIGOT TAP SUMMARY")
    print(f"{'='*65}")
    print(f"\n  {'Type':<20} {'Count':>6}")
    print(f"  {'-'*26}")
    for tp in ["2-SPIGOT TAP", "4-SPIGOT TAP", "8-SPIGOT TAP"]:
        print(f"  {tp:<20} {type_counts[tp]:>6}")
    print(f"\n  Total taps: {len(all_taps)}")

    print(f"\n  All taps (value | type | spigot label | page | position)")
    print(f"  {'-'*65}")
    for t in sorted(all_taps, key=lambda x: (x["page"], x["y"], x["x"])):
        print(
            f"  value={t['value']:<3}  {t['type']:<15}  "
            f"label={t['spigot_label']:<4}  page={t['page']}  "
            f"({t['x']}, {t['y']})"
        )

    cables = []
    for pn in range(len(doc)):
        cables.extend(find_cables(extract_text_spans(doc[pn])))

    output = {
        "source_pdf": PDF_PATH,
        "note": (
            "Tap VALUE = number inside square symbol (dB rating). "
            "Tap TYPE = from nearby circle label 2/2, 4/4, or 8/8. "
            "Pairing = one-to-one matching within spatial clusters."
        ),
        "total_spigot_taps": len(all_taps),
        "tap_type_counts": dict(type_counts),
        "taps": sorted(all_taps, key=lambda x: (x["page"], x["y"], x["x"])),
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
