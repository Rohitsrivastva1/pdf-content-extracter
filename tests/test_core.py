"""Unit tests for pure extraction / georef helpers."""

from __future__ import annotations

import math

import pytest

from extraction.detectors.taps import (
    _cluster_indices,
    dedupe_taps,
    pair_one_to_one,
    pairing_cost,
)
from extraction.geometry import ang_diff, seg_len, seg_mid
from geocode_apartments import is_house_level_geocode
from georeference import normalize_control_point
from build_control_points import _drop_collapsed_geocodes, _drop_residual_outliers
from shared.paths import resolve_pdf_path
from shared.text_spans import find_label_center


def test_house_level_rejects_street_centroid():
    assert not is_house_level_geocode(
        32,
        formatted_address=(
            "Margate Crescent, Birchcliffe-Cliffside, Scarborough, "
            "Toronto, Ontario, Canada"
        ),
        location_type="residential",
    )


def test_house_level_accepts_civic_prefix():
    assert is_house_level_geocode(
        22,
        formatted_address="22 Eastmoor Crescent, Scarborough, ON, Canada",
        location_type="residential",
    )


def test_house_level_accepts_google_rooftop():
    assert is_house_level_geocode(
        99,
        formatted_address="Somewhere without the digits",
        location_type="ROOFTOP",
    )


def test_drop_collapsed_geocodes():
    pts = [
        {
            "name": "32 Margate",
            "pdf": {"x": 1.0, "y": 1.0},
            "gps": {"lat": 43.703508, "lng": -79.250279},
        },
        {
            "name": "34 Margate",
            "pdf": {"x": 2.0, "y": 2.0},
            "gps": {"lat": 43.703508, "lng": -79.250279},
        },
        {
            "name": "10 Good",
            "pdf": {"x": 3.0, "y": 3.0},
            "gps": {"lat": 43.7040, "lng": -79.2540},
        },
        {
            "name": "12 Good",
            "pdf": {"x": 4.0, "y": 4.0},
            "gps": {"lat": 43.7041, "lng": -79.2541},
        },
        {
            "name": "14 Good",
            "pdf": {"x": 5.0, "y": 5.0},
            "gps": {"lat": 43.7042, "lng": -79.2542},
        },
    ]
    kept = _drop_collapsed_geocodes(pts)
    names = {p["name"] for p in kept}
    assert "32 Margate" not in names
    assert "34 Margate" not in names
    assert "10 Good" in names
    assert len(kept) == 3


def test_normalize_nested_control_point():
    raw = {
        "name": "A",
        "pdf": {"x": 10.5, "y": 20.25},
        "gps": {"lat": 43.7, "lng": -79.2},
        "query": "test",
    }
    n = normalize_control_point(raw)
    assert n["pdf_x"] == 10.5
    assert n["pdf_y"] == 20.25
    assert n["lat"] == 43.7
    assert n["lon"] == -79.2
    assert n["name"] == "A"


def test_normalize_legacy_flat_control_point():
    raw = {"name": "B", "pdf_x": 1, "pdf_y": 2, "lat": 40.0, "lon": -70.0}
    n = normalize_control_point(raw)
    assert n["lon"] == -70.0
    assert n["pdf_x"] == 1.0


def test_cluster_indices_merges_neighbors():
    points = [(0.0, 0.0), (5.0, 0.0), (100.0, 100.0)]
    groups = _cluster_indices(points, radius=10)
    assert len(groups) == 2
    sizes = sorted(len(g) for g in groups)
    assert sizes == [1, 2]


def test_pair_one_to_one_assigns_closest():
    candidates = [
        {"value": 14, "x": 100.0, "y": 100.0, "size": 0.177},
        {"value": 17, "x": 200.0, "y": 100.0, "size": 0.177},
    ]
    labels = [
        {"label": "4/4", "type": "4-SPIGOT TAP", "x": 102.0, "y": 120.0},
        {"label": "8/8", "type": "8-SPIGOT TAP", "x": 201.0, "y": 118.0},
    ]
    matches = pair_one_to_one(candidates, labels, max_dist=50)
    assert len(matches) == 2
    assigned_values = {candidates[vi]["value"] for vi, _, _ in matches}
    assert assigned_values == {14, 17}


def test_pairing_cost_penalizes_value_below_label():
    cand = {"x": 0.0, "y": 20.0}
    lbl = {"x": 0.0, "y": 0.0}
    base = pairing_cost(cand, lbl, [cand])
    above = {"x": 0.0, "y": -10.0}
    cost_above = pairing_cost(above, lbl, [above])
    assert base > cost_above


def test_dedupe_keeps_parallel_same_value():
    taps = [
        {"value": 14, "x": 100.0, "y": 100.0, "type_source": "spigot_label", "label_dist_px": 5},
        {"value": 14, "x": 112.0, "y": 100.0, "type_source": "spigot_label", "label_dist_px": 5},
        {"value": 14, "x": 101.0, "y": 100.5, "type_source": "shape", "label_dist_px": 0},
    ]
    kept = dedupe_taps(taps)
    assert len(kept) == 2  # near-duplicate dropped; 12pt neighbor kept


def test_geometry_helpers():
    s = (0.0, 0.0, 3.0, 4.0)
    assert seg_len(s) == pytest.approx(5.0)
    assert seg_mid(s) == (1.5, 2.0)
    assert ang_diff(0.0, math.pi / 2) == pytest.approx(math.pi / 2)


def test_find_label_center_vertical():
    spans = [
        {"text": "4", "x": 10.0, "y": 8.0, "bbox": (8, 6, 12, 10), "size": 0.2},
        {"text": "/", "x": 10.0, "y": 12.0, "bbox": (9, 11, 11, 13), "size": 0.2},
        {"text": "4", "x": 10.0, "y": 16.0, "bbox": (8, 14, 12, 18), "size": 0.2},
    ]
    hit = find_label_center(spans, "4/4", near_x=10.0, near_y=12.0, radius=80)
    assert hit is not None
    assert hit[0] == pytest.approx(10.0)


def test_resolve_pdf_path_explicit(tmp_path, monkeypatch):
    monkeypatch.delenv("HH_PDF_PATH", raising=False)
    monkeypatch.delenv("PDF_PATH", raising=False)
    target = tmp_path / "drawing.pdf"
    target.write_bytes(b"%PDF")
    assert resolve_pdf_path(target) == target.resolve()


def test_splitter_helpers_horiz_vert():
    from extraction.detectors.splitters import _is_horiz, _is_vert

    assert _is_horiz((0.0, 0.0, 5.0, 0.1))
    assert _is_vert((0.0, 0.0, 0.1, 5.0))
    assert not _is_horiz((0.0, 0.0, 1.0, 5.0))


def test_splitter_digit_2_inside():
    from extraction.detectors.splitters import _has_digit_2

    spans = [
        {"text": "2", "x": 10.0, "y": 8.0, "size": 0.08},
        {"text": "2", "x": 100.0, "y": 100.0, "size": 0.08},
    ]
    assert _has_digit_2(spans, 10.0, 10.0, rad=5.0) is True
    assert _has_digit_2(spans, 50.0, 50.0, rad=5.0) is False


def test_find_spigot_labels_partial_ports():
    """Plant taps often use 1/4, 3/4, 6/8 — not only equal 4/4 / 8/8."""
    from extraction.detectors.taps import find_spigot_labels

    spans = [
        {"text": "1", "x": 10.0, "y": 10.0, "bbox": (8, 8, 11, 12), "size": 0.15},
        {"text": "/", "x": 12.0, "y": 10.0, "bbox": (11, 8, 13, 12), "size": 0.13},
        {"text": "4", "x": 14.0, "y": 10.0, "bbox": (13, 8, 16, 12), "size": 0.15},
        {"text": "6", "x": 30.0, "y": 10.0, "bbox": (28, 8, 31, 12), "size": 0.15},
        {"text": "/", "x": 32.0, "y": 10.0, "bbox": (31, 8, 33, 12), "size": 0.13},
        {"text": "8", "x": 34.0, "y": 10.0, "bbox": (33, 8, 36, 12), "size": 0.15},
        # 0/0 must not become a spigot label
        {"text": "0", "x": 50.0, "y": 10.0, "bbox": (48, 8, 51, 12), "size": 0.15},
        {"text": "/", "x": 52.0, "y": 10.0, "bbox": (51, 8, 53, 12), "size": 0.13},
        {"text": "0", "x": 54.0, "y": 10.0, "bbox": (53, 8, 56, 12), "size": 0.15},
    ]
    labels = find_spigot_labels(spans)
    found = {l["label"] for l in labels}
    assert "1/4" in found
    assert "6/8" in found
    assert "0/0" not in found


def test_find_spigot_labels_rejects_self_paired_digits():
    """A digit overlapping '/' must not invent phantom 2/2 next to real 2/4."""
    from extraction.detectors.taps import find_spigot_labels

    # Rotated/diagonal 2/4: digit boxes nearly touch the slash (gap allowance -8).
    two = {"text": "2", "x": 10.0, "y": 10.0, "bbox": (8.0, 8.0, 12.5, 12.0), "size": 0.15}
    slash = {"text": "/", "x": 12.0, "y": 10.5, "bbox": (11.0, 8.5, 13.0, 12.5), "size": 0.13}
    four = {"text": "4", "x": 14.5, "y": 11.0, "bbox": (13.0, 9.0, 16.0, 13.0), "size": 0.15}
    labels = find_spigot_labels([two, slash, four])
    found = {l["label"] for l in labels}
    assert "2/4" in found
    assert "2/2" not in found
    assert "4/4" not in found


def test_nearest_compatible_label_backfill():
    from extraction.detectors.taps import _nearest_compatible_label

    labels = [
        {"label": "8/8", "type": "8-SPIGOT TAP", "x": 100.0, "y": 100.0},
        {"label": "1/4", "type": "4-SPIGOT TAP", "x": 10.0, "y": 12.0},
    ]
    hit = _nearest_compatible_label(labels, 12.0, 10.0, "4-SPIGOT TAP", max_dist=40)
    assert hit is not None
    assert hit[0]["label"] == "1/4"
    assert _nearest_compatible_label(labels, 12.0, 10.0, "8-SPIGOT TAP", max_dist=40) is None


def test_splitter_rejects_pole_legend_text():
    from extraction.detectors.splitters import _is_pole_like_circle

    spans = [
        {"text": "NEW UTILITY POLE", "x": 30.0, "y": 10.0, "size": 0.1},
        {"text": "R", "x": 10.0, "y": 10.0, "size": 0.12},
    ]
    assert _is_pole_like_circle([], spans, 10.0, 10.0, rad=5.0) is True
    assert (
        _is_pole_like_circle(
            [],
            [{"text": "TV104", "x": 12.0, "y": 12.0, "size": 0.1}],
            10.0,
            10.0,
            rad=5.0,
        )
        is False
    )

