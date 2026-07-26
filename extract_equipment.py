#!/usr/bin/env python3
"""
Telecom Network Drawing — SPIGOT TAP Extractor

CORRECT tap symbols (per drawing legend):
  - Small SQUARE with a number inside  → tap VALUE (e.g. 11, 14, 15, 20 dB)
  - Small CIRCLE nearby labelled 2/2, 4/4, or 8/8  → tap TYPE
  - Fallback when n/n is missing: infer type from the value's enclosing
    vector shape (circle / square / octagon per legend).

Usage:
    python3 extract_equipment.py --pdf /path/to/drawing.pdf
    HH_PDF_PATH=/path/to/drawing.pdf python3 extract_equipment.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from extraction.pipeline import extract_equipment
from shared.paths import get_paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract spigot taps and related plant equipment from a PDF drawing"
    )
    parser.add_argument(
        "--pdf",
        type=Path,
        default=None,
        help="Source PDF (or set HH_PDF_PATH / configs/map_config.yaml paths.pdf)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output equipment_report.json path",
    )
    parser.add_argument("-q", "--quiet", action="store_true")
    args = parser.parse_args(argv)

    get_paths.cache_clear()
    paths = get_paths(args.pdf)
    try:
        extract_equipment(
            paths.pdf,
            out_json=args.out or paths.report,
            paths=paths,
            quiet=args.quiet,
        )
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
