"""User-bound Google grants. No generic proxy and no refresh credentials in the browser."""
import base64
import hashlib
import json
import os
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
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from . import config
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


def expire(db):
    for table, field in (("google_grants", "until"), ("google_cache", "expires"), ("google_state", "expires")):
        db.execute(f"DELETE FROM {table} WHERE {field} > 0 AND {field} <= ?", (now(),))


def env(key):
    return os.getenv("ORBIT_GOOGLE_" + key, "").strip()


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


def ready():
    return not callback_issues() and not token_key_issues()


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


def busy_window(db, uid):
    """Return just this owner's recent, explicitly requested free/busy snapshot."""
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
    try:
        return get(db, row, "window")
    except HTTPException:
        return None


def cached_busy(db, uid, start, end):
    data = busy_window(db, uid)
    if not data or end <= start or start < data["start"] or end > data["end"]:
        return None
    return any(a < end and b > start for a, b in data["intervals"])


def busy_minutes(db, uid, day, zone):
    """Filter only checked intervals. Never export this snapshot to shared calendars."""
    data = busy_window(db, uid)
    if not data:
        return []
    start = datetime.combine(date.fromisoformat(day), datetime.min.time(), tzinfo=ZoneInfo(zone))
    lo, hi = int(start.timestamp()), int((start + timedelta(days=1)).timestamp())
    windows = []
    for a, b in data["intervals"]:
        if a >= hi or b <= lo or a >= b:
            continue
        x = datetime.fromtimestamp(max(lo, a), start.tzinfo)
        y = datetime.fromtimestamp(min(hi, b) - 1, start.tzinfo)
        # A wall-clock UI cannot distinguish duplicate minutes on a DST fold.
        if x.utcoffset() != y.utcoffset():
            windows.append((0, 1440))
        else:
            windows.append((x.hour * 60 + x.minute, y.hour * 60 + y.minute + 1))
    return windows


def session_active(db, ctx):
    return db.execute("SELECT 1 FROM sessions WHERE user_id=? AND csrf_token=? AND expires_at>?",
                      (ctx["user"]["id"], ctx["csrf"], now())).fetchone() is not None


def checked(db, ctx, kind, generation=None):
    row = db.execute("SELECT * FROM google_grants WHERE uid=? AND kind=?",
                     (ctx["user"]["id"], kind)).fetchone()
    if (not row or row["paused"] or (row["until"] and row["until"] <= now())
            or row["demo"] != config.demo_enabled()
            or (generation and row["generation"] != generation) or not session_active(db, ctx)
            or (row["session_hash"] and row["session_hash"] != digest(ctx["csrf"]))):
        raise HTTPException(403, "google_inactive")
    return row


def request(method, url, *, limit=2_000_000, **kwargs):
    # Only internal constants and percent-encoded resource names reach this helper.
    try:
        with httpx.stream(method, url, timeout=12, follow_redirects=False, **kwargs) as resp:
            if resp.status_code in (401, 403):
                raise HTTPException(403, "google_reconnect")
            if resp.status_code in (409, 410, 412):
                raise HTTPException(resp.status_code, "google_changed")
            if not resp.is_success:
                raise HTTPException(502, "google_unavailable")
            data = bytearray()
            for chunk in resp.iter_bytes(65536):
                if len(data) + len(chunk) > limit:
                    raise HTTPException(413, "google_large")
                data.extend(chunk)
            return bytes(data)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "google_unavailable") from exc


def decoded(data):
    try:
        obj = json.loads(data)
        if isinstance(obj, dict) and not obj.get("error"):
            return obj
    except (ValueError, TypeError):
        pass
    raise HTTPException(502, "google_unavailable")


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
    if creds["expiry"] <= now() + 60:
        if not creds.get("refresh_token"):
            raise HTTPException(403, "google_reconnect")
        updated = exchange(grant_type="refresh_token", refresh_token=creds["refresh_token"])
        creds.update(updated)
        if SCOPE + SCOPES[grant["kind"]] not in creds.get("scope", "").split():
            raise HTTPException(403, "google_reconnect")
        with get_db() as db:
            checked(db, ctx, grant["kind"], grant["generation"])
            db.execute("UPDATE google_grants SET credential=? WHERE generation=?",
                       (seal(creds, False), grant["generation"]))
    return creds["access_token"]


def access(ctx, kind):
    with get_db() as db:
        row = checked(db, ctx, kind)
        db.execute("UPDATE google_grants SET last_used=? WHERE generation=?", (now(), row["generation"]))
    return row, None if row["demo"] else token_for(ctx, row)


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


class Finish(Input):
    state: str = Field(min_length=20, max_length=256)
    code: str = Field(max_length=3072)


class Manage(Input):
    action: Literal["pause", "resume", "remove", "disconnect"]
    kind: Kind | None = None


def save(db, ctx, kind, account, credentials, until, session):
    uid = ctx["user"]["id"]
    demo = config.demo_enabled()
    for row in db.execute("SELECT * FROM google_grants WHERE uid=?", (uid,)):
        if bool(row["demo"]) != demo:
            raise HTTPException(409, "google_mismatch")
        if unseal(row["account"], row["demo"])["sub"] != account["sub"]:
            raise HTTPException(409, "google_mismatch")
    db.execute("""INSERT OR REPLACE INTO google_grants
        (uid,kind,generation,account,credential,session_hash,until,demo) VALUES(?,?,?,?,?,?,?,?)""",
        (uid, kind, secrets.token_hex(18), seal(account, demo), seal(credentials, demo),
         digest(ctx["csrf"]) if session else "", until, int(demo)))


def status(ctx):
    with get_db() as db:
        init(db)
        expire(db)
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
            grants.append({k: row[k] for k in ("kind", "paused", "last_used", "until")})
    return {"configured": ready() and not config.demo_enabled(), "demo": config.demo_enabled(),
            "email": email, "grants": grants, "picker": not picker_issues()}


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
            expire(db)
            until = ttl(db, uid, body.lifetime, body.trip_id)
            if config.demo_enabled() and body.demo:
                save(db, ctx, body.kind, {"sub": "sample", "email": "demo@example.invalid"}, {}, until, session)
                return {"demo": True}
            if config.demo_enabled() or body.demo or not ready():
                raise HTTPException(503, "google_unconfigured")
            state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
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
        # SameSite=Strict session cookies are not sent on the first cross-site redirect.
        return HTMLResponse('<!doctype html><meta charset=utf-8><title>Orbit</title>'
                            '<script src="/api/google/complete.js"></script>',
                            headers={"Referrer-Policy": "no-referrer"})

    @app.get(PREFIX + "/complete.js", include_in_schema=False)
    def google_complete_js():
        return Response("""(async () => {
          const q=new URLSearchParams(location.search);
          history.replaceState(null,'',location.pathname);
          let result='google_reconnect';
          try {
            const me=await (await fetch('/api/me')).json();
            const r=await fetch('/api/google/finish', {method:'POST',
              headers:{'Content-Type':'application/json','X-Orbit-CSRF':me.csrf},
              body:JSON.stringify({state:q.get('state'),code:q.get('code')||''})});
            const data=await r.json();
            result=r.ok?'google_connected':(typeof data.detail==='string'?data.detail:result);
          } finally {
            sessionStorage.setItem('orbit.google.result',result);
            sessionStorage.setItem('orbit.focus_agents_tab','time');
            location.replace('/#agents');
          }
        })()""", media_type="application/javascript")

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
        if not row or not body.code:
            raise HTTPException(403, "google_reconnect")
        token = exchange(grant_type="authorization_code", code=body.code, code_verifier=row["verifier"],
                         redirect_uri=env("REDIRECT_URI"))
        if SCOPE + SCOPES[row["kind"]] not in token.get("scope", "").split():
            raise HTTPException(403, "google_reconnect")
        info = decoded(request("GET", USER, headers={"Authorization": "Bearer " + token["access_token"]}))
        if not info.get("sub") or not info.get("email") or not info.get("email_verified"):
            raise HTTPException(403, "google_reconnect")
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            if (not session_active(db, ctx) or (row["until"] and row["until"] <= now())
                    or not db.execute("DELETE FROM google_state WHERE state=? AND expires>?", (claim, now())).rowcount):
                raise HTTPException(403, "google_inactive")
            save(db, ctx, row["kind"], {"sub": info["sub"], "email": info["email"]}, token,
                 row["until"], row["once_only"])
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
                db.execute("DELETE FROM google_state WHERE kind=? AND uid=?", (body.kind, uid))
                if body.action == "remove":
                    db.execute("DELETE FROM google_grants WHERE kind=? AND uid=?", (body.kind, uid))
                else:
                    db.execute("""DELETE FROM google_cache WHERE generation IN
                       (SELECT generation FROM google_grants WHERE uid=? AND kind=?) AND expires<>0""", (uid, body.kind))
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
