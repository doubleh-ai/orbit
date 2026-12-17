"""Encrypted overrides for external services, independent of workspace snapshots."""

import json
import os
import stat
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from . import config


def _path():
    # Configuration inspection must never initialize the workspace.
    return Path(os.environ.get("ORBIT_DATA_DIR", config.ROOT / "data")) / ".integrations.enc"


def _cipher():
    key = os.environ.get("ORBIT_INTEGRATIONS_KEY", "").strip()
    if not config.demo_enabled() and key:
        try:
            return Fernet(key.encode())
        except ValueError:
            pass
    return None


def read():
    """A damaged store must not silently reactivate an environment credential."""
    if config.demo_enabled():
        return {}, False
    cipher = _cipher()
    path = _path()
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {}, cipher is not None
    except OSError:
        raise HTTPException(503, "integration_locked") from None
    if (cipher is None or not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077
            or info.st_size > 65536):
        raise HTTPException(503, "integration_locked")
    try:
        data = json.loads(cipher.decrypt(path.read_bytes()))
        if data.get("version") == 1 and isinstance(data.get("values"), dict):
            return data["values"], True
    except (OSError, ValueError, InvalidToken, AttributeError, RecursionError):
        pass
    raise HTTPException(503, "integration_locked")


def value(name, default=""):
    overrides, _ = read()
    return overrides.get(name, os.environ.get(name, default)).strip()


def write(values):
    """Caller holds BEGIN IMMEDIATE, shared with OAuth and call reservations."""
    cipher = _cipher()
    if cipher is None:
        raise HTTPException(503, "integration_locked")
    path = _path()
    payload = cipher.encrypt(json.dumps({"version": 1, "values": values}).encode())
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".integrations-", delete=False) as f:
            pending = Path(f.name)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(pending, path)
    except OSError:
        raise HTTPException(503, "integration_unavailable") from None
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
