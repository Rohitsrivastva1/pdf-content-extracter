"""Central path resolution for the telecom PDF pipeline.

Resolution order for the source PDF:
  1. Explicit CLI / function argument
  2. HH_PDF_PATH environment variable
  3. `paths.pdf` in configs/map_config.yaml
  4. First *.pdf under ./data/pdfs/ (if present)

All other outputs default under the repo root and can be overridden via
`paths:` in map_config.yaml or HH_* environment variables.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

BASE = Path(__file__).resolve().parent.parent
CONFIG_YAML = BASE / "configs" / "map_config.yaml"
JOBS_DIR = BASE / "jobs"


@dataclass(frozen=True)
class Paths:
    base: Path
    pdf: Path
    report: Path
    control_points: Path
    tap_crops: Path
    equipment_crops: Path
    page_overviews: Path
    output: Path
    package_dir: Path
    config_yaml: Path

    def ensure_dirs(self) -> None:
        for d in (
            self.tap_crops,
            self.equipment_crops,
            self.page_overviews,
            self.output,
            self.package_dir,
            self.pdf.parent if self.pdf.suffix.lower() == ".pdf" else None,
        ):
            if d is not None:
                d.mkdir(parents=True, exist_ok=True)


def _load_yaml_paths() -> dict[str, Any]:
    if not CONFIG_YAML.exists():
        return {}
    with CONFIG_YAML.open() as f:
        raw = yaml.safe_load(f) or {}
    return dict(raw.get("paths") or {})


def resolve_pdf_path(explicit: str | Path | None = None) -> Path:
    """Resolve the source PDF path (does not require the file to exist yet)."""
    if explicit:
        return Path(explicit).expanduser().resolve()

    env = os.environ.get("HH_PDF_PATH") or os.environ.get("PDF_PATH")
    if env:
        return Path(env).expanduser().resolve()

    cfg = _load_yaml_paths()
    if cfg.get("pdf"):
        p = Path(cfg["pdf"])
        return (p if p.is_absolute() else BASE / p).expanduser().resolve()

    data_pdfs = BASE / "data" / "pdfs"
    if data_pdfs.is_dir():
        candidates = sorted(data_pdfs.glob("*.pdf"))
        if candidates:
            return candidates[0].resolve()

    # Last resort: keep a clear relative default so errors mention a real path
    return (BASE / "data" / "pdfs" / "drawing.pdf").resolve()


@lru_cache(maxsize=4)
def get_paths(pdf: str | Path | None = None) -> Paths:
    """Return resolved Paths. Pass pdf= to override; clears via get_paths.cache_clear()."""
    cfg = _load_yaml_paths()
    map_cfg: dict[str, Any] = {}
    if CONFIG_YAML.exists():
        with CONFIG_YAML.open() as f:
            map_cfg = (yaml.safe_load(f) or {}).get("map") or {}

    def _path(key: str, default: str, env_key: str | None = None) -> Path:
        if env_key and os.environ.get(env_key):
            return Path(os.environ[env_key]).expanduser().resolve()
        raw = cfg.get(key, default)
        p = Path(raw)
        return (p if p.is_absolute() else BASE / p).resolve()

    package = map_cfg.get("package_dir") or cfg.get("package_dir") or "map_package"

    return Paths(
        base=BASE,
        pdf=resolve_pdf_path(pdf),
        report=_path("report", "equipment_report.json", "HH_REPORT_PATH"),
        control_points=_path("control_points", "control_points.json", "HH_CONTROL_POINTS"),
        tap_crops=_path("tap_crops", "tap_crops", "HH_TAP_CROPS"),
        equipment_crops=_path("equipment_crops", "equipment_crops", "HH_EQUIPMENT_CROPS"),
        page_overviews=_path("page_overviews", "page_overviews", "HH_PAGE_OVERVIEWS"),
        output=_path("output", "output", "HH_OUTPUT"),
        package_dir=(BASE / package).resolve() if not Path(package).is_absolute() else Path(package),
        config_yaml=CONFIG_YAML,
    )


def get_job_paths(job_dir: str | Path, *, pdf_name: str = "source.pdf") -> Paths:
    """Paths scoped to a single upload job folder (jobs/{id}/)."""
    root = Path(job_dir).expanduser().resolve()
    return Paths(
        base=BASE,
        pdf=root / pdf_name,
        report=root / "equipment_report.json",
        control_points=root / "control_points.json",
        tap_crops=root / "tap_crops",
        equipment_crops=root / "equipment_crops",
        page_overviews=root / "page_overviews",
        output=root / "output",
        package_dir=root / "map_package",
        config_yaml=CONFIG_YAML,
    )


def job_env(job_dir: str | Path, *, pdf_name: str = "source.pdf") -> dict[str, str]:
    """Environment overrides so CLI scripts write only into the job folder."""
    jp = get_job_paths(job_dir, pdf_name=pdf_name)
    return {
        "HH_PDF_PATH": str(jp.pdf),
        "HH_REPORT_PATH": str(jp.report),
        "HH_CONTROL_POINTS": str(jp.control_points),
        "HH_TAP_CROPS": str(jp.tap_crops),
        "HH_EQUIPMENT_CROPS": str(jp.equipment_crops),
        "HH_PAGE_OVERVIEWS": str(jp.page_overviews),
        "HH_OUTPUT": str(jp.output),
    }
