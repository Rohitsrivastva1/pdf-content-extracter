"""
Click PDF intersections on the plan view to calibrate control_points.json.

Pairs each click with OSM intersection GPS (or manual entry). Run after
`python3 mark_page.py 1` so page_overviews/page1_taps.png exists.

Usage:
    python3 calibrate_control_points.py
    python3 calibrate_control_points.py --list          # show OSM intersections
    python3 calibrate_control_points.py --auto          # grid-search PDF positions
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import cv2
import fitz

from georeference import (
    compute_affine_transform,
    pdf_to_gps,
    save_control_points,
    validate_transform,
)
from label_utils import PDF_PATH
from osm_intersections import find_intersections
from shared.paths import get_paths

BASE = Path(__file__).resolve().parent
_paths = get_paths()
CONTROL_JSON = _paths.control_points
ACCURACY_JSON = _paths.output / "georef_accuracy.json"
PAGE_ZOOM = 2.0
MAP_BBOX = (120, 120, 2150, 1320)

# Default OSM intersection GPS (Birchcliffe–Cliffside)
DEFAULT_OSM = [
    {
        "name": "Margate Cres × Cliffside Dr",
        "lat": 43.703775,
        "lon": -79.250197,
        # Visual junction on plan (old 1320,540 was ~1 lot west of Margate)
        "pdf_x": 1420.0,
        "pdf_y": 470.0,
    },
    {
        "name": "Margate Cres cul-de-sac tip",
        "lat": 43.703242,
        "lon": -79.250361,
        "pdf_x": 1404.0,
        "pdf_y": 655.0,
    },
    {
        "name": "Kingston Rd × Cliffside Dr",
        "lat": 43.703942,
        "lon": -79.252669,
        "pdf_x": 885.0,
        "pdf_y": 430.0,
    },
    {
        "name": "Kingston Rd × Highview Ave",
        "lat": 43.703208,
        "lon": -79.253378,
        "pdf_x": 695.0,
        "pdf_y": 650.0,
    },
    {
        "name": "Claremore Ave × Sandown Lane",
        "lat": 43.704156,
        "lon": -79.253421,
        "pdf_x": 725.0,
        "pdf_y": 365.0,
    },
]


def render_page(page_num: int = 1) -> tuple[object, float]:
    pdf = get_paths().pdf
    with fitz.open(pdf) as doc:
        page = doc[page_num - 1]
        mat = fitz.Matrix(PAGE_ZOOM, PAGE_ZOOM)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
        img = cv2.cvtColor(
            __import__("numpy").frombuffer(pix.samples, dtype="uint8").reshape(
                pix.height, pix.width, pix.n
            ),
            cv2.COLOR_RGB2BGR,
        )
    return img, PAGE_ZOOM


def auto_fit_intersections(
    osm_points: list[dict],
    tap_anchor: tuple[float, float, float, float] | None = None,
) -> list[dict]:
    """
    Grid-search PDF positions for Margate×Cliffside and Kingston×Cliffside
    while holding other intersections fixed. Optional tap anchor:
    (pdf_x, pdf_y, target_lat, target_lon).
    """
    fixed = {p["name"]: p for p in osm_points}
    best = None
    # Search near the visual Margate junction (NOT the old west-of-street seed).
    for mx in range(1380, 1460, 5):
        for my in range(440, 500, 5):
            for kx in range(860, 960, 10):
                for ky in range(400, 480, 10):
                    pts = []
                    for p in osm_points:
                        name = p["name"]
                        pdf_x, pdf_y = p["pdf_x"], p["pdf_y"]
                        if name == "Margate Cres × Cliffside Dr":
                            pdf_x, pdf_y = mx, my
                        elif name == "Kingston Rd × Cliffside Dr":
                            pdf_x, pdf_y = kx, ky
                        pts.append({
                            "name": name,
                            "pdf_x": pdf_x,
                            "pdf_y": pdf_y,
                            "lat": p["lat"],
                            "lon": p["lon"],
                        })
                    tform = compute_affine_transform(pts)
                    acc = validate_transform(pts, tform)
                    score = acc["mean_error_m"]
                    if tap_anchor:
                        ax, ay, tlat, tlon = tap_anchor
                        lat, lon = pdf_to_gps(tform, ax, ay)
                        dlat = (lat - tlat) * 111_320
                        dlon = (lon - tlon) * 111_320 * math.cos(math.radians(tlat))
                        score += 2 * math.hypot(dlat, dlon)
                    if best is None or score < best[0]:
                        best = (score, mx, my, kx, ky, acc["mean_error_m"])
    assert best is not None
    _, mx, my, kx, ky, mean_m = best
    out = []
    for p in osm_points:
        pdf_x, pdf_y = p["pdf_x"], p["pdf_y"]
        if p["name"] == "Margate Cres × Cliffside Dr":
            pdf_x, pdf_y = mx, my
        elif p["name"] == "Kingston Rd × Cliffside Dr":
            pdf_x, pdf_y = kx, ky
        out.append({
            "name": p["name"],
            "pdf": {"x": pdf_x, "y": pdf_y},
            "gps": {"lat": p["lat"], "lng": p["lon"]},
            "source": "osm_intersection_auto",
        })
    print(f"Auto-fit mean error: {mean_m:.1f} m")
    print(f"  Margate×Cliffside PDF ({mx}, {my})")
    print(f"  Kingston×Cliffside PDF ({kx}, {ky})")
    return out


def interactive_calibrate(page_num: int = 1) -> list[dict]:
    """Click each intersection on the rendered page; order follows OSM list."""
    try:
        intersections = find_intersections()
    except Exception as exc:
        print(f"OSM fetch failed ({exc}); using defaults.")
        intersections = [
            {"name": p["name"], "lat": p["lat"], "lon": p["lon"]}
            for p in DEFAULT_OSM
        ]

    img, zoom = render_page(page_num)
    clicks: list[tuple[float, float]] = []
    names = [p["name"] for p in intersections[:6]]

    def on_mouse(event, x, y, _flags, _param):
        if event != cv2.EVENT_LBUTTONDOWN:
            return
        clicks.append((x / zoom, y / zoom))
        cv2.circle(img, (x, y), 8, (0, 0, 255), 2)
        cv2.imshow("calibrate", img)

    print("Click intersections on the plan (in listed order):")
    for i, name in enumerate(names, 1):
        print(f"  {i}. {name}")
    print("Press Q when done (need ≥3 clicks).")

    cv2.namedWindow("calibrate", cv2.WINDOW_NORMAL)
    cv2.setMouseCallback("calibrate", on_mouse)
    cv2.imshow("calibrate", img)
    while True:
        if cv2.waitKey(50) & 0xFF == ord("q"):
            break
    cv2.destroyAllWindows()

    if len(clicks) < 3:
        raise SystemExit("Need at least 3 clicks.")

    out = []
    for click, meta in zip(clicks, intersections):
        out.append({
            "name": meta["name"],
            "pdf": {"x": round(click[0], 1), "y": round(click[1], 1)},
            "gps": {"lat": meta["lat"], "lng": meta["lon"]},
            "source": "manual_click",
        })
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Calibrate PDF↔GPS control points")
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--list", action="store_true", help="List OSM intersections")
    parser.add_argument("--auto", action="store_true", help="Auto-fit PDF positions")
    parser.add_argument(
        "--tap-anchor",
        nargs=4,
        type=float,
        metavar=("PDF_X", "PDF_Y", "LAT", "LON"),
        help="Optional tap position anchor for auto-fit",
    )
    args = parser.parse_args()

    if args.list:
        for p in find_intersections():
            print(f"{p['name']}: {p['lat']:.6f}, {p['lon']:.6f}")
        return 0

    if args.auto:
        # Default: tap 20 near OSM Margate cul-de-sac tip
        anchor = tuple(args.tap_anchor) if args.tap_anchor else (1378, 648, 43.703242, -79.250361)
        points = auto_fit_intersections(DEFAULT_OSM, anchor)
    else:
        points = interactive_calibrate(args.page)

    save_control_points(points, CONTROL_JSON)
    loaded = [
        {
            "name": p["name"],
            "pdf_x": p["pdf"]["x"],
            "pdf_y": p["pdf"]["y"],
            "lat": p["gps"]["lat"],
            "lon": p["gps"]["lng"],
        }
        for p in json.loads(CONTROL_JSON.read_text())
    ]
    tform = compute_affine_transform(loaded)
    acc = validate_transform(loaded, tform)
    ACCURACY_JSON.parent.mkdir(parents=True, exist_ok=True)
    ACCURACY_JSON.write_text(json.dumps(acc, indent=2) + "\n")

    print(f"\nSaved {len(points)} points → {CONTROL_JSON}")
    print(f"Mean error: {acc['mean_error_m']} m  |  Max: {acc['max_error_m']} m")
    if acc["warning"]:
        print(f"⚠️  {acc['warning_message']}")
    else:
        print("✓ Within tolerance")
    print("\nNext:")
    print("  python3 georeference.py enrich")
    print("  python3 plot_map.py --page 1")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
