"""Job folder helpers — create, list, status.json read/write."""

from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from shared.paths import BASE, JOBS_DIR, get_job_paths

STATUS_NAME = "status.json"
INDEX_NAME = "index.json"
EXCEL_NAME = "tap_report.xlsx"

__all__ = [
    "JOBS_DIR",
    "BASE",
    "STATUS_NAME",
    "EXCEL_NAME",
    "create_job",
    "list_jobs",
    "read_status",
    "write_status",
    "excel_path",
    "ensure_jobs_root",
    "validate_job_id",
    "job_dir",
    "try_acquire_worker",
    "release_worker",
    "shared_geocode_cache",
]

_JOB_ID_RE = re.compile(r"^[0-9]{8}-[0-9]{6}-[a-f0-9]{8}$")
_lock = threading.Lock()
_queue_lock = threading.Lock()
_worker_busy = False


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_job_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def validate_job_id(job_id: str) -> str:
    job_id = (job_id or "").strip()
    if not _JOB_ID_RE.match(job_id):
        raise ValueError(f"Invalid job_id: {job_id!r}")
    return job_id


def job_dir(job_id: str) -> Path:
    return JOBS_DIR / validate_job_id(job_id)


def ensure_jobs_root() -> Path:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    return JOBS_DIR


def default_status(job_id: str, filename: str) -> dict[str, Any]:
    return {
        "id": job_id,
        "filename": filename,
        "state": "queued",
        "percent": 0,
        "step": "queued",
        "steps_done": [],
        "steps_total": 6,
        "message": "Queued…",
        "branches": {
            "extract": {"state": "pending", "percent": 0, "message": ""},
            "anchors": {"state": "pending", "percent": 0, "message": ""},
        },
        "error": None,
        "created_at": utc_now(),
        "updated_at": utc_now(),
        "stats": {},
    }


def read_status(job_id: str) -> dict[str, Any]:
    path = job_dir(job_id) / STATUS_NAME
    if not path.is_file():
        raise FileNotFoundError(f"Job not found: {job_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def write_status(job_id: str, patch: dict[str, Any] | None = None, **kwargs: Any) -> dict[str, Any]:
    """Merge patch into status.json (thread-safe)."""
    with _lock:
        path = job_dir(job_id) / STATUS_NAME
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            data = default_status(job_id, kwargs.get("filename") or "unknown.pdf")
        if patch:
            # Deep-merge branches if present
            if "branches" in patch and isinstance(patch["branches"], dict):
                branches = dict(data.get("branches") or {})
                for key, val in patch["branches"].items():
                    cur = dict(branches.get(key) or {})
                    if isinstance(val, dict):
                        cur.update(val)
                    branches[key] = cur
                data["branches"] = branches
                patch = {k: v for k, v in patch.items() if k != "branches"}
            data.update(patch)
        if kwargs:
            data.update(kwargs)
        data["updated_at"] = utc_now()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        _update_index(data)
        return data


def _update_index(status: dict[str, Any]) -> None:
    ensure_jobs_root()
    index_path = JOBS_DIR / INDEX_NAME
    rows: list[dict[str, Any]] = []
    if index_path.is_file():
        try:
            rows = json.loads(index_path.read_text(encoding="utf-8"))
            if not isinstance(rows, list):
                rows = []
        except Exception:
            rows = []
    job_id = status.get("id")
    entry = {
        "id": job_id,
        "filename": status.get("filename"),
        "state": status.get("state"),
        "percent": status.get("percent"),
        "created_at": status.get("created_at"),
        "updated_at": status.get("updated_at"),
        "error": status.get("error"),
        "stats": status.get("stats") or {},
    }
    rows = [r for r in rows if r.get("id") != job_id]
    rows.insert(0, entry)
    index_path.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")


def list_jobs() -> list[dict[str, Any]]:
    ensure_jobs_root()
    index_path = JOBS_DIR / INDEX_NAME
    if index_path.is_file():
        try:
            rows = json.loads(index_path.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                return rows
        except Exception:
            pass
    # Fallback: scan folders
    out: list[dict[str, Any]] = []
    for d in sorted(JOBS_DIR.iterdir(), reverse=True):
        if not d.is_dir():
            continue
        sp = d / STATUS_NAME
        if not sp.is_file():
            continue
        try:
            out.append(json.loads(sp.read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


def create_job(filename: str, pdf_bytes: bytes) -> dict[str, Any]:
    ensure_jobs_root()
    job_id = new_job_id()
    root = job_dir(job_id)
    root.mkdir(parents=True, exist_ok=False)
    jp = get_job_paths(root)
    jp.ensure_dirs()
    (root / "apartment_marks").mkdir(exist_ok=True)
    (root / "apartment_geocode").mkdir(exist_ok=True)
    jp.pdf.write_bytes(pdf_bytes)
    status = default_status(job_id, filename)
    write_status(job_id, status)
    return status


def excel_path(job_id: str) -> Path:
    return job_dir(job_id) / EXCEL_NAME


def try_acquire_worker() -> bool:
    global _worker_busy
    with _queue_lock:
        if _worker_busy:
            return False
        _worker_busy = True
        return True


def release_worker() -> None:
    global _worker_busy
    with _queue_lock:
        _worker_busy = False


def shared_geocode_cache() -> Path:
    return BASE / "output" / "apartment_geocode" / "geocode_cache.json"
