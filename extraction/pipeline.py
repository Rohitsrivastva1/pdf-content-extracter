"""Orchestrate all equipment detectors over a PDF and write the report."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import fitz

from extraction.detectors.cables import find_cables
from extraction.detectors.directional_couplers import find_directional_couplers
from extraction.detectors.fibre_splices import find_fibre_splices
from extraction.detectors.mid_span import find_mid_span_taps
from extraction.detectors.splitters import find_splitters
from extraction.detectors.taps import (
    dedupe_taps,
    find_shape_only_taps,
    find_spigot_labels,
    find_spigot_taps,
)
from extraction.detectors.terminators import (
    attach_terminator_flags,
    find_terminator_marks,
)
from shared.paths import Paths, get_paths
from shared.text_spans import get_spans


def extract_equipment(
    pdf_path: str | Path | None = None,
    *,
    out_json: str | Path | None = None,
    paths: Paths | None = None,
    quiet: bool = False,
) -> dict[str, Any]:
    """
    Run full extraction over every page of the PDF.

    Returns the report dict and writes it to out_json (default: paths.report).
    """
    paths = paths or get_paths(pdf_path)
    pdf = Path(paths.pdf)
    report_path = Path(out_json) if out_json else paths.report

    if not pdf.exists():
        raise FileNotFoundError(
            f"PDF not found: {pdf}\n"
            "Set HH_PDF_PATH, pass --pdf, or put the file under data/pdfs/."
        )

    with fitz.open(pdf) as doc:
        if not quiet:
            print(f"\n{'=' * 65}")
            print("  Network Drawing — SPIGOT TAP Extraction")
            print(f"  File: {pdf}")
            print(f"  Pages: {len(doc)} (full PDF)")
            print(f"{'=' * 65}\n")

        all_taps: list[dict] = []
        all_labels: list[dict] = []
        all_splices: list[dict] = []
        all_mid_span: list[dict] = []
        all_couplers: list[dict] = []
        all_splitters: list[dict] = []

        for page_num in range(len(doc)):
            page = doc[page_num]
            spans = get_spans(page)
            labels = find_spigot_labels(spans)
            taps = find_spigot_taps(spans, labels)
            for t in taps:
                t["page"] = page_num + 1
                t["type_source"] = "spigot_label"
                t.setdefault("shape", None)

            shape_taps = find_shape_only_taps(page, spans, taps, spigot_labels=labels)
            for t in shape_taps:
                t["page"] = page_num + 1

            page_taps = dedupe_taps(taps + shape_taps)
            term_marks = find_terminator_marks(page)
            n_term = attach_terminator_flags(page_taps, term_marks)

            page_splices = find_fibre_splices(page, spans, include_legend=False)
            for s in page_splices:
                s["page"] = page_num + 1
            all_splices.extend(page_splices)

            page_mid = find_mid_span_taps(page, spans, include_legend=False)
            for m in page_mid:
                m["page"] = page_num + 1
            all_mid_span.extend(page_mid)

            page_dc = find_directional_couplers(page, spans, include_legend=False)
            for c in page_dc:
                c["page"] = page_num + 1
            all_couplers.extend(page_dc)

            page_splitters = find_splitters(page, spans, include_legend=False)
            for sp in page_splitters:
                sp["page"] = page_num + 1
            all_splitters.extend(page_splitters)

            all_taps.extend(page_taps)
            all_labels.extend(labels)

            if not quiet:
                n_label = sum(1 for t in page_taps if t.get("type_source") == "spigot_label")
                n_shape = sum(1 for t in page_taps if t.get("type_source") == "shape")
                print(
                    f"Page {page_num + 1}: {len(labels)} spigot labels, "
                    f"{len(page_taps)} taps ({n_label} via n/n, {n_shape} via shape), "
                    f"terminator_found={n_term}, fibre_splices={len(page_splices)}, "
                    f"mid_span={len(page_mid)}, dir_couplers={len(page_dc)}, "
                    f"splitters={len(page_splitters)}"
                )

        all_taps = dedupe_taps(all_taps)

        type_counts: dict[str, int] = defaultdict(int)
        source_counts: dict[str, int] = defaultdict(int)
        n_terminators = 0
        for t in all_taps:
            type_counts[t["type"]] += 1
            source_counts[t.get("type_source", "spigot_label")] += 1
            if t.get("terminator_found"):
                n_terminators += 1

        if not quiet:
            _print_summary(
                all_taps, type_counts, source_counts, n_terminators,
                all_splices, all_mid_span, all_couplers, all_splitters,
            )

        cables: list[dict] = []
        for pn in range(len(doc)):
            cables.extend(find_cables(get_spans(doc[pn])))

        output = {
            "source_pdf": str(pdf),
            "note": (
                "Tap VALUE = number inside symbol (dB rating). "
                "Primary TYPE = nearby spigot label 2/2, 4/4, or 8/8. "
                "Fallback TYPE = enclosing PDF shape (circle/square/octagon) "
                "when n/n is missing. "
                "terminator_found = zigzag TERMINATOR symbol (legend) near the tap. "
                "fibre_splices = solid plant bowtie + legend outline FIBRE SPLICE "
                "(proposed/existing). "
                "mid_span_taps = circle containing MT (legend / plant). "
                "directional_couplers = half-hatched circle. "
                "splitters = 2-WAY / 3-WAY circle with parallel exit stubs "
                "(3-WAY has internal T, digit 2, and/or rim node)."
            ),
            "total_spigot_taps": len(all_taps),
            "tap_type_counts": dict(type_counts),
            "tap_source_counts": dict(source_counts),
            "terminator_found_count": n_terminators,
            "total_fibre_splices": len(all_splices),
            "total_mid_span_taps": len(all_mid_span),
            "total_directional_couplers": len(all_couplers),
            "total_splitters": len(all_splitters),
            "taps": sorted(all_taps, key=lambda x: (x["page"], x["y"], x["x"])),
            "fibre_splices": sorted(
                all_splices, key=lambda x: (x["page"], x["y"], x["x"])
            ),
            "mid_span_taps": sorted(
                all_mid_span, key=lambda x: (x["page"], x["y"], x["x"])
            ),
            "directional_couplers": sorted(
                all_couplers, key=lambda x: (x["page"], x["y"], x["x"])
            ),
            "splitters": sorted(
                all_splitters, key=lambda x: (x["page"], x["y"], x["x"])
            ),
            "cables": [
                {"id": c["cable_id"], "context": c["nearby"]}
                for c in cables
            ],
        }

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(output, indent=2) + "\n")
    if not quiet:
        print(f"\nJSON saved → {report_path}")
        print("Done!")
    return output


def _print_summary(
    all_taps, type_counts, source_counts, n_terminators,
    all_splices, all_mid_span, all_couplers, all_splitters,
) -> None:
    print(f"\n{'=' * 65}")
    print("  SPIGOT TAP SUMMARY")
    print(f"{'=' * 65}")
    print(f"\n  {'Type':<20} {'Count':>6}")
    print(f"  {'-' * 26}")
    for tp in ["2-SPIGOT TAP", "4-SPIGOT TAP", "8-SPIGOT TAP"]:
        print(f"  {tp:<20} {type_counts[tp]:>6}")
    print(f"\n  Total taps: {len(all_taps)}")
    print(
        f"  Sources: n/n={source_counts['spigot_label']}  "
        f"shape={source_counts['shape']}"
    )
    print(f"  terminator_found: {n_terminators}")
    print(f"  fibre_splices (plant): {len(all_splices)}")
    if all_splices:
        for s in all_splices:
            print(
                f"    {s['type']}  page={s['page']}  "
                f"({s['x']}, {s['y']})  oval={s['in_oval']}"
            )
    else:
        print("    (none on plant — check legend via mark_page.py)")
    print(f"  mid_span_taps (plant): {len(all_mid_span)}")
    if all_mid_span:
        for m in all_mid_span:
            print(
                f"    {m['type']}  page={m['page']}  "
                f"({m['x']}, {m['y']})  style={m.get('style')}"
            )
    else:
        print("    (none on plant — check legend via mark_page.py)")
    print(f"  directional_couplers (plant): {len(all_couplers)}")
    if all_couplers:
        for c in all_couplers:
            print(
                f"    {c['type']}  page={c['page']}  "
                f"({c['x']}, {c['y']})  hatch={c.get('n_hatch')}"
            )
    else:
        print("    (none on plant — check legend via mark_page.py)")
    print(f"  splitters (plant): {len(all_splitters)}")
    if all_splitters:
        for sp in all_splitters:
            print(
                f"    {sp['type']}  page={sp['page']}  "
                f"({sp['x']}, {sp['y']})  side={sp.get('exit_side')}"
            )
    else:
        print("    (none on plant — check legend via mark_page.py)")

    print(f"\n  All taps (value | type | source | term | label | page | position)")
    print(f"  {'-' * 65}")
    for t in sorted(all_taps, key=lambda x: (x["page"], x["y"], x["x"])):
        label = t.get("spigot_label") or (t.get("shape") or "-")
        term = "Y" if t.get("terminator_found") else "N"
        print(
            f"  value={t['value']:<3}  {t['type']:<15}  "
            f"{t.get('type_source', '?'):<13}  "
            f"term={term}  "
            f"label={label:<8}  page={t['page']}  "
            f"({t['x']}, {t['y']})"
        )
