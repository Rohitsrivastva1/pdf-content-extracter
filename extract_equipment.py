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

PDF_PATH = "/Users/rohitsrivastava/Downloads/T19C991A02_CS123878 (1).pdf"
OUT_JSON = "/Users/rohitsrivastava/Desktop/hh/equipment_report.json"

# Tap value text inside the square symbol (PDF font size)
TAP_VALUE_SIZE_MIN = 0.17
TAP_VALUE_SIZE_MAX = 0.20

# Max distance (PDF points) from tap value to spigot label circle
SPIGOT_MAX_DIST = 70

TYPE_FROM_LABEL = {
    "2/2": "2-SPIGOT TAP",
    "4/4": "4-SPIGOT TAP",
    "8/8": "8-SPIGOT TAP",
    "7/8": "8-SPIGOT TAP",   # PDF often renders 8/8 as 7/8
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


def find_spigot_taps(spans, spigot_labels):
    """
    Find tap VALUE numbers inside square symbols, paired with nearest spigot label.
    """
    taps = []

    for s in spans:
        t = s["text"]
        if not re.match(r"^\d{1,2}$", t):
            continue
        val = int(t)
        if val < 2 or val > 30:
            continue
        if not (TAP_VALUE_SIZE_MIN <= s["size"] <= TAP_VALUE_SIZE_MAX):
            continue

        best = None
        best_dist = SPIGOT_MAX_DIST
        for lbl in spigot_labels:
            d = math.hypot(s["x"] - lbl["x"], s["y"] - lbl["y"])
            if d < best_dist:
                best_dist = d
                best = lbl

        if not best:
            continue

        taps.append({
            "value": val,
            "type": best["type"],
            "spigot_label": best["label"],
            "x": round(s["x"], 1),
            "y": round(s["y"], 1),
            "label_dist_px": round(best_dist, 1),
        })

    return taps


def dedupe_taps(taps):
    seen = set()
    out = []
    for t in taps:
        key = (round(t["x"]), round(t["y"]))
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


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
        taps = find_spigot_taps(spans, labels)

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
            "Tap TYPE = from nearby circle label 2/2, 4/4, or 8/8."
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
