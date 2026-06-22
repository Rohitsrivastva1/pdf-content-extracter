"""
Georeference SPIGOT TAPs from equipment_report.json and plot on OpenStreetMap.

Uses control_points.json to map PDF (x,y) → (lat, lon) via affine transform,
then writes an interactive Folium map (network_map.html).

Usage:
    python3 plot_map.py                  # use saved control points
    python3 plot_map.py --geocode        # refresh control points via Nominatim
    python3 plot_map.py --page 1         # only taps on page 1
"""

import argparse
import json
import math
import ssl
import time
from pathlib import Path

import certifi
import fitz
import folium
import numpy as np
from geopy.geocoders import Nominatim
from skimage.transform import estimate_transform

BASE = Path(__file__).parent
PDF_PATH = Path("/Users/rohitsrivastava/Downloads/T19C991A02_CS123878 (1).pdf")
TAP_JSON = BASE / "equipment_report.json"
CONTROL_JSON = BASE / "control_points.json"
MAP_HTML = BASE / "network_map.html"
GEOJSON_OUT = BASE / "network_taps.geojson"

# Default anchors: PDF street-label position ↔ geocoded location
DEFAULT_ANCHORS = [
    ("Sandown Lane, Scarborough, Toronto, Ontario, Canada", 722, 234),
    ("Claremore Avenue, Scarborough, Toronto, Ontario, Canada", 606, 324),
    ("Highview Avenue, Scarborough, Toronto, Ontario, Canada", 542, 740),
    ("Danforth Road, Scarborough, Toronto, Ontario, Canada", 473, 1195),
    ("Kingston Road, Scarborough, Toronto, Ontario, Canada", 1500, 600),
]

TYPE_COLOR = {
    "2-SPIGOT TAP": "blue",
    "4-SPIGOT TAP": "green",
    "8-SPIGOT TAP": "red",
}


def geocode_anchors():
    ctx = ssl.create_default_context(cafile=certifi.where())
    geolocator = Nominatim(user_agent="hh-rogers-network-map-v1", ssl_context=ctx)
    points = []
    for query, pdf_x, pdf_y in DEFAULT_ANCHORS:
        time.sleep(1.1)
        loc = geolocator.geocode(query)
        if not loc:
            print(f"  Geocode failed: {query}")
            continue
        points.append({
            "name": query.split(",")[0],
            "pdf_x": pdf_x,
            "pdf_y": pdf_y,
            "lat": loc.latitude,
            "lon": loc.longitude,
            "query": query,
        })
        print(f"  {query[:40]:40} → {loc.latitude:.6f}, {loc.longitude:.6f}")
    return points


def load_control_points(geocode=False):
    if geocode or not CONTROL_JSON.exists():
        print("Geocoding control points (Nominatim / OpenStreetMap)...")
        points = geocode_anchors()
        CONTROL_JSON.write_text(json.dumps(points, indent=2))
        print(f"Saved → {CONTROL_JSON}")
    else:
        points = json.loads(CONTROL_JSON.read_text())
    return points


def build_transform(control_points):
    """Affine: PDF xy → [lon, lat]."""
    pdf_pts = np.array([[p["pdf_x"], p["pdf_y"]] for p in control_points], dtype=float)
    geo_pts = np.array([[p["lon"], p["lat"]] for p in control_points], dtype=float)
    if len(pdf_pts) < 3:
        raise ValueError("Need at least 3 control points")
    return estimate_transform("affine", pdf_pts, geo_pts)


def pdf_to_geo(tform, x, y):
    lon, lat = tform(np.array([[x, y]]))[0]
    return float(lat), float(lon)


def extract_trunk_lines(page, tform, min_width=1.2, min_len=40):
    """Extract thick PDF vector strokes and convert to map polylines."""
    lines = []
    for path in page.get_drawings():
        width = path.get("width") or 0
        if width < min_width:
            continue
        items = path.get("items") or []
        current = []
        for item in items:
            op = item[0]
            if op == "l":  # line to
                pt = item[1]
                current.append((pt.x, pt.y))
            elif op == "m":  # move to
                if len(current) >= 2:
                    lines.append(current)
                current = [(item[1].x, item[1].y)]
            elif op == "re":  # rectangle — skip
                pass
        if len(current) >= 2:
            lines.append(current)

    features = []
    for pts in lines:
        length = sum(
            math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
            for i in range(len(pts) - 1)
        )
        if length < min_len:
            continue
        coords = []
        for x, y in pts:
            lat, lon = pdf_to_geo(tform, x, y)
            coords.append([lon, lat])
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {"kind": "cable_stroke", "pdf_width": width},
        })
    return features


def taps_to_geojson(taps):
    features = []
    for tap in taps:
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [tap["lon"], tap["lat"]],
            },
            "properties": {
                "value": tap["value"],
                "type": tap["type"],
                "spigot_label": tap["spigot_label"],
                "page": tap.get("page"),
            },
        })
    return {"type": "FeatureCollection", "features": features}


def build_map(taps, line_features=None):
    center_lat = sum(t["lat"] for t in taps) / len(taps)
    center_lon = sum(t["lon"] for t in taps) / len(taps)

    m = folium.Map(
        location=[center_lat, center_lon],
        zoom_start=15,
        tiles="OpenStreetMap",
        control_scale=True,
    )

    folium.TileLayer("CartoDB positron", name="Light map").add_to(m)

    # Cable lines (thick PDF strokes)
    if line_features:
        folium.GeoJson(
            {"type": "FeatureCollection", "features": line_features},
            name="Cable lines (PDF vectors)",
            style_function=lambda _: {
                "color": "#1a1a1a",
                "weight": 3,
                "opacity": 0.7,
            },
        ).add_to(m)

    for tap in taps:
        color = TYPE_COLOR.get(tap["type"], "gray")
        folium.CircleMarker(
            location=[tap["lat"], tap["lon"]],
            radius=7,
            color=color,
            fill=True,
            fill_color=color,
            fill_opacity=0.85,
            popup=folium.Popup(
                f"<b>{tap['type']}</b><br>"
                f"Value: <b>{tap['value']} dB</b><br>"
                f"Label: {tap['spigot_label']}<br>"
                f"Page: {tap.get('page', '?')}<br>"
                f"PDF: ({tap['x']}, {tap['y']})",
                max_width=220,
            ),
            tooltip=f"{tap['type']} — {tap['value']} dB",
        ).add_to(m)

    # Control point markers
    for cp in load_control_points(geocode=False):
        folium.Marker(
            location=[cp["lat"], cp["lon"]],
            popup=f"Control: {cp['name']}",
            icon=folium.Icon(color="lightgray", icon="map-pin", prefix="fa"),
        ).add_to(m)

    folium.LayerControl().add_to(m)
    return m


def main():
    parser = argparse.ArgumentParser(description="Plot georeferenced taps on OSM")
    parser.add_argument("--geocode", action="store_true", help="Refresh control points")
    parser.add_argument("--page", type=int, default=None, help="Filter taps by page")
    parser.add_argument("--no-lines", action="store_true", help="Skip cable line extraction")
    args = parser.parse_args()

    control = load_control_points(geocode=args.geocode)
    tform = build_transform(control)

    with open(TAP_JSON) as f:
        report = json.load(f)

    taps = report["taps"]
    if args.page:
        taps = [t for t in taps if t.get("page") == args.page]

    print(f"\nGeoreferencing {len(taps)} taps...")
    for tap in taps:
        lat, lon = pdf_to_geo(tform, tap["x"], tap["y"])
        tap["lat"] = round(lat, 7)
        tap["lon"] = round(lon, 7)

    line_features = []
    if not args.no_lines and PDF_PATH.exists():
        print("Extracting cable lines from PDF page 1...")
        doc = fitz.open(PDF_PATH)
        line_features = extract_trunk_lines(doc[0], tform)
        doc.close()
        print(f"  {len(line_features)} line segments")

    geojson = taps_to_geojson(taps)
    if line_features:
        geojson["features"].extend(line_features)
    GEOJSON_OUT.write_text(json.dumps(geojson, indent=2))
    print(f"GeoJSON → {GEOJSON_OUT}")

    m = build_map(taps, line_features)
    m.save(str(MAP_HTML))
    print(f"Map → {MAP_HTML}")
    print("\nOpen network_map.html in your browser.")
    print("Legend: green=4-SPIGOT  red=8-SPIGOT  gray pins=control points")


if __name__ == "__main__":
    main()
