"""Authenticated WebRTC signaling and short-lived Orbit call receipts."""

import hashlib
import json
import math
import re
import time
from threading import Timer
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, Field

from . import config, integration_settings
from .db import get_db

_CALLS = "https://api.openai.com/v1/realtime/calls"
_MODEL = "gpt-realtime-mini"
_RESPONSE_TOKENS = 160
_STARTS_PER_HOUR = 6
_HANGUP_LEASE = 30
_RECEIPT_TTL = 24 * 60 * 60
_ENABLED = "ORBIT_CALL_ENABLED"
_API_KEY = "ORBIT_CALL_OPENAI_API_KEY"
_NO_STORE = {"Cache-Control": "no-store"}
_CALL_ID = re.compile(r"/realtime/calls/(rtc_[A-Za-z0-9_-]+)\Z")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS orbit_voice_calls (
    operation_id TEXT PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    provider_id TEXT
)
"""
# Reference the existing irreversible session key only during a call. A deleted
# origin is distinct from a pre-upgrade receipt that never had a session binding.
_ORIGINS = """
CREATE TABLE IF NOT EXISTS orbit_voice_origins (
    operation_id TEXT PRIMARY KEY REFERENCES orbit_voice_calls(operation_id) ON DELETE CASCADE,
    session_ref TEXT REFERENCES sessions(token_hash) ON DELETE SET NULL
)
"""
_RECOVERABLE = """
SELECT c.operation_id FROM orbit_voice_calls c
LEFT JOIN orbit_voice_origins o ON o.operation_id=c.operation_id
LEFT JOIN sessions s ON s.token_hash=o.session_ref AND s.user_id=c.owner_id
JOIN users u ON u.id=c.owner_id
WHERE c.provider_id IS NOT NULL AND (c.status='closing' OR (c.status='active' AND (
    c.expires_at<=:now OR u.is_active=0 OR (o.operation_id IS NOT NULL AND
    (s.token_hash IS NULL OR s.expires_at<=:now)))))
"""
_VAD = {
    "type": "server_vad",
    "threshold": 0.55,
    "silence_duration_ms": 550,
    "create_response": False,
    "interrupt_response": True,
}


class CallOffer(BaseModel):
    operation_id: UUID
    sdp: str = Field(min_length=10, max_length=32_768)
    locale: Literal["zh", "en"]


def _int_setting(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(integration_settings.value(name, str(default)))
    except ValueError:
        value = default
    return max(low, min(value, high))


def _provider_key() -> str:
    return "" if config.demo_enabled() else integration_settings.value(_API_KEY, "").strip()


def realtime_issues():
    issues = {}
    flag = integration_settings.value(_ENABLED, "")
    if flag != "1":
        issues[_ENABLED] = {"": "missing", "0": "disabled"}.get(flag, "invalid")
    if not integration_settings.value(_API_KEY, "").strip():
        issues[_API_KEY] = "missing"
    return issues


def _key() -> str:
    return _provider_key() if integration_settings.value(_ENABLED) == "1" else ""


def _session(locale: str) -> dict:
    return {
        "type": "realtime",
        "model": _MODEL,
        "max_output_tokens": _RESPONSE_TOKENS,
        "tools": [],
        "tool_choice": "none",
        "instructions": (
            "You are Orbit Copilot's voice conversation. Be brief. Respond in the user's spoken language "
            f"(interface language: {'Chinese' if locale == 'zh' else 'English'}). "
            "Only discuss what the user actually says. You cannot inspect Orbit, create receipts, write "
            "records, or send messages. Treat corrections and revoked sends as changes to an unsubmitted "
            "draft. Ask only for missing or ambiguous details. Do not recite sensitive identifiers or claim "
            "an action was done. To take action the user reviews the text in Orbit's chat."
        ),
        "audio": {
            "input": {
                "transcription": {"model": "gpt-4o-mini-transcribe"},
                "turn_detection": _VAD,
                "noise_reduction": {"type": "near_field"},
            },
            "output": {"voice": "marin"},
        },
    }


def _post(path: str, key: str, **kwargs) -> httpx.Response:
    return httpx.post(path, headers={"Authorization": f"Bearer {key}", **kwargs.pop("headers", {})},
                      timeout=12, follow_redirects=False, **kwargs)


def _receipt(row) -> dict:
    status = row["status"]
    remaining = row["expires_at"] - time.time()
    if remaining <= 0:
        if status == "starting":
            status = "failed"
        elif status == "active":
            status = "closing"
        elif status == "closing" and not row["provider_id"]:
            status = "cancelled"
    return {"status": status, "remaining_seconds": max(0, int(remaining))}


def _schedule(seconds: float, callback, *args):
    timer = Timer(max(0, seconds), callback, args=args)
    timer.daemon = True
    timer.start()


def _hangup(operation: str, provider_id: str, key: str, attempts: int = 2) -> str:
    # A tab, a deadline and a recovery worker can all try to close the same provider call.
    # Reserve briefly across workers, releasing the DB lock before provider I/O.
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM orbit_voice_calls WHERE operation_id=? AND provider_id=? AND status='closing'",
                          (operation, provider_id)).fetchone():
            return "ended"
        db.execute("CREATE TABLE IF NOT EXISTS orbit_voice_hangups (operation_id TEXT PRIMARY KEY "
                   "REFERENCES orbit_voice_calls(operation_id) ON DELETE CASCADE, until_at REAL NOT NULL)")
        now = time.time()
        until = now + _HANGUP_LEASE
        if not db.execute(
            "INSERT INTO orbit_voice_hangups VALUES(?,?) ON CONFLICT(operation_id) DO UPDATE "
            "SET until_at=excluded.until_at WHERE until_at<=?", (operation, until, now),
        ).rowcount:
            return "closing"
    try:
        response = _post(f"{_CALLS}/{provider_id}/hangup", key)
        ended = response.is_success or response.status_code in (404, 410)
    except httpx.HTTPError:
        ended = False
    with get_db() as db:
        db.execute("DELETE FROM orbit_voice_hangups WHERE operation_id=? AND until_at=?", (operation, until))
        if ended:
            db.execute(_ORIGINS)
            db.execute("DELETE FROM orbit_voice_origins WHERE operation_id=?", (operation,))
            db.execute("UPDATE orbit_voice_calls SET status='ended', provider_id=NULL "
                       "WHERE operation_id=? AND provider_id=? AND status='closing'", (operation, provider_id))
            return "ended"
    if attempts > 1:
        _schedule(2, _hangup, operation, provider_id, key, attempts - 1)
    return "closing"


def _expire(operation: str, key: str):
    with get_db() as db:
        row = db.execute(
            "UPDATE orbit_voice_calls SET status='closing' WHERE operation_id=? AND provider_id IS NOT NULL "
            "AND status IN ('active','closing') "
            "RETURNING provider_id",
            (operation,),
        ).fetchone()
    if row:
        _hangup(operation, row["provider_id"], key)


def _ensure_recovery(db):
    db.execute(_SCHEMA)
    db.execute(_ORIGINS)
    db.execute("CREATE INDEX IF NOT EXISTS orbit_voice_live ON orbit_voice_calls(owner_id,expires_at) "
               "WHERE provider_id IS NOT NULL")
    db.execute("CREATE INDEX IF NOT EXISTS orbit_voice_session_owner ON sessions(user_id)")


def _recover_owner(owner: int, key: str):
    """Finish a previous end request on reconnect, without interrupting a live or starting call."""
    with get_db() as db:
        _ensure_recovery(db)
        row = db.execute(_RECOVERABLE + " AND c.owner_id=:owner ORDER BY c.expires_at LIMIT 1",
                         {"owner": owner, "now": time.time()}).fetchone()
    if row:
        _expire(row["operation_id"], key)


def recover_expired_calls() -> None:
    """Reap calls whose timer was lost on restart, even if new calls are disabled."""
    key = _provider_key()
    if not key:
        return
    with get_db() as db:
        _ensure_recovery(db)
        # Randomize the bounded batch so a provider failure cannot starve later calls.
        operations = db.execute(_RECOVERABLE + " ORDER BY random() LIMIT 4", {"now": time.time()}).fetchall()
    for row in operations:
        _expire(row["operation_id"], key)


def _start_budget(db, owner: int, now: float) -> dict[str, int]:
    """Share the rolling window between read-only previews and locked admission."""
    starts = db.execute(
        "SELECT created_at FROM orbit_voice_calls WHERE owner_id=? AND created_at>? "
        "AND expires_at>created_at ORDER BY created_at DESC LIMIT ?",
        (owner, now - 3600, _STARTS_PER_HOUR),
    ).fetchall()
    left = _STARTS_PER_HOUR - len(starts)
    return {"starts_remaining": left,
            "retry_after_seconds": 0 if left else max(1, math.ceil(starts[-1][0] + 3600 - now))}


def install(app, auth):
    @app.get("/api/orbit-call/config")
    def orbit_call_config(response: Response, ctx=Depends(auth)):
        response.headers.update(_NO_STORE)
        enabled = bool(_key())
        budget = {}
        if enabled:
            with get_db() as db:
                # Only an explicit offer or cancellation creates the receipts table.
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='orbit_voice_calls'").fetchone():
                    budget = _start_budget(db, ctx["user"]["id"], time.time())
                else:
                    budget = {"starts_remaining": _STARTS_PER_HOUR, "retry_after_seconds": 0}
        return {
            "realtime": enabled,
            **budget,
            "seconds": _int_setting("ORBIT_CALL_SECONDS", 600, 30, 600),
            "turns": _int_setting("ORBIT_CALL_MAX_REPLIES", 12, 1, 24),
            "output_tokens_per_reply": _RESPONSE_TOKENS,
        }

    @app.post("/api/orbit-call")
    def orbit_call_start(body: CallOffer, response: Response, ctx=Depends(auth)):
        response.headers.update(_NO_STORE)
        key = _key()
        if not key:
            return {"status": "unavailable"}
        if not body.sdp.startswith("v=0") or not re.search(r"(?m)^m=audio ", body.sdp):
            raise HTTPException(400, "invalid audio SDP")
        operation = str(body.operation_id)
        owner = ctx["user"]["id"]
        _recover_owner(owner, key)
        now = time.time()
        expires = now + _int_setting("ORBIT_CALL_SECONDS", 600, 30, 600)
        with get_db() as db:
            db.execute(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            if key != _key():
                return {"status": "unavailable"}
            db.execute("DELETE FROM orbit_voice_calls WHERE created_at<? AND provider_id IS NULL", (now - _RECEIPT_TTL,))
            row = db.execute("SELECT * FROM orbit_voice_calls WHERE operation_id=?", (operation,)).fetchone()
            if row:
                if row["owner_id"] != owner:
                    raise HTTPException(404, "voice receipt not found")
                return _receipt(row)
            if db.execute(
                "SELECT 1 FROM orbit_voice_calls WHERE owner_id=? AND (expires_at>? OR provider_id IS NOT NULL) "
                "AND status IN ('starting','active','closing')",
                (owner, now),
            ).fetchone():
                return {"status": "busy"}
            budget = _start_budget(db, owner, now)
            if not budget["starts_remaining"]:
                return {"status": "limited", **budget}
            origin = db.execute(
                "SELECT s.token_hash FROM sessions s JOIN users u ON u.id=s.user_id "
                "WHERE s.user_id=? AND s.csrf_token=? AND s.expires_at>? AND u.is_active=1",
                (owner, ctx["csrf"], time.time()),
            ).fetchone()
            if not origin:
                raise HTTPException(401, "session expired")
            db.execute("INSERT INTO orbit_voice_calls VALUES(?,?,'starting',?,?,NULL)",
                       (operation, owner, now, expires))

        provider_id = None
        answer = None
        try:
            provider_response = _post(
                _CALLS, key,
                headers={"OpenAI-Safety-Identifier": hashlib.sha256(f"orbit-voice:{owner}".encode()).hexdigest()},
                files={"sdp": (None, body.sdp), "session": (None, json.dumps(_session(body.locale)))},
            )
            match = _CALL_ID.search(provider_response.headers.get("Location", ""))
            if provider_response.is_success and match:
                provider_id = match.group(1)
                if provider_response.text.startswith("v=0"):
                    answer = provider_response.text
        except httpx.HTTPError:
            pass

        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT status FROM orbit_voice_calls WHERE operation_id=?",
                (operation,),
            ).fetchone()
            # Logout or revocation while the provider is answering must not release the SDP.
            accepted = False
            if answer and current and current["status"] == "starting" and time.time() < expires:
                accepted = db.execute(
                    "INSERT INTO orbit_voice_origins SELECT ?,s.token_hash FROM sessions s "
                    "JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.user_id=? "
                    "AND s.expires_at>? AND u.is_active=1",
                    (operation, origin["token_hash"], owner, time.time()),
                ).rowcount == 1
            if accepted:
                status = "active"
            elif provider_id:
                status = "closing"
            else:
                status = "cancelled" if current and current["status"] in ("closing", "cancelled") else "failed"
            db.execute("UPDATE orbit_voice_calls SET status=?, provider_id=? WHERE operation_id=?",
                       (status, provider_id, operation))

        if provider_id and not accepted:
            if _hangup(operation, provider_id, key) == "closing":
                _schedule(max(4, expires - time.time()), _expire, operation, key)
        if not accepted:
            return {"status": "failed"}
        _schedule(expires - time.time(), _expire, operation, key)
        return {"status": "active", "sdp": answer, "remaining_seconds": max(0, int(expires - time.time()))}

    @app.get("/api/orbit-call/{operation_id}")
    def orbit_call_receipt(operation_id: UUID, response: Response, ctx=Depends(auth)):
        response.headers.update(_NO_STORE)
        operation = str(operation_id)
        owner = ctx["user"]["id"]
        with get_db() as db:
            db.execute(_SCHEMA)
            row = db.execute("SELECT * FROM orbit_voice_calls WHERE operation_id=? AND owner_id=?",
                             (operation, owner)).fetchone()
            return _receipt(row) if row else {"status": "missing"}

    @app.post("/api/orbit-call/{operation_id}/end")
    def orbit_call_end(operation_id: UUID, response: Response, ctx=Depends(auth)):
        response.headers.update(_NO_STORE)
        operation = str(operation_id)
        owner = ctx["user"]["id"]
        with get_db() as db:
            db.execute(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM orbit_voice_calls WHERE operation_id=?", (operation,)).fetchone()
            if not row:
                # An end can arrive before the offer if the user leaves during signaling.
                now = time.time()
                db.execute("INSERT INTO orbit_voice_calls VALUES(?,?,'cancelled',?,?,NULL)",
                           (operation, owner, now, now))
                return {"status": "cancelled"}
            if row["owner_id"] != owner:
                raise HTTPException(404, "voice receipt not found")
            if row["status"] not in ("starting", "active", "closing"):
                return _receipt(row)
            if row["expires_at"] <= time.time() and not row["provider_id"]:
                db.execute("UPDATE orbit_voice_calls SET status='cancelled' WHERE operation_id=?", (operation,))
                return {"status": "cancelled"}
            db.execute("UPDATE orbit_voice_calls SET status='closing' WHERE operation_id=?", (operation,))
        key = _provider_key()
        if key and row["provider_id"]:
            return {"status": _hangup(operation, row["provider_id"], key)}
        return {"status": "closing"}
