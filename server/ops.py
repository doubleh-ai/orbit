"""Isolated Ops & Admin Console API (`/api/ops/*`) + runtime settings & invite gate."""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import BinaryIO

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from . import config, google_link, ops_integrations, seed
from .db import get_db
from .security import hash_password

if os.name == "posix":
    from fcntl import LOCK_EX, flock

START_TIME = time.time()
STATIC_DIR = Path(__file__).resolve().parent / "static" / "ops"
TABLES = ("users", "sessions", "projects", "tasks", "schedule_blocks", "trip_items", "life_vault", "llm_ledger")
SNAPSHOT_NAME = re.compile(r"orbit-snapshot-[0-9]{8}-[0-9]{6}\.db")
SNAPSHOT_FORMAT = "orbit-snapshot-%Y%m%d-%H%M%S.db"
SNAPSHOT_LIMIT = 7
_snapshot_mutex = Lock()
DOMESTIC_DIRECT_HOSTS = (
    "localhost",
    "api.deepseek.com", "api.minimaxi.com", "api.minimax.chat",
    "open.bigmodel.cn", "dashscope.aliyuncs.com", "ark.cn-beijing.volces.com",
)
_LLM_DEFAULT_PROVIDER = "openai-compatible"
_LLM_NATIVE_GATEWAYS = {
    _LLM_DEFAULT_PROVIDER: {"base_url": "https://api.openai.com/v1", "env_key": "OPENAI_API_KEY", "model": "gpt-6.3-astra"},
    "deepseek": {"base_url": "https://api.deepseek.com/v1", "env_key": "DEEPSEEK_API_KEY", "model": "deepseek-chat"},
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "env_key": "GEMINI_API_KEY", "model": "gemini-2.5-flash"},
}
_LLM_PROVIDERS_BY_HOST = {
    urllib.parse.urlsplit(gateway["base_url"]).hostname: provider for provider, gateway in _LLM_NATIVE_GATEWAYS.items()
}
_LOGICAL_SEAT_MODELS = {"deepseek-v4-flash", "minimax-m4", "gemini-flash", "gpt-mini"}
_VISION_MODEL = re.compile(
    r"gemini-|gpt-4o|gpt-4\.1|gpt-[5-9]|(?:^|[/.:_-])o[1-9](?:$|[.:_-])|"
    r"claude-[34]|qwen-vl|qwen2\.5-vl|pixtral|(?:^|[/.:_-])vl(?:$|[.:_-])|vision",
    re.IGNORECASE,
)
_DISPLAY_MODEL_PREFIX = re.compile(
    r"^(?:gpt|o[1-9]|gemini|claude|deepseek|qwen|minimax)[\s._-]",
    re.IGNORECASE,
)


def normalize_model_id(value: str) -> str:
    cleaned = (value or "").strip()
    if re.fullmatch(r"(?:gpt[- _]?)?(?:6\.3[- _]+astra|astra[- _]+6\.3)", cleaned, re.I):
        return "gpt-6.3-astra"
    if cleaned and re.search(r"\s", cleaned) and _DISPLAY_MODEL_PREFIX.match(cleaned):
        return re.sub(r"[\s_]+", "-", cleaned).lower()
    return cleaned


class _NoGatewayRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _SnapshotDownload(StreamingResponse):
    def __init__(self, handle: BinaryIO, name: str, size: int):
        self.handle = handle
        super().__init__(
            iter(lambda: handle.read(65536), b""),
            media_type="application/octet-stream",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{name}"',
                "Content-Length": str(size),
            },
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.handle.close()


class _BackupDownload(FileResponse):
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.path.unlink(missing_ok=True)


class OpsBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OpsLlmPatch(OpsBody):
    llm_provider: str | None = Field(default=None, max_length=40)
    llm_base_url: str | None = Field(default=None, max_length=240)
    llm_model: str | None = Field(default=None, max_length=80)
    llm_fallback_model: str | None = Field(default=None, max_length=80)
    llm_vision_model: str | None = Field(default=None, max_length=80)
    llm_api_key: str | None = Field(default=None, max_length=240)
    llm_proxy_url: str | None = Field(default=None, max_length=240)
    global_monthly_budget_cny: float | None = Field(default=None, ge=0.0, le=100000.0)


class OpsSettingsPatch(OpsLlmPatch):
    registration_mode: str | None = Field(default=None, pattern="^(invite_only|closed|open)$")


class OpsRegistrationPatch(OpsBody):
    registration_mode: str = Field(pattern="^(invite_only|closed|open)$")


class InviteCreate(OpsBody):
    label: str = Field(default="", max_length=60)
    max_uses: int = Field(default=1, ge=1, le=50)
    expires_days: int = Field(default=14, ge=1, le=365)


class OpsUserPatch(OpsBody):
    is_active: bool | None = None
    is_owner: bool | None = None
    new_password: str | None = Field(default=None, min_length=8, max_length=128)
    revoke_sessions: bool = False


def app_version() -> str:
    rev_file = config.ROOT / "REVISION"
    if rev_file.is_file():
        val = rev_file.read_text(encoding="utf-8").strip()
        if val:
            return val[:16]
    return "dev"


def get_setting(db, key: str, default: str = "") -> str:
    row = db.execute("SELECT value FROM system_settings WHERE key=?", (key,)).fetchone()
    return str(row[0]) if row else default


def set_setting(db, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO system_settings(key,value,updated_at) VALUES(?,?,?)"
        " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
        (key, value, int(time.time())),
    )


def delete_setting(db, key: str) -> None:
    db.execute("DELETE FROM system_settings WHERE key=?", (key,))


def log_ops_action(db, action: str, target: str = "", detail: str = "", actor: str = "ops-admin") -> None:
    db.execute(
        "INSERT INTO ops_audit_logs(id, actor, action, target, detail, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (secrets.token_hex(16), actor[:80], action, target, detail, datetime.now(timezone.utc).isoformat()),
    )


def mask_secret(val: str) -> str:
    val = (val or "").strip()
    if not val:
        return ""
    if len(val) >= 10:
        return f"{val[:3]}••••{val[-4:]}"
    return "••••••••"


def effective_registration_mode(db) -> tuple[str, bool]:
    """Return (effective_mode, is_bootstrap_claim)."""
    user_count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    stored = get_setting(db, "registration_mode", "auto")
    if stored in ("open", "invite_only", "closed"):
        return stored, (user_count == 0 and stored != "closed" and not config.demo_enabled())
    if config.demo_enabled():
        return "open", False
    if user_count == 0:
        return "bootstrap", True
    return "invite_only", False


def get_bridge_key(db) -> str:
    return (get_setting(db, "prism_bridge_key") or os.environ.get("ORBIT_BRIDGE_KEY", "")).strip()


def _native_gateway_provider(base_url: str) -> str | None:
    try:
        base = urllib.parse.urlsplit(base_url)
        if base.scheme == "https" and base.port in (None, 443) and base.username is None:
            return _LLM_PROVIDERS_BY_HOST.get(base.hostname)
    except ValueError:
        pass
    return None


def model_override(value: str) -> str:
    """Treat legacy routing aliases as inheritance in the editor and the gateway alike."""
    model = normalize_model_id(value)
    return "" if model.casefold() in _LOGICAL_SEAT_MODELS else model


def resolve_model_for_provider(provider: str, base_url: str, configured_model: str, seat_model: str) -> str:
    model = model_override(seat_model) or model_override(configured_model)
    if model:
        return model
    native = _native_gateway_provider(base_url) if base_url else provider.lower()
    if native == "openai":
        native = _LLM_DEFAULT_PROVIDER
    return _LLM_NATIVE_GATEWAYS.get(native, _LLM_NATIVE_GATEWAYS[_LLM_DEFAULT_PROVIDER])["model"]


def is_vision_capable(cfg: dict, model: str = "") -> bool:
    if cfg.get("vision_model"):
        return True
    model = model or cfg.get("model", "")
    return bool(_VISION_MODEL.search(model))


def get_llm_config(db=None) -> dict:
    db_provider = get_setting(db, "llm_provider") if db is not None else ""
    db_base = get_setting(db, "llm_base_url") if db is not None else ""
    db_model = get_setting(db, "llm_model") if db is not None else ""
    fallback_model = get_setting(db, "llm_fallback_model") if db is not None else ""
    vision_model = get_setting(db, "llm_vision_model") if db is not None else ""
    db_key = get_setting(db, "llm_api_key") if db is not None else ""
    db_proxy = get_setting(db, "llm_proxy_url") if db is not None else ""
    db_budget = get_setting(db, "global_monthly_budget_cny") if db is not None else ""

    provider = (db_provider or os.environ.get("ORBIT_LLM_PROVIDER", "")).strip()
    base_url = (db_base or os.environ.get("ORBIT_LLM_BASE_URL", "")).strip().rstrip("/")
    base_provider = _native_gateway_provider(base_url)
    declared_provider = _LLM_DEFAULT_PROVIDER if provider.lower() == "openai" else provider.lower()
    resolved_provider = base_provider or declared_provider
    api_key = (db_key or os.environ.get("ORBIT_LLM_API_KEY", "")).strip()
    if not api_key:
        if provider or base_url:
            # Explicit gateway settings can only borrow a provider-specific credential that matches.
            gateway = _LLM_NATIVE_GATEWAYS.get(base_provider if base_url else declared_provider)
            api_key = os.environ.get(gateway["env_key"], "").strip() if gateway else ""
        else:
            for name, gateway in _LLM_NATIVE_GATEWAYS.items():
                if api_key := os.environ.get(gateway["env_key"], "").strip():
                    resolved_provider = name
                    break
    if not base_url:
        resolved_provider = resolved_provider or _LLM_DEFAULT_PROVIDER
        gateway = _LLM_NATIVE_GATEWAYS.get(resolved_provider, _LLM_NATIVE_GATEWAYS[_LLM_DEFAULT_PROVIDER])
        base_url = gateway["base_url"]
    elif base_provider == "gemini" and "/openai" not in base_url:
        base_url = _LLM_NATIVE_GATEWAYS["gemini"]["base_url"]
    provider = provider or resolved_provider or _LLM_DEFAULT_PROVIDER
    saved = model_override(db_model)
    model = saved or model_override(os.environ.get("ORBIT_LLM_MODEL", ""))
    model_origin = "ops" if saved else "environment" if model else "default"
    if not model and resolved_provider in _LLM_NATIVE_GATEWAYS:
        model = _LLM_NATIVE_GATEWAYS[resolved_provider]["model"]
    env_proxy = (
        os.environ.get("ORBIT_LLM_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTPS_PROXY")
        or os.environ.get("http_proxy")
        or os.environ.get("HTTP_PROXY")
        or ""
    ).strip()
    effective_proxy = "" if db_proxy.upper() == "DIRECT" else (db_proxy.strip() or env_proxy)
    raw_budget = db_budget if db_budget != "" else os.environ.get("ORBIT_GLOBAL_BUDGET_CNY", "50")
    try:
        budget = max(0.0, float(raw_budget))
    except ValueError:
        budget = 50.0
    cfg = {
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "model_origin": model_origin,
        "fallback_model": normalize_model_id(fallback_model),
        "vision_model": normalize_model_id(vision_model),
        "api_key": api_key,
        "proxy_url": db_proxy.strip(),
        "effective_proxy": effective_proxy,
        "global_monthly_budget_cny": budget,
    }
    cfg["vision_capable"] = is_vision_capable(cfg, resolve_model_for_provider(provider, base_url, model, ""))
    return cfg


def _is_domestic_host(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return _is_loopback(host) or any(host == d or host.endswith(f".{d}") for d in DOMESTIC_DIRECT_HOSTS)


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def build_llm_opener(target_url: str, effective_proxy: str) -> urllib.request.OpenerDirector:
    proxies = {"http": effective_proxy, "https": effective_proxy} if effective_proxy and not _is_domestic_host(target_url) else {}
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies), _NoGatewayRedirect())


def month_total_cost_cny(db) -> float:
    now = datetime.now(timezone.utc)
    month_start = int(datetime(now.year, now.month, 1, tzinfo=timezone.utc).timestamp())
    val = db.execute("SELECT COALESCE(SUM(cost_cny), 0) FROM llm_ledger WHERE created_at>=?", (month_start,)).fetchone()[0]
    return round(float(val or 0.0), 4)


def _authorize_ops(request: Request, *, allow_local_demo: bool) -> str:
    expected = os.environ.get("ORBIT_OPS_TOKEN", "").strip()
    given = request.headers.get("X-Orbit-Ops-Token", "")
    if expected:
        if not hmac.compare_digest(given.encode(), expected.encode()):
            raise HTTPException(403, "ops token invalid")
    else:
        if not allow_local_demo or not config.demo_enabled():
            raise HTTPException(503, "ops disabled")
        host = request.client.host if request.client else ""
        if host != "testclient" and not _is_loopback(host):
            raise HTTPException(403, "ops loopback only")
    if request.method in ("POST", "PATCH", "DELETE") and request.headers.get("X-Orbit-Ops-Action") != "1":
        raise HTTPException(403, "missing ops action header")
    return request.headers.get("X-Orbit-Ops-Principal", "").strip() or "local-dev"


def require_ops(request: Request) -> str:
    return _authorize_ops(request, allow_local_demo=True)


def require_ops_token(request: Request) -> str:
    return _authorize_ops(request, allow_local_demo=False)


router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/integrations")
def integrations(_principal: str = Depends(require_ops)):
    return JSONResponse(ops_integrations.status(), headers={"Cache-Control": "no-store"})


@router.patch("/integrations")
def update_integrations(principal: str = Depends(require_ops_token), data=Depends(ops_integrations.payload)):
    result = ops_integrations.update(data, principal, log_ops_action)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/integrations/check")
def check_integrations(principal: str = Depends(require_ops_token), data=Depends(ops_integrations.payload)):
    result = ops_integrations.check(data, principal, log_ops_action)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("", include_in_schema=False)
def ops_redirect(_principal: str = Depends(require_ops)):
    return RedirectResponse(url="/api/ops/", status_code=307)


@router.get("/", include_in_schema=False)
def ops_index(_principal: str = Depends(require_ops)):
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")


@router.get("/ops.css", include_in_schema=False)
def ops_css(_principal: str = Depends(require_ops)):
    return FileResponse(STATIC_DIR / "ops.css", media_type="text/css; charset=utf-8")


@router.get("/ops.js", include_in_schema=False)
def ops_js(_principal: str = Depends(require_ops)):
    return FileResponse(STATIC_DIR / "ops.js", media_type="application/javascript; charset=utf-8")


@router.get("/state")
def ops_state(principal: str = Depends(require_ops)):
    now = int(time.time())
    db_file = config.db_path()
    wal_file = Path(f"{db_file}-wal")
    db_bytes = (db_file.stat().st_size if db_file.is_file() else 0) + (wal_file.stat().st_size if wal_file.is_file() else 0)
    with get_db() as db:
        counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
        eff_mode, is_boot = effective_registration_mode(db)
        stored_mode = get_setting(db, "registration_mode", "auto")
        invites = [
            {
                "id": r["id"],
                "code": r["code"],
                "label": r["label"],
                "max_uses": r["max_uses"],
                "used_count": r["used_count"],
                "expires_at": r["expires_at"],
                "expired": r["expires_at"] <= now,
                "exhausted": r["used_count"] >= r["max_uses"],
                "created_by": r["created_by"],
                "created_at": r["created_at"],
            }
            for r in db.execute("SELECT * FROM invite_codes ORDER BY id DESC LIMIT 40").fetchall()
        ]
        users = [
            {
                "id": r["id"],
                "username": r["username"],
                "display_name": r["display_name"],
                "is_owner": bool(r["is_owner"]),
                "is_active": bool(r["is_active"]),
                "home_timezone": r["home_timezone"],
                "created_at": r["created_at"],
                "project_count": db.execute("SELECT COUNT(*) FROM project_members WHERE user_id=?", (r["id"],)).fetchone()[0],
                "active_sessions": db.execute("SELECT COUNT(*) FROM sessions WHERE user_id=? AND expires_at>?", (r["id"], now)).fetchone()[0],
                "total_cost_cny": round(float(db.execute("SELECT COALESCE(SUM(cost_cny),0) FROM llm_ledger WHERE user_id=?", (r["id"],)).fetchone()[0]), 4),
            }
            for r in db.execute("SELECT * FROM users ORDER BY is_owner DESC, id ASC").fetchall()
        ]
        llm_cfg = get_llm_config(db)
        attachments = db.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(byte_size),0) AS total_bytes "
            "FROM chat_attachments WHERE purged_at IS NULL"
        ).fetchone()
        month_cost = month_total_cost_cny(db)
        budget = llm_cfg["global_monthly_budget_cny"]
        by_model = [
            {
                "model": r["model"],
                "calls": r["calls"],
                "tokens": int(r["tokens"] or 0),
                "cost_cny": round(float(r["cost_cny"] or 0.0), 4),
            }
            for r in db.execute(
                "SELECT model, COUNT(*) AS calls, SUM(prompt_tokens + completion_tokens) AS tokens, SUM(cost_cny) AS cost_cny"
                " FROM llm_ledger GROUP BY model ORDER BY cost_cny DESC"
            ).fetchall()
        ]
        bridge_key = get_bridge_key(db)
        notif_logs = [
            {
                "id": r["id"],
                "provider": r["provider"],
                "title": r["title"],
                "status": r["status"],
                "detail": r["detail"],
                "created_at": r["created_at"],
            }
            for r in db.execute("SELECT * FROM notification_logs ORDER BY id DESC LIMIT 20").fetchall()
        ]
    return {
        "principal": principal,
        "version": app_version(),
        "public_domain": config.public_domain(),
        "demo": config.demo_enabled(),
        "uptime_sec": int(time.time() - START_TIME),
        "db_bytes": db_bytes,
        "table_counts": counts,
        "registration": {
            "stored_mode": stored_mode,
            "effective_mode": eff_mode,
            "bootstrap": is_boot,
            "user_count": counts["users"],
        },
        "invites": invites,
        "users": users,
        "llm": {
            "provider": llm_cfg["provider"],
            "base_url": llm_cfg["base_url"],
            "model": llm_cfg["model"],
            "fallback_model": llm_cfg["fallback_model"],
            "vision_model": llm_cfg["vision_model"],
            "vision_capable": llm_cfg["vision_capable"],
            "has_api_key": bool(llm_cfg["api_key"]),
            "masked_api_key": mask_secret(llm_cfg["api_key"]),
            "proxy_url": llm_cfg["proxy_url"],
            "effective_proxy": llm_cfg["effective_proxy"],
            "global_monthly_budget_cny": budget,
            "month_cost_cny": month_cost,
            "circuit_open": bool(budget > 0 and month_cost >= budget),
        },
        "chat_attachments": dict(attachments),
        "finops_by_model": by_model,
        "bridge": {
            "has_key": bool(bridge_key),
            "masked_key": mask_secret(bridge_key),
            "endpoint": "http://localhost:8095/api/bridge/prism",
        },
        "notification_logs": notif_logs,
    }


def _update_ops_settings(body: OpsSettingsPatch | OpsLlmPatch | OpsRegistrationPatch, principal: str):
    updates = body.model_dump(exclude_none=True)
    with get_db() as db:
        if mode := updates.pop("registration_mode", None):
            set_setting(db, "registration_mode", mode)
            log_ops_action(db, "registration_mode_update", "registration", mode, principal)
        if updates.get("llm_api_key") == "":
            del updates["llm_api_key"]
        for key, value in updates.items():
            if key in ("llm_api_key", "llm_proxy_url") and value in ("", "__CLEAR__"):
                delete_setting(db, key)
            elif key in ("llm_model", "llm_fallback_model", "llm_vision_model"):
                set_setting(db, key, normalize_model_id(str(value)))
            else:
                set_setting(db, key, f"{value:.2f}" if key == "global_monthly_budget_cny" else str(value))
        if updates:
            log_ops_action(db, "llm_config_update", "llm", ", ".join(updates), principal)
    return {"ok": True}


@router.patch("/settings")
def ops_patch_settings(body: OpsSettingsPatch, principal: str = Depends(require_ops)):
    return _update_ops_settings(body, principal)


@router.post("/llm")
def ops_update_llm(body: OpsLlmPatch, principal: str = Depends(require_ops)):
    return _update_ops_settings(body, principal)


@router.post("/registration")
def ops_update_registration(body: OpsRegistrationPatch, principal: str = Depends(require_ops)):
    return _update_ops_settings(body, principal)


@router.post("/invites", status_code=201)
def ops_create_invite(body: InviteCreate, principal: str = Depends(require_ops)):
    now = int(time.time())
    raw = secrets.token_hex(4).upper()
    code = f"ORB-{raw[:4]}-{raw[4:]}"
    expires_at = now + body.expires_days * 86400
    with get_db() as db:
        cur = db.execute(
            "INSERT INTO invite_codes(code,label,max_uses,used_count,expires_at,created_by,created_at) VALUES(?,?,?,0,?,?,?)",
            (code, body.label, body.max_uses, expires_at, principal[:40], now),
        )
        iid = cur.lastrowid
        log_ops_action(db, "invite_create", str(iid), actor=principal)
    return {"id": iid, "code": code, "expires_at": expires_at}


@router.delete("/invites/{code}")
def ops_delete_invite(code: str, principal: str = Depends(require_ops)):
    with get_db() as db:
        column = "id" if re.fullmatch(r"[0-9]+", code) else "code"
        invite = db.execute(f"DELETE FROM invite_codes WHERE {column}=? RETURNING id", (code,)).fetchone()
        if invite is None:
            raise HTTPException(404, "invite not found")
        log_ops_action(db, "invite_revoke", str(invite["id"]), actor=principal)
    return {"ok": True}


@router.patch("/users/{user_id}")
def ops_patch_user(user_id: int, body: OpsUserPatch, principal: str = Depends(require_ops)):
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not user:
            raise HTTPException(404, "user not found")
        if body.is_active is False and user["is_owner"]:
            other_owners = db.execute(
                "SELECT COUNT(*) FROM users WHERE is_owner=1 AND is_active=1 AND id!=?", (user_id,)
            ).fetchone()[0]
            if other_owners == 0:
                raise HTTPException(422, "cannot disable sole active owner")
        if body.is_owner is False and user["is_owner"]:
            other_owners = db.execute(
                "SELECT COUNT(*) FROM users WHERE is_owner=1 AND is_active=1 AND id!=?", (user_id,)
            ).fetchone()[0]
            if other_owners == 0:
                raise HTTPException(422, "cannot demote sole active owner")
        if body.is_active is not None:
            db.execute("UPDATE users SET is_active=? WHERE id=?", (int(body.is_active), user_id))
            log_ops_action(db, "user_enable" if body.is_active else "user_disable", str(user_id), actor=principal)
        if body.is_owner is not None:
            db.execute("UPDATE users SET is_owner=? WHERE id=?", (int(body.is_owner), user_id))
            log_ops_action(db, "user_role_update", str(user_id), "owner" if body.is_owner else "member", principal)
        if body.new_password is not None:
            db.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(body.new_password), user_id))
            log_ops_action(db, "user_password_reset", str(user_id), actor=principal)
        if body.revoke_sessions:
            log_ops_action(db, "user_sessions_revoke", str(user_id), actor=principal)
        if body.is_active is False or body.new_password is not None or body.revoke_sessions:
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            google_link.prune_session_access(db, user_id)
    return {"ok": True}


def _test_llm_gateway(cfg: dict) -> dict:
    if not cfg["api_key"]:
        return {"ok": True, "latency_ms": 0, "mode": "local_planner", "detail": "No API key configured; local context planner active."}
    t0 = time.monotonic()
    url = f"{cfg['base_url']}/models"
    try:
        opener = build_llm_opener(url, cfg["effective_proxy"])
        req = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {cfg['api_key']}",
                "User-Agent": "Orbit-LivingOS/1.0",
                "Accept": "application/json",
            },
            method="GET",
        )
        with opener.open(req, timeout=10.0) as resp:
            ms = int((time.monotonic() - t0) * 1000)
            body = resp.read().decode("utf-8", errors="ignore")
            detail = f"HTTP {resp.status} ({cfg['provider']})"
            try:
                parsed = json.loads(body)
                data = parsed.get("data") if isinstance(parsed, dict) else None
                if isinstance(data, list) and data:
                    ids = [str(m.get("id", "")) for m in data if isinstance(m, dict) and m.get("id")]
                    if cfg["model"] and ids and cfg["model"] not in ids:
                        sample = ", ".join(ids[:4])
                        detail = f"HTTP {resp.status} OK · 注意当前模型 '{cfg['model']}' 不在可用列表中（示例：{sample}）"
                    else:
                        detail = f"HTTP {resp.status} OK ({cfg['provider']} · {len(ids)} models)"
            except Exception:
                pass
            return {"ok": 200 <= resp.status < 300, "latency_ms": ms, "mode": "live_gateway", "detail": detail}
    except urllib.error.HTTPError as exc:
        ms = int((time.monotonic() - t0) * 1000)
        err_body = ""
        try:
            raw = exc.read().decode("utf-8", errors="ignore")
            parsed = json.loads(raw)
            err_obj = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err_obj, dict):
                err_body = str(err_obj.get("message") or err_obj.get("code") or "")
        except Exception:
            pass
        detail = f"HTTP {exc.code}: {err_body or exc.reason}"[:180]
        return {"ok": False, "latency_ms": ms, "mode": "live_gateway", "detail": detail}
    except Exception as exc:
        ms = int((time.monotonic() - t0) * 1000)
        return {"ok": False, "latency_ms": ms, "mode": "live_gateway", "detail": str(exc)[:180]}


@router.post("/test-llm")
def ops_test_llm(principal: str = Depends(require_ops)):
    with get_db() as db:
        cfg = get_llm_config(db)
    result = _test_llm_gateway(cfg)
    detail = result["mode"] if result["ok"] else "gateway_failed"
    with get_db() as db:
        log_ops_action(db, "llm_test", "llm", detail, principal)
    return result


@router.post("/rotate-bridge-key")
def ops_rotate_bridge_key(principal: str = Depends(require_ops)):
    raw = secrets.token_urlsafe(24)
    with get_db() as db:
        set_setting(db, "prism_bridge_key", raw)
        log_ops_action(db, "bridge_key_rotate", "prism_bridge", actor=principal)
    return {"bridge_key": raw, "masked_key": mask_secret(raw)}


@router.post("/test-bridge")
def ops_test_bridge(principal: str = Depends(require_ops)):
    with get_db() as db:
        row = db.execute("SELECT id FROM users WHERE is_active=1 ORDER BY is_owner DESC, id ASC LIMIT 1").fetchone()
        if not row:
            log_ops_action(db, "bridge_test", "prism_bridge", "no_active_user", principal)
            return {"ok": True, "has_user": False}
        seed.add_triage(
            db, row["id"], "briefing", "forge", "prism_bridge",
            "运维联调：Prism ↔ Orbit 桥接通道验证通过。",
            "Ops check: Prism ↔ Orbit bridge channel verified.",
        )
        log_ops_action(db, "bridge_test", str(row["id"]), actor=principal)
    return {"ok": True, "has_user": True}


@router.post("/prune-sessions")
def ops_prune_sessions(principal: str = Depends(require_ops)):
    now = int(time.time())
    with get_db() as db:
        cur = db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
        deleted = cur.rowcount
        google_link.prune_session_access(db)
        log_ops_action(db, "session_prune", "sessions", str(deleted), principal)
    return {"ok": True, "deleted": deleted}


@router.get("/audit")
def ops_audit(limit: int = Query(default=50, ge=1, le=200), _principal: str = Depends(require_ops_token)):
    with get_db() as db:
        rows = db.execute(
            "SELECT id, actor, action, target, detail, created_at FROM ops_audit_logs "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return {"entries": [dict(row) for row in rows]}


@contextmanager
def _snapshot_vault():
    directory = config.db_path().parent / "snapshots"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.is_symlink():
        raise HTTPException(500, "invalid snapshot directory")
    with _snapshot_mutex, (directory / ".lock").open("ab") as lock:
        if os.name == "posix":
            flock(lock.fileno(), LOCK_EX)
        yield directory


def _snapshot_timestamp(name: str) -> datetime | None:
    if not SNAPSHOT_NAME.fullmatch(name):
        return None
    try:
        stamp = datetime.strptime(name, SNAPSHOT_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return stamp if stamp.strftime(SNAPSHOT_FORMAT) == name else None


def _snapshot_paths(directory: Path) -> list[Path]:
    return sorted(
        (path for path in directory.iterdir()
         if _snapshot_timestamp(path.name) is not None and not path.is_symlink() and path.is_file()),
        reverse=True,
    )


def _snapshot_list(directory: Path) -> dict:
    snapshots = []
    for path in _snapshot_paths(directory):
        stat = path.stat()
        snapshots.append({
            "name": path.name,
            "size_bytes": stat.st_size,
            "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        })
    return {"snapshots": snapshots}


def _snapshot_path(directory: Path, name: str) -> Path:
    if _snapshot_timestamp(name) is None:
        raise HTTPException(404, "snapshot not found")
    path = directory / name
    if path.is_symlink() or not path.is_file():
        raise HTTPException(404, "snapshot not found")
    return path


def _write_backup(directory: Path | None = None) -> Path:
    fd, tmp_path = tempfile.mkstemp(prefix=".orbit-backup-", suffix=".db", dir=directory)
    os.close(fd)
    path = Path(tmp_path)
    try:
        with closing(sqlite3.connect(config.db_path(), timeout=5)) as src, closing(sqlite3.connect(path)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


@contextmanager
def _retire_snapshots(directory: Path, paths: list[Path]):
    # Stage removals so an audit transaction failure can restore the original files.
    retired = Path(tempfile.mkdtemp(prefix=".retired-", dir=directory))
    try:
        for path in paths:
            path.replace(retired / path.name)
        yield
    except BaseException:
        # Keep any files that could not be moved back so the operator can recover them.
        for path in retired.iterdir():
            path.replace(directory / path.name)
        shutil.rmtree(retired, ignore_errors=True)
        raise
    else:
        shutil.rmtree(retired, ignore_errors=True)


@router.get("/snapshots")
def ops_snapshots(_principal: str = Depends(require_ops_token)):
    with _snapshot_vault() as directory:
        return _snapshot_list(directory)


@router.post("/snapshots", status_code=201)
def ops_create_snapshot(principal: str = Depends(require_ops_token)):
    with _snapshot_vault() as directory:
        existing = _snapshot_paths(directory)
        stamp = datetime.now(timezone.utc)
        if existing:
            latest = datetime.strptime(existing[0].name, SNAPSHOT_FORMAT).replace(tzinfo=timezone.utc)
            # Filenames have second precision. Advance the slot without overwriting rapid backups.
            stamp = max(stamp, latest + timedelta(seconds=1))
        destination = directory / stamp.strftime(SNAPSHOT_FORMAT)
        staged = _write_backup(directory)
        retired = existing[SNAPSHOT_LIMIT - 1:]
        published = False
        try:
            with _retire_snapshots(directory, retired), get_db() as db:
                for path in retired:
                    log_ops_action(db, "snapshot_prune", path.name, actor=principal)
                log_ops_action(db, "snapshot_create", destination.name, str(staged.stat().st_size), principal)
                if os.name == "nt":
                    staged.rename(destination)
                else:
                    os.link(staged, destination)
                published = True
        except Exception:
            if published:
                destination.unlink(missing_ok=True)
            raise
        finally:
            staged.unlink(missing_ok=True)
        return _snapshot_list(directory)


@router.get("/snapshots/{name:path}")
def ops_download_snapshot(name: str, principal: str = Depends(require_ops_token)):
    with _snapshot_vault() as directory:
        path = _snapshot_path(directory, name)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        except OSError as exc:
            raise HTTPException(404, "snapshot not found") from exc
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise HTTPException(404, "snapshot not found")
            with get_db() as db:
                log_ops_action(db, "snapshot_download", name, actor=principal)
            handle = os.fdopen(fd, "rb")
        except Exception:
            os.close(fd)
            raise
    return _SnapshotDownload(handle, name, info.st_size)


@router.delete("/snapshots/{name:path}")
def ops_delete_snapshot(name: str, principal: str = Depends(require_ops_token)):
    with _snapshot_vault() as directory:
        path = _snapshot_path(directory, name)
        with _retire_snapshots(directory, [path]), get_db() as db:
            log_ops_action(db, "snapshot_delete", name, actor=principal)
        return _snapshot_list(directory)


@router.get("/backup.db")
def ops_backup_db(principal: str = Depends(require_ops_token)):
    tmp_path = _write_backup()
    try:
        with get_db() as db:
            log_ops_action(db, "backup_download", actor=principal)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    fname = f"orbit-backup-{time.strftime('%Y%m%d-%H%M%S')}.db"
    return _BackupDownload(
        tmp_path,
        media_type="application/octet-stream",
        filename=fname,
        headers={"Cache-Control": "no-store"},
    )
