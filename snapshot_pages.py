"""
Render high-quality PNG snapshots of every page in a PDF.

Usage:
    python3 snapshot_pages.py
    python3 snapshot_pages.py --zoom 3
    python3 snapshot_pages.py --pdf /path/to/file.pdf --out page_overviews
    python3 snapshot_pages.py --pages 1 2
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import fitz

from shared.paths import get_paths

_paths = get_paths()
PDF_PATH = _paths.pdf
OUT_DIR = _paths.page_overviews
DEFAULT_ZOOM = 3.0  # 216 DPI — sharper than mark_page's PAGE_ZOOM=2


def snapshot_pages(
    pdf_path: Path,
    out_dir: Path,
    zoom: float = DEFAULT_ZOOM,
    pages: list[int] | None = None,
) -> list[Path]:
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    doc = fitz.open(pdf_path)
    mat = fitz.Matrix(zoom, zoom)
    saved: list[Path] = []

    try:
        page_nums = pages or list(range(1, len(doc) + 1))
        for page_num in page_nums:
            if page_num < 1 or page_num > len(doc):
                raise ValueError(f"Page {page_num} out of range (1–{len(doc)})")

            page = doc[page_num - 1]
            pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)
            out_path = out_dir / f"page{page_num}.png"
            pix.save(str(out_path))
            saved.append(out_path)
            print(
                f"  page {page_num}/{len(doc)}: "
                f"{pix.width}×{pix.height} → {out_path.name} "
                f"({out_path.stat().st_size / 1e6:.1f} MB)"
            )
    finally:
        doc.close()

    return saved


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Take high-quality PNG snapshots of each PDF page"
    )
    parser.add_argument(
        "--pdf",
        type=Path,
        default=PDF_PATH,
        help=f"input PDF (default: {PDF_PATH.name})",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=OUT_DIR,
        help=f"output directory (default: {OUT_DIR.name})",
    )
    parser.add_argument(
        "--zoom",
        type=float,
        default=DEFAULT_ZOOM,
        help=f"render scale vs 72 DPI (default: {DEFAULT_ZOOM})",
    )
    parser.add_argument(
        "--pages",
        type=int,
        nargs="+",
        default=None,
        help="optional 1-based page numbers (default: all)",
    )
    args = parser.parse_args()

    print(f"PDF:  {args.pdf}")
    print(f"Out:  {args.out}")
    print(f"Zoom: {args.zoom} ({args.zoom * 72:.0f} DPI)")
    paths = snapshot_pages(args.pdf, args.out, zoom=args.zoom, pages=args.pages)
    print(f"Done — {len(paths)} page(s) saved.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
