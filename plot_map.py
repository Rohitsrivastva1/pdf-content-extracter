"""
Interactive telecom network map — equipment-agnostic GIS viewer.

Pipeline:
    equipment_report.json  →  georeference  →  maps/network_map.html

Usage:
    python3 plot_map.py
    python3 plot_map.py --geocode          # refresh control points
    python3 plot_map.py --page 1
    python3 plot_map.py --no-lines
"""

from __future__ import annotations

import argparse
import html
import json
import math
import ssl
import time
from pathlib import Path

import certifi
import fitz
import folium
import yaml
from geopy.geocoders import Nominatim

from georeference import (
    compute_affine_transform,
    enrich_equipment_report,
    load_control_points,
    pdf_to_gps,
    save_control_points,
    validate_transform,
)

BASE = Path(__file__).resolve().parent
PDF_PATH = Path("/Users/rohitsrivastava/Downloads/T19C991A02_CS123878 (1).pdf")
REPORT_JSON = BASE / "equipment_report.json"
CONTROL_JSON = BASE / "control_points.json"
CONFIG_YAML = BASE / "configs" / "map_config.yaml"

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
    ctx = ssl.create_default_context(cafile=certifi.where())
    geolocator = Nominatim(user_agent="hh-telecom-gis-v2", ssl_context=ctx)
    points = []
    for query, pdf_x, pdf_y in DEFAULT_ANCHORS:
        time.sleep(1.1)
        loc = geolocator.geocode(query)
        if not loc:
            print(f"  Geocode failed: {query}")
            continue
        points.append({
            "name": query.split(",")[0],
            "pdf": {"x": pdf_x, "y": pdf_y},
            "gps": {"lat": loc.latitude, "lng": loc.longitude},
            "query": query,
        })
        print(f"  {query[:42]:42} → {loc.latitude:.6f}, {loc.longitude:.6f}")
    return points


def refresh_control_points(geocode: bool) -> list[dict]:
    if geocode or not CONTROL_JSON.exists():
        print("Geocoding control points (Nominatim)...")
        points = geocode_anchors()
        save_control_points(points, CONTROL_JSON)
        print(f"Saved → {CONTROL_JSON}")
    return load_control_points(CONTROL_JSON)


def equipment_color(item: dict, config: dict) -> str:
    colors = config.get("equipment_colors", {})
    eq = item.get("equipment", "SPIGOT TAP")
    if eq in colors and isinstance(colors[eq], dict):
        subtype = item.get("subtype", "")
        return colors[eq].get(subtype, colors[eq].get("default", "#374151"))
    return colors.get("default", "#374151")


def equipment_hover_key(item: dict) -> str:
    geo = item["geo"]
    return f"{geo['lat']:.6f},{geo['lng']:.6f}"


def build_tooltip_html(item: dict) -> str:
    """Rich hover card: value, type, crop name, thumbnail."""
    value = item.get("value", "?")
    subtype = html.escape(str(item.get("subtype", item.get("type", "?"))))
    spigot = html.escape(str(item.get("spigot_label", "—")))
    crop_name = html.escape(str(item.get("crop_filename", "—")))
    conf = item.get("confidence", "—")
    page = item.get("page", "?")
    eq_id = html.escape(str(item.get("id", "")))
    crop = item.get("crop_image")

    img_block = ""
    if crop:
        img_block = (
            f"<img src='{html.escape(crop)}' width='200' "
            f"style='display:block;margin:6px 0 4px;border:1px solid #ddd;border-radius:4px'>"
        )

    return f"""
    <div style="font:12px/1.4 sans-serif;max-width:220px">
      <div style="font-size:15px;font-weight:700;color:#111">
        {value} dB &nbsp;·&nbsp; {subtype}
      </div>
      <div><b>Spigot:</b> {spigot}</div>
      <div><b>Page:</b> {page} &nbsp; <b>Conf:</b> {conf}</div>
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
        f"<b>{item.get('equipment', 'Equipment')}</b>",
        f"<hr style='margin:4px 0'>",
        f"<b>ID:</b> {item.get('id', '—')}",
        f"<b>Type:</b> {item.get('type', item.get('subtype', '—'))}",
    ]
    if "value" in item:
        lines.append(f"<b>Tap value:</b> {item['value']} dB")
    if item.get("spigot_label"):
        lines.append(f"<b>Spigot:</b> {item['spigot_label']}")
    if item.get("crop_filename"):
        lines.append(f"<b>Crop:</b> <code>{item['crop_filename']}</code>")
    lines += [
        f"<b>Page:</b> {item.get('page', '?')}",
        f"<b>PDF:</b> ({pdf.get('x', '?')}, {pdf.get('y', '?')})",
        f"<b>GPS:</b> {geo.get('lat', '?'):.6f}, {geo.get('lng', '?'):.6f}",
        f"<b>Confidence:</b> {item.get('confidence', '—')}",
    ]
    crop = item.get("crop_image")
    if crop:
        lines.append(
            f"<br><img src='{crop}' width='220' "
            f"style='margin-top:6px;border:1px solid #ccc'>"
        )
    return "<br>".join(lines)


def extract_trunk_lines(page, tform, config: dict) -> list[dict]:
    cable_cfg = config.get("cables", {})
    min_width = cable_cfg.get("min_stroke_width", 1.2)
    min_len = cable_cfg.get("min_segment_length", 40)
    lines = []
    for path in page.get_drawings():
        width = path.get("width") or 0
        if width < min_width:
            continue
        items = path.get("items") or []
        current = []
        for item in items:
            op = item[0]
            if op == "l":
                pt = item[1]
                current.append((pt.x, pt.y))
            elif op == "m":
                if len(current) >= 2:
                    lines.append(current)
                current = [(item[1].x, item[1].y)]
        if len(current) >= 2:
            lines.append(current)

    features = []
    for pts in lines:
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
            "properties": {"kind": "cable_stroke"},
        })
    return features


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


def build_filter_panel(equipment: list[dict], config: dict) -> str:
    """HTML sidebar for equipment type filters."""
    subtypes = sorted({item.get("subtype", item.get("equipment", "?")) for item in equipment})
    defaults = config.get("filter_defaults", {}).get("SPIGOT TAP", {})
    checks = []
    for st in subtypes:
        checked = "checked" if defaults.get(st, True) else ""
        checks.append(
            f'<label style="display:block;margin:4px 0">'
            f'<input type="checkbox" class="eq-filter" data-subtype="{st}" {checked}> {st}'
            f"</label>"
        )
    return f"""
    <div id="filter-panel" style="
        position:fixed;top:10px;right:10px;z-index:9999;
        background:white;padding:12px 14px;border-radius:8px;
        box-shadow:0 2px 8px rgba(0,0,0,.25);font:13px sans-serif;max-width:200px">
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
    tap_data = {}
    for item in equipment:
        if not item.get("geo"):
            continue
        tap_data[equipment_hover_key(item)] = {
            "value": item.get("value"),
            "subtype": item.get("subtype", item.get("type")),
            "spigot_label": item.get("spigot_label"),
            "page": item.get("page"),
            "confidence": item.get("confidence"),
            "crop_image": item.get("crop_image"),
            "crop_filename": item.get("crop_filename", ""),
            "id": item.get("id", ""),
        }
    data_json = json.dumps(tap_data)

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
      var TAP_DATA = {data_json};
      var panel = document.getElementById('hover-preview');
      var title = document.getElementById('hp-title');
      var meta = document.getElementById('hp-meta');
      var img = document.getElementById('hp-img');
      var fname = document.getElementById('hp-filename');

      function showPreview(key) {{
        var d = TAP_DATA[key];
        if (!d) return;
        title.textContent = d.value + ' dB · ' + d.subtype;
        meta.innerHTML = '<b>Spigot:</b> ' + (d.spigot_label || '—')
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
              var k = e.latlng.lat.toFixed(6) + ',' + e.latlng.lng.toFixed(6);
              showPreview(k);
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

    for layer in config.get("tiles", {}).get("layers", []):
        folium.TileLayer(
            tiles=layer["url"],
            attr=layer.get("attribution", ""),
            name=layer["name"],
            overlay=False,
            control=True,
        ).add_to(m)

    if not config.get("tiles", {}).get("layers"):
        folium.TileLayer("OpenStreetMap").add_to(m)

    groups: dict[str, folium.FeatureGroup] = {}
    for item in equipment:
        geo = item.get("geo")
        if not geo:
            continue
        subtype = item.get("subtype", item.get("equipment", "Other"))
        if subtype not in groups:
            groups[subtype] = folium.FeatureGroup(name=subtype, show=True)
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
        marker.add_to(groups[subtype])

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


def main() -> int:
    parser = argparse.ArgumentParser(description="Plot georeferenced telecom equipment")
    parser.add_argument("--geocode", action="store_true", help="Refresh control points")
    parser.add_argument("--page", type=int, default=None, help="Filter by PDF page")
    parser.add_argument("--no-lines", action="store_true", help="Skip cable extraction")
    parser.add_argument("--no-enrich", action="store_true", help="Skip re-enriching report")
    args = parser.parse_args()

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
    if not args.no_lines and PDF_PATH.exists():
        print("Extracting cable lines from PDF...")
        doc = fitz.open(PDF_PATH)
        line_features = extract_trunk_lines(doc[0], tform, config)
        doc.close()
        print(f"  {len(line_features)} segments")

    geojson = equipment_to_geojson(equipment)
    if line_features:
        geojson["features"].extend(line_features)

    out_geojson = BASE / cfg_map.get("output_geojson", "output/network.geojson")
    out_geojson.parent.mkdir(parents=True, exist_ok=True)
    out_geojson.write_text(json.dumps(geojson, indent=2) + "\n")

    out_html = BASE / cfg_map.get("output_html", "maps/network_map.html")
    out_html.parent.mkdir(parents=True, exist_ok=True)

    m = build_map(equipment, control, accuracy, line_features, config)
    m.save(str(out_html))

    acc_path = BASE / cfg_map.get("accuracy_report", "output/georef_accuracy.json")
    acc_path.parent.mkdir(parents=True, exist_ok=True)
    acc_path.write_text(json.dumps(accuracy, indent=2) + "\n")

    print(f"GeoJSON → {out_geojson}")
    print(f"Map     → {out_html}")
    print(f"Accuracy→ {acc_path}")
    print("\nOpen maps/network_map.html in your browser.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
