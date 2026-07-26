"""Tunable extraction thresholds and type maps for plant drawings."""

from __future__ import annotations

# Tap value text inside the square symbol (PDF font size).
# Real tap values cluster ~0.177; ~0.199 are usually other labels (poles, ports).
TAP_VALUE_SIZE_MIN = 0.17
TAP_VALUE_SIZE_MAX = 0.185

# Max distance (PDF points) from tap value to spigot label circle
SPIGOT_MAX_DIST = 55
# Shape-only taps may still inherit a nearby compatible n/n (shared drop).
SPIGOT_BACKFILL_DIST = 80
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
