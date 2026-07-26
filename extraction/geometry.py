"""Shared PDF vector drawing geometry helpers."""

from __future__ import annotations

import math


def line_segs(drawing) -> list[tuple[float, float, float, float]]:
    segs = []
    for it in drawing.get("items") or []:
        if it[0] == "l":
            p1, p2 = it[1], it[2]
            segs.append((p1.x, p1.y, p2.x, p2.y))
    return segs


def seg_len(s) -> float:
    return math.hypot(s[2] - s[0], s[3] - s[1])


def seg_dir(s) -> float:
    return math.atan2(s[3] - s[1], s[2] - s[0])


def ang_diff(a: float, b: float) -> float:
    d = abs(a - b) % math.pi
    return min(d, math.pi - d)


def seg_mid(s) -> tuple[float, float]:
    return ((s[0] + s[2]) / 2, (s[1] + s[3]) / 2)
