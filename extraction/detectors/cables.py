"""Cable ID text extraction from drawing spans."""

from __future__ import annotations

import re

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

