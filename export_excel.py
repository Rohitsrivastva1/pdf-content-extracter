"""
Export all tap/equipment details to Excel with embedded crop images.

Usage:
    python3 export_excel.py
    python3 export_excel.py --page 1
    python3 export_excel.py --output output/tap_report.xlsx
"""

from __future__ import annotations

import argparse
import json
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from label_utils import CROP_DIR, JSON_PATH

BASE = Path(__file__).resolve().parent
DEFAULT_OUTPUT = BASE / "output" / "tap_report.xlsx"

HEADERS = [
    "#",
    "ID",
    "Equipment",
    "Subtype",
    "Tap Value (dB)",
    "Spigot Label",
    "Type",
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
IMAGE_MAX_PX = 140
ROW_HEIGHT = 110
HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT = Font(bold=True, color="FFFFFF")
WRAP = Alignment(vertical="top", wrap_text=True)


def load_report(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"Report not found: {path}")
    return json.loads(path.read_text())


def equipment_rows(report: dict, page: int | None = None) -> list[dict]:
    items = report.get("equipment") or []
    if not items:
        # Fallback before enrich
        items = [
            {
                "id": f"P{item['page']}_{round(item['x'])}_{round(item['y'])}",
                "equipment": "SPIGOT TAP",
                "subtype": item["type"].replace(" TAP", "").replace("-SPIGOT", "-SPIGOT"),
                "value": item["value"],
                "type": item["type"],
                "spigot_label": item["spigot_label"],
                "page": item["page"],
                "pdf": {"x": item["x"], "y": item["y"]},
                "geo": {},
                "confidence": None,
                "label_dist_px": item.get("label_dist_px"),
                "crop_filename": (
                    f"tap_value_{item['value']:02d}_p{item['page']}_"
                    f"{round(item['x'])}_{round(item['y'])}.png"
                ),
            }
            for item in report.get("taps", [])
        ]
    if page is not None:
        items = [i for i in items if int(i.get("page", 0)) == page]
    return items


def resize_image(path: Path, max_px: int = IMAGE_MAX_PX) -> BytesIO | None:
    try:
        from PIL import Image
    except ImportError:
        return None

    if not path.exists():
        return None

    img = Image.open(path)
    img.thumbnail((max_px, max_px), Image.Resampling.LANCZOS)
    buf = BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf


def crop_path(item: dict) -> Path | None:
    name = item.get("crop_filename")
    if not name:
        return None
    path = CROP_DIR / name
    return path if path.exists() else None


def maps_url(lat: float | None, lon: float | None) -> str:
    if lat is None or lon is None:
        return ""
    return f"https://www.google.com/maps?q={lat:.7f},{lon:.7f}"


def write_summary(ws, report: dict, count: int) -> None:
    ws.title = "Summary"
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 50

    rows = [
        ("Source PDF", report.get("source_pdf", "")),
        ("Total taps exported", count),
        ("Total equipment (report)", report.get("total_equipment", count)),
        ("", ""),
        ("Tap type counts", ""),
    ]
    for k, v in (report.get("tap_type_counts") or {}).items():
        rows.append((f"  {k}", v))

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
        ws.cell(row=r, column=1, value=label).font = Font(bold=bool(label and not str(label).startswith("  ")))
        cell = ws.cell(row=r, column=2, value=value)
        cell.alignment = WRAP


def write_taps_sheet(ws, items: list[dict]) -> None:
    ws.title = "Taps"

    for col, header in enumerate(HEADERS, start=1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    # column widths
    widths = {
        1: 5, 2: 22, 3: 14, 4: 12, 5: 12, 6: 12, 7: 16, 8: 6,
        9: 9, 10: 9, 11: 12, 12: 12, 13: 14, 14: 11, 15: 12, 16: 30, 17: 20,
    }
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width

    ws.freeze_panes = "A2"

    for idx, item in enumerate(items, start=1):
        row = idx + 1
        pdf = item.get("pdf") or {}
        geo = item.get("geo") or {}
        lat = geo.get("lat")
        lon = geo.get("lng", geo.get("lon"))
        url = maps_url(lat, lon)

        values = [
            idx,
            item.get("id", ""),
            item.get("equipment", "SPIGOT TAP"),
            item.get("subtype", ""),
            item.get("value"),
            item.get("spigot_label", ""),
            item.get("type", ""),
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

        if url:
            link_cell = ws.cell(row=row, column=13)
            link_cell.hyperlink = url
            link_cell.style = "Hyperlink"

        ws.row_dimensions[row].height = ROW_HEIGHT

        path = crop_path(item)
        if path:
            buf = resize_image(path)
            if buf:
                img = XLImage(buf)
                img.width = min(img.width, IMAGE_MAX_PX)
                img.height = min(img.height, IMAGE_MAX_PX)
                anchor = f"{get_column_letter(IMAGE_COL)}{row}"
                ws.add_image(img, anchor)


def export_excel(
    report_path: Path = JSON_PATH,
    output_path: Path = DEFAULT_OUTPUT,
    page: int | None = None,
) -> Path:
    report = load_report(report_path)
    items = equipment_rows(report, page=page)
    if not items:
        raise ValueError("No equipment records to export.")

    output_path.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    summary_ws = wb.active
    write_summary(summary_ws, report, len(items))
    taps_ws = wb.create_sheet("Taps", 1)
    write_taps_sheet(taps_ws, items)

    wb.save(output_path)
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Export taps to Excel with images")
    parser.add_argument("--report", type=Path, default=JSON_PATH, help="equipment_report.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output .xlsx path")
    parser.add_argument("--page", type=int, default=None, help="Filter by PDF page")
    args = parser.parse_args()

    try:
        out = export_excel(args.report, args.output, page=args.page)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}")
        return 1

    print(f"Exported {args.report.name} → {out}")
    print(f"Open: open {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
