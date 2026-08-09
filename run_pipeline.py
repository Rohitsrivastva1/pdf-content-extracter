#!/usr/bin/env python3
"""Run the full extract → georeference → map package pipeline."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from shared.paths import get_paths

BASE = Path(__file__).resolve().parent


def run(cmd: list[str]) -> None:
    print(f"\n→ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=str(BASE), check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Full telecom PDF → map pipeline")
    parser.add_argument("--pdf", type=Path, default=None, help="Source PDF")
    parser.add_argument("--skip-extract", action="store_true")
    parser.add_argument("--skip-enrich", action="store_true")
    parser.add_argument(
        "--draw-lines",
        action="store_true",
        help="Draw PDF cable strokes on the map",
    )
    parser.add_argument("--no-lines", action="store_true")
    parser.add_argument("--no-zip", action="store_true")
    args = parser.parse_args(argv)

    get_paths.cache_clear()
    paths = get_paths(args.pdf)
    pdf_args = ["--pdf", str(paths.pdf)] if args.pdf or paths.pdf.exists() else []

    if not paths.pdf.exists():
        print(f"ERROR: PDF not found: {paths.pdf}", file=sys.stderr)
        print("Pass --pdf or set HH_PDF_PATH / configs/map_config.yaml paths.pdf", file=sys.stderr)
        return 1

    py = sys.executable
    try:
        if not args.skip_extract:
            run([py, "extract_equipment.py", *pdf_args])
        if not args.skip_enrich:
            run([py, "georeference.py", "enrich", "--report", str(paths.report)])
        plot = [py, "plot_map.py", "--no-enrich", *pdf_args]
        if args.draw_lines:
            plot.append("--draw-lines")
        if args.no_lines:
            plot.append("--no-lines")
        if args.no_zip:
            plot.append("--no-zip")
        run(plot)
    except subprocess.CalledProcessError as exc:
        print(f"Pipeline failed (exit {exc.returncode})", file=sys.stderr)
        return exc.returncode or 1

    print(f"\nDone. Open {paths.package_dir / 'network_map.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
