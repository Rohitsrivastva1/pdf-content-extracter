#!/usr/bin/env python3
"""
Local web UI for PDF ↔ map georeferencing calibration.

Usage:
    python3 calibrate_ui.py
    # open http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import fitz

from georeference import (
    CONTROL_JSON,
    REPORT_JSON,
    compute_affine_transform,
    enrich_equipment_report,
    load_control_points,
    normalize_control_point,
    save_control_points,
    validate_transform,
)
from label_utils import PDF_PATH

BASE = Path(__file__).resolve().parent
WEB_DIR = BASE / "calibrate_web"
PAGE_CACHE_DIR = BASE / "output" / "calibrate_pages"
MAP_CONFIG = BASE / "configs" / "map_config.yaml"
PACKAGE_DIR = BASE / "map_package"
MAP_HTML = PACKAGE_DIR / "network_map.html"
PACKAGE_ACCURACY = PACKAGE_DIR / "georef_accuracy.json"
HOST = "127.0.0.1"
PORT = 8765
RENDER_ZOOM = 2.0


def _tile_layers() -> dict[str, Any]:
    """Same basemap list as network_map.html (from map_config.yaml)."""
    default = {
        "default": "OpenStreetMap",
        "layers": [
            {
                "name": "OpenStreetMap",
                "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                "attribution": "© OpenStreetMap contributors",
            }
        ],
    }
    if not MAP_CONFIG.exists():
        return default
    try:
        import yaml

        cfg = yaml.safe_load(MAP_CONFIG.read_text()) or {}
        tiles = cfg.get("tiles") or {}
        layers = tiles.get("layers") or default["layers"]
        return {
            "default": tiles.get("default") or layers[0]["name"],
            "layers": layers,
        }
    except Exception:
        return default


def _pdf_page_count() -> int:
    doc = fitz.open(PDF_PATH)
    n = doc.page_count
    doc.close()
    return n


def _page_size(page_num: int) -> dict[str, float]:
    doc = fitz.open(PDF_PATH)
    page = doc[page_num - 1]
    rect = page.rect
    info = {"width": float(rect.width), "height": float(rect.height), "page": page_num}
    doc.close()
    return info


def _render_page_png(page_num: int) -> Path:
    PAGE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    out = PAGE_CACHE_DIR / f"page_{page_num}_z{RENDER_ZOOM:g}.png"
    if out.exists() and out.stat().st_mtime >= PDF_PATH.stat().st_mtime:
        return out
    doc = fitz.open(PDF_PATH)
    page = doc[page_num - 1]
    pix = page.get_pixmap(matrix=fitz.Matrix(RENDER_ZOOM, RENDER_ZOOM), colorspace=fitz.csRGB)
    pix.save(str(out))
    doc.close()
    return out


def _points_as_api(points: list[dict] | None = None) -> list[dict]:
    if points is None:
        if not CONTROL_JSON.exists():
            return []
        points = load_control_points(CONTROL_JSON)
    out = []
    for p in points:
        n = normalize_control_point(p)
        out.append({
            "name": n.get("name", ""),
            "pdf": {"x": float(n["pdf_x"]), "y": float(n["pdf_y"])},
            "gps": {"lat": float(n["lat"]), "lng": float(n["lon"])},
            "query": n.get("query", "") or "manual_ui",
        })
    return out


def _flat_points(api_points: list[dict]) -> list[dict]:
    flat = []
    for p in api_points:
        n = normalize_control_point(p)
        flat.append(n)
    return flat


def _validate_points(api_points: list[dict]) -> dict[str, Any]:
    if len(api_points) < 3:
        return {
            "ok": False,
            "error": "Need at least 3 complete control points.",
            "control_point_count": len(api_points),
        }
    flat = _flat_points(api_points)
    tform = compute_affine_transform(flat)
    acc = validate_transform(flat, tform)
    acc["ok"] = True
    return acc


def _apply_points(api_points: list[dict]) -> dict[str, Any]:
    if len(api_points) < 3:
        return {"ok": False, "error": "Need at least 3 complete control points."}

    for i, p in enumerate(api_points):
        if not str(p.get("name", "")).strip():
            p["name"] = f"Point {i + 1}"
        p["query"] = p.get("query") or "manual_ui"

    save_control_points(api_points, CONTROL_JSON)
    flat = load_control_points(CONTROL_JSON)
    tform = compute_affine_transform(flat)
    accuracy = validate_transform(flat, tform)
    ACCURACY_JSON.parent.mkdir(parents=True, exist_ok=True)
    ACCURACY_JSON.write_text(json.dumps(accuracy, indent=2) + "\n")

    if REPORT_JSON.exists():
        report = json.loads(REPORT_JSON.read_text())
        report = enrich_equipment_report(report, tform, accuracy, generate_crops=False)
        REPORT_JSON.write_text(json.dumps(report, indent=2) + "\n")

    proc = subprocess.run(
        [sys.executable, str(BASE / "plot_map.py"), "--no-enrich", "--no-lines"],
        cwd=str(BASE),
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "error": "Map rebuild failed.",
            "accuracy": accuracy,
            "stderr": (proc.stderr or proc.stdout or "")[-2000:],
        }

    return {
        "ok": True,
        "accuracy": accuracy,
        "map_url": "/map_package/network_map.html",
        "zip_path": "map_package.zip",
        "saved": str(CONTROL_JSON.relative_to(BASE)),
        "message": "Control points saved and map package rebuilt.",
    }


def _meta() -> dict[str, Any]:
    points = _points_as_api()
    accuracy = None
    for acc_path in (PACKAGE_ACCURACY, ACCURACY_JSON):
        if acc_path.exists():
            try:
                accuracy = json.loads(acc_path.read_text())
                break
            except json.JSONDecodeError:
                continue
    if accuracy is None and len(points) >= 3:
        accuracy = _validate_points(points)

    center = {"lat": 43.7035, "lng": -79.2515}
    if points:
        center = {
            "lat": sum(p["gps"]["lat"] for p in points) / len(points),
            "lng": sum(p["gps"]["lng"] for p in points) / len(points),
        }

    return {
        "pdf_name": PDF_PATH.name,
        "pdf_exists": PDF_PATH.exists(),
        "page_count": _pdf_page_count() if PDF_PATH.exists() else 0,
        "render_zoom": RENDER_ZOOM,
        "points": points,
        "accuracy": accuracy,
        "map_center": center,
        "control_points_path": str(CONTROL_JSON.relative_to(BASE)),
        "tiles": _tile_layers(),
    }


class CalibrateHandler(BaseHTTPRequestHandler):
    server_version = "CalibrateUI/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, content_type: str, extra_headers: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self._send(code, body, "application/json; charset=utf-8")

    def _read_json(self) -> Any:
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    def _serve_file(self, path: Path, content_type: str | None = None) -> None:
        if not path.exists() or not path.is_file():
            self._send_json(404, {"error": f"Not found: {path.name}"})
            return
        ctype = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        self._send(200, path.read_bytes(), ctype)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            self._serve_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            return

        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            self._serve_file(WEB_DIR / rel)
            return

        # Convenience aliases used by index.html
        if path in ("/app.js", "/style.css"):
            self._serve_file(WEB_DIR / path.lstrip("/"))
            return

        if path == "/api/meta":
            if not PDF_PATH.exists():
                self._send_json(500, {
                    "error": f"PDF not found: {PDF_PATH}",
                    "pdf_exists": False,
                })
                return
            self._send_json(200, _meta())
            return

        if path == "/api/points":
            self._send_json(200, {"points": _points_as_api()})
            return

        if path.startswith("/api/page/") and path.endswith(".png"):
            # /api/page/1.png
            try:
                page_num = int(path[len("/api/page/") : -4])
            except ValueError:
                self._send_json(400, {"error": "Invalid page number"})
                return
            if page_num < 1 or page_num > _pdf_page_count():
                self._send_json(404, {"error": "Page out of range"})
                return
            png = _render_page_png(page_num)
            self._serve_file(png, "image/png")
            return

        if path.startswith("/api/page/") and path.endswith("/info"):
            # /api/page/1/info
            try:
                page_num = int(path[len("/api/page/") : -len("/info")])
            except ValueError:
                self._send_json(400, {"error": "Invalid page number"})
                return
            info = _page_size(page_num)
            info["render_zoom"] = RENDER_ZOOM
            info["image_url"] = f"/api/page/{page_num}.png"
            self._send_json(200, info)
            return

        # Self-contained map_package/ (HTML + crops side by side)
        if path in ("/map_package/network_map.html", "/maps/network_map.html"):
            self._serve_file(MAP_HTML, "text/html; charset=utf-8")
            return

        if path.startswith("/map_package/"):
            rel = path[len("/map_package/") :]
            # allow tap_crops/foo.png and equipment_crops/foo.png only
            parts = Path(rel).parts
            if (
                len(parts) == 2
                and parts[0] in ("tap_crops", "equipment_crops")
                and parts[1]
                and not parts[1].startswith(".")
            ):
                self._serve_file(PACKAGE_DIR / parts[0] / parts[1])
                return
            if len(parts) == 1 and parts[0].endswith((".html", ".json", ".txt", ".geojson")):
                self._serve_file(PACKAGE_DIR / parts[0])
                return
            self._send_json(404, {"error": "Not found in map_package", "path": path})
            return

        # Legacy absolute crop URLs (older maps)
        for prefix, folder in (
            ("/tap_crops/", PACKAGE_DIR / "tap_crops"),
            ("/equipment_crops/", PACKAGE_DIR / "equipment_crops"),
        ):
            if path.startswith(prefix):
                name = path[len(prefix) :]
                if not name or "/" in name or "\\" in name or name.startswith("."):
                    self._send_json(400, {"error": "Invalid filename"})
                    return
                target = folder / name
                if not target.exists():
                    target = (BASE / prefix.strip("/") / name)
                self._serve_file(target)
                return

        self._send_json(404, {"error": "Not found", "path": path})

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/points":
            self._send_json(404, {"error": "Not found"})
            return
        try:
            payload = self._read_json()
            points = payload.get("points", payload if isinstance(payload, list) else [])
            if not isinstance(points, list):
                raise ValueError("points must be a list")
            # Save without full apply (persist only)
            for i, p in enumerate(points):
                if not str(p.get("name", "")).strip():
                    p["name"] = f"Point {i + 1}"
            save_control_points(points, CONTROL_JSON)
            acc = _validate_points(points) if len(points) >= 3 else None
            if acc and acc.get("ok"):
                ACCURACY_JSON.parent.mkdir(parents=True, exist_ok=True)
                ACCURACY_JSON.write_text(json.dumps(acc, indent=2) + "\n")
            self._send_json(200, {"ok": True, "points": _points_as_api(), "accuracy": acc})
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            payload = self._read_json()
        except json.JSONDecodeError as exc:
            self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
            return

        points = payload.get("points")
        if points is None:
            points = _points_as_api()

        if path == "/api/validate":
            self._send_json(200, _validate_points(points))
            return

        if path == "/api/apply":
            self._send_json(200, _apply_points(points))
            return

        self._send_json(404, {"error": "Not found"})


def main() -> int:
    parser = argparse.ArgumentParser(description="PDF ↔ map calibration web UI")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    if not PDF_PATH.exists():
        print(f"ERROR: PDF not found: {PDF_PATH}", file=sys.stderr)
        print("Update PDF_PATH in label_utils.py", file=sys.stderr)
        return 1

    if not WEB_DIR.exists():
        print(f"ERROR: UI folder missing: {WEB_DIR}", file=sys.stderr)
        return 1

    # Warm page 1 render in background
    def warm() -> None:
        try:
            _render_page_png(1)
        except Exception as exc:
            print(f"Page render warning: {exc}", file=sys.stderr)

    threading.Thread(target=warm, daemon=True).start()

    server = ThreadingHTTPServer((args.host, args.port), CalibrateHandler)
    url = f"http://{args.host}:{args.port}/"
    print(f"Calibration UI → {url}", flush=True)
    print(f"PDF: {PDF_PATH}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
