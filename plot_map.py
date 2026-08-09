"""
Interactive telecom network map — equipment-agnostic GIS viewer.

Pipeline:
    equipment_report.json  →  georeference  →  map_package/ (zippable)

Usage:
    python3 plot_map.py
    python3 plot_map.py --geocode          # refresh control points
    python3 plot_map.py --page 1
    python3 plot_map.py --draw-lines       # extract + draw PDF cable strokes
    python3 plot_map.py --no-lines         # force skip lines
    python3 plot_map.py --no-zip           # skip map_package.zip
"""

from __future__ import annotations

import argparse
import html
import json
import math
import shutil
from pathlib import Path

import fitz
import folium
import yaml

from georeference import (
    compute_affine_transform,
    enrich_equipment_report,
    load_control_points,
    pdf_to_gps,
    save_control_points,
    validate_transform,
)
from shared.env import load_dotenv, get_google_maps_api_key
from shared.geocode import geocode_address, geocode_provider_label
from shared.paths import get_paths
from plot_google_map import build_google_maps_html

BASE = Path(__file__).resolve().parent
_paths = get_paths()
PDF_PATH = _paths.pdf
REPORT_JSON = _paths.report
CONTROL_JSON = _paths.control_points
CONFIG_YAML = _paths.config_yaml
SRC_TAP_CROPS = _paths.tap_crops
SRC_EQUIPMENT_CROPS = _paths.equipment_crops

DEFAULT_ANCHORS = [
    ("Sandown Lane, Scarborough, Toronto, Ontario, Canada", 722, 234),
    ("Claremore Avenue, Scarborough, Toronto, Ontario, Canada", 606, 324),
    ("Highview Avenue, Scarborough, Toronto, Ontario, Canada", 542, 740),
    ("Danforth Road, Scarborough, Toronto, Ontario, Canada", 473, 1195),
    ("Kingston Road, Scarborough, Toronto, Ontario, Canada", 1500, 600),
]


def load_map_config() -> dict:
    if CONFIG_YAML.exists():
        with CONFIG_YAML.open() as f:
            return yaml.safe_load(f)
    return {}


def geocode_anchors() -> list[dict]:
    points = []
    for query, pdf_x, pdf_y in DEFAULT_ANCHORS:
        result = geocode_address([query])
        if not result:
            print(f"  Geocode failed: {query}")
            continue
        lat, lon, matched, provider = result
        points.append({
            "name": query.split(",")[0],
            "pdf": {"x": pdf_x, "y": pdf_y},
            "gps": {"lat": lat, "lng": lon},
            "query": matched,
            "source": f"plot_map_{provider}",
        })
        print(f"  {query[:42]:42} → {lat:.6f}, {lon:.6f}")
    return points


def refresh_control_points(geocode: bool) -> list[dict]:
    if geocode:
        print(
            "Note: --geocode uses legacy DEFAULT_ANCHORS. Prefer:\n"
            "  python3 build_control_points.py --apartments\n"
            "then re-run plot_map without --geocode."
        )
        print(f"Geocoding control points ({geocode_provider_label()})...")
        points = geocode_anchors()
        save_control_points(points, CONTROL_JSON)
        print(f"Saved → {CONTROL_JSON}")
    elif not CONTROL_JSON.exists():
        raise FileNotFoundError(
            f"No control points at {CONTROL_JSON}.\n"
            "Build from apartment geocodes (no hardcoded anchors):\n"
            "  python3 build_control_points.py --apartments\n"
            "  python3 plot_map.py"
        )
    return load_control_points(CONTROL_JSON)


def equipment_color(item: dict, config: dict) -> str:
    colors = config.get("equipment_colors", {})
    eq = item.get("equipment", "SPIGOT TAP")
    if eq in colors and isinstance(colors[eq], dict):
        subtype = item.get("subtype", "")
        return colors[eq].get(subtype, colors[eq].get("default", "#374151"))
    if eq in colors and isinstance(colors[eq], str):
        return colors[eq]
    return colors.get("default", "#374151")


def equipment_display_title(item: dict) -> str:
    """Human title for hover/tooltip — works for taps and non-taps."""
    if item.get("equipment") == "SPIGOT TAP" and item.get("value") is not None:
        subtype = item.get("subtype", item.get("type", "TAP"))
        return f"{item['value']} dB · {subtype}"
    if item.get("label"):
        return str(item["label"])
    eq = item.get("equipment", "Equipment")
    subtype = item.get("subtype")
    if subtype and subtype != eq:
        return f"{eq} · {subtype}"
    return str(eq)


def equipment_layer_name(item: dict) -> str:
    """FeatureGroup / filter key."""
    eq = item.get("equipment", "Other")
    subtype = item.get("subtype")
    if eq == "SPIGOT TAP" and subtype:
        return subtype
    if eq == "FIBRE SPLICE" and subtype:
        return f"SPLICE · {subtype}"
    if eq == "SPLITTER" and subtype:
        return f"{subtype} SPLITTER"
    return subtype or eq


def equipment_hover_key(item: dict) -> str:
    geo = item["geo"]
    # Include id so co-located markers (tap + terminator) don't collide
    return f"{geo['lat']:.6f},{geo['lng']:.6f}|{item.get('id', '')}"


def build_tooltip_html(item: dict) -> str:
    """Rich hover card: title, type, crop name, thumbnail."""
    title = html.escape(equipment_display_title(item))
    eq = html.escape(str(item.get("equipment", "—")))
    subtype = html.escape(str(item.get("subtype", item.get("type", "—"))))
    crop_name = html.escape(str(item.get("crop_filename", "—")))
    conf = item.get("confidence", "—")
    page = item.get("page", "?")
    eq_id = html.escape(str(item.get("id", "")))
    crop = item.get("crop_image")

    meta_bits = [f"<b>{eq}</b>"]
    if item.get("spigot_label"):
        meta_bits.append(f"<b>Spigot:</b> {html.escape(str(item['spigot_label']))}")
    if item.get("attached_tap_value") is not None:
        meta_bits.append(f"<b>Near tap:</b> {item['attached_tap_value']} dB")
    meta_bits.append(f"<b>Page:</b> {page} &nbsp; <b>Conf:</b> {conf}")

    img_block = ""
    if crop:
        img_block = (
            f"<img src='{html.escape(crop)}' width='200' "
            f"style='display:block;margin:6px 0 4px;border:1px solid #ddd;border-radius:4px'>"
        )

    return f"""
    <div style="font:12px/1.4 sans-serif;max-width:220px">
      <div style="font-size:15px;font-weight:700;color:#111">
        {title}
      </div>
      <div>{' &nbsp;·&nbsp; '.join(meta_bits)}</div>
      {img_block}
      <div style="font-size:10px;color:#555;word-break:break-all">
        {crop_name}
      </div>
      <div style="font-size:10px;color:#888">{eq_id}</div>
    </div>
    """


def build_popup_html(item: dict) -> str:
    geo = item.get("geo", {})
    pdf = item.get("pdf", {})
    lines = [
        f"<b>{html.escape(equipment_display_title(item))}</b>",
        f"<hr style='margin:4px 0'>",
        f"<b>ID:</b> {html.escape(str(item.get('id', '—')))}",
        f"<b>Equipment:</b> {html.escape(str(item.get('equipment', '—')))}",
        f"<b>Type:</b> {html.escape(str(item.get('type', item.get('subtype', '—'))))}",
    ]
    if item.get("value") is not None:
        lines.append(f"<b>Tap value:</b> {item['value']} dB")
    if item.get("spigot_label"):
        lines.append(f"<b>Spigot:</b> {html.escape(str(item['spigot_label']))}")
    if item.get("attached_tap_value") is not None:
        lines.append(f"<b>Near tap:</b> {item['attached_tap_value']} dB")
    if item.get("crop_filename"):
        lines.append(
            f"<b>Crop:</b> <code>{html.escape(str(item['crop_filename']))}</code>"
        )
    lines += [
        f"<b>Page:</b> {item.get('page', '?')}",
        f"<b>PDF:</b> ({pdf.get('x', '?')}, {pdf.get('y', '?')})",
        f"<b>GPS:</b> {geo.get('lat', '?'):.6f}, {geo.get('lng', '?'):.6f}",
        f"<b>Confidence:</b> {item.get('confidence', '—')}",
    ]
    crop = item.get("crop_image")
    if crop:
        lines.append(
            f"<br><img src='{html.escape(crop)}' width='220' "
            f"style='margin-top:6px;border:1px solid #ccc'>"
        )
    return "<br>".join(lines)


def extract_trunk_lines(page, tform, config: dict) -> list[dict]:
    """
    Trace plant cable / construction linework from PDF vector strokes → GeoJSON.

    PyMuPDF encodes straight strokes as ('l', p1, p2). Older code only read p1,
    and required stroke width ≥ 1.2 — but this plan uses width≈0 black vectors,
    so extraction returned 0 segments.
    """
    cable_cfg = config.get("cables", {})
    min_width = float(cable_cfg.get("min_stroke_width", 0.0))
    min_len = float(cable_cfg.get("min_segment_length", 25))
    join_tol = float(cable_cfg.get("join_tolerance_pt", 2.5))
    max_gray = float(cable_cfg.get("max_gray", 0.25))  # drop light lot lines
    geo_cfg = config.get("geocode") or {}
    bbox = geo_cfg.get("map_bbox") or cable_cfg.get("map_bbox")
    if bbox and len(bbox) == 4:
        x0, y0, x1, y1 = [float(v) for v in bbox]
    else:
        r = page.rect
        x0, y0, x1, y1 = float(r.x0), float(r.y0), float(r.x1), float(r.y1)

    def _lum(color) -> float:
        if not color or not isinstance(color, (list, tuple)) or len(color) < 3:
            return 0.0
        return (float(color[0]) + float(color[1]) + float(color[2])) / 3.0

    def _in_bbox(px: float, py: float) -> bool:
        return x0 <= px <= x1 and y0 <= py <= y1

    raw_segs: list[tuple[tuple[float, float], tuple[float, float]]] = []
    for path in page.get_drawings():
        width = float(path.get("width") or 0.0)
        if width < min_width:
            continue
        if _lum(path.get("color")) > max_gray:
            continue
        for item in path.get("items") or []:
            if item[0] != "l" or len(item) < 3:
                continue
            p1, p2 = item[1], item[2]
            a = (float(p1.x), float(p1.y))
            b = (float(p2.x), float(p2.y))
            if not (_in_bbox(a[0], a[1]) or _in_bbox(b[0], b[1])):
                continue
            if math.hypot(b[0] - a[0], b[1] - a[1]) < 2.0:
                continue
            raw_segs.append((a, b))

    # Also take long thin filled bars (some trunks are solid fills, not strokes)
    for path in page.get_drawings():
        fill = path.get("fill")
        if not fill or _lum(fill) > max_gray:
            continue
        rect = path.get("rect")
        if not rect:
            continue
        rx0, ry0, rx1, ry1 = float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)
        cx, cy = (rx0 + rx1) / 2.0, (ry0 + ry1) / 2.0
        if not _in_bbox(cx, cy):
            continue
        w, h = abs(rx1 - rx0), abs(ry1 - ry0)
        long, short = max(w, h), min(w, h)
        if long < min_len or short <= 0 or short > 8 or long / short < 4:
            continue
        if w >= h:
            raw_segs.append(((rx0, cy), (rx1, cy)))
        else:
            raw_segs.append(((cx, ry0), (cx, ry1)))

    polylines = _chain_segments(raw_segs, join_tol=join_tol)

    features = []
    for pts in polylines:
        length = sum(
            math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
            for i in range(len(pts) - 1)
        )
        if length < min_len:
            continue
        coords = []
        for x, y in pts:
            lat, lon = pdf_to_gps(tform, x, y)
            coords.append([lon, lat])
        features.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": coords},
            "properties": {
                "kind": "cable_stroke",
                "length_pt": round(length, 1),
            },
        })
    return features


def _chain_segments(
    segs: list[tuple[tuple[float, float], tuple[float, float]]],
    *,
    join_tol: float = 2.5,
) -> list[list[tuple[float, float]]]:
    """Greedy endpoint chaining so dashed/broken strokes become longer polylines."""
    if not segs:
        return []

    # Union-Find over segment endpoints via a spatial grid for near-matches.
    points: list[tuple[float, float]] = []
    seg_idx: list[tuple[int, int]] = []
    for a, b in segs:
        ia, ib = len(points), len(points) + 1
        points.extend([a, b])
        seg_idx.append((ia, ib))

    parent = list(range(len(points)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    cell = max(join_tol, 0.5)
    grid: dict[tuple[int, int], list[int]] = {}
    for i, (x, y) in enumerate(points):
        key = (int(x // cell), int(y // cell))
        grid.setdefault(key, []).append(i)

    for i, (x, y) in enumerate(points):
        gx, gy = int(x // cell), int(y // cell)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for j in grid.get((gx + dx, gy + dy), []):
                    if j <= i:
                        continue
                    px, py = points[j]
                    if math.hypot(x - px, y - py) <= join_tol:
                        union(i, j)

    # Group segments into connected components, then order each into a polyline
    from collections import defaultdict

    comp_segs: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for ia, ib in seg_idx:
        comp_segs[find(ia)].append((ia, ib))

    chains: list[list[tuple[float, float]]] = []
    for segs_in_comp in comp_segs.values():
        # Build adjacency of endpoints (using component root of each point)
        adj: dict[int, list[int]] = defaultdict(list)
        for ia, ib in segs_in_comp:
            adj[ia].append(ib)
            adj[ib].append(ia)

        # Walk from degree-1 nodes (or any if loop)
        visited_edge: set[tuple[int, int]] = set()

        def edge_key(u: int, v: int) -> tuple[int, int]:
            return (u, v) if u < v else (v, u)

        starts = [n for n, nbrs in adj.items() if len(nbrs) == 1] or list(adj.keys())[:1]
        used_nodes: set[int] = set()
        for start in starts:
            if start in used_nodes and all(
                edge_key(start, n) in visited_edge for n in adj[start]
            ):
                continue
            path = [start]
            cur = start
            while True:
                used_nodes.add(cur)
                nxt = None
                for n in adj[cur]:
                    ek = edge_key(cur, n)
                    if ek not in visited_edge:
                        visited_edge.add(ek)
                        nxt = n
                        break
                if nxt is None:
                    break
                path.append(nxt)
                cur = nxt
            if len(path) >= 2:
                chains.append([points[i] for i in path])

        # leftover unvisited edges as simple pairs
        for ia, ib in segs_in_comp:
            ek = edge_key(ia, ib)
            if ek not in visited_edge:
                visited_edge.add(ek)
                chains.append([points[ia], points[ib]])

    return chains


def equipment_to_geojson(equipment: list[dict]) -> dict:
    features = []
    for item in equipment:
        geo = item.get("geo", {})
        if not geo:
            continue
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [geo["lng"], geo["lat"]],
            },
            "properties": {k: v for k, v in item.items() if k != "geo"},
        })
    return {"type": "FeatureCollection", "features": features}


def _filter_default_on(layer_name: str, item_sample: dict, config: dict) -> bool:
    defaults = config.get("filter_defaults", {})
    eq = item_sample.get("equipment", "")
    subtype = item_sample.get("subtype", "")
    eq_def = defaults.get(eq, True)
    if isinstance(eq_def, dict):
        return bool(eq_def.get(subtype, True))
    return bool(eq_def)


def build_filter_panel(equipment: list[dict], config: dict) -> str:
    """HTML sidebar for equipment type filters."""
    by_layer: dict[str, dict] = {}
    for item in equipment:
        name = equipment_layer_name(item)
        by_layer.setdefault(name, item)
    checks = []
    for st in sorted(by_layer):
        checked = "checked" if _filter_default_on(st, by_layer[st], config) else ""
        checks.append(
            f'<label style="display:block;margin:4px 0">'
            f'<input type="checkbox" class="eq-filter" data-subtype="{html.escape(st)}" {checked}> '
            f"{html.escape(st)}"
            f"</label>"
        )
    return f"""
    <div id="filter-panel" style="
        position:fixed;top:10px;right:10px;z-index:9999;
        background:white;padding:12px 14px;border-radius:8px;
        box-shadow:0 2px 8px rgba(0,0,0,.25);font:13px sans-serif;max-width:240px;
        max-height:70vh;overflow:auto">
      <b>Equipment filters</b>
      {''.join(checks)}
    </div>
  """


def build_hover_preview_panel() -> str:
    return """
    <div id="hover-preview" style="
        display:none; position:fixed; bottom:72px; right:12px; z-index:10000;
        background:#fff; padding:12px 14px; border-radius:10px;
        box-shadow:0 4px 20px rgba(0,0,0,.28); font:13px/1.45 sans-serif;
        max-width:260px; pointer-events:none">
      <div id="hp-title" style="font-size:16px;font-weight:700;margin-bottom:4px"></div>
      <div id="hp-meta" style="color:#333;margin-bottom:6px"></div>
      <img id="hp-img" style="display:none;width:220px;border:1px solid #ddd;border-radius:6px">
      <div id="hp-filename" style="font-size:10px;color:#666;margin-top:6px;word-break:break-all"></div>
    </div>
    """


def build_hover_script(equipment: list[dict], map_id: str) -> str:
    """Fixed preview panel + bind CircleMarker mouseover."""
    eq_data = {}
    for item in equipment:
        if not item.get("geo"):
            continue
        eq_data[equipment_hover_key(item)] = {
            "title": equipment_display_title(item),
            "equipment": item.get("equipment"),
            "subtype": item.get("subtype", item.get("type")),
            "spigot_label": item.get("spigot_label"),
            "page": item.get("page"),
            "confidence": item.get("confidence"),
            "crop_image": item.get("crop_image"),
            "crop_filename": item.get("crop_filename", ""),
            "id": item.get("id", ""),
            "lat": item["geo"]["lat"],
            "lng": item["geo"]["lng"],
        }
    data_json = json.dumps(eq_data)

    return f"""
    <style>
      .leaflet-tooltip.tap-tooltip {{
        padding: 8px 10px !important;
        border-radius: 8px !important;
        box-shadow: 0 3px 14px rgba(0,0,0,.22) !important;
        border: 1px solid #ccc !important;
        max-width: none !important;
        white-space: normal !important;
      }}
      .leaflet-interactive:hover {{
        cursor: pointer;
      }}
    </style>
    <script>
    (function() {{
      var EQ_DATA = {data_json};
      var panel = document.getElementById('hover-preview');
      var title = document.getElementById('hp-title');
      var meta = document.getElementById('hp-meta');
      var img = document.getElementById('hp-img');
      var fname = document.getElementById('hp-filename');

      function findByLatLng(lat, lng) {{
        var best = null, bestD = 1e9;
        Object.keys(EQ_DATA).forEach(function(k) {{
          var d = EQ_DATA[k];
          var dist = Math.hypot(d.lat - lat, d.lng - lng);
          if (dist < bestD) {{ bestD = dist; best = d; }}
        }});
        return bestD < 1e-5 ? best : null;
      }}

      function showPreview(d) {{
        if (!d) return;
        title.textContent = d.title;
        meta.innerHTML = '<b>' + (d.equipment || '') + '</b>'
          + (d.spigot_label ? ('<br><b>Spigot:</b> ' + d.spigot_label) : '')
          + '<br><b>Page:</b> ' + d.page
          + ' &nbsp; <b>Conf:</b> ' + d.confidence
          + '<br><span style="font-size:10px;color:#888">' + d.id + '</span>';
        fname.textContent = d.crop_filename || '';
        if (d.crop_image) {{
          img.src = d.crop_image;
          img.style.display = 'block';
        }} else {{
          img.style.display = 'none';
        }}
        panel.style.display = 'block';
      }}

      function hidePreview() {{
        panel.style.display = 'none';
      }}

      function bindMarkers() {{
        var map = window.{map_id};
        if (!map) return;
        map.eachLayer(function(layer) {{
          if (layer instanceof L.CircleMarker) {{
            layer.on('mouseover', function(e) {{
              showPreview(findByLatLng(e.latlng.lat, e.latlng.lng));
            }});
            layer.on('mouseout', hidePreview);
          }}
        }});
      }}

      setTimeout(bindMarkers, 600);
    }})();
    </script>
    """


def build_accuracy_panel(accuracy: dict, georef_summary: dict | None) -> str:
    warn = accuracy.get("warning", False)
    color = "#b45309" if warn else "#15803d"
    msg = accuracy.get("warning_message") or "Transform within tolerance"
    return f"""
    <div style="
        position:fixed;bottom:10px;left:10px;z-index:9999;
        background:white;padding:10px 14px;border-radius:8px;
        box-shadow:0 2px 8px rgba(0,0,0,.25);font:12px sans-serif;max-width:280px">
      <b>Georef accuracy</b><br>
      Mean error: <b>{accuracy.get('mean_error_m', '?')} m</b><br>
      Max error: {accuracy.get('max_error_m', '?')} m<br>
      RMSE: {accuracy.get('rmse_m', '?')} m<br>
      Control points: {accuracy.get('control_point_count', '?')}<br>
      <span style="color:{color}">{msg}</span>
    </div>
  """


def build_map(
    equipment: list[dict],
    control_points: list[dict],
    accuracy: dict,
    line_features: list[dict] | None,
    config: dict,
) -> folium.Map:
    cfg_map = config.get("map", {})
    marker_cfg = config.get("marker", {})
    cable_cfg = config.get("cables", {})

    lats = [e["geo"]["lat"] for e in equipment if e.get("geo")]
    lons = [e["geo"]["lng"] for e in equipment if e.get("geo")]
    center = [sum(lats) / len(lats), sum(lons) / len(lons)]

    m = folium.Map(
        location=center,
        zoom_start=cfg_map.get("default_center_zoom", 15),
        tiles=None,
        control_scale=True,
    )

    tile_cfg = config.get("tiles", {}) or {}
    layers = list(tile_cfg.get("layers") or [])
    default_name = tile_cfg.get("default")
    # Folium shows the last base layer added; put the configured default last.
    if default_name and layers:
        preferred = [L for L in layers if L.get("name") == default_name]
        others = [L for L in layers if L.get("name") != default_name]
        layers = others + preferred
    for layer in layers:
        folium.TileLayer(
            tiles=layer["url"],
            attr=layer.get("attribution", ""),
            name=layer["name"],
            overlay=False,
            control=True,
            max_zoom=21,
        ).add_to(m)

    if not layers:
        folium.TileLayer("OpenStreetMap").add_to(m)

    groups: dict[str, folium.FeatureGroup] = {}
    for item in equipment:
        geo = item.get("geo")
        if not geo:
            continue
        layer_name = equipment_layer_name(item)
        if layer_name not in groups:
            groups[layer_name] = folium.FeatureGroup(name=layer_name, show=True)
        color = equipment_color(item, config)
        marker = folium.CircleMarker(
            location=[geo["lat"], geo["lng"]],
            radius=marker_cfg.get("radius", 9),
            color=color,
            fill=True,
            fill_color=color,
            fill_opacity=marker_cfg.get("fill_opacity", 0.9),
            weight=2,
            popup=folium.Popup(build_popup_html(item), max_width=300),
            tooltip=folium.Tooltip(
                build_tooltip_html(item),
                sticky=True,
                class_name="tap-tooltip",
            ),
        )
        marker.add_to(groups[layer_name])

    for grp in groups.values():
        grp.add_to(m)

    if line_features and cable_cfg.get("enabled", True):
        folium.GeoJson(
            {"type": "FeatureCollection", "features": line_features},
            name="Cable lines",
            style_function=lambda _: {
                "color": cable_cfg.get("color", "#1a1a1a"),
                "weight": cable_cfg.get("weight", 3),
                "opacity": cable_cfg.get("opacity", 0.7),
            },
        ).add_to(m)

    for cp in control_points:
        folium.Marker(
            location=[cp["lat"], cp["lon"]],
            popup=f"Control: {cp['name']}",
            icon=folium.Icon(color="lightgray", icon="map-pin", prefix="fa"),
        ).add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)

    map_id = m.get_name()
    filter_html = build_filter_panel(equipment, config)
    accuracy_html = build_accuracy_panel(accuracy, None)
    preview_html = build_hover_preview_panel()
    hover_js = build_hover_script(equipment, map_id)
    m.get_root().html.add_child(
        folium.Element(filter_html + preview_html + accuracy_html + hover_js)
    )

    return m


def _resolve_crop_source(crop_image: str | None, crop_filename: str | None) -> Path | None:
    """Find a crop file on disk from report path or filename."""
    candidates: list[Path] = []
    if crop_image:
        raw = str(crop_image).replace("\\", "/")
        # strip leading ../ used by older maps/ layout
        while raw.startswith("../"):
            raw = raw[3:]
        candidates.append(BASE / raw)
        candidates.append(Path(raw))
    if crop_filename:
        name = Path(str(crop_filename)).name
        candidates.append(SRC_TAP_CROPS / name)
        candidates.append(SRC_EQUIPMENT_CROPS / name)
    for path in candidates:
        if path.is_file():
            return path
    return None


def package_equipment_for_share(
    equipment: list[dict],
    package_dir: Path,
) -> tuple[list[dict], int]:
    """
    Copy crop images into package_dir and rewrite crop_image to portable
    relative paths (tap_crops/... or equipment_crops/...) next to the HTML.
    """
    tap_dst = package_dir / "tap_crops"
    eq_dst = package_dir / "equipment_crops"
    tap_dst.mkdir(parents=True, exist_ok=True)
    eq_dst.mkdir(parents=True, exist_ok=True)

    portable: list[dict] = []
    copied = 0
    for item in equipment:
        row = dict(item)
        src = _resolve_crop_source(row.get("crop_image"), row.get("crop_filename"))
        if src is None:
            portable.append(row)
            continue

        # Prefer tap_crops naming when source lives there
        if SRC_TAP_CROPS in src.parents or src.parent.name == "tap_crops":
            rel_dir = "tap_crops"
            dest = tap_dst / src.name
        else:
            rel_dir = "equipment_crops"
            dest = eq_dst / src.name

        if not dest.exists() or dest.stat().st_mtime < src.stat().st_mtime:
            shutil.copy2(src, dest)
            copied += 1

        row["crop_filename"] = src.name
        row["crop_image"] = f"{rel_dir}/{src.name}"
        portable.append(row)

    return portable, copied


def write_share_readme(package_dir: Path) -> None:
    (package_dir / "README.txt").write_text(
        "Network map package\n"
        "===================\n"
        "1. Keep this folder together (do not move network_map.html alone).\n"
        "2. Open network_map.html in a browser (uses Google Maps JavaScript API).\n"
        "3. Crop images load from tap_crops/ and equipment_crops/ beside the HTML.\n"
        "4. Enable Maps JavaScript API on the key baked into the HTML at build time.\n"
        "5. To share: zip this whole folder (or use map_package.zip).\n"
        "   Basemap tiles need internet.\n",
        encoding="utf-8",
    )


def make_package_zip(package_dir: Path, zip_path: Path) -> Path:
    """Create zip of package_dir contents; zip opens as map_package/…"""
    if zip_path.exists():
        zip_path.unlink()
    # make_archive adds .zip; pass stem path
    stem = zip_path.with_suffix("")
    archive = shutil.make_archive(str(stem), "zip", root_dir=str(package_dir.parent), base_dir=package_dir.name)
    return Path(archive)


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Plot georeferenced telecom equipment")
    parser.add_argument("--geocode", action="store_true", help="Refresh control points")
    parser.add_argument("--page", type=int, default=None, help="Filter by PDF page")
    parser.add_argument("--pdf", type=Path, default=None, help="Source PDF for cable lines")
    parser.add_argument(
        "--draw-lines",
        action="store_true",
        help="Extract PDF cable strokes and draw them on the map (overrides cables.draw_lines)",
    )
    parser.add_argument(
        "--no-lines",
        action="store_true",
        help="Force skip cable line extraction/drawing",
    )
    parser.add_argument("--no-enrich", action="store_true", help="Skip re-enriching report")
    parser.add_argument("--no-zip", action="store_true", help="Skip writing map_package.zip")
    parser.add_argument(
        "--folium",
        action="store_true",
        help="Use Folium HTML instead of official Google Maps JavaScript API",
    )
    args = parser.parse_args()

    get_paths.cache_clear()
    paths = get_paths(args.pdf)
    global PDF_PATH, REPORT_JSON, CONTROL_JSON, SRC_TAP_CROPS, SRC_EQUIPMENT_CROPS
    PDF_PATH = paths.pdf
    REPORT_JSON = paths.report
    CONTROL_JSON = paths.control_points
    SRC_TAP_CROPS = paths.tap_crops
    SRC_EQUIPMENT_CROPS = paths.equipment_crops

    config = load_map_config()
    cfg_map = config.get("map", {})
    warn_m = cfg_map.get("warn_if_mean_error_m", 5.0)

    control = refresh_control_points(args.geocode)
    tform = compute_affine_transform(control)
    accuracy = validate_transform(control, tform, warn_m)

    with REPORT_JSON.open() as f:
        report = json.load(f)

    if not args.no_enrich:
        report = enrich_equipment_report(report, tform, accuracy)
        REPORT_JSON.write_text(json.dumps(report, indent=2) + "\n")

    equipment = report.get("equipment", [])
    if not equipment:
        from georeference import enrich_tap_record

        equipment = [
            enrich_tap_record(t, tform, i)
            for i, t in enumerate(report.get("taps", []), 1)
        ]

    if args.page:
        equipment = [e for e in equipment if e.get("page") == args.page]

    print(f"\nPlotting {len(equipment)} equipment items...")
    print(
        f"Georef: mean={accuracy['mean_error_m']}m  "
        f"max={accuracy['max_error_m']}m  rmse={accuracy['rmse_m']}m"
    )
    if accuracy["warning"]:
        print(f"⚠️  {accuracy['warning_message']}")

    line_features = []
    cable_cfg = config.get("cables", {}) or {}
    cable_cfg_enabled = bool(cable_cfg.get("enabled", True))
    # Flag-based: CLI --draw-lines OR config cables.draw_lines; --no-lines always wins
    draw_lines = (
        cable_cfg_enabled
        and not args.no_lines
        and (bool(args.draw_lines) or bool(cable_cfg.get("draw_lines", False)))
    )
    # Affine control points are for the plan sheet — only trace that page by default.
    line_pages = cable_cfg.get("pages") or [1]
    if draw_lines and PDF_PATH.exists():
        print("Extracting cable lines from PDF (--draw-lines / cables.draw_lines)...")
        with fitz.open(PDF_PATH) as doc:
            for page_num in line_pages:
                if page_num < 1 or page_num > len(doc):
                    continue
                page_lines = extract_trunk_lines(doc[page_num - 1], tform, config)
                for feat in page_lines:
                    feat.setdefault("properties", {})["page"] = page_num
                line_features.extend(page_lines)
        print(f"  {len(line_features)} segments across page(s) {line_pages}")
    elif args.no_lines:
        print("Cable lines skipped (--no-lines)")
    elif not cable_cfg_enabled:
        print("Cable lines skipped (cables.enabled: false)")
    else:
        print("Cable lines skipped (pass --draw-lines or set cables.draw_lines: true)")

    package_dir = BASE / cfg_map.get("package_dir", "map_package")
    package_dir.mkdir(parents=True, exist_ok=True)

    portable_equipment, n_copied = package_equipment_for_share(equipment, package_dir)
    print(f"Packaged {n_copied} crop image(s) into {package_dir.name}/")

    geojson = equipment_to_geojson(portable_equipment)
    if line_features:
        geojson["features"].extend(line_features)

    out_geojson = BASE / cfg_map.get("output_geojson", "map_package/network.geojson")
    out_geojson.parent.mkdir(parents=True, exist_ok=True)
    out_geojson.write_text(json.dumps(geojson, indent=2) + "\n")

    out_html = BASE / cfg_map.get("output_html", "map_package/network_map.html")
    out_html.parent.mkdir(parents=True, exist_ok=True)

    if args.folium:
        m = build_map(portable_equipment, control, accuracy, line_features, config)
        m.save(str(out_html))
        print("Map engine: Folium")
    else:
        api_key = get_google_maps_api_key()
        if not api_key:
            print("GOOGLE_MAPS_API_KEY missing — falling back to Folium.")
            m = build_map(portable_equipment, control, accuracy, line_features, config)
            m.save(str(out_html))
        else:
            lats = [e["geo"]["lat"] for e in portable_equipment if e.get("geo")]
            lons = [e["geo"]["lng"] for e in portable_equipment if e.get("geo")]
            center = (
                {"lat": sum(lats) / len(lats), "lng": sum(lons) / len(lons)}
                if lats
                else None
            )
            html_doc = build_google_maps_html(
                portable_equipment,
                control,
                accuracy,
                api_key=api_key,
                center=center,
                zoom=int(cfg_map.get("default_center_zoom", 16)),
                line_features=line_features if draw_lines else None,
                line_style={
                    "color": cable_cfg.get("color", "#1a1a1a"),
                    "weight": cable_cfg.get("weight", 2.5),
                    "opacity": cable_cfg.get("opacity", 0.75),
                },
                draw_lines=draw_lines,
            )
            out_html.write_text(html_doc, encoding="utf-8")
            print("Map engine: Google Maps JavaScript API")

    acc_path = BASE / cfg_map.get("accuracy_report", "map_package/georef_accuracy.json")
    acc_path.parent.mkdir(parents=True, exist_ok=True)
    acc_path.write_text(json.dumps(accuracy, indent=2) + "\n")

    write_share_readme(package_dir)

    zip_path = None
    if not args.no_zip:
        zip_path = BASE / cfg_map.get("output_zip", "map_package.zip")
        zip_path = make_package_zip(package_dir, zip_path)

    print(f"GeoJSON → {out_geojson}")
    print(f"Map     → {out_html}")
    print(f"Accuracy→ {acc_path}")
    if zip_path:
        print(f"Zip     → {zip_path}")
    print(f"\nOpen {out_html.relative_to(BASE)} in your browser.")
    print("To share: send map_package.zip (images stay with the map).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
