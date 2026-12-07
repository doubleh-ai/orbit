"""Runtime configuration (read lazily so tests can override the environment)."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIST = ROOT / "web" / "dist"
SESSION_COOKIE = "orbit_session"
SESSION_TTL = 14 * 24 * 3600
CSRF_HEADER = "X-Orbit-CSRF"


def data_dir() -> Path:
    path = Path(os.environ.get("ORBIT_DATA_DIR", ROOT / "data"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "orbit.db"


def demo_enabled() -> bool:
    """Demo workspace + one-click login. Off by default; never enable in production."""
    return os.environ.get("ORBIT_DEMO", "0") == "1"


def cookie_secure() -> bool:
    return os.environ.get("ORBIT_COOKIE_SECURE", "0") == "1"


def public_domain() -> str:
    return os.environ.get("ORBIT_PUBLIC_DOMAIN", "orbit.local").strip() or "orbit.local"
