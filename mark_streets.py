#!/usr/bin/env python3
"""
Extract street-name labels from a plant PDF and mark each with a square.

Standalone — does not modify build_control_points / plot_map / extraction.

Outputs (under output/street_marks/ by default):
  street_names.txt / street_names.json
  page{N}_streets.png   — page render with magenta squares + labels

Usage:
    python3 mark_streets.py
    python3 mark_streets.py --page 1
    python3 mark_streets.py --all
    python3 mark_streets.py --pdf /path/to/drawing.pdf --out output/street_marks
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import fitz

from shared.paths import get_paths

PAGE_ZOOM = 2.0
# Magenta square + text
SQUARE_COLOR = (1.0, 0.0, 0.8)  # RGB 0–1 for fitz
TEXT_COLOR = (0.55, 0.0, 0.45)
PAD_PT = 3.0  # padding around text bbox (PDF points)

STREET_SUFFIX = re.compile(
    r"\b(RD|ROAD|AVE|AVENUE|LN|LANE|DR|DRIVE|ST|STREET|CRES|CRESCENT|BLVD|WAY|CS)\b",
    re.I,
)

SKIP_PATTERNS = re.compile(
    r"(^\d+\s*-?\s*WAY$|DISTANCE|SYMBOL|LEGEND|PLAN VIEW|SCALE|"
    r"COPYRIGHT|HORIZONTAL|VERTICAL|^[0-9]+$|MHZ|ES PAD|"
    r"INSTALL|REMOVE EXISTING|SPLITTER|NEW\s+\d|PORT TAPS)",
    re.I,
)

EMBEDDED_ADDR = re.compile(
    r"(?<!\d)(\d{1,5})\s+"
    r"([A-Za-z][A-Za-z0-9'.\-]*(?:\s+[A-Za-z][A-Za-z0-9'.\-]*){0,4}\s+"
    r"(?:RD|ROAD|AVE|AVENUE|LN|LANE|DR|DRIVE|ST|STREET|CRES|CRESCENT|BLVD|WAY))\b",
    re.I,
)


def _clean_name(text: str) -> str:
    t = re.sub(r"^T\d+\s*-\s*", "", text.strip(), flags=re.I)
    m = EMBEDDED_ADDR.search(t)
    if m:
        return re.sub(r"\s+", " ", m.group(2)).strip().title()
    t = re.sub(r"^\d{1,5}\s+", "", t)
    return re.sub(r"\s+", " ", t).strip().title()


def extract_street_labels(page, page_num: int, map_bbox: tuple[float, ...] | None) -> list[dict]:
    """Find street-name text on a page; keep original PDF bboxes for squaring."""
    if map_bbox:
        x0, y0, x1, y1 = map_bbox
    else:
        r = page.rect
        x0, y0, x1, y1 = r.x0, r.y0, r.x1, r.y1

    found: list[dict] = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            text = "".join(s["text"] for s in line["spans"]).strip()
            if len(text) < 5 or len(text) > 55:
                continue
            if SKIP_PATTERNS.search(text):
                continue
            if re.search(r"T\d{5,}", text) and not EMBEDDED_ADDR.search(text):
                continue
            if not STREET_SUFFIX.search(text):
                continue

            b = line["bbox"]  # x0, y0, x1, y1 in PDF points
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue

            found.append({
                "name": _clean_name(text),
                "raw_text": text,
                "page": page_num,
                "pdf_x": round(cx, 1),
                "pdf_y": round(cy, 1),
                "bbox": [round(v, 2) for v in b],
            })
    return found


def mark_page_streets(
    page,
    labels: list[dict],
    out_png: Path,
    zoom: float = PAGE_ZOOM,
) -> Path:
    """Render page and draw a square around each street-label bbox."""
    # Draw on a copy so we don't mutate extraction geometry oddly
    shape = page.new_shape()
    for lab in labels:
        x0, y0, x1, y1 = lab["bbox"]
        rect = fitz.Rect(x0 - PAD_PT, y0 - PAD_PT, x1 + PAD_PT, y1 + PAD_PT)
        shape.draw_rect(rect)
        shape.finish(color=SQUARE_COLOR, width=1.2)
        # Small caption above the box
        shape.insert_text(
            fitz.Point(rect.x0, max(8, rect.y0 - 2)),
            lab["name"][:28],
            fontsize=6,
            color=TEXT_COLOR,
        )
    shape.commit()

    mat = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out_png))
    return out_png


def write_lists(labels: list[dict], out_dir: Path, pdf_path: Path) -> tuple[Path, Path]:
    """Write street_names.txt + street_names.json (unique + all instances)."""
    out_dir.mkdir(parents=True, exist_ok=True)

    by_name: dict[str, dict] = {}
    for lab in labels:
        key = lab["name"].upper()
        if key not in by_name:
            by_name[key] = {
                "name": lab["name"],
                "pages": [lab["page"]],
                "instances": [lab],
            }
        else:
            if lab["page"] not in by_name[key]["pages"]:
                by_name[key]["pages"].append(lab["page"])
            by_name[key]["instances"].append(lab)

    unique = sorted(by_name.values(), key=lambda x: x["name"])

    json_path = out_dir / "street_names.json"
    json_path.write_text(
        json.dumps(
            {
                "source_pdf": str(pdf_path),
                "total_labels": len(labels),
                "total_unique_streets": len(unique),
                "streets": [
                    {
                        "name": u["name"],
                        "pages": u["pages"],
                        "count": len(u["instances"]),
                        "instances": [
                            {
                                "page": i["page"],
                                "pdf_x": i["pdf_x"],
                                "pdf_y": i["pdf_y"],
                                "bbox": i["bbox"],
                                "raw_text": i["raw_text"],
                            }
                            for i in u["instances"]
                        ],
                    }
                    for u in unique
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    txt_path = out_dir / "street_names.txt"
    lines = [
        f"Source PDF: {pdf_path}",
        f"Labels: {len(labels)}  |  Unique streets: {len(unique)}",
        "",
        "Squares are drawn on each label's PDF text bbox (see page*_streets.png).",
        "",
    ]
    for u in unique:
        pages = ",".join(str(p) for p in u["pages"])
        first = u["instances"][0]
        lines.append(
            f"{u['name']:<28} pages={pages:<8} "
            f"pdf=({first['pdf_x']}, {first['pdf_y']})  n={len(u['instances'])}"
        )
    txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return txt_path, json_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Mark PDF street names with squares")
    parser.add_argument("--pdf", type=Path, default=None, help="Source PDF")
    parser.add_argument("--page", type=int, default=1, help="Page number (default 1)")
    parser.add_argument("--all", action="store_true", help="Mark all pages")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output folder (default: output/street_marks)",
    )
    parser.add_argument("--zoom", type=float, default=PAGE_ZOOM, help="Render zoom")
    parser.add_argument(
        "--full-page",
        action="store_true",
        help="Search whole page (default uses map_bbox from map_config if present)",
    )
    args = parser.parse_args()

    paths = get_paths(args.pdf)
    pdf_path = paths.pdf
    if not pdf_path.exists():
        print(f"PDF not found: {pdf_path}")
        return 1

    out_dir = args.out or (paths.output / "street_marks")

    map_bbox = None
    if not args.full_page:
        cfg_path = Path(__file__).resolve().parent / "configs" / "map_config.yaml"
        if cfg_path.exists():
            try:
                import yaml

                raw = yaml.safe_load(cfg_path.read_text()) or {}
                mb = (raw.get("geocode") or {}).get("map_bbox")
                if mb and len(mb) == 4:
                    map_bbox = tuple(float(x) for x in mb)
            except Exception:
                map_bbox = (120, 120, 2150, 1320)
        else:
            map_bbox = (120, 120, 2150, 1320)

    all_labels: list[dict] = []
    with fitz.open(pdf_path) as doc:
        pages = range(1, len(doc) + 1) if args.all else [args.page]
        for page_num in pages:
            if page_num < 1 or page_num > len(doc):
                print(f"Skip invalid page {page_num}")
                continue
            # Re-open page fresh for drawing (shape.commit mutates)
            page = doc[page_num - 1]
            labels = extract_street_labels(page, page_num, map_bbox)
            all_labels.extend(labels)

            # Draw on a one-page scratch doc so we don't alter shared doc state oddly
            scratch = fitz.open()
            scratch.insert_pdf(doc, from_page=page_num - 1, to_page=page_num - 1)
            spage = scratch[0]
            out_png = out_dir / f"page{page_num}_streets.png"
            mark_page_streets(spage, labels, out_png, zoom=args.zoom)
            scratch.close()
            print(f"Page {page_num}: {len(labels)} street labels → {out_png}")

    txt_path, json_path = write_lists(all_labels, out_dir, pdf_path)
    print(f"\nList  → {txt_path}")
    print(f"JSON  → {json_path}")
    print(f"Unique streets: {len({x['name'].upper() for x in all_labels})}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
