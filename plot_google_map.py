"""Build a standalone Google Maps JS HTML viewer (official Maps JavaScript API).

Replaces Folium unofficial tiles with real Google Maps (house numbers, north-up).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _js_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def build_google_maps_html(
    equipment: list[dict],
    control_points: list[dict],
    accuracy: dict,
    *,
    api_key: str,
    center: dict[str, float] | None = None,
    zoom: int = 16,
    line_features: list[dict] | None = None,
    line_style: dict | None = None,
    draw_lines: bool = False,
) -> str:
    """Return full HTML document using Google Maps JavaScript API."""
    points: list[dict[str, Any]] = []
    for item in equipment:
        geo = item.get("geo") or {}
        lat, lng = geo.get("lat"), geo.get("lng")
        if lat is None or lng is None:
            continue
        crop = item.get("crop_image") or ""
        points.append({
            "id": item.get("id"),
            "lat": float(lat),
            "lng": float(lng),
            "title": (
                f"{item.get('equipment', 'EQ')}"
                + (f" · {item['subtype']}" if item.get("subtype") else "")
                + (f" ({item['value']})" if item.get("value") is not None else "")
            ),
            "equipment": item.get("equipment"),
            "subtype": item.get("subtype"),
            "label": item.get("label") or item.get("type"),
            "page": item.get("page"),
            "color": _color_for(item),
            "image": crop,
        })

    cps = []
    for cp in control_points:
        lat = cp.get("lat")
        lon = cp.get("lon") or cp.get("lng")
        if lat is None or lon is None:
            gps = cp.get("gps") or {}
            lat, lon = gps.get("lat"), gps.get("lng")
        if lat is None or lon is None:
            continue
        cps.append({
            "name": cp.get("name") or "Control",
            "lat": float(lat),
            "lng": float(lon),
        })

    lines: list[dict[str, Any]] = []
    if draw_lines:
        for feat in line_features or []:
            geom = feat.get("geometry") or {}
            if geom.get("type") != "LineString":
                continue
            coords = geom.get("coordinates") or []
            if len(coords) < 2:
                continue
            path = [{"lat": float(lat), "lng": float(lng)} for lng, lat in coords]
            props = feat.get("properties") or {}
            lines.append({
                "path": path,
                "page": props.get("page"),
                "length_pt": props.get("length_pt"),
            })

    if center is None and points:
        center = {
            "lat": sum(p["lat"] for p in points) / len(points),
            "lng": sum(p["lng"] for p in points) / len(points),
        }
    if center is None:
        center = {"lat": 43.704, "lng": -79.252}

    mean_err = accuracy.get("mean_error_m", "?")
    max_err = accuracy.get("max_error_m", "?")
    rmse = accuracy.get("rmse_m", "?")
    n_cp = accuracy.get("control_point_count", "?")
    warn = accuracy.get("warning_message") or ("OK" if not accuracy.get("warning") else "Recalibrate")

    style = {
        "color": "#111827",
        "weight": 2.5,
        "opacity": 0.75,
        **(line_style or {}),
    }

    points_json = json.dumps(points, ensure_ascii=False)
    cps_json = json.dumps(cps, ensure_ascii=False)
    lines_json = json.dumps(lines, ensure_ascii=False)
    center_json = json.dumps(center)
    style_json = json.dumps(style)
    draw_lines_json = json.dumps(bool(draw_lines and lines))
    lines_toggle_html = ""
    if lines:
        lines_toggle_html = f"""
    <label class="layer-toggle" title="Toggle PDF cable / plan strokes">
      <input type="checkbox" id="toggle-lines" {"checked" if draw_lines else ""} />
      <span>Draw lines ({len(lines)})</span>
    </label>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>HH Network Map (Google Maps)</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;600&family=Fraunces:wght@600&display=swap" rel="stylesheet" />
  <style>
    :root {{
      --ink: #0c1222;
      --muted: #5b6577;
      --line: #d8dee8;
      --accent: #0f6e56;
      --panel: rgba(255,255,255,0.92);
    }}
    * {{ box-sizing: border-box; }}
    html, body {{ margin: 0; height: 100%; font-family: "IBM Plex Sans", system-ui, sans-serif; color: var(--ink); }}
    #map {{ position: absolute; inset: 0; }}
    .topbar {{
      position: absolute; z-index: 5; left: 12px; right: 12px; top: 12px;
      display: flex; gap: 12px; align-items: center; justify-content: space-between;
      pointer-events: none;
    }}
    .card {{
      pointer-events: auto;
      background: var(--panel);
      backdrop-filter: blur(10px);
      border: 1px solid var(--line);
      border-radius: 12px;
      box-shadow: 0 10px 30px rgba(12,18,34,0.12);
      padding: 10px 14px;
    }}
    .brand h1 {{ margin: 0; font-family: Fraunces, Georgia, serif; font-size: 1.1rem; }}
    .brand p {{ margin: 2px 0 0; color: var(--muted); font-size: 0.78rem; }}
    .stats {{ display: flex; gap: 10px; font-size: 0.8rem; }}
    .stats strong {{ display: block; font-size: 0.95rem; }}
    .stats span {{ color: var(--muted); font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.04em; }}
    .north {{
      position: absolute; z-index: 5; top: 12px; right: 12px;
      width: 40px; height: 40px; border-radius: 999px;
      display: grid; place-items: center;
      background: #fff; border: 1px solid var(--line);
      font-family: Fraunces, Georgia, serif; font-weight: 700;
      box-shadow: 0 8px 20px rgba(12,18,34,0.12);
    }}
    .panel {{
      position: absolute; z-index: 5; left: 12px; bottom: 12px; width: min(340px, calc(100% - 24px));
      max-height: 45vh; overflow: auto;
    }}
    .panel h2 {{ margin: 0 0 6px; font-size: 0.72rem; text-transform: uppercase; letter-spacing: 0.08em; color: var(--muted); }}
    .panel img {{ width: 100%; max-height: 160px; object-fit: contain; background: #111827; border-radius: 8px; }}
    .meta {{ font-size: 0.82rem; margin-top: 8px; }}
    .meta code {{ font-size: 0.75rem; color: var(--muted); }}
    .info-win {{ max-width: 220px; font-family: "IBM Plex Sans", sans-serif; font-size: 13px; }}
    .info-win img {{ width: 100%; max-height: 120px; object-fit: contain; background: #111; border-radius: 6px; margin-bottom: 6px; }}
    .layer-toggle {{
      position: absolute; z-index: 5; top: 64px; right: 12px;
      display: flex; align-items: center; gap: 8px;
      background: var(--panel); border: 1px solid var(--line); border-radius: 10px;
      padding: 8px 12px; font-size: 0.82rem; box-shadow: 0 8px 20px rgba(12,18,34,0.12);
      cursor: pointer; user-select: none;
    }}
    .layer-toggle input {{ accent-color: var(--accent); }}
  </style>
</head>
<body>
  <div id="map"></div>
  <div class="north" title="Heading locked north">N</div>
  {lines_toggle_html}
  <div class="topbar">
    <div class="card brand">
      <h1>HH Network Map</h1>
      <p>Official Google Maps · house numbers · north-up</p>
    </div>
    <div class="card stats">
      <div><strong>{len(points)}</strong><span>Equipment</span></div>
      <div><strong>{len(lines) if draw_lines else 0}</strong><span>Lines</span></div>
      <div><strong>{mean_err} m</strong><span>Mean err</span></div>
      <div><strong>{n_cp}</strong><span>Anchors</span></div>
    </div>
  </div>
  <div class="card panel" id="detail">
    <h2>Selected</h2>
    <div id="detail-body"><p style="color:var(--muted);margin:0">Click a marker to see crop + details.</p></div>
    <div class="meta" style="margin-top:10px;border-top:1px solid var(--line);padding-top:8px">
      RMSE {rmse} m · max {max_err} m · {warn}
    </div>
  </div>

  <script>
    const POINTS = {points_json};
    const CONTROLS = {cps_json};
    const LINES = {lines_json};
    const LINE_STYLE = {style_json};
    const DRAW_LINES = {draw_lines_json};
    const CENTER = {center_json};
    const ZOOM = {zoom};

    function lockNorth(map) {{
      try {{
        if (map.getHeading && map.getHeading() !== 0) map.setHeading(0);
        if (map.getTilt && map.getTilt() !== 0) map.setTilt(0);
      }} catch (e) {{}}
    }}

    function showDetail(p) {{
      const el = document.getElementById('detail-body');
      const img = p.image
        ? `<img src="${{p.image}}" alt="" />`
        : `<div style="padding:18px;text-align:center;color:#5b6577;border:1px dashed #d8dee8;border-radius:8px">No crop</div>`;
      el.innerHTML = `
        ${{img}}
        <div class="meta">
          <strong>${{p.title || p.id}}</strong><br/>
          <code>${{p.lat.toFixed(6)}}, ${{p.lng.toFixed(6)}}</code><br/>
          ${{p.equipment || ''}} ${{p.label || ''}} · page ${{p.page ?? '—'}}
        </div>`;
    }}

    async function initMap() {{
      const {{ Map }} = await google.maps.importLibrary('maps');

      const map = new Map(document.getElementById('map'), {{
        center: CENTER,
        zoom: ZOOM,
        heading: 0,
        tilt: 0,
        rotateControl: false,
        streetViewControl: false,
        fullscreenControl: true,
        mapTypeControl: true,
        gestureHandling: 'greedy',
        clickableIcons: false,
      }});

      lockNorth(map);
      map.addListener('heading_changed', () => lockNorth(map));
      map.addListener('tilt_changed', () => lockNorth(map));

      const polylines = [];
      for (const line of LINES) {{
        polylines.push(new google.maps.Polyline({{
          map: DRAW_LINES ? map : null,
          path: line.path,
          geodesic: true,
          strokeColor: LINE_STYLE.color || '#111827',
          strokeOpacity: LINE_STYLE.opacity ?? 0.75,
          strokeWeight: LINE_STYLE.weight || 2.5,
          clickable: false,
          zIndex: 1,
        }}));
      }}

      const toggle = document.getElementById('toggle-lines');
      if (toggle) {{
        toggle.addEventListener('change', () => {{
          const on = toggle.checked;
          for (const pl of polylines) pl.setMap(on ? map : null);
        }});
      }}

      const info = new google.maps.InfoWindow();

      for (const p of POINTS) {{
        const marker = new google.maps.Marker({{
          map,
          position: {{ lat: p.lat, lng: p.lng }},
          title: p.title || String(p.id),
          zIndex: 2,
          icon: {{
            path: google.maps.SymbolPath.CIRCLE,
            scale: 6,
            fillColor: p.color || '#1d4ed8',
            fillOpacity: 0.95,
            strokeColor: '#ffffff',
            strokeWeight: 1.5,
          }},
        }});
        marker.addListener('click', () => {{
          showDetail(p);
          const img = p.image ? `<img src="${{p.image}}" alt="" />` : '';
          info.setContent(`<div class="info-win">${{img}}<strong>${{p.title || ''}}</strong><br/>${{p.lat.toFixed(6)}}, ${{p.lng.toFixed(6)}}</div>`);
          info.open({{ map, anchor: marker }});
        }});
      }}

      for (const c of CONTROLS) {{
        new google.maps.Marker({{
          map,
          position: {{ lat: c.lat, lng: c.lng }},
          title: c.name,
          zIndex: 3,
          icon: {{
            path: google.maps.SymbolPath.CIRCLE,
            scale: 5,
            fillColor: '#111827',
            fillOpacity: 0.9,
            strokeColor: '#fff',
            strokeWeight: 1,
          }},
        }});
      }}
    }}

    window.initMap = initMap;
  </script>
  <script>
    (g=>{{var h,a,k,p="The Google Maps JavaScript API",c="google",l="importLibrary",q="__ib__",m=document,b=window;b=b[c]||(b[c]={{}});var d=b.maps||(b.maps={{}}),r=new Set,e=new URLSearchParams,u=()=>h||(h=new Promise(async(f,n)=>{{await (a=m.createElement("script"));e.set("libraries",[...r]+"");for(k of e.keys())e.set(k,e.get(k));e.set("callback",c+".maps."+q);a.src=`https://maps.googleapis.com/maps/api/js?`+e;d[q]=f;a.onerror=()=>h=n(Error(p+" could not load."));a.nonce=m.querySelector("script[nonce]")?.nonce||"";m.head.append(a)}}));d[l]?console.warn(p+" only loads once. Ignoring:",g):d[l]=(f,...n)=>r.add(f)&&u().then(()=>d[l](f,...n))}})({{
      key: {_js_string(api_key)},
      v: "weekly"
    }});
    google.maps.importLibrary("maps").then(initMap).catch((err) => {{
      document.getElementById('detail-body').innerHTML =
        '<p style="color:#9f1239">Google Maps failed to load. Enable <b>Maps JavaScript API</b> for this key.<br/>' +
        String(err) + '</p>';
    }});
  </script>
</body>
</html>
"""


def _color_for(item: dict) -> str:
    colors = {
        "SPIGOT TAP": "#1d4ed8",
        "FIBRE SPLICE": "#15803d",
        "MID-SPAN TAP": "#a16207",
        "DIRECTIONAL COUPLER": "#7e22ce",
        "SPLITTER": "#b91c1c",
        "TERMINATOR": "#475569",
    }
    return colors.get(item.get("equipment") or "", "#374151")
