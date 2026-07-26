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
    compute_affine_transform,
    enrich_equipment_report,
    load_control_points,
    normalize_control_point,
    save_control_points,
    validate_transform,
)
from shared.paths import get_paths

BASE = Path(__file__).resolve().parent
WEB_DIR = BASE / "calibrate_web"
HOST = "127.0.0.1"
PORT = 8765
RENDER_ZOOM = 2.0
MAX_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB

# Resolved at request time via _state() so --pdf / HH_PDF_PATH work
def _state():
    paths = get_paths()
    return {
        "pdf": paths.pdf,
        "control": paths.control_points,
        "report": paths.report,
        "package": paths.package_dir,
        "map_html": paths.package_dir / "network_map.html",
        "package_accuracy": paths.package_dir / "georef_accuracy.json",
        "accuracy": paths.output / "georef_accuracy.json",
        "page_cache": paths.output / "calibrate_pages",
        "map_config": paths.config_yaml,
    }


def _safe_under(root: Path, rel: str) -> Path | None:
    """Resolve rel under root; return None if it escapes (path traversal)."""
    if not rel or rel.startswith(("/", "\\")):
        return None
    parts = Path(rel).parts
    if ".." in parts or any(p.startswith("/") for p in parts):
        return None
    root = root.resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target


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
    cfg_path = _state()["map_config"]
    if not cfg_path.exists():
        return default
    try:
        import yaml

        cfg = yaml.safe_load(cfg_path.read_text()) or {}
        tiles = cfg.get("tiles") or {}
        layers = tiles.get("layers") or default["layers"]
        return {
            "default": tiles.get("default") or layers[0]["name"],
            "layers": layers,
        }
    except Exception:
        return default


def _pdf_page_count() -> int:
    pdf = _state()["pdf"]
    with fitz.open(pdf) as doc:
        return doc.page_count


def _page_size(page_num: int) -> dict[str, float]:
    with fitz.open(_state()["pdf"]) as doc:
        page = doc[page_num - 1]
        rect = page.rect
        return {"width": float(rect.width), "height": float(rect.height), "page": page_num}


def _render_page_png(page_num: int) -> Path:
    st = _state()
    cache = st["page_cache"]
    cache.mkdir(parents=True, exist_ok=True)
    out = cache / f"page_{page_num}_z{RENDER_ZOOM:g}.png"
    pdf = st["pdf"]
    if out.exists() and out.stat().st_mtime >= pdf.stat().st_mtime:
        return out
    with fitz.open(pdf) as doc:
        page = doc[page_num - 1]
        pix = page.get_pixmap(matrix=fitz.Matrix(RENDER_ZOOM, RENDER_ZOOM), colorspace=fitz.csRGB)
        pix.save(str(out))
    return out


def _points_as_api(points: list[dict] | None = None) -> list[dict]:
    control = _state()["control"]
    if points is None:
        if not control.exists():
            return []
        points = load_control_points(control)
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

    st = _state()
    for i, p in enumerate(api_points):
        if not str(p.get("name", "")).strip():
            p["name"] = f"Point {i + 1}"
        p["query"] = p.get("query") or "manual_ui"

    save_control_points(api_points, st["control"])
    flat = load_control_points(st["control"])
    tform = compute_affine_transform(flat)
    accuracy = validate_transform(flat, tform)
    st["accuracy"].parent.mkdir(parents=True, exist_ok=True)
    st["accuracy"].write_text(json.dumps(accuracy, indent=2) + "\n")

    if st["report"].exists():
        report = json.loads(st["report"].read_text())
        report = enrich_equipment_report(report, tform, accuracy, generate_crops=False)
        st["report"].write_text(json.dumps(report, indent=2) + "\n")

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
        "saved": str(st["control"].relative_to(BASE)),
        "message": "Control points saved and map package rebuilt.",
    }


def _meta() -> dict[str, Any]:
    st = _state()
    points = _points_as_api()
    accuracy = None
    for acc_path in (st["package_accuracy"], st["accuracy"]):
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

    pdf = st["pdf"]
    return {
        "pdf_name": pdf.name,
        "pdf_exists": pdf.exists(),
        "page_count": _pdf_page_count() if pdf.exists() else 0,
        "render_zoom": RENDER_ZOOM,
        "points": points,
        "accuracy": accuracy,
        "map_center": center,
        "control_points_path": str(st["control"].relative_to(BASE)),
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
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError(f"Body too large (max {MAX_BODY_BYTES} bytes)")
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
        st = _state()

        if path in ("/", "/index.html"):
            self._serve_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
            return

        if path.startswith("/static/"):
            rel = path[len("/static/") :]
            target = _safe_under(WEB_DIR, rel)
            if target is None:
                self._send_json(400, {"error": "Invalid static path"})
                return
            self._serve_file(target)
            return

        # Convenience aliases used by index.html
        if path in ("/app.js", "/style.css"):
            target = _safe_under(WEB_DIR, path.lstrip("/"))
            if target is None:
                self._send_json(400, {"error": "Invalid path"})
                return
            self._serve_file(target)
            return

        if path == "/api/meta":
            if not st["pdf"].exists():
                self._send_json(500, {
                    "error": f"PDF not found: {st['pdf']}",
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
            self._serve_file(st["map_html"], "text/html; charset=utf-8")
            return

        if path.startswith("/map_package/"):
            rel = path[len("/map_package/") :]
            parts = Path(rel).parts
            if (
                len(parts) == 2
                and parts[0] in ("tap_crops", "equipment_crops")
                and parts[1]
                and not parts[1].startswith(".")
                and "/" not in parts[1]
                and "\\" not in parts[1]
            ):
                target = _safe_under(st["package"] / parts[0], parts[1])
                if target is None:
                    self._send_json(400, {"error": "Invalid crop path"})
                    return
                self._serve_file(target)
                return
            if len(parts) == 1 and parts[0].endswith((".html", ".json", ".txt", ".geojson")):
                target = _safe_under(st["package"], parts[0])
                if target is None:
                    self._send_json(400, {"error": "Invalid path"})
                    return
                self._serve_file(target)
                return
            self._send_json(404, {"error": "Not found in map_package", "path": path})
            return

        # Legacy absolute crop URLs (older maps)
        for prefix, folder in (
            ("/tap_crops/", st["package"] / "tap_crops"),
            ("/equipment_crops/", st["package"] / "equipment_crops"),
        ):
            if path.startswith(prefix):
                name = path[len(prefix) :]
                if not name or "/" in name or "\\" in name or name.startswith("."):
                    self._send_json(400, {"error": "Invalid filename"})
                    return
                target = _safe_under(folder, name)
                if target is None:
                    self._send_json(400, {"error": "Invalid filename"})
                    return
                if not target.exists():
                    alt = _safe_under(BASE / prefix.strip("/"), name)
                    target = alt if alt and alt.exists() else target
                self._serve_file(target)
                return

        self._send_json(404, {"error": "Not found", "path": path})

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/api/points":
            self._send_json(404, {"error": "Not found"})
            return
        st = _state()
        try:
            payload = self._read_json()
            points = payload.get("points", payload if isinstance(payload, list) else [])
            if not isinstance(points, list):
                raise ValueError("points must be a list")
            # Save without full apply (persist only)
            for i, p in enumerate(points):
                if not str(p.get("name", "")).strip():
                    p["name"] = f"Point {i + 1}"
            save_control_points(points, st["control"])
            acc = _validate_points(points) if len(points) >= 3 else None
            if acc and acc.get("ok"):
                st["accuracy"].parent.mkdir(parents=True, exist_ok=True)
                st["accuracy"].write_text(json.dumps(acc, indent=2) + "\n")
            self._send_json(200, {"ok": True, "points": _points_as_api(), "accuracy": acc})
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            payload = self._read_json()
        except (json.JSONDecodeError, ValueError) as exc:
            self._send_json(400, {"ok": False, "error": f"Invalid request: {exc}"})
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
    parser.add_argument("--pdf", type=Path, default=None, help="Source PDF path")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    get_paths.cache_clear()
    if args.pdf:
        get_paths(args.pdf)
    st = _state()

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "WARNING: Binding outside localhost exposes an unauthenticated write API. "
            "Prefer --host 127.0.0.1.",
            file=sys.stderr,
        )

    if not st["pdf"].exists():
        print(f"ERROR: PDF not found: {st['pdf']}", file=sys.stderr)
        print("Pass --pdf, set HH_PDF_PATH, or put the file in data/pdfs/.", file=sys.stderr)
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
    print(f"PDF: {st['pdf']}", flush=True)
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
