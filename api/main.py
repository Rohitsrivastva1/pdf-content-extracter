"""
FastAPI backend — serve georeferenced equipment as map points JSON.

Run:
    pip install -r api/requirements.txt
    uvicorn api.main:app --reload --port 8000

Env (repo root .env):
    GOOGLE_MAPS_API_KEY=...
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from shared.env import get_google_maps_api_key, load_dotenv
from shared.paths import get_paths

load_dotenv()

BASE = Path(__file__).resolve().parent.parent
paths = get_paths()
# Absolute base for image URLs when clients are not using the Angular proxy.
# Empty string keeps paths relative (/media/...) so ng serve proxy works.
API_PUBLIC_BASE = ""

app = FastAPI(
    title="HH Telecom Map API",
    description="Serves PDF→GPS equipment points for the Angular Google Maps client.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:4200",
        "http://127.0.0.1:4200",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Crop images from the extraction pipeline
if paths.tap_crops.is_dir():
    app.mount(
        "/media/tap_crops",
        StaticFiles(directory=str(paths.tap_crops)),
        name="tap_crops",
    )
if paths.equipment_crops.is_dir():
    app.mount(
        "/media/equipment_crops",
        StaticFiles(directory=str(paths.equipment_crops)),
        name="equipment_crops",
    )
# Packaged map crops (optional)
pkg_tap = paths.package_dir / "tap_crops"
pkg_eq = paths.package_dir / "equipment_crops"
if pkg_tap.is_dir() and not paths.tap_crops.is_dir():
    app.mount("/media/tap_crops", StaticFiles(directory=str(pkg_tap)), name="pkg_tap_crops")
if pkg_eq.is_dir() and not paths.equipment_crops.is_dir():
    app.mount(
        "/media/equipment_crops",
        StaticFiles(directory=str(pkg_eq)),
        name="pkg_equipment_crops",
    )


class MapPoint(BaseModel):
    id: str
    lat: float
    lng: float
    title: str = ""
    equipment: str | None = None
    subtype: str | None = None
    label: str | None = None
    page: int | None = None
    value: float | int | None = None
    color: str | None = None
    source: str = "fastapi"
    imageUrl: str | None = None
    cropFilename: str | None = None


class MapPointsPayload(BaseModel):
    """Client can POST custom points to validate / echo for map display."""

    points: list[MapPoint] = Field(default_factory=list)


class MapPointsResponse(BaseModel):
    count: int
    center: dict[str, float] | None = None
    points: list[MapPoint]


EQUIPMENT_COLORS = {
    "SPIGOT TAP": "#1d4ed8",
    "FIBRE SPLICE": "#15803d",
    "MID-SPAN TAP": "#a16207",
    "DIRECTIONAL COUPLER": "#7e22ce",
    "SPLITTER": "#b91c1c",
    "TERMINATOR": "#475569",
}


def _media_url(mount: str, name: str) -> str:
    path = f"/media/{mount}/{name}"
    return f"{API_PUBLIC_BASE}{path}" if API_PUBLIC_BASE else path


def _crop_to_url(crop_image: str | None, crop_filename: str | None) -> str | None:
    """Build public URL for a crop under /media/..."""
    rel = crop_image or (f"tap_crops/{crop_filename}" if crop_filename else None)
    if not rel:
        return None
    rel = rel.replace("\\", "/").lstrip("/")
    # Only allow known crop roots
    if rel.startswith("tap_crops/"):
        name = rel.split("/", 1)[1]
        path = paths.tap_crops / name
        if path.is_file() or (paths.package_dir / "tap_crops" / name).is_file():
            return _media_url("tap_crops", name)
    if rel.startswith("equipment_crops/"):
        name = rel.split("/", 1)[1]
        path = paths.equipment_crops / name
        if path.is_file() or (paths.package_dir / "equipment_crops" / name).is_file():
            return _media_url("equipment_crops", name)
    # Fallback: try filename in tap_crops then equipment_crops
    if crop_filename:
        for folder, mount in (
            (paths.tap_crops, "tap_crops"),
            (paths.equipment_crops, "equipment_crops"),
        ):
            if (folder / crop_filename).is_file():
                return _media_url(mount, crop_filename)
    return None


def _load_equipment_report() -> dict[str, Any]:
    report_path = paths.report
    if not report_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"equipment_report.json not found at {report_path}. Run the pipeline first.",
        )
    return json.loads(report_path.read_text(encoding="utf-8"))


def _equipment_to_point(item: dict[str, Any]) -> MapPoint | None:
    geo = item.get("geo") or {}
    lat, lng = geo.get("lat"), geo.get("lng")
    if lat is None or lng is None:
        return None
    eq = item.get("equipment") or "EQUIPMENT"
    subtype = item.get("subtype")
    label = item.get("label") or item.get("type") or eq
    title = f"{eq}" + (f" · {subtype}" if subtype else "")
    if item.get("value") is not None:
        title = f"{title} ({item['value']})"
    crop_filename = item.get("crop_filename")
    image_url = _crop_to_url(item.get("crop_image"), crop_filename)
    return MapPoint(
        id=str(item.get("id") or f"{eq}_{lat}_{lng}"),
        lat=float(lat),
        lng=float(lng),
        title=title,
        equipment=eq,
        subtype=subtype,
        label=label,
        page=item.get("page"),
        value=item.get("value"),
        color=EQUIPMENT_COLORS.get(eq, "#374151"),
        source="fastapi",
        imageUrl=image_url,
        cropFilename=crop_filename,
    )


def _center_of(points: list[MapPoint]) -> dict[str, float] | None:
    if not points:
        return None
    return {
        "lat": sum(p.lat for p in points) / len(points),
        "lng": sum(p.lng for p in points) / len(points),
    }


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/config")
def config() -> dict[str, Any]:
    """Frontend reads Maps JS key from here so rollout only changes .env."""
    key = get_google_maps_api_key()
    return {
        "googleMapsApiKey": key or "",
        "apiBaseUrl": API_PUBLIC_BASE or "",
        "hasMapsKey": bool(key),
    }


@app.get("/api/map/points", response_model=MapPointsResponse)
def get_map_points(equipment: str | None = None, page: int | None = None) -> MapPointsResponse:
    """
    Return georeferenced equipment from the FastAPI/pipeline report.

    Optional filters: ?equipment=SPIGOT%20TAP&page=1
    """
    report = _load_equipment_report()
    items = report.get("equipment") or []
    points: list[MapPoint] = []
    for item in items:
        if equipment and item.get("equipment") != equipment:
            continue
        if page is not None and item.get("page") != page:
            continue
        pt = _equipment_to_point(item)
        if pt:
            points.append(pt)
    return MapPointsResponse(
        count=len(points),
        center=_center_of(points),
        points=points,
    )


@app.post("/api/map/points", response_model=MapPointsResponse)
def post_map_points(payload: MapPointsPayload) -> MapPointsResponse:
    """
    Accept client JSON [{lat, lng, ...}] and echo normalized points for the map.
    Useful for overlaying extra markers sent from the Angular app.
    """
    points: list[MapPoint] = []
    for i, p in enumerate(payload.points):
        points.append(
            MapPoint(
                id=p.id or f"client_{i}",
                lat=p.lat,
                lng=p.lng,
                title=p.title or p.label or p.id or f"Point {i + 1}",
                equipment=p.equipment,
                subtype=p.subtype,
                label=p.label,
                page=p.page,
                value=p.value,
                color=p.color or "#ea580c",
                source="client",
                imageUrl=p.imageUrl,
                cropFilename=p.cropFilename,
            )
        )
    return MapPointsResponse(
        count=len(points),
        center=_center_of(points),
        points=points,
    )


@app.get("/api/map/control-points", response_model=MapPointsResponse)
def get_control_points() -> MapPointsResponse:
    """Control-point anchors used for PDF↔GPS transform."""
    cp_path = paths.control_points
    if not cp_path.exists():
        raise HTTPException(status_code=404, detail="control_points.json not found")
    raw = json.loads(cp_path.read_text(encoding="utf-8"))
    points: list[MapPoint] = []
    for i, p in enumerate(raw):
        gps = p.get("gps") or {}
        lat, lng = gps.get("lat"), gps.get("lng")
        if lat is None or lng is None:
            lat, lng = p.get("lat"), p.get("lon") or p.get("lng")
        if lat is None or lng is None:
            continue
        points.append(
            MapPoint(
                id=f"cp_{i}",
                lat=float(lat),
                lng=float(lng),
                title=p.get("name") or f"Control {i + 1}",
                equipment="CONTROL_POINT",
                label=p.get("query"),
                color="#111827",
                source="control_points",
            )
        )
    return MapPointsResponse(
        count=len(points),
        center=_center_of(points),
        points=points,
    )
