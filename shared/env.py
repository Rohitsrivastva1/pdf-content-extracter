"""Load local .env into os.environ (no third-party dependency).

Existing process env wins over .env values so deployment can override:
  export GOOGLE_MAPS_API_KEY=...
"""

from __future__ import annotations

import os
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = BASE / ".env"


def load_dotenv(path: Path | None = None, *, override: bool = False) -> Path | None:
    """Parse KEY=VALUE lines from .env into os.environ. Returns path if loaded."""
    env_path = path or DEFAULT_ENV_FILE
    if not env_path.is_file():
        return None

    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if not key:
            continue
        if override or key not in os.environ:
            os.environ[key] = value
    return env_path


def get_google_maps_api_key() -> str | None:
    """Return GOOGLE_MAPS_API_KEY from env / .env, or None."""
    load_dotenv()
    key = (os.environ.get("GOOGLE_MAPS_API_KEY") or "").strip()
    return key or None
