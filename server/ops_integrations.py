"""Ops management of Google and realtime voice. Only the credential flags leave this module."""

import hashlib
import json
import os
import re
from threading import Lock

from cryptography.fernet import Fernet
from fastapi import HTTPException, Request

from . import config, google_link, integration_probe, integration_settings as store, orbit_call
from .db import get_db

_FIELDS = {
    "google": {
        "enabled": "ORBIT_GOOGLE_ENABLED", "client_id": "ORBIT_GOOGLE_CLIENT_ID",
        "client_secret": "ORBIT_GOOGLE_CLIENT_SECRET", "redirect_uri": "ORBIT_GOOGLE_REDIRECT_URI",
        "picker_key": "ORBIT_GOOGLE_PICKER_KEY", "app_id": "ORBIT_GOOGLE_APP_ID",
        "token_key": "ORBIT_GOOGLE_TOKEN_KEY",
    },
    "voice": {
        "enabled": "ORBIT_CALL_ENABLED", "api_key": "ORBIT_CALL_OPENAI_API_KEY",
        "seconds": "ORBIT_CALL_SECONDS", "turns": "ORBIT_CALL_MAX_REPLIES",
    },
}
_CHECKING = {service: Lock() for service in _FIELDS}
_LIMITS = {"seconds": (30, 600), "turns": (1, 24)}


def _invalid():
    raise HTTPException(422, "integration_invalid")


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        _invalid()
    return obj


async def payload(request: Request):
    # FastAPI's standard validation errors can echo raw secrets back to the UI.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        _invalid()
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 16384:
            _invalid()
        raw.extend(chunk)
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise HTTPException(422, "integration_invalid") from None
    if not isinstance(data, dict) or len(data) != 1:
        _invalid()
    return data


def _settings(values, service):
    return {field: values.get(key, os.getenv(key, "")).strip() for field, key in _FIELDS[service].items()}


def _fingerprint(settings):
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def status():
    values, editable = store.read()
    google = _settings(values, "google")
    voice = _settings(values, "voice")
    configured = not google_link.callback_issues() and not google_link.token_key_issues()
    checks = {}
    for service, settings in (("voice", voice), ("google", google)):
        saved = values.get("check_" + service)
        if saved and saved["revision"] == _fingerprint(settings):
            checks[service] = saved["result"]
    return {
        "demo": config.demo_enabled(), "editable": editable, "checks": checks,
        "google": {
            "enabled": google["enabled"] == "1" or (not google["enabled"] and configured),
            "configured": configured, "picker_ready": configured and not google_link.picker_issues(),
            "redirect_uri": google["redirect_uri"] if "ORBIT_GOOGLE_REDIRECT_URI"
                            not in google_link.callback_issues() else "",
            **{k + "_set": bool(google[k]) for k in ("client_id", "client_secret", "token_key", "picker_key", "app_id")},
        },
        "voice": {
            "enabled": voice["enabled"] == "1", "configured": bool(voice["api_key"]),
            "api_key_set": bool(voice["api_key"]),
            "seconds": orbit_call._int_setting("ORBIT_CALL_SECONDS", 600, 30, 600),
            "turns": orbit_call._int_setting("ORBIT_CALL_MAX_REPLIES", 12, 1, 24),
        },
    }


def _writable():
    values, editable = store.read()
    if not editable:
        raise HTTPException(503, "integration_locked")
    return values


def _changes(service, patch):
    if service not in _FIELDS or not isinstance(patch, dict) or not patch:
        _invalid()
    fields = _FIELDS[service]
    changes = {}
    for name, value in patch.items():
        if name == "generate_token_key" and service == "google" and value is True:
            changes[fields["token_key"]] = Fernet.generate_key().decode()
            continue
        if name not in fields or name == "token_key":
            _invalid()
        if name == "enabled":
            if type(value) is not bool:
                _invalid()
            value = str(int(value))
        elif name in _LIMITS:
            low, high = _LIMITS[name]
            if type(value) is not int or not low <= value <= high:
                _invalid()
            value = str(value)
        elif not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,1024}", value):
            _invalid()
        changes[fields[name]] = value
    return changes


def _used(db, table, condition):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
    return exists and db.execute(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1").fetchone()


def _validate_google(db, old, new, patch):
    if patch.get("generate_token_key") and old["token_key"]:
        raise HTTPException(409, "integration_in_use")
    if patch == {"enabled": False}:
        return
    if any(new[key] != old[key] for key in ("client_id", "redirect_uri", "app_id", "token_key")):
        if (_used(db, "google_grants", "demo=0")
                or _used(db, "google_state", "expires>CAST(strftime('%s','now') AS INTEGER)")):
            raise HTTPException(409, "integration_in_use")
    client, app_id = new["client_id"], new["app_id"]
    if client and not re.fullmatch(r"[1-9][0-9]*-[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com", client):
        _invalid()
    if app_id and (not re.fullmatch(r"[1-9][0-9]*", app_id) or client and not client.startswith(app_id + "-")):
        _invalid()
    domain = config.public_domain()
    callback = new["redirect_uri"]
    if callback and (not re.fullmatch(r"[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", domain)
                     or callback != "https://" + domain + google_link.CALLBACK):
        _invalid()
    if new["enabled"] == "1" and (not client or not new["client_secret"] or not callback or
                                  (not patch.get("generate_token_key") and google_link.token_key_issues())):
        raise HTTPException(409, "integration_not_ready")


def update(data, principal, audit):
    service, patch = next(iter(data.items()))
    changes = _changes(service, patch)
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        values = _writable()
        old = _settings(values, service)
        values.update(changes)
        new = _settings(values, service)
        if service == "google":
            # A staged first configuration must not grant access before activation.
            if not new["enabled"] and not google_link.ready():
                values[_FIELDS["google"]["enabled"]] = "0"
            _validate_google(db, old, new, patch)
        elif new["enabled"] == "1" and not new["api_key"]:
            raise HTTPException(409, "integration_not_ready")
        elif old["api_key"] != new["api_key"] and _used(
                db, "orbit_voice_calls", "provider_id IS NOT NULL OR (status IN ('starting','closing') "
                "AND expires_at>CAST(strftime('%s','now') AS INTEGER))"):
            raise HTTPException(409, "integration_in_use")
        values.pop("check_" + service, None)
        audit(db, "integration_update", service, actor=principal)
        store.write(values)
    return status()


def check(data, principal, audit):
    service = data.get("service")
    if not isinstance(service, str) or service not in _FIELDS:
        _invalid()
    lock = _CHECKING[service]
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "integration_busy")
    try:
        current = _settings(_writable(), service)
        if service == "voice" and not current["api_key"]:
            raise HTTPException(409, "integration_not_ready")
        # No workspace transaction is held across the network.
        result = integration_probe.probe(service, current.get("api_key", ""))
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            values = _writable()
            if _settings(values, service) != current:
                raise HTTPException(409, "integration_busy")
            values["check_" + service] = {"revision": _fingerprint(current), "result": result}
            audit(db, "integration_check", service, "ok" if result["ok"] else "failed", principal)
            store.write(values)
        return status()
    finally:
        lock.release()
