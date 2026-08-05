"""Parallel PDF job pipeline worker.

Branch A: extract_equipment (+ crops later via excel)
Branch B: mark_apartments → geocode → build_control_points
Join: enrich → export_excel
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from api.jobs import (
    excel_path,
    job_dir,
    read_status,
    release_worker,
    shared_geocode_cache,
    try_acquire_worker,
    write_status,
)
from shared.paths import BASE, get_job_paths, job_env

PY = sys.executable


def _run(
    cmd: list[str],
    *,
    env: dict[str, str],
    cwd: Path = BASE,
) -> None:
    full_env = {**os.environ, **env}
    print(f"→ {' '.join(cmd)}", flush=True)
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        env=full_env,
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.stdout:
        print(proc.stdout, flush=True)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd)}\n{err}")


def _blend_percent(status: dict[str, Any]) -> int:
    branches = status.get("branches") or {}
    ex = float((branches.get("extract") or {}).get("percent") or 0)
    an = float((branches.get("anchors") or {}).get("percent") or 0)
    # Parallel phase contributes up to 75%
    return int(min(75, 0.45 * ex + 0.45 * an))


def _branch_message(status: dict[str, Any]) -> str:
    branches = status.get("branches") or {}
    parts = []
    for key in ("extract", "anchors"):
        b = branches.get(key) or {}
        msg = (b.get("message") or "").strip()
        if msg:
            parts.append(msg)
    return " | ".join(parts) if parts else (status.get("message") or "")


def _update_parallel(job_id: str, branch: str, **branch_fields: Any) -> None:
    st = write_status(
        job_id,
        {
            "state": "running",
            "step": "extract+anchors",
            "branches": {branch: branch_fields},
        },
    )
    # Re-read after merge and set overall percent/message
    st = read_status(job_id)
    write_status(
        job_id,
        {
            "percent": _blend_percent(st),
            "message": _branch_message(st),
        },
    )


def _run_extract(job_id: str, env: dict[str, str], jp) -> None:
    _update_parallel(
        job_id,
        "extract",
        state="running",
        percent=10,
        message="Extracting equipment…",
    )
    _run(
        [
            PY,
            "extract_equipment.py",
            "--pdf",
            str(jp.pdf),
            "--out",
            str(jp.report),
            "-q",
        ],
        env=env,
    )
    _update_parallel(
        job_id,
        "extract",
        state="completed",
        percent=100,
        message="Equipment extracted",
    )
    write_status(
        job_id,
        steps_done=list(
            dict.fromkeys([*(read_status(job_id).get("steps_done") or []), "extract"])
        ),
    )


def _run_anchors(job_id: str, env: dict[str, str], jp) -> None:
    root = job_dir(job_id)
    apt_marks = root / "apartment_marks"
    apt_geo = root / "apartment_geocode"
    apartments_json = apt_marks / "apartments.json"
    geocode_json = apt_geo / "apartment_geocode.json"
    cache = shared_geocode_cache()
    cache.parent.mkdir(parents=True, exist_ok=True)

    _update_parallel(
        job_id,
        "anchors",
        state="running",
        percent=10,
        message="Finding streets & apartment numbers…",
    )
    _run(
        [
            PY,
            "mark_apartments.py",
            "--pdf",
            str(jp.pdf),
            "--out",
            str(apt_marks),
            "--all",
        ],
        env=env,
    )
    write_status(
        job_id,
        steps_done=list(
            dict.fromkeys([*(read_status(job_id).get("steps_done") or []), "apartments"])
        ),
    )
    _update_parallel(
        job_id,
        "anchors",
        state="running",
        percent=35,
        message="Geocoding apartments…",
    )
    geo_cmd = [
        PY,
        "geocode_apartments.py",
        "--apartments",
        str(apartments_json),
        "--out",
        str(apt_geo),
        "--provider",
        "nominatim",
        "--fallback-google",
        "--cache",
        str(cache),
    ]
    _run(geo_cmd, env=env)
    write_status(
        job_id,
        steps_done=list(
            dict.fromkeys([*(read_status(job_id).get("steps_done") or []), "geocode"])
        ),
    )
    _update_parallel(
        job_id,
        "anchors",
        state="running",
        percent=75,
        message="Building control points…",
    )
    _run(
        [
            PY,
            "build_control_points.py",
            "--apartments",
            "--apartments-json",
            str(geocode_json),
            "--pdf",
            str(jp.pdf),
        ],
        env=env,
    )
    write_status(
        job_id,
        steps_done=list(
            dict.fromkeys(
                [*(read_status(job_id).get("steps_done") or []), "control_points"]
            )
        ),
    )
    _update_parallel(
        job_id,
        "anchors",
        state="completed",
        percent=100,
        message="Control points ready",
    )


def _run_enrich_excel(job_id: str, env: dict[str, str], jp) -> None:
    write_status(
        job_id,
        {
            "state": "running",
            "step": "enrich",
            "percent": 85,
            "message": "Georeferencing equipment…",
        },
    )
    _run(
        [
            PY,
            "georeference.py",
            "enrich",
            "--report",
            str(jp.report),
            "--control",
            str(jp.control_points),
        ],
        env=env,
    )
    write_status(
        job_id,
        steps_done=list(
            dict.fromkeys([*(read_status(job_id).get("steps_done") or []), "enrich"])
        ),
    )

    write_status(
        job_id,
        {
            "step": "excel",
            "percent": 92,
            "message": "Generating Excel…",
        },
    )
    xlsx = excel_path(job_id)
    _run(
        [
            PY,
            "export_excel.py",
            "--report",
            str(jp.report),
            "--output",
            str(xlsx),
        ],
        env=env,
    )
    write_status(
        job_id,
        steps_done=list(
            dict.fromkeys([*(read_status(job_id).get("steps_done") or []), "excel"])
        ),
    )


def _collect_stats(job_id: str, jp) -> dict[str, Any]:
    stats: dict[str, Any] = {}
    if jp.report.is_file():
        try:
            rep = json.loads(jp.report.read_text(encoding="utf-8"))
            stats["equipment"] = int(rep.get("total_equipment") or len(rep.get("equipment") or []))
            if not stats["equipment"]:
                # pre-enrich reports may lack equipment[] 
                n = 0
                for key in (
                    "taps",
                    "fibre_splices",
                    "mid_span_taps",
                    "directional_couplers",
                    "splitters",
                ):
                    n += len(rep.get(key) or [])
                stats["equipment"] = n
            geo = rep.get("georef") or {}
            if geo.get("mean_error_m") is not None:
                stats["mean_error_m"] = geo.get("mean_error_m")
        except Exception:
            pass
    if jp.control_points.is_file():
        try:
            cps = json.loads(jp.control_points.read_text(encoding="utf-8"))
            stats["control_points"] = len(cps) if isinstance(cps, list) else 0
        except Exception:
            pass
    acc = jp.output / "georef_accuracy.json"
    if acc.is_file():
        try:
            a = json.loads(acc.read_text(encoding="utf-8"))
            stats["mean_error_m"] = a.get("mean_error_m", stats.get("mean_error_m"))
            stats["control_point_count"] = a.get("control_point_count")
        except Exception:
            pass
    return stats


def run_job(job_id: str) -> None:
    """Execute the full parallel pipeline for one job (blocking)."""
    root = job_dir(job_id)
    jp = get_job_paths(root)
    env = job_env(root)
    jp.ensure_dirs()

    write_status(
        job_id,
        {
            "state": "running",
            "step": "extract+anchors",
            "percent": 5,
            "message": "Starting parallel extract + anchors…",
            "error": None,
            "branches": {
                "extract": {"state": "running", "percent": 0, "message": "Starting…"},
                "anchors": {"state": "running", "percent": 0, "message": "Starting…"},
            },
        },
    )

    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {
            pool.submit(_run_extract, job_id, env, jp): "extract",
            pool.submit(_run_anchors, job_id, env, jp): "anchors",
        }
        for fut in as_completed(futures):
            name = futures[fut]
            try:
                fut.result()
            except Exception as exc:
                errors.append(f"{name}: {exc}")
                write_status(
                    job_id,
                    {
                        "branches": {
                            name: {
                                "state": "failed",
                                "message": str(exc)[:240],
                            }
                        }
                    },
                )

    if errors:
        write_status(
            job_id,
            {
                "state": "failed",
                "step": "failed",
                "percent": _blend_percent(read_status(job_id)),
                "message": "Pipeline failed",
                "error": "\n".join(errors)[:2000],
            },
        )
        return

    write_status(
        job_id,
        {
            "percent": 75,
            "step": "join",
            "message": "Branches complete — enriching…",
        },
    )

    try:
        _run_enrich_excel(job_id, env, jp)
        stats = _collect_stats(job_id, jp)
        write_status(
            job_id,
            {
                "state": "completed",
                "step": "done",
                "percent": 100,
                "message": "Done",
                "error": None,
                "stats": stats,
            },
        )
    except Exception as exc:
        write_status(
            job_id,
            {
                "state": "failed",
                "step": "failed",
                "percent": 90,
                "message": "Enrich/Excel failed",
                "error": f"{exc}\n{traceback.format_exc()}"[:2000],
            },
        )


def enqueue_job(job_id: str) -> None:
    """
    Start job in a daemon thread. If another job is running, wait in this
    thread until the worker slot is free (one job at a time).
    """

    def _runner() -> None:
        # Wait for slot
        while not try_acquire_worker():
            write_status(
                job_id,
                {
                    "state": "queued",
                    "message": "Waiting for previous job to finish…",
                },
            )
            threading.Event().wait(1.0)
        try:
            run_job(job_id)
        finally:
            release_worker()

    t = threading.Thread(target=_runner, name=f"job-{job_id}", daemon=True)
    t.start()
