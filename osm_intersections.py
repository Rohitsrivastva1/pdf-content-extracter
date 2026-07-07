"""Fetch named-street intersection coordinates from OpenStreetMap (Overpass)."""

from __future__ import annotations

import json
import ssl
import urllib.request
from collections import defaultdict
from itertools import combinations

import certifi

STREET_NAMES = (
    "Kingston Road",
    "Cliffside Drive",
    "Sandown Lane",
    "Highview Avenue",
    "Claremore Avenue",
    "Danforth Road",
    "Danforth Avenue",
    "Aylesford Drive",
)

# Birchcliffe–Cliffside plan area
DEFAULT_BBOX = "43.695,-79.275,43.720,-79.235"


def _seg_intersect(a1, a2, b1, b2):
    x1, y1 = a1
    x2, y2 = a2
    x3, y3 = b1
    x4, y4 = b2
    den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(den) < 1e-12:
        return None
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
    u = -((x1 - x2) * (y1 - y3) - (y1 - y2) * (x1 - x3)) / den
    if 0 <= t <= 1 and 0 <= u <= 1:
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))
    return None


def fetch_street_segments(bbox: str = DEFAULT_BBOX) -> dict[str, list[list[tuple[float, float]]]]:
    """Return {street_name: [ [(lon, lat), ...], ... ]} from OSM."""
    names_re = "|".join(STREET_NAMES)
    query = f"""
[out:json][timeout:25];
(
  way["highway"]["name"~"^({names_re})$",i]({bbox});
);
out geom;
"""
    ctx = ssl.create_default_context(cafile=certifi.where())
    req = urllib.request.Request(
        "https://overpass-api.de/api/interpreter",
        data=query.encode(),
        headers={"User-Agent": "hh-telecom-gis/1.0"},
    )
    with urllib.request.urlopen(req, context=ctx, timeout=60) as resp:
        data = json.loads(resp.read())

    segments: dict[str, list[list[tuple[float, float]]]] = defaultdict(list)
    for el in data.get("elements", []):
        if el.get("type") != "way":
            continue
        name = el.get("tags", {}).get("name", "").title()
        coords = [(n["lon"], n["lat"]) for n in el.get("geometry", [])]
        if len(coords) >= 2:
            segments[name].append(coords)
    return dict(segments)


def find_intersections(
    segments: dict[str, list[list[tuple[float, float]]]] | None = None,
    dedupe_tol: float = 0.00015,
) -> list[dict]:
    """Return sorted list of {name, streets, lat, lon}."""
    if segments is None:
        segments = fetch_street_segments()

    raw: list[tuple[str, str, float, float]] = []
    for n1, n2 in combinations(sorted(segments), 2):
        for s1 in segments[n1]:
            for s2 in segments[n2]:
                for i in range(len(s1) - 1):
                    for j in range(len(s2) - 1):
                        pt = _seg_intersect(s1[i], s1[i + 1], s2[j], s2[j + 1])
                        if pt:
                            raw.append((n1, n2, pt[1], pt[0]))

    out: list[dict] = []
    for n1, n2, lat, lon in raw:
        if any(
            abs(lat - p["lat"]) < dedupe_tol and abs(lon - p["lon"]) < dedupe_tol
            for p in out
        ):
            continue
        out.append({
            "name": f"{n1} × {n2}",
            "streets": [n1, n2],
            "lat": lat,
            "lon": lon,
        })
    return sorted(out, key=lambda p: (-p["lat"], p["lon"]))
