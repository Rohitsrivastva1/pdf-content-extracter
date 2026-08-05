"""
Equipment-agnostic georeferencing engine.

Converts PDF (x, y) coordinates to GPS (lat, lng) using affine control points.
Independent of equipment type — reusable for taps, nodes, poles, amplifiers, etc.

Usage:
    python3 georeference.py validate
    python3 georeference.py enrich
    python3 georeference.py enrich --report equipment_report.json
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from skimage.transform import estimate_transform

BASE = Path(__file__).resolve().parent

def _default_paths():
    from shared.paths import get_paths
    return get_paths()

CONTROL_JSON = BASE / "control_points.json"
REPORT_JSON = BASE / "equipment_report.json"
ACCURACY_JSON = BASE / "output" / "georef_accuracy.json"

METERS_PER_DEG_LAT = 111_320.0


def load_control_points(path: Path | str = CONTROL_JSON) -> list[dict]:
    """Load control points; supports legacy and nested pdf/gps schemas."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Control points not found: {path}")
    raw = json.loads(path.read_text())
    return [normalize_control_point(p) for p in raw]


def normalize_control_point(point: dict) -> dict:
    """Normalize to flat pdf_x, pdf_y, lat, lon."""
    if "pdf" in point and "gps" in point:
        gps = point["gps"]
        return {
            "name": point.get("name", ""),
            "pdf_x": float(point["pdf"]["x"]),
            "pdf_y": float(point["pdf"]["y"]),
            "lat": float(gps["lat"]),
            "lon": float(gps.get("lng", gps.get("lon"))),
            "query": point.get("query", ""),
        }
    return {
        "name": point.get("name", ""),
        "pdf_x": float(point["pdf_x"]),
        "pdf_y": float(point["pdf_y"]),
        "lat": float(point["lat"]),
        "lon": float(point.get("lon", point.get("lng"))),
        "query": point.get("query", ""),
    }


def save_control_points(points: list[dict], path: Path | str = CONTROL_JSON) -> None:
    """Save control points in canonical nested schema."""
    path = Path(path)
    out = []
    for p in points:
        norm = normalize_control_point(p)
        out.append({
            "name": norm["name"],
            "pdf": {"x": norm["pdf_x"], "y": norm["pdf_y"]},
            "gps": {"lat": norm["lat"], "lng": norm["lon"]},
            **({"query": norm["query"]} if norm.get("query") else {}),
        })
    path.write_text(json.dumps(out, indent=2) + "\n")


def compute_affine_transform(control_points: list[dict], kind: str = "affine"):
    """
    Compute transform: PDF (x,y) → geographic [lon, lat].
    Default affine (stable). Use projective only with 8+ verified points.
    """
    if len(control_points) < 3:
        raise ValueError(f"Need at least 3 control points, got {len(control_points)}")
    pdf_pts = np.array(
        [[p["pdf_x"], p["pdf_y"]] for p in control_points], dtype=float
    )
    geo_pts = np.array(
        [[p["lon"], p["lat"]] for p in control_points], dtype=float
    )
    return estimate_transform(kind, pdf_pts, geo_pts)


def pdf_to_gps(tform, x: float, y: float) -> tuple[float, float]:
    """Convert PDF point to (latitude, longitude)."""
    lon, lat = tform(np.array([[float(x), float(y)]]))[0]
    return float(lat), float(lon)


def gps_to_pdf(tform, lat: float, lon: float) -> tuple[float, float]:
    """Inverse: GPS → PDF coordinates."""
    mat = np.array(tform.params, dtype=float)
    if mat.shape == (2, 3):
        mat = np.vstack([mat, [0.0, 0.0, 1.0]])
    inv_mat = np.linalg.inv(mat)
    geo_h = np.array([float(lon), float(lat), 1.0])
    pdf_h = inv_mat @ geo_h
    return float(pdf_h[0] / pdf_h[2]), float(pdf_h[1] / pdf_h[2])


def _meters_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine distance in meters."""
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlon / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def validate_transform(
    control_points: list[dict],
    tform,
    warn_threshold_m: float = 5.0,
) -> dict:
    """
    Compute georeferencing accuracy at control points.
    Returns max/mean/RMSE error in meters and per-point breakdown.
    """
    per_point = []
    errors = []
    for p in control_points:
        pred_lat, pred_lon = pdf_to_gps(tform, p["pdf_x"], p["pdf_y"])
        err_m = _meters_between(p["lat"], p["lon"], pred_lat, pred_lon)
        errors.append(err_m)
        per_point.append({
            "name": p["name"],
            "pdf": {"x": p["pdf_x"], "y": p["pdf_y"]},
            "gps_expected": {"lat": p["lat"], "lng": p["lon"]},
            "gps_predicted": {"lat": round(pred_lat, 7), "lng": round(pred_lon, 7)},
            "error_m": round(err_m, 2),
        })

    mean_err = float(np.mean(errors))
    rmse = float(math.sqrt(np.mean([e ** 2 for e in errors])))
    report = {
        "control_point_count": len(control_points),
        "max_error_m": round(max(errors), 2),
        "mean_error_m": round(mean_err, 2),
        "rmse_m": round(rmse, 2),
        "warning": mean_err > warn_threshold_m,
        "warning_message": (
            "Control points require recalibration."
            if mean_err > warn_threshold_m
            else None
        ),
        "per_point": per_point,
    }
    return report


def _spigot_subtype(tap_type: str) -> str:
    if "8" in tap_type:
        return "8-SPIGOT"
    if "2" in tap_type:
        return "2-SPIGOT"
    return "4-SPIGOT"


def _extraction_confidence(tap: dict) -> float:
    dist = float(tap.get("label_dist_px", 30))
    return round(max(0.5, min(1.0, 1.0 - dist / 80.0)), 3)


def _equipment_id(equipment_type: str, page: int, x: float, y: float, idx: int) -> str:
    prefix = equipment_type.split()[0][:4].upper()
    return f"{prefix}_{idx:03d}_P{page}_{round(x)}_{round(y)}"


def _attach_crop(
    record: dict,
    kind: str,
    page: int,
    x: float,
    y: float,
    *,
    page_obj=None,
    prefer_tap_crop: bool = False,
    tap_value: int | None = None,
    annotate: bool = True,
) -> dict:
    """
    Attach crop_image / crop_filename to a record.
    Prefer existing tap_crops for taps; otherwise render into equipment_crops/.
    Non-tap crops get review marks (circle + tag) when annotate=True.
    """
    from label_utils import (
        equipment_crop_name,
        refresh_paths,
        render_annotated_equipment_crop,
        render_point_crop,
        tap_crop_name,
    )
    from shared.paths import get_paths

    get_paths.cache_clear()
    refresh_paths()
    paths = get_paths()
    pdf_path = paths.pdf
    tap_dir = paths.tap_crops
    eq_dir = paths.equipment_crops
    tap_dir.mkdir(parents=True, exist_ok=True)
    eq_dir.mkdir(parents=True, exist_ok=True)

    # Reuse or create tap crop when available
    if prefer_tap_crop and tap_value is not None:
        tap_name = tap_crop_name({
            "value": tap_value,
            "page": page,
            "x": x,
            "y": y,
        })
        tap_path = tap_dir / tap_name
        if not tap_path.exists():
            import fitz

            with fitz.open(pdf_path) as doc:
                if page_obj is not None:
                    render_point_crop(page_obj, x, y, tap_path)
                else:
                    render_point_crop(doc[page - 1], x, y, tap_path)
        if tap_path.exists():
            record["crop_filename"] = tap_name
            record["crop_image"] = f"tap_crops/{tap_name}"
            return record

    name = equipment_crop_name(kind, page, x, y)
    out_path = eq_dir / name
    if not out_path.exists():
        if annotate and not prefer_tap_crop:
            import fitz

            with fitz.open(pdf_path) as doc:
                render_annotated_equipment_crop(doc, record, out_path)
        elif page_obj is not None:
            render_point_crop(page_obj, x, y, out_path)
        else:
            import fitz

            with fitz.open(pdf_path) as doc:
                render_point_crop(doc[page - 1], x, y, out_path)

    record["crop_filename"] = name
    if out_path.exists():
        record["crop_image"] = f"equipment_crops/{name}"
    return record


def enrich_tap_record(tap: dict, tform, idx: int, page_obj=None) -> dict:
    """Convert legacy tap dict to production equipment record with geo."""
    x = float(tap["x"])
    y = float(tap["y"])
    page = int(tap.get("page", 1))
    lat, lon = pdf_to_gps(tform, x, y)
    subtype = _spigot_subtype(tap["type"])

    record = {
        "id": _equipment_id("SPIGOT TAP", page, x, y, idx),
        "equipment": "SPIGOT TAP",
        "subtype": subtype,
        "value": tap["value"],
        "type": tap["type"],
        "spigot_label": tap.get("spigot_label"),
        "shape": tap.get("shape"),
        "type_source": tap.get("type_source", "spigot_label"),
        "terminator_found": bool(tap.get("terminator_found")),
        "terminator": tap.get("terminator"),
        "page": page,
        "pdf": {"x": round(x, 1), "y": round(y, 1)},
        "geo": {"lat": round(lat, 7), "lng": round(lon, 7)},
        "confidence": _extraction_confidence(tap),
        "label_dist_px": tap.get("label_dist_px"),
        "label": f"{tap['value']} dB",
    }
    return _attach_crop(
        record,
        "spigot_tap",
        page,
        x,
        y,
        page_obj=page_obj,
        prefer_tap_crop=True,
        tap_value=int(tap["value"]),
    )


def enrich_generic_record(
    item: dict,
    tform,
    idx: int,
    *,
    equipment: str,
    subtype: str,
    kind: str,
    page_obj=None,
    extra: dict | None = None,
) -> dict:
    """Georeference any x/y equipment dict into a map record with crop."""
    x = float(item["x"])
    y = float(item["y"])
    page = int(item.get("page", 1))
    lat, lon = pdf_to_gps(tform, x, y)
    record = {
        "id": _equipment_id(equipment, page, x, y, idx),
        "equipment": equipment,
        "subtype": subtype,
        "type": item.get("type", equipment),
        "page": page,
        "pdf": {"x": round(x, 1), "y": round(y, 1)},
        "geo": {"lat": round(lat, 7), "lng": round(lon, 7)},
        "confidence": 0.9,
        "label": subtype or equipment,
    }
    if extra:
        record.update(extra)
    return _attach_crop(record, kind, page, x, y, page_obj=page_obj)


def enrich_equipment_report(
    report: dict,
    tform,
    accuracy: dict | None = None,
    *,
    generate_crops: bool = True,
) -> dict:
    """
    Build unified `equipment` array with geo + crop previews for:
    taps, fibre splices, mid-span taps, directional couplers, terminators.
    """
    import fitz
    from label_utils import EQUIPMENT_CROP_DIR
    from shared.paths import get_paths

    pdf_path = get_paths().pdf

    if generate_crops:
        EQUIPMENT_CROP_DIR.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(pdf_path) if generate_crops else None
    pages_cache: dict[int, Any] = {}

    def page_for(page_num: int):
        if doc is None:
            return None
        if page_num not in pages_cache:
            pages_cache[page_num] = doc[page_num - 1]
        return pages_cache[page_num]

    try:
        equipment: list[dict] = []
        idx = 1

        for tap in report.get("taps", []):
            equipment.append(
                enrich_tap_record(tap, tform, idx, page_obj=page_for(int(tap.get("page", 1))))
            )
            idx += 1

        for sp in report.get("fibre_splices", []):
            subtype = sp.get("subtype") or (
                "PROPOSED" if "PROPOSED" in str(sp.get("type", "")).upper() else "EXISTING"
            )
            equipment.append(
                enrich_generic_record(
                    sp,
                    tform,
                    idx,
                    equipment="FIBRE SPLICE",
                    subtype=subtype,
                    kind="fibre_splice",
                    page_obj=page_for(int(sp.get("page", 1))),
                    extra={
                        "style": sp.get("style"),
                        "in_oval": sp.get("in_oval"),
                        "in_legend": sp.get("in_legend"),
                        "label": f"FIBRE SPLICE · {subtype}",
                    },
                )
            )
            idx += 1

        for mid in report.get("mid_span_taps", []):
            equipment.append(
                enrich_generic_record(
                    mid,
                    tform,
                    idx,
                    equipment="MID-SPAN TAP",
                    subtype="MID-SPAN TAP",
                    kind="mid_span_tap",
                    page_obj=page_for(int(mid.get("page", 1))),
                    extra={
                        "style": mid.get("style"),
                        "in_legend": mid.get("in_legend"),
                        "label": "MID-SPAN TAP",
                    },
                )
            )
            idx += 1

        for dc in report.get("directional_couplers", []):
            equipment.append(
                enrich_generic_record(
                    dc,
                    tform,
                    idx,
                    equipment="DIRECTIONAL COUPLER",
                    subtype="DIRECTIONAL COUPLER",
                    kind="directional_coupler",
                    page_obj=page_for(int(dc.get("page", 1))),
                    extra={
                        "style": dc.get("style"),
                        "n_hatch": dc.get("n_hatch"),
                        "in_legend": dc.get("in_legend"),
                        "label": "DIRECTIONAL COUPLER",
                    },
                )
            )
            idx += 1

        for sp in report.get("splitters", []):
            subtype = sp.get("subtype") or (
                "3-WAY" if "3-WAY" in str(sp.get("type", "")).upper() else "2-WAY"
            )
            equipment.append(
                enrich_generic_record(
                    sp,
                    tform,
                    idx,
                    equipment="SPLITTER",
                    subtype=subtype,
                    kind="splitter",
                    page_obj=page_for(int(sp.get("page", 1))),
                    extra={
                        "style": sp.get("style"),
                        "exit_side": sp.get("exit_side"),
                        "in_legend": sp.get("in_legend"),
                        "label": f"{subtype} SPLITTER",
                    },
                )
            )
            idx += 1

        # Terminators as standalone markers (at zigzag position)
        for tap in report.get("taps", []):
            if not tap.get("terminator_found"):
                continue
            term = tap.get("terminator") or {}
            if not term or "x" not in term or "y" not in term:
                continue
            term_item = {
                "x": term["x"],
                "y": term["y"],
                "page": tap.get("page", 1),
                "type": "TERMINATOR",
            }
            equipment.append(
                enrich_generic_record(
                    term_item,
                    tform,
                    idx,
                    equipment="TERMINATOR",
                    subtype="TERMINATOR",
                    kind="terminator",
                    page_obj=page_for(int(tap.get("page", 1))),
                    extra={
                        "attached_tap_value": tap.get("value"),
                        "attached_tap_type": tap.get("type"),
                        "label": "TERMINATOR",
                    },
                )
            )
            idx += 1
    finally:
        if doc is not None:
            doc.close()

    report = dict(report)
    report["equipment"] = equipment
    report["total_equipment"] = len(equipment)
    if accuracy:
        report["georef"] = {
            "control_point_count": accuracy["control_point_count"],
            "max_error_m": accuracy["max_error_m"],
            "mean_error_m": accuracy["mean_error_m"],
            "rmse_m": accuracy["rmse_m"],
            "warning": accuracy["warning"],
            "warning_message": accuracy.get("warning_message"),
        }
    return report


def georeference_point(tform, x: float, y: float) -> dict:
    """Generic PDF→GPS for any future equipment type."""
    lat, lon = pdf_to_gps(tform, x, y)
    return {"lat": round(lat, 7), "lng": round(lon, 7)}


def cmd_validate(args) -> int:
    points = load_control_points(args.control)
    tform = compute_affine_transform(points)
    accuracy = validate_transform(points, tform, args.warn_m)
    ACCURACY_JSON.parent.mkdir(parents=True, exist_ok=True)
    ACCURACY_JSON.write_text(json.dumps(accuracy, indent=2) + "\n")

    print(f"Control points : {accuracy['control_point_count']}")
    print(f"Max error      : {accuracy['max_error_m']} m")
    print(f"Mean error     : {accuracy['mean_error_m']} m")
    print(f"RMSE           : {accuracy['rmse_m']} m")
    if accuracy["warning"]:
        print(f"\n⚠️  {accuracy['warning_message']}")
    else:
        print("\n✓ Transform accuracy within tolerance")
    print(f"\nReport → {ACCURACY_JSON}")
    return 0


def cmd_enrich(args) -> int:
    points = load_control_points(args.control)
    tform = compute_affine_transform(points)
    accuracy = validate_transform(points, tform, args.warn_m)

    report_path = Path(args.report)
    report = json.loads(report_path.read_text())
    enriched = enrich_equipment_report(report, tform, accuracy)
    report_path.write_text(json.dumps(enriched, indent=2) + "\n")

    from shared.paths import get_paths

    get_paths.cache_clear()
    accuracy_path = get_paths().output / "georef_accuracy.json"
    accuracy_path.parent.mkdir(parents=True, exist_ok=True)
    accuracy_path.write_text(json.dumps(accuracy, indent=2) + "\n")

    print(f"Enriched {len(enriched['equipment'])} equipment records")
    print(f"Report   → {report_path}")
    print(f"Accuracy → {accuracy_path}")
    if accuracy["warning"]:
        print(f"⚠️  {accuracy['warning_message']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Telecom PDF georeferencing engine")
    sub = parser.add_subparsers(dest="command")

    p_val = sub.add_parser("validate", help="validate affine transform accuracy")
    p_val.add_argument("--control", default=str(CONTROL_JSON))
    p_val.add_argument("--warn-m", type=float, default=5.0)

    p_enr = sub.add_parser("enrich", help="add geo coords to equipment_report.json")
    p_enr.add_argument("--report", default=str(REPORT_JSON))
    p_enr.add_argument("--control", default=str(CONTROL_JSON))
    p_enr.add_argument("--warn-m", type=float, default=5.0)

    args = parser.parse_args()
    if args.command == "validate":
        return cmd_validate(args)
    if args.command == "enrich":
        return cmd_enrich(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
