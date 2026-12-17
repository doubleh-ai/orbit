"""User-bound Google grants. No generic proxy and no refresh credentials in the browser."""
import base64
import hashlib
import hmac
import json
import secrets
import time
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from . import config, integration_settings
from .db import get_db

# Only the current authenticated request can use a session-only snapshot.
request_session: ContextVar[str] = ContextVar("google_request_session", default="")
SCOPE = "https://www.googleapis.com/auth/"
SCOPES = {
    "busy": "calendar.freebusy", "events": "calendar.events.readonly",
    "calendar": "calendar.app.created", "files": "drive.file", "mail": "gmail.readonly",
}
Kind = Literal["busy", "events", "calendar", "files", "mail"]
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
USER = "https://www.googleapis.com/oauth2/v3/userinfo"
PREFIX = "/api/google"
CALLBACK = PREFIX + "/callback"
BUSY_TTL = 300


def now():
    return int(time.time())


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS google_grants (
        uid INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL,
        generation TEXT UNIQUE NOT NULL, account TEXT NOT NULL, credential TEXT NOT NULL,
        session_hash TEXT NOT NULL, until INTEGER NOT NULL, paused INTEGER NOT NULL DEFAULT 0,
        last_used INTEGER NOT NULL DEFAULT 0, demo INTEGER NOT NULL, PRIMARY KEY(uid,kind))""")
    db.execute("""CREATE TABLE IF NOT EXISTS google_state (
        state TEXT PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT, verifier TEXT, session_hash TEXT, expires INTEGER, until INTEGER, once_only INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS google_cache (
        generation TEXT NOT NULL REFERENCES google_grants(generation) ON DELETE CASCADE,
        name TEXT NOT NULL, value TEXT NOT NULL, expires INTEGER NOT NULL, PRIMARY KEY(generation,name))""")
    # Grant deletion must discard credentials and receipts immediately, but it
    # cannot cancel a write that has already left the process. Keep a bounded
    # exclusion window without the account, address, ticket or written content.
    db.execute("""CREATE TABLE IF NOT EXISTS google_dispatches (
        uid INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        target BLOB NOT NULL, owner TEXT NOT NULL, expires INTEGER NOT NULL,
        PRIMARY KEY(uid,target))""")


def _dispatch_target(grant, address):
    sub = unseal(grant["account"], False)["sub"]
    data = json.dumps(["orbit-dispatch-v1", grant["uid"], sub, grant["kind"], address])
    return hmac.digest(env("TOKEN_KEY").encode(), data.encode(), "sha256")


def dispatch_pending(db, grant, address):
    if grant["demo"]:
        return False
    return db.execute("SELECT 1 FROM google_dispatches WHERE uid=? AND target=? AND expires>?",
                      (grant["uid"], _dispatch_target(grant, address), now())).fetchone() is not None


def reserve_dispatch(db, grant, address, ticket, ttl, reason):
    """Claim in the same immediate transaction as the session-bound receipt."""
    if grant["demo"]:
        return
    at = now()
    claimed = db.execute("""INSERT INTO google_dispatches(uid,target,owner,expires) VALUES(?,?,?,?)
        ON CONFLICT(uid,target) DO UPDATE SET owner=excluded.owner, expires=excluded.expires
        WHERE google_dispatches.expires<=?""",
        (grant["uid"], _dispatch_target(grant, address), digest(ticket), at + ttl, at))
    if not claimed.rowcount:
        raise HTTPException(409, reason)


def settle_dispatch(db, grant, ticket, address=None):
    # Only a verified outcome or an explicit refusal releases this attempt.
    # A late callback cannot release a newer reservation for the same target.
    query = "DELETE FROM google_dispatches WHERE uid=? AND owner=?"
    args = (grant["uid"], digest(ticket))
    if address is not None:
        query += " AND target=?"
        args += (_dispatch_target(grant, address),)
    db.execute(query, args)


def prune_session_access(db, uid=None):
    """Drop pending logins and session-only grants whose originating login ended."""
    # Call in the same write transaction as session changes. An empty hash
    # denotes an independent grant (ongoing or trip) and must survive logout.
    orphaned = set()
    for table in ("google_state", "google_grants"):
        orphaned.update((user, key) for user, key in db.execute(
            f"SELECT uid,session_hash FROM {table} WHERE session_hash<>'' AND (? IS NULL OR uid=?)",
            (uid, uid)))
    if not orphaned:
        return
    for user, csrf in db.execute("SELECT user_id,csrf_token FROM sessions WHERE expires_at>? "
                                 "AND (? IS NULL OR user_id=?)", (now(), uid, uid)):
        orphaned.discard((user, digest(csrf)))
        if not orphaned:
            return
    for table in ("google_state", "google_grants"):
        db.executemany(f"DELETE FROM {table} WHERE uid=? AND session_hash=?", orphaned)


def expire(db, uid=None):
    for table, field in (("google_grants", "until"), ("google_cache", "expires"),
                         ("google_state", "expires"), ("google_dispatches", "expires")):
        db.execute(f"DELETE FROM {table} WHERE {field} > 0 AND {field} <= ?", (now(),))
    prune_session_access(db, uid)


def env(key):
    return integration_settings.value("ORBIT_GOOGLE_" + key)


def callback_issues():
    issues = {"ORBIT_GOOGLE_" + key: "missing" for key in ("CLIENT_ID", "CLIENT_SECRET") if not env(key)}
    key = "ORBIT_GOOGLE_REDIRECT_URI"
    value = env("REDIRECT_URI")
    if not value:
        return {**issues, key: "missing"}
    try:
        u = urlsplit(value)
        if (u.path != CALLBACK or not u.hostname or u.username is not None or u.port == 0
                or any(char.isspace() or ord(char) < 32 or char in "?#\\" for char in value)
                or not (u.scheme == "https" or (u.scheme == "http" and u.hostname in {"localhost", "127.0.0.1"}))):
            issues[key] = "invalid"
    except ValueError:
        issues[key] = "invalid"
    return issues


def callback_origin_matches(origin):
    """Compare the browser's actual origin, including the port, with the OAuth return URL."""
    if origin is None:  # CLI and same-origin clients without an Origin header
        return True
    try:
        source, target = urlsplit(origin), urlsplit(env("REDIRECT_URI"))
        default = 443 if target.scheme == "https" else 80
        return (source.scheme == target.scheme and source.hostname == target.hostname
                and source.username is None and not source.path and not source.query and not source.fragment
                and (source.port if source.port is not None else default) == (target.port or default))
    except ValueError:
        return False


def token_key_issues():
    key = env("TOKEN_KEY")
    if not key:
        return {"ORBIT_GOOGLE_TOKEN_KEY": "missing"}
    try:
        base64.b64decode(key, altchars=b"-_", validate=True)
        Fernet(key.encode())
    except ValueError:
        return {"ORBIT_GOOGLE_TOKEN_KEY": "invalid"}
    return {}


def picker_issues():
    issues = {"ORBIT_GOOGLE_PICKER_KEY": "missing"} if not env("PICKER_KEY") else {}
    app_id = env("APP_ID")
    if not app_id:
        issues["ORBIT_GOOGLE_APP_ID"] = "missing"
    elif not (app_id.isascii() and app_id.isdecimal() and app_id.lstrip("0")):
        issues["ORBIT_GOOGLE_APP_ID"] = "invalid"
    return issues


def enabled():
    return integration_settings.value("ORBIT_GOOGLE_ENABLED", "1") == "1"


def ready():
    return enabled() and not callback_issues() and not token_key_issues()


def seal(value, demo):
    raw = json.dumps(value, ensure_ascii=False)
    return raw if demo else Fernet(env("TOKEN_KEY").encode()).encrypt(raw.encode()).decode()


def unseal(value, demo):
    try:
        return json.loads(value if demo else Fernet(env("TOKEN_KEY").encode()).decrypt(value.encode()))
    except (ValueError, InvalidToken, TypeError) as exc:
        raise HTTPException(409, "google_reconnect") from exc


def put(db, grant, key, value, ttl=600):
    db.execute("INSERT OR REPLACE INTO google_cache VALUES(?,?,?,?)",
               (grant["generation"], key, seal(value, grant["demo"]), now() + ttl if ttl else 0))


def get(db, grant, key):
    row = db.execute("SELECT value FROM google_cache WHERE generation=? AND name=? AND (expires=0 OR expires>?)",
                     (grant["generation"], key, now())).fetchone()
    return unseal(row[0], grant["demo"]) if row else None


def _busy_parts(db, grant, at):
    row = db.execute("SELECT value,expires FROM google_cache WHERE generation=? AND name='window' AND expires>?",
                     (grant["generation"], at)).fetchone()
    if not row:
        return []
    data = unseal(row["value"], grant["demo"])
    if "parts" not in data:  # A snapshot taken before the multi-day cache was introduced.
        return [dict(data, order=0, expires=row["expires"],
                     intervals=_clipped(data["intervals"], data["start"], data["end"]))]
    return [p for p in data["parts"] if p["expires"] > at]


def _merged(intervals):
    out = []
    for a, b in sorted(intervals):
        if a >= b:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _clipped(intervals, lo, hi):
    return _merged((max(a, lo), min(b, hi)) for a, b in intervals)


def _outside(part, lo, hi):
    """Trim just the superseded range, retaining the original expiry on either side."""
    start, end = part["start"], part["end"]
    if start >= hi or end <= lo:
        return [part]
    return [dict(part, start=x, end=y, intervals=_clipped(part["intervals"], x, y))
            for x, y in ((start, lo), (hi, end)) if x < y]


def store_busy(db, grant, reservation, lo, hi, intervals):
    """Apply only the latest successful request for each instant, including checked empty time."""
    order, expires = reservation
    at = now()
    if expires <= at:
        raise HTTPException(409, "google_changed")
    incoming = [{"start": lo, "end": hi, "intervals": _clipped(intervals, lo, hi),
                 "checked": at, "order": order, "expires": expires}]
    parts = []
    for old in _busy_parts(db, grant, at):
        if old["order"] > order:
            # An earlier request returned late. Its uncovered portion is still useful.
            incoming = [piece for p in incoming for piece in _outside(p, old["start"], old["end"])]
            parts.append(old)
        else:
            parts.extend(_outside(old, lo, hi))
    parts.extend(incoming)
    db.execute("INSERT OR REPLACE INTO google_cache VALUES(?, 'window', ?, ?)",
               (grant["generation"], seal({"parts": parts}, grant["demo"]), max(p["expires"] for p in parts)))
    # A late response must not show stale data in the requesting tab either.
    active = [p for p in parts if p["start"] < hi and p["end"] > lo]
    return {"start": lo, "end": hi, "checked": min(p["checked"] for p in active),
            "intervals": _clipped((pair for p in active for pair in p["intervals"]), lo, hi)}


def _busy_grant(db, uid):
    """Only an active owner grant for this mode and (if bound) session applies."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='google_grants'").fetchone():
        return None
    row = db.execute("""SELECT * FROM google_grants WHERE uid=? AND kind='busy' AND paused=0
        AND (until=0 OR until>?) AND demo=?""", (uid, now(), int(config.demo_enabled()))).fetchone()
    if not row:
        return None
    if row["session_hash"]:
        current = db.execute(
            "SELECT csrf_token FROM sessions WHERE user_id=? AND token_hash=? AND expires_at>?",
            (uid, request_session.get(), now()),
        ).fetchone()
        if not current or not secrets.compare_digest(digest(current["csrf_token"]), row["session_hash"]):
            return None
    return row


def busy_revision(db, uid) -> str | None:
    """Bind private proposals to the grant, independent of ordinary cache refreshes."""
    row = _busy_grant(db, uid)
    return digest(row["generation"])[:24] if row else None


def _busy_snapshot(db, uid):
    """None means local-only. An eligible owner with no usable cache has empty coverage."""
    row = _busy_grant(db, uid)
    if not row:
        return None
    # Missing credentials must not silently downgrade an eligible owner to local-only placement.
    if not row["demo"] and not ready():
        return {"coverage": [], "intervals": []}
    try:
        parts = _busy_parts(db, row, now())
    except HTTPException:
        parts = []
    return {"coverage": _merged((p["start"], p["end"]) for p in parts),
            "intervals": _merged((a, b) for p in parts for a, b in p["intervals"])}


def busy_window(db, uid):
    data = _busy_snapshot(db, uid)
    return data if data and data["coverage"] else None


def cached_busy(db, uid, start, end):
    data = busy_window(db, uid)
    if not data or end <= start:
        return None
    # Even a partial check can establish a collision. Only complete coverage establishes availability.
    if any(a < end and b > start for a, b in data["intervals"]):
        return True
    return False if any(a <= start and b >= end for a, b in data["coverage"]) else None


def private_minutes(db, uid, day, zone):
    """Project busy time and gaps from one snapshot, even if another session refreshes mid-read."""
    data = _busy_snapshot(db, uid)
    if data is None:
        return [], []
    return _wall_minutes(data["intervals"], day, zone), _wall_minutes(data["coverage"], day, zone, gaps=True)


def busy_minutes(db, uid, day, zone):
    """Filter only checked intervals. Never export this snapshot to shared calendars."""
    data = busy_window(db, uid)
    return _wall_minutes(data["intervals"], day, zone) if data else []


def unchecked_minutes(db, uid, day, zone):
    """Exclude gaps only from new private placements, never from public slots or conflict flags."""
    data = _busy_snapshot(db, uid)
    if data is None:
        return []
    return _wall_minutes(data["coverage"], day, zone, gaps=True)


def _wall_minutes(intervals, day, zone, *, gaps=False):
    start = datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=ZoneInfo(zone))
    lo, hi = int(start.timestamp()), int((start + timedelta(days=1)).timestamp())
    if gaps:
        # Complement in absolute seconds first. Even a one-second gap invalidates its minute.
        spans = _clipped(intervals, lo, hi)
        if not spans:
            return [(0, 1440)]
        intervals = zip([lo, *(b for _, b in spans)], [*(a for a, _ in spans), hi])
    windows = []
    for a, b in intervals:
        if a >= hi or b <= lo or a >= b:
            continue
        left, right = max(lo, a), min(hi, b) - 1
        x = datetime.fromtimestamp(left, start.tzinfo)
        y = datetime.fromtimestamp(right, start.tzinfo)
        if x.utcoffset() != y.utcoffset():
            # Split at the offset change. Both copies of a repeated minute share the
            # same wall slot, but an overnight gap must not mask a checked afternoon.
            while right - left > 1:
                mid = (left + right) // 2
                if datetime.fromtimestamp(mid, start.tzinfo).utcoffset() == x.utcoffset():
                    left = mid
                else:
                    right = mid
            before = datetime.fromtimestamp(left, start.tzinfo)
            windows.append((x.hour * 60 + x.minute, before.hour * 60 + before.minute + 1))
            x = datetime.fromtimestamp(right, start.tzinfo)
        windows.append((x.hour * 60 + x.minute, y.hour * 60 + y.minute + 1))
    return [(a, b) for a, b in _merged(windows)]


def session_active(db, ctx):
    return db.execute("SELECT 1 FROM sessions WHERE user_id=? AND csrf_token=? AND expires_at>?",
                      (ctx["user"]["id"], ctx["csrf"], now())).fetchone() is not None


def checked(db, ctx, kind, generation=None):
    if not enabled():
        raise HTTPException(503, "google_unconfigured")
    row = db.execute("SELECT * FROM google_grants WHERE uid=? AND kind=?",
                     (ctx["user"]["id"], kind)).fetchone()
    if (not row or row["paused"] or (row["until"] and row["until"] <= now())
            or row["demo"] != config.demo_enabled()
            or (generation and row["generation"] != generation) or not session_active(db, ctx)
            or (row["session_hash"] and row["session_hash"] != digest(ctx["csrf"]))):
        raise HTTPException(403, "google_inactive")
    return row


class GoogleUnavailable(HTTPException):
    """Keep the upstream cause internal. Never retain provider text or URLs here."""
    def __init__(self, reason: int | Literal["timeout", "transport", "decode"]):
        super().__init__(502, "google_unavailable")
        self.reason = reason


def request(method, url, *, limit=2_000_000, empty_object_on_204=False, **kwargs):
    if not enabled() and url != REVOKE:
        raise HTTPException(503, "google_unconfigured")
    # Only internal constants and percent-encoded resource names reach this helper.
    try:
        with httpx.stream(method, url, timeout=12, follow_redirects=False, **kwargs) as resp:
            if resp.status_code == 204 and empty_object_on_204 and method == "GET":
                return b"{}"
            if resp.status_code == 401:
                if url == TOKEN:
                    raise HTTPException(503, "google_unconfigured")
                raise HTTPException(403, "google_reconnect")
            if resp.status_code == 403:
                raise HTTPException(403, "google_denied")
            if resp.status_code == 429:
                raise HTTPException(429, "google_limited")
            if resp.status_code in (409, 410, 412):
                raise HTTPException(resp.status_code, "google_changed")
            token_error = url == TOKEN and resp.status_code == 400
            if not resp.is_success and not token_error:
                raise GoogleUnavailable(resp.status_code)
            data = bytearray()
            for chunk in resp.iter_bytes(65536):
                if len(data) + len(chunk) > limit:
                    raise HTTPException(413, "google_large")
                data.extend(chunk)
            if token_error:
                try:
                    error = json.loads(data)
                except ValueError:
                    error = None
                if isinstance(error, dict) and error.get("error") == "invalid_grant":
                    if kwargs.get("data", {}).get("grant_type") == "authorization_code":
                        raise HTTPException(403, "google_code")
                    raise HTTPException(403, "google_reconnect")
                raise GoogleUnavailable(resp.status_code)
            return bytes(data)
    except httpx.HTTPError as exc:
        raise GoogleUnavailable("timeout" if isinstance(exc, httpx.TimeoutException) else "transport") from None


def decoded(data):
    try:
        obj = json.loads(data)
        if isinstance(obj, dict) and not obj.get("error"):
            return obj
    except (ValueError, TypeError):
        pass
    raise GoogleUnavailable("decode")


def exchange(**fields):
    body = dict(client_id=env("CLIENT_ID"), client_secret=env("CLIENT_SECRET"), **fields)
    token = decoded(request("POST", TOKEN, data=body))
    if not token.get("access_token"):
        raise HTTPException(403, "google_reconnect")
    token["expiry"] = now() + int(token.get("expires_in", 3600))
    return token


def token_for(ctx, grant):
    if not ready() or grant["demo"]:
        raise HTTPException(503, "google_unconfigured")
    creds = unseal(grant["credential"], False)
    if creds["expiry"] <= now() + (60 if creds.get("refresh_token") else 0):
        if not creds.get("refresh_token"):
            raise HTTPException(403, "google_reconnect")
        updated = exchange(grant_type="refresh_token", refresh_token=creds["refresh_token"])
        creds.update(updated)
        if SCOPE + SCOPES[grant["kind"]] not in creds.get("scope", "").split():
            raise HTTPException(403, "google_reconnect")
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            checked(db, ctx, grant["kind"], grant["generation"])
            db.execute("UPDATE google_grants SET credential=? WHERE generation=? AND credential=?",
                       (seal(creds, False), grant["generation"], grant["credential"]))
    return creds["access_token"]


def retire_invalid(grant, error):
    # A late rejection must never erase a newer authorization or refreshed token.
    # Cache rows, including the free/busy window, cascade with this exact grant.
    if error.status_code == 403 and error.detail == "google_reconnect":
        with get_db() as db:
            db.execute("DELETE FROM google_grants WHERE generation=? AND credential=?",
                       (grant["generation"], grant["credential"]))


def access(ctx, kind, revision=None):
    reservation = None
    with get_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = checked(db, ctx, kind)
        if revision and revision != digest(row["generation"])[:24]:
            raise HTTPException(409, "google_changed")
        db.execute("UPDATE google_grants SET last_used=? WHERE generation=?", (now(), row["generation"]))
        if kind == "busy":
            # Order before any network call, including refresh, across workers and devices.
            order = (get(db, row, "busy-order") or 0) + 1
            reservation = (order, now() + BUSY_TTL)
            put(db, row, "busy-order", order, BUSY_TTL)
    if row["demo"]:
        return row, None, reservation
    try:
        token = token_for(ctx, row)
    except HTTPException as error:
        retire_invalid(row, error)
        raise
    with get_db() as db:
        latest = checked(db, ctx, kind, row["generation"])
        if latest["credential"] != row["credential"]:
            # Another request may have refreshed it while ours was in flight.
            token = unseal(latest["credential"], False)["access_token"]
        return latest, token, reservation


def ttl(db, uid, lifetime, trip_id):
    if lifetime == "session":
        return now() + 3600
    if lifetime == "trip":
        trip = db.execute("""SELECT p.timezone,p.end_date FROM projects p JOIN project_members m ON
           p.id=m.project_id WHERE m.user_id=? AND p.domain='trip' AND p.id=?""", (uid, trip_id)).fetchone()
        if not trip or not trip["end_date"]:
            raise HTTPException(422, "google_trip")
        until = int(datetime.combine(date.fromisoformat(trip["end_date"]) + timedelta(days=1),
                                     datetime.min.time(), tzinfo=ZoneInfo(trip["timezone"])).timestamp())
        if until <= now():
            raise HTTPException(422, "google_trip")
        return until
    return 0


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Begin(Input):
    kind: Kind
    lifetime: Literal["session", "trip", "ongoing"] = "session"
    trip_id: int | None = None
    demo: bool = False
    replace_session: bool = Field(default=False, strict=True)
    access_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")


class Finish(Input):
    state: str = Field(min_length=20, max_length=256)
    code: str = Field(max_length=3072)


class Manage(Input):
    action: Literal["pause", "resume", "remove", "disconnect"]
    kind: Kind | None = None
    revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{24}$")


def save(db, ctx, kind, account, credentials, until, session):
    uid = ctx["user"]["id"]
    demo = config.demo_enabled()
    if not demo and not credentials.get("refresh_token") and credentials.get("expiry"):
        until = min(until or credentials["expiry"], credentials["expiry"])
    write_history = []
    for row in db.execute("SELECT * FROM google_grants WHERE uid=?", (uid,)):
        if bool(row["demo"]) != demo:
            raise HTTPException(409, "google_mismatch")
        if unseal(row["account"], row["demo"])["sub"] != account["sub"]:
            raise HTTPException(409, "google_mismatch")
        # Never transfer old session tickets, file selections or content. A late
        # provider write may still land after the same account reauthorizes.
        if kind == row["kind"] and kind in ("calendar", "files") and (not row["until"] or row["until"] > now()):
            write_history = db.execute("""SELECT name,value,expires FROM google_cache
                WHERE generation=? AND (expires=0 OR expires>?) AND
                (name IN ('secondary','event-salt','calendar-creating') OR name GLOB 'event-write/*'
                 OR name GLOB 'cell-write/*')""", (row["generation"], now())).fetchall()
    generation = secrets.token_hex(18)
    db.execute("""INSERT OR REPLACE INTO google_grants
        (uid,kind,generation,account,credential,session_hash,until,demo) VALUES(?,?,?,?,?,?,?,?)""",
        (uid, kind, generation, seal(account, demo), seal(credentials, demo),
         digest(ctx["csrf"]) if session else "", until, int(demo)))
    if write_history:
        db.executemany("INSERT INTO google_cache VALUES(?,?,?,?)",
                       [(generation, *row) for row in write_history])


def access_revision(db, uid):
    # Account disconnect also cancels pending logins and permissions on other
    # devices. Bind the confirmation to that set without revealing their details.
    grants = db.execute("SELECT generation, paused FROM google_grants WHERE uid=? ORDER BY kind", (uid,))
    pending = db.execute("SELECT state FROM google_state WHERE uid=? ORDER BY kind", (uid,))
    return digest(json.dumps([[(g[0], g[1]) for g in grants], [p[0] for p in pending]]))[:24]


def status(ctx):
    with get_db() as db:
        init(db)
        expire(db, ctx["user"]["id"])
        if not session_active(db, ctx):
            raise HTTPException(403, "google_inactive")
        revision = access_revision(db, ctx["user"]["id"])
        grants = []
        email = ""
        for row in db.execute("SELECT * FROM google_grants WHERE uid=? AND demo=?",
                              (ctx["user"]["id"], int(config.demo_enabled()))):
            if row["session_hash"] and row["session_hash"] != digest(ctx["csrf"]):
                continue
            try:
                email = unseal(row["account"], row["demo"])["email"]
            except HTTPException:
                email = ""
            grants.append({"kind": row["kind"], "paused": row["paused"], "last_used": row["last_used"],
                           "until": row["until"], "session": bool(row["session_hash"]),
                           "revision": digest(row["generation"])[:24]})
    return {"configured": ready() and not config.demo_enabled(), "demo": config.demo_enabled(),
            "email": email, "grants": grants, "picker": enabled() and not picker_issues(), "access_revision": revision}


def install(app, auth):
    @app.get(PREFIX + "/status")
    def google_status(ctx=Depends(auth)):
        return status(ctx)

    @app.post(PREFIX + "/begin")
    def google_begin(body: Begin, req: Request, ctx=Depends(auth)):
        uid = ctx["user"]["id"]
        session = body.lifetime == "session"
        if req.headers.get("X-Orbit-Temporary") == "1" and not session:
            raise HTTPException(403, "google_temporary")
        with get_db() as db:
            init(db)
            db.execute("BEGIN IMMEDIATE")
            if not session_active(db, ctx):
                raise HTTPException(403, "google_inactive")
            expire(db, uid)
            if body.access_revision and access_revision(db, uid) != body.access_revision:
                raise HTTPException(409, "google_permissions")
            # There is only one grant per purpose. A session-only grant is
            # intentionally absent from another device's status response.
            # Never replace it as a side effect of an ordinary first connect.
            previous = db.execute("SELECT session_hash FROM google_grants WHERE uid=? AND kind=? AND demo=?",
                                  (uid, body.kind, int(config.demo_enabled()))).fetchone()
            if (previous and previous["session_hash"] and previous["session_hash"] != digest(ctx["csrf"])
                    and not (body.replace_session and body.access_revision)):
                raise HTTPException(409, "google_other_session")
            until = ttl(db, uid, body.lifetime, body.trip_id)
            if config.demo_enabled() and body.demo:
                save(db, ctx, body.kind, {"sub": "sample", "email": "demo@example.invalid"}, {}, until, session)
                return {"demo": True}
            if config.demo_enabled() or body.demo or not ready():
                raise HTTPException(503, "google_unconfigured")
            if not callback_origin_matches(req.headers.get("origin")):
                raise HTTPException(409, "google_origin")
            state, verifier = body.kind + "." + secrets.token_urlsafe(32), secrets.token_urlsafe(48)
            db.execute("DELETE FROM google_state WHERE kind=? AND uid=?", (body.kind, uid))
            db.execute("INSERT INTO google_state VALUES (?,?,?,?,?,?,?,?)",
                       (digest(state), uid, body.kind, verifier, digest(ctx["csrf"]), now() + 600, until, session))
        params = dict(client_id=env("CLIENT_ID"), redirect_uri=env("REDIRECT_URI"), response_type="code",
                      scope="openid email " + SCOPE + SCOPES[body.kind], state=state,
                      code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode(),
                      code_challenge_method="S256", include_granted_scopes="false",
                      access_type="online" if session else "offline", prompt="consent select_account")
        return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)}

    @app.get(CALLBACK, include_in_schema=False)
    def google_callback():
        # The first cross-site request may not carry the Strict session cookie.
        # Strip the code before any second resource can stall, including this site's JS.
        nonce = secrets.token_urlsafe(24)
        policy = (f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; "
                  "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        return HTMLResponse("""<!doctype html><meta charset=utf-8>
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Orbit</title>
<p>Google · Orbit…</p><a id="back" href="/#agents?google=busy">← Orbit</a>
<script nonce="__NONCE__">
(async () => {
  const q=new URLSearchParams(location.search);
  history.replaceState(null, '', location.pathname);
  const state=q.get('state') || '';
  const kind=state.split('.')[0];
  const back=document.getElementById('back');
  if (['busy','events','calendar','files','mail'].includes(kind)) back.href='/#agents?google='+kind;
  const abort=new AbortController();
  const timer=setTimeout(()=>abort.abort(),30000);
  let result='google_unconfirmed';
  let leaving=false;
  back.addEventListener('click',()=>{leaving=true;abort.abort();});
  try {
    if (!state) {result='google_state';return;}
    const opts={cache:'no-store',redirect:'error',signal:abort.signal};
    const session=await fetch('/api/me',{...opts,headers:{'X-Orbit-Temporary':'1'}});
    if([401,403].includes(session.status)) {result='google_state';return;}
    if(!session.ok) return;
    const me=await session.json();
    if(!me.csrf) return;
    const r=await fetch('/api/google/finish', {...opts,method:'POST',
      headers:{'Content-Type':'application/json','X-Orbit-CSRF':me.csrf},
      body:JSON.stringify({state,code:q.get('code')||''})});
    const data=await r.json();
    if(r.ok && data.ok) result='google_connected';
    else if(data.detail==='google_code' && q.get('error')==='access_denied' && !q.get('code')) result='google_cancelled';
    else if(['google_state','google_code','google_scope','google_identity',
             'google_inactive','google_unconfigured','google_denied','google_reconnect',
             'google_limited','google_mismatch','google_unavailable'].includes(data.detail)) result=data.detail;
  } catch { /* The grant may exist even if the browser lost the reply. */ }
  finally {
    clearTimeout(timer);
    if (!leaving) {
      try { sessionStorage.setItem('orbit.google.result',result); } catch {}
      location.replace(back.href);
    }
  }
})();
</script>""".replace("__NONCE__", nonce), headers={"Referrer-Policy": "no-referrer", "Content-Security-Policy": policy,
                        "Cache-Control": "no-store"})

    @app.post(PREFIX + "/finish")
    def google_finish(body: Finish, ctx=Depends(auth)):
        if config.demo_enabled() or not ready():
            raise HTTPException(503, "google_unconfigured")
        uid = ctx["user"]["id"]
        with get_db() as db:
            init(db)
            # Atomically claim the one-time nonce. Retain a tombstone until the
            # exchange finishes so disconnect or logout can cancel a pending grant.
            claim = digest(secrets.token_urlsafe(32))
            row = db.execute("""UPDATE google_state SET state=? WHERE state=? AND uid=? AND session_hash=?
                AND expires>? RETURNING *""", (claim, digest(body.state), uid, digest(ctx["csrf"]), now())).fetchone()
        if not row:
            raise HTTPException(403, "google_state")
        try:
            if not body.code:
                raise HTTPException(403, "google_code")
            token = exchange(grant_type="authorization_code", code=body.code, code_verifier=row["verifier"],
                             redirect_uri=env("REDIRECT_URI"))
            scopes = token.get("scope")
            if not isinstance(scopes, str) or SCOPE + SCOPES[row["kind"]] not in scopes.split():
                raise HTTPException(403, "google_scope")
            info = decoded(request("GET", USER, headers={"Authorization": "Bearer " + token["access_token"]}))
            if not info.get("sub") or not info.get("email") or info.get("email_verified") is not True:
                raise HTTPException(403, "google_identity")
            with get_db() as db:
                db.execute("BEGIN IMMEDIATE")
                if not ready():
                    raise HTTPException(503, "google_unconfigured")
                if row["expires"] <= now():
                    raise HTTPException(403, "google_state")
                if (not session_active(db, ctx) or (row["until"] and row["until"] <= now())
                        or not db.execute("DELETE FROM google_state WHERE state=? AND expires>?", (claim, now())).rowcount):
                    raise HTTPException(403, "google_inactive")
                expire(db, uid)
                save(db, ctx, row["kind"], {"sub": info["sub"], "email": info["email"]}, token,
                     row["until"], row["once_only"])
        except Exception:
            # A newer attempt may already own this purpose. Only drop our exact claim.
            with get_db() as db:
                db.execute("DELETE FROM google_state WHERE state=? AND uid=? AND session_hash=?",
                           (claim, uid, row["session_hash"]))
            raise
        return {"ok": True}

    @app.post(PREFIX + "/manage")
    def google_manage(body: Manage, ctx=Depends(auth)):
        uid = ctx["user"]["id"]
        revoke = None
        with get_db() as db:
            init(db)
            db.execute("BEGIN IMMEDIATE")
            if not session_active(db, ctx):
                raise HTTPException(403, "google_inactive")
            if db.execute("SELECT 1 FROM google_grants WHERE uid=? AND demo<>?",
                          (uid, int(config.demo_enabled()))).fetchone():
                raise HTTPException(409, "google_mismatch")
            if body.action == "disconnect":
                expire(db, uid)
                if body.revision and access_revision(db, uid) != body.revision:
                    raise HTTPException(409, "google_permissions")
                for row in db.execute("SELECT * FROM google_grants WHERE uid=?", (uid,)):
                    if not row["demo"]:
                        try:
                            creds = unseal(row["credential"], False)
                            revoke = creds.get("refresh_token") or creds.get("access_token")
                        except HTTPException:
                            revoke = ""
                db.execute("DELETE FROM google_grants WHERE uid=?", (uid,))
                db.execute("DELETE FROM google_state WHERE uid=?", (uid,))
            else:
                if not body.kind:
                    raise HTTPException(422, "google_inactive")
                current = db.execute("SELECT * FROM google_grants WHERE uid=? AND kind=?",
                                     (uid, body.kind)).fetchone()
                if (current and current["session_hash"] and current["session_hash"] != digest(ctx["csrf"])):
                    raise HTTPException(403, "google_inactive")
                if body.revision and (not current or digest(current["generation"])[:24] != body.revision):
                    raise HTTPException(409, "google_changed")
                if body.action == "resume" and current and not current["paused"]:
                    return {"ok": True}  # A second device may already have resumed and written.
                db.execute("DELETE FROM google_state WHERE kind=? AND uid=?", (body.kind, uid))
                if body.action == "remove":
                    db.execute("DELETE FROM google_grants WHERE kind=? AND uid=?", (body.kind, uid))
                else:
                    db.execute("""DELETE FROM google_cache WHERE generation IN
                       (SELECT generation FROM google_grants WHERE uid=? AND kind=?) AND expires<>0
                       AND name NOT GLOB 'event-write/*' AND name NOT GLOB 'cell-write/*'
                       AND name<>'calendar-creating'""", (uid, body.kind))
                    if body.action == "pause":
                        # Invalidate in-flight requests even if another device immediately resumes.
                        # Keep durable cache entries such as the Orbit-created calendar ID.
                        db.execute("PRAGMA defer_foreign_keys=ON")
                        generation = secrets.token_hex(18)
                        row = db.execute("SELECT generation FROM google_grants WHERE uid=? AND kind=?",
                                         (uid, body.kind)).fetchone()
                        if row:
                            db.execute("UPDATE google_cache SET generation=? WHERE generation=?", (generation, row[0]))
                            db.execute("UPDATE google_grants SET paused=1, generation=? WHERE generation=?",
                                       (generation, row[0]))
                    else:
                        db.execute("UPDATE google_grants SET paused=0 WHERE uid=? AND kind=?", (uid, body.kind))
        if revoke is not None:
            try:
                if not revoke:
                    return {"manual": True}
                request("POST", REVOKE, data={"token": revoke})
            except HTTPException:
                return {"manual": True}
        return {"ok": True}

    from . import google_workspace
    google_workspace.install(app, auth)
