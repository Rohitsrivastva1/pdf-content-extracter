"""
Export equipment details to Excel — one sheet per equipment type, with crops.

Usage:
    python3 export_excel.py
    python3 export_excel.py --page 1
    python3 export_excel.py --output output/tap_report.xlsx
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, OrderedDict
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from label_utils import (
    CROP_DIR,
    EQUIPMENT_CROP_DIR,
    JSON_PATH,
    ensure_annotated_equipment_crops,
    equipment_crop_name,
    tap_crop_name,
)

BASE = Path(__file__).resolve().parent
DEFAULT_OUTPUT = BASE / "output" / "tap_report.xlsx"

# Preferred sheet order (unknown types append alphabetically after these).
EQUIPMENT_SHEET_ORDER = [
    "SPIGOT TAP",
    "MID-SPAN TAP",
    "SPLITTER",
    "DIRECTIONAL COUPLER",
    "FIBRE SPLICE",
    "TERMINATOR",
]

SHEET_TITLES = {
    "SPIGOT TAP": "Spigot Taps",
    "MID-SPAN TAP": "Mid-Span Taps",
    "SPLITTER": "Splitters",
    "DIRECTIONAL COUPLER": "Directional Couplers",
    "FIBRE SPLICE": "Fibre Splices",
    "TERMINATOR": "Terminators",
}

HEADERS = [
    "#",
    "ID",
    "Equipment",
    "Subtype",
    "Tap Value (dB)",
    "Spigot Label",
    "Shape",
    "Type Source",
    "Terminator Found",
    "Terminator Dist (px)",
    "Terminator Source",
    "Type",
    "Style",
    "Exit Side",
    "Page",
    "PDF X",
    "PDF Y",
    "Latitude",
    "Longitude",
    "Google Maps",
    "Confidence",
    "Label Dist (px)",
    "Crop Filename",
    "Crop Image",
]

IMAGE_COL = len(HEADERS)
IMAGE_MAX_PX = 480
ROW_HEIGHT = 370
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT = Font(bold=True, color="FFFFFF")
WRAP = Alignment(vertical="top", wrap_text=True)
SOURCE_FILL = {
    "spigot_label": PatternFill("solid", fgColor="C6EFCE"),
    "shape": PatternFill("solid", fgColor="FFEB9C"),
}


def load_report(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"Report not found: {path}")
    return json.loads(path.read_text())


def _pdf_xy(item: dict) -> tuple[float | None, float | None]:
    pdf = item.get("pdf") or {}
    if pdf.get("x") is not None and pdf.get("y") is not None:
        return float(pdf["x"]), float(pdf["y"])
    if item.get("x") is not None and item.get("y") is not None:
        return float(item["x"]), float(item["y"])
    return None, None


def _normalize_tap(item: dict, idx: int) -> dict:
    x, y = _pdf_xy(item)
    page = int(item.get("page", 1))
    crop = item.get("crop_filename")
    if not crop and x is not None and y is not None and item.get("value") is not None:
        crop = tap_crop_name(
            {"value": item["value"], "page": page, "x": x, "y": y}
        )
    return {
        "id": item.get("id") or f"TAP_P{page}_{round(x or 0)}_{round(y or 0)}_{idx}",
        "equipment": "SPIGOT TAP",
        "subtype": item.get("subtype")
        or str(item.get("type", "")).replace(" TAP", "").replace("-SPIGOT", "-SPIGOT"),
        "value": item.get("value"),
        "type": item.get("type"),
        "spigot_label": item.get("spigot_label"),
        "shape": item.get("shape"),
        "type_source": item.get("type_source", "spigot_label"),
        "terminator_found": bool(item.get("terminator_found")),
        "terminator": item.get("terminator"),
        "style": item.get("style"),
        "exit_side": item.get("exit_side"),
        "page": page,
        "pdf": {"x": x, "y": y},
        "geo": item.get("geo") or {},
        "confidence": item.get("confidence"),
        "label_dist_px": item.get("label_dist_px"),
        "crop_filename": crop,
    }


def _normalize_generic(
    item: dict,
    *,
    equipment: str,
    kind: str,
    idx: int,
    subtype: str | None = None,
) -> dict:
    x, y = _pdf_xy(item)
    page = int(item.get("page", 1))
    crop = item.get("crop_filename")
    if not crop and x is not None and y is not None:
        crop = equipment_crop_name(kind, page, x, y)
    return {
        "id": item.get("id") or f"{kind.upper()}_P{page}_{round(x or 0)}_{round(y or 0)}_{idx}",
        "equipment": equipment,
        "subtype": subtype or item.get("subtype") or "",
        "value": item.get("value"),
        "type": item.get("type", equipment),
        "spigot_label": item.get("spigot_label"),
        "shape": item.get("shape"),
        "type_source": item.get("type_source"),
        "terminator_found": bool(item.get("terminator_found")),
        "terminator": item.get("terminator"),
        "style": item.get("style"),
        "exit_side": item.get("exit_side"),
        "page": page,
        "pdf": {"x": x, "y": y},
        "geo": item.get("geo") or {},
        "confidence": item.get("confidence"),
        "label_dist_px": item.get("label_dist_px"),
        "crop_filename": crop,
    }


def equipment_rows(report: dict, page: int | None = None) -> list[dict]:
    """
    Collect all equipment for export.

    Prefer the enriched `equipment` array; otherwise build from detector lists.
    """
    items: list[dict] = []
    raw = report.get("equipment") or []
    if raw:
        for i, item in enumerate(raw, start=1):
            eq = item.get("equipment") or "SPIGOT TAP"
            if eq == "SPIGOT TAP":
                items.append(_normalize_tap(item, i))
            else:
                kind = str(eq).lower().replace(" ", "_").replace("-", "_")
                items.append(
                    _normalize_generic(
                        item,
                        equipment=eq,
                        kind=kind,
                        idx=i,
                        subtype=item.get("subtype"),
                    )
                )
    else:
        idx = 1
        for tap in report.get("taps", []):
            items.append(_normalize_tap(tap, idx))
            idx += 1
        for sp in report.get("fibre_splices", []):
            subtype = sp.get("subtype") or (
                "PROPOSED" if "PROPOSED" in str(sp.get("type", "")).upper() else "EXISTING"
            )
            items.append(
                _normalize_generic(
                    sp,
                    equipment="FIBRE SPLICE",
                    kind="fibre_splice",
                    idx=idx,
                    subtype=subtype,
                )
            )
            idx += 1
        for mid in report.get("mid_span_taps", []):
            items.append(
                _normalize_generic(
                    mid,
                    equipment="MID-SPAN TAP",
                    kind="mid_span_tap",
                    idx=idx,
                )
            )
            idx += 1
        for dc in report.get("directional_couplers", []):
            items.append(
                _normalize_generic(
                    dc,
                    equipment="DIRECTIONAL COUPLER",
                    kind="directional_coupler",
                    idx=idx,
                )
            )
            idx += 1
        for sp in report.get("splitters", []):
            items.append(
                _normalize_generic(
                    sp,
                    equipment="SPLITTER",
                    kind="splitter",
                    idx=idx,
                    subtype=sp.get("subtype") or sp.get("type"),
                )
            )
            idx += 1

    if page is not None:
        items = [i for i in items if int(i.get("page", 0)) == page]
    return items


def group_by_equipment(items: list[dict]) -> OrderedDict[str, list[dict]]:
    counts = Counter(i.get("equipment") or "OTHER" for i in items)
    ordered_keys: list[str] = []
    for key in EQUIPMENT_SHEET_ORDER:
        if counts.get(key):
            ordered_keys.append(key)
    for key in sorted(counts):
        if key not in ordered_keys:
            ordered_keys.append(key)

    groups: OrderedDict[str, list[dict]] = OrderedDict()
    for key in ordered_keys:
        groups[key] = [
            i
            for i in items
            if (i.get("equipment") or "OTHER") == key
        ]
    return groups


def sheet_title_for(equipment: str) -> str:
    title = SHEET_TITLES.get(equipment) or equipment.title()
    # Excel sheet name limit 31; ban : \ / ? * [ ]
    title = re.sub(r'[:\\/?*\[\]]', "-", title)[:31]
    return title or "Equipment"


def resize_image(path: Path, max_px: int = IMAGE_MAX_PX) -> BytesIO | None:
    try:
        from PIL import Image
    except ImportError:
        return None

    if not path.exists():
        return None

    img = Image.open(path).convert("RGB")
    img.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    buf = BytesIO()
    img.save(buf, format="PNG", optimize=True)
    buf.seek(0)
    return buf


def crop_path(item: dict) -> Path | None:
    name = item.get("crop_filename")
    if not name:
        return None
    name = Path(str(name)).name
    for folder in (CROP_DIR, EQUIPMENT_CROP_DIR):
        path = folder / name
        if path.exists():
            return path
    return None


def maps_url(lat: float | None, lon: float | None) -> str:
    if lat is None or lon is None:
        return ""
    return f"https://www.google.com/maps?q={lat:.7f},{lon:.7f}"


def write_summary(
    ws,
    report: dict,
    groups: OrderedDict[str, list[dict]],
    total: int,
) -> None:
    ws.title = "Summary"
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 55

    rows: list[tuple[str, object]] = [
        ("Source PDF", report.get("source_pdf", "")),
        ("Total equipment exported", total),
        ("Total equipment (report)", report.get("total_equipment", total)),
        ("", ""),
        ("Counts by equipment (Excel tabs)", ""),
    ]
    for eq, items in groups.items():
        rows.append((f"  {sheet_title_for(eq)}", len(items)))

    rows.append(("", ""))
    rows.append(("Tap type counts", ""))
    for k, v in (report.get("tap_type_counts") or {}).items():
        rows.append((f"  {k}", v))

    rows.append(("", ""))
    rows.append(("Tap source counts", ""))
    for k, v in (report.get("tap_source_counts") or {}).items():
        rows.append((f"  {k}", v))
    rows.append(("terminator_found count", report.get("terminator_found_count", "")))
    rows.append(("fibre_splices", report.get("total_fibre_splices", "")))
    rows.append(("mid_span_taps", report.get("total_mid_span_taps", "")))
    rows.append(("directional_couplers", report.get("total_directional_couplers", "")))
    rows.append(("splitters", report.get("total_splitters", "")))

    rows.append(("", ""))
    rows.append(("Color key (Type Source)", ""))
    rows.append(("  green", "spigot_label = high confidence (n/n)"))
    rows.append(("  yellow", "shape = review (no n/n, inferred)"))
    rows.append(("  blue Terminator Found", "YES = zigzag TERMINATOR near tap"))

    georef = report.get("georef") or {}
    if georef:
        rows.extend([
            ("", ""),
            ("Georef mean error (m)", georef.get("mean_error_m")),
            ("Georef max error (m)", georef.get("max_error_m")),
            ("Georef RMSE (m)", georef.get("rmse_m")),
            ("Georef warning", georef.get("warning_message", "")),
        ])

    note = report.get("note")
    if note:
        rows.extend([("", ""), ("Note", note)])

    for r, (label, value) in enumerate(rows, start=1):
        ws.cell(row=r, column=1, value=label).font = Font(
            bold=bool(label and not str(label).startswith("  "))
        )
        cell = ws.cell(row=r, column=2, value=value)
        cell.alignment = WRAP


def write_equipment_sheet(ws, items: list[dict], title: str) -> None:
    ws.title = title

    for col, header in enumerate(HEADERS, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    widths = {
        1: 5, 2: 22, 3: 18, 4: 14, 5: 12, 6: 12, 7: 10, 8: 14, 9: 12, 10: 14,
        11: 14, 12: 18, 13: 16, 14: 10, 15: 6, 16: 9, 17: 9, 18: 12, 19: 12,
        20: 14, 21: 11, 22: 12, 23: 30, 24: 62,
    }
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width

    ws.freeze_panes = "A2"
    source_col = HEADERS.index("Type Source") + 1
    term_col = HEADERS.index("Terminator Found") + 1
    maps_col = HEADERS.index("Google Maps") + 1

    for idx, item in enumerate(items, start=1):
        row = idx + 1
        pdf = item.get("pdf") or {}
        geo = item.get("geo") or {}
        lat = geo.get("lat")
        lon = geo.get("lng", geo.get("lon"))
        url = maps_url(lat, lon)
        source = item.get("type_source") or ""
        term = bool(item.get("terminator_found"))
        term_info = item.get("terminator") or {}

        values = [
            idx,
            item.get("id", ""),
            item.get("equipment", ""),
            item.get("subtype", ""),
            item.get("value"),
            item.get("spigot_label") or "",
            item.get("shape") or "",
            source,
            "YES" if term else ("NO" if item.get("equipment") == "SPIGOT TAP" else ""),
            term_info.get("dist_px", "") if term else "",
            term_info.get("source", "") if term else "",
            item.get("type", ""),
            item.get("style") or "",
            item.get("exit_side") or "",
            item.get("page"),
            pdf.get("x"),
            pdf.get("y"),
            lat,
            lon,
            "Open map" if url else "",
            item.get("confidence"),
            item.get("label_dist_px"),
            item.get("crop_filename", ""),
            "",
        ]

        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row, column=col, value=value)
            cell.alignment = WRAP

        fill = SOURCE_FILL.get(source)
        if fill:
            ws.cell(row=row, column=source_col).fill = fill
        if term:
            ws.cell(row=row, column=term_col).fill = PatternFill("solid", fgColor="BDD7EE")

        if url:
            link_cell = ws.cell(row=row, column=maps_col)
            link_cell.hyperlink = url
            link_cell.style = "Hyperlink"

        ws.row_dimensions[row].height = ROW_HEIGHT

        path = crop_path(item)
        if path:
            buf = resize_image(path)
            if buf:
                img = XLImage(buf)
                img.width = IMAGE_MAX_PX
                img.height = IMAGE_MAX_PX
                anchor = f"{get_column_letter(IMAGE_COL)}{row}"
                ws.add_image(img, anchor)


def export_excel(
    report_path: Path = JSON_PATH,
    output_path: Path = DEFAULT_OUTPUT,
    page: int | None = None,
) -> Path:
    from label_utils import refresh_paths

    refresh_paths()
    report = load_report(report_path)
    items = equipment_rows(report, page=page)
    if not items:
        raise ValueError("No equipment records to export.")

    # Splitters / splices / mid-span / DC: generate annotated crops (marks)
    # so Excel tabs always have circled symbols, not blank clean clips.
    from shared.paths import get_paths

    n_crops = ensure_annotated_equipment_crops(
        items,
        get_paths().pdf,
        force=True,
        skip_equipment=frozenset({"SPIGOT TAP"}),
    )
    if n_crops:
        print(f"Annotated equipment crops written: {n_crops}")

    groups = group_by_equipment(items)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    summary_ws = wb.active
    write_summary(summary_ws, report, groups, len(items))

    used_titles: set[str] = {"Summary"}
    for eq, eq_items in groups.items():
        title = sheet_title_for(eq)
        base = title
        n = 2
        while title in used_titles:
            suffix = f" ({n})"
            title = (base[: 31 - len(suffix)] + suffix)[:31]
            n += 1
        used_titles.add(title)
        ws = wb.create_sheet(title)
        write_equipment_sheet(ws, eq_items, title=title)

    # Extra review sheet: taps that have a terminator mark
    term_items = [
        i for i in items
        if i.get("equipment") == "SPIGOT TAP" and i.get("terminator_found")
    ]
    if term_items:
        title = "Terminators (review)"
        ws = wb.create_sheet(title)
        write_equipment_sheet(ws, term_items, title=title)

    wb.save(output_path)
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export equipment to Excel (one tab per equipment type)"
    )
    parser.add_argument("--report", type=Path, default=JSON_PATH, help="equipment_report.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output .xlsx path")
    parser.add_argument("--page", type=int, default=None, help="Filter by PDF page")
    args = parser.parse_args()

    try:
        out = export_excel(args.report, args.output, page=args.page)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}")
        return 1

    report = load_report(args.report)
    items = equipment_rows(report, page=args.page)
    groups = group_by_equipment(items)
    print(f"Exported {args.report.name} → {out}")
    print(f"  Total: {len(items)} equipment across {len(groups)} tabs")
    for eq, eq_items in groups.items():
        print(f"    {sheet_title_for(eq)}: {len(eq_items)}")
    print(f"Open: open '{out}'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
