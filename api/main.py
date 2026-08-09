"""
FastAPI backend — POST-only job APIs + Google Maps config.

Run:
    pip install -r api/requirements.txt
    uvicorn api.main:app --reload --port 8000 --reload-dir api

Env (repo root .env):
    GOOGLE_MAPS_API_KEY=...
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from api.jobs import (
    JOBS_DIR,
    create_job,
    excel_path,
    ensure_jobs_root,
    list_jobs,
    read_status,
    validate_job_id,
)
from api.pipeline_worker import enqueue_job
from shared.env import get_google_maps_api_key, load_dotenv
from shared.paths import get_job_paths

load_dotenv()

BASE = Path(__file__).resolve().parent.parent
API_PUBLIC_BASE = ""

app = FastAPI(
    title="HH Telecom Map API",
    description="PDF job processing + map points (POST-only /api).",
    version="2.0.0",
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

ensure_jobs_root()
app.mount(
    "/media/jobs",
    StaticFiles(directory=str(JOBS_DIR)),
    name="job_media",
)


class JobIdBody(BaseModel):
    job_id: str


class MapPointsFilter(BaseModel):
    job_id: str
    equipment: str | None = None
    page: int | None = None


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
    points: list[MapPoint] = Field(default_factory=list)


class MapPointsResponse(BaseModel):
    count: int
    center: dict[str, float] | None = None
    points: list[MapPoint]


class MapLinePath(BaseModel):
    path: list[dict[str, float]]
    page: int | None = None
    length_pt: float | None = None


class MapLinesResponse(BaseModel):
    count: int
    draw_lines: bool = True
    lines: list[MapLinePath]
    style: dict[str, Any] = Field(default_factory=dict)


class MapLinesBody(BaseModel):
    job_id: str
    draw_lines: bool = True
    page: int | None = 1
    force: bool = False


EQUIPMENT_COLORS = {
    "SPIGOT TAP": "#1d4ed8",
    "FIBRE SPLICE": "#15803d",
    "MID-SPAN TAP": "#a16207",
    "DIRECTIONAL COUPLER": "#7e22ce",
    "SPLITTER": "#b91c1c",
    "TERMINATOR": "#475569",
}


def _media_job_url(job_id: str, mount: str, name: str) -> str:
    path = f"/media/jobs/{job_id}/{mount}/{name}"
    return f"{API_PUBLIC_BASE}{path}" if API_PUBLIC_BASE else path


def _crop_to_url(job_id: str, item: dict[str, Any]) -> str | None:
    jp = get_job_paths(JOBS_DIR / job_id)
    crop_image = item.get("crop_image")
    crop_filename = item.get("crop_filename")
    rel = crop_image or (f"tap_crops/{crop_filename}" if crop_filename else None)
    if not rel:
        # try convention from enrich
        return None
    rel = rel.replace("\\", "/").lstrip("/")
    if rel.startswith("tap_crops/"):
        name = rel.split("/", 1)[1]
        if (jp.tap_crops / name).is_file():
            return _media_job_url(job_id, "tap_crops", name)
    if rel.startswith("equipment_crops/"):
        name = rel.split("/", 1)[1]
        if (jp.equipment_crops / name).is_file():
            return _media_job_url(job_id, "equipment_crops", name)
    if crop_filename:
        for folder, mount in (
            (jp.tap_crops, "tap_crops"),
            (jp.equipment_crops, "equipment_crops"),
        ):
            if (folder / crop_filename).is_file():
                return _media_job_url(job_id, mount, crop_filename)
    return None


def _equipment_to_point(job_id: str, item: dict[str, Any]) -> MapPoint | None:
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
        imageUrl=_crop_to_url(job_id, item),
        cropFilename=crop_filename,
    )


def _center_of(points: list[MapPoint]) -> dict[str, float] | None:
    if not points:
        return None
    return {
        "lat": sum(p.lat for p in points) / len(points),
        "lng": sum(p.lng for p in points) / len(points),
    }


def _require_job(job_id: str) -> str:
    try:
        job_id = validate_job_id(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        read_status(job_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return job_id


# ── POST-only API ──────────────────────────────────────────────


@app.post("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/config")
def config() -> dict[str, Any]:
    key = get_google_maps_api_key()
    return {
        "googleMapsApiKey": key or "",
        "apiBaseUrl": API_PUBLIC_BASE or "",
        "hasMapsKey": bool(key),
    }


@app.post("/api/jobs/upload")
async def jobs_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Upload a .pdf file")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    status = create_job(file.filename, data)
    enqueue_job(status["id"])
    return {
        "id": status["id"],
        "state": status["state"],
        "filename": status["filename"],
        "message": status.get("message"),
    }


@app.post("/api/jobs/list")
def jobs_list(_body: dict[str, Any] | None = None) -> dict[str, Any]:
    rows = list_jobs()
    return {"count": len(rows), "jobs": rows}


@app.post("/api/jobs/status")
def jobs_status(body: JobIdBody) -> dict[str, Any]:
    job_id = _require_job(body.job_id)
    return read_status(job_id)


@app.post("/api/jobs/detail")
def jobs_detail(body: JobIdBody) -> dict[str, Any]:
    return jobs_status(body)


@app.post("/api/jobs/excel")
def jobs_excel(body: JobIdBody) -> FileResponse:
    job_id = _require_job(body.job_id)
    st = read_status(job_id)
    if st.get("state") != "completed":
        raise HTTPException(
            status_code=409,
            detail=f"Job not completed (state={st.get('state')})",
        )
    path = excel_path(job_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Excel not found for this job")
    fname = f"{Path(st.get('filename') or 'job').stem}_equipment.xlsx"
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=fname,
    )


@app.post("/api/jobs/map/points", response_model=MapPointsResponse)
def jobs_map_points(body: MapPointsFilter) -> MapPointsResponse:
    job_id = _require_job(body.job_id)
    st = read_status(job_id)
    if st.get("state") != "completed":
        raise HTTPException(
            status_code=409,
            detail=f"Job not completed (state={st.get('state')})",
        )
    jp = get_job_paths(JOBS_DIR / job_id)
    if not jp.report.is_file():
        raise HTTPException(status_code=404, detail="equipment_report.json missing")
    report = json.loads(jp.report.read_text(encoding="utf-8"))
    items = report.get("equipment") or []
    points: list[MapPoint] = []
    for item in items:
        if body.equipment and item.get("equipment") != body.equipment:
            continue
        if body.page is not None and item.get("page") != body.page:
            continue
        pt = _equipment_to_point(job_id, item)
        if pt:
            points.append(pt)
    return MapPointsResponse(
        count=len(points),
        center=_center_of(points),
        points=points,
    )


@app.post("/api/jobs/map/control-points", response_model=MapPointsResponse)
def jobs_map_control_points(body: JobIdBody) -> MapPointsResponse:
    job_id = _require_job(body.job_id)
    jp = get_job_paths(JOBS_DIR / job_id)
    if not jp.control_points.is_file():
        raise HTTPException(status_code=404, detail="control_points.json not found")
    raw = json.loads(jp.control_points.read_text(encoding="utf-8"))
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


@app.post("/api/jobs/map/lines", response_model=MapLinesResponse)
def jobs_map_lines(body: MapLinesBody) -> MapLinesResponse:
    """Extract (or load cached) PDF cable strokes — only when draw_lines=true."""
    if not body.draw_lines:
        return MapLinesResponse(count=0, draw_lines=False, lines=[], style={})

    job_id = _require_job(body.job_id)
    st = read_status(job_id)
    if st.get("state") != "completed":
        raise HTTPException(
            status_code=409,
            detail=f"Job not completed (state={st.get('state')})",
        )

    jp = get_job_paths(JOBS_DIR / job_id)
    cache_path = jp.output / "network_lines.geojson"
    style = {"color": "#1a1a1a", "weight": 2.5, "opacity": 0.75}

    features: list[dict[str, Any]] = []
    if cache_path.is_file() and not body.force:
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            features = list(cached.get("features") or [])
        except Exception:
            features = []

    if not features:
        if not jp.pdf.is_file():
            raise HTTPException(status_code=404, detail="source.pdf missing for job")
        if not jp.control_points.is_file():
            raise HTTPException(status_code=404, detail="control_points.json missing")

        import fitz

        from georeference import (
            compute_affine_transform,
            load_control_points,
        )
        from plot_map import extract_trunk_lines, load_map_config

        config = load_map_config()
        cable_cfg = dict(config.get("cables") or {})
        style = {
            "color": cable_cfg.get("color", "#1a1a1a"),
            "weight": cable_cfg.get("weight", 2.5),
            "opacity": cable_cfg.get("opacity", 0.75),
        }
        control = load_control_points(jp.control_points)
        tform = compute_affine_transform(control)
        page = body.page or (cable_cfg.get("pages") or [1])[0]

        with fitz.open(jp.pdf) as doc:
            if page < 1 or page > len(doc):
                raise HTTPException(status_code=400, detail=f"Invalid page {page}")
            features = extract_trunk_lines(doc[page - 1], tform, config)
            for feat in features:
                feat.setdefault("properties", {})["page"] = page

        jp.output.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({"type": "FeatureCollection", "features": features}, indent=2)
            + "\n",
            encoding="utf-8",
        )

    lines: list[MapLinePath] = []
    for feat in features:
        geom = feat.get("geometry") or {}
        if geom.get("type") != "LineString":
            continue
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue
        props = feat.get("properties") or {}
        lines.append(
            MapLinePath(
                path=[{"lat": float(lat), "lng": float(lng)} for lng, lat in coords],
                page=props.get("page"),
                length_pt=props.get("length_pt"),
            )
        )

    return MapLinesResponse(
        count=len(lines),
        draw_lines=True,
        lines=lines,
        style=style,
    )


@app.post("/api/map/points", response_model=MapPointsResponse)
def post_client_map_points(payload: MapPointsPayload) -> MapPointsResponse:
    """Echo client-supplied markers (overlay)."""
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
