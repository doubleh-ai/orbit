"""Orbit API: auth, areas (work / trips / life), triage, schedule, timezones, agents, chat, ICS, SSE."""

import asyncio
import json
import re
import time
from contextlib import asynccontextmanager
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import config, mascots, schedule, seed, timezones, travel
from .db import get_db, init_db
from .security import new_token, throttled, token_hash, verify_password

ROLES_WRITE = ("owner", "editor")
_revision = {"n": 0}
LEAD = {"triage": "navi", "schedule": "tempo", "work": "forge", "trips": "roam", "life": "roam", "agents": "navi"}
AGENT_NAMES = {"navi": "Navi", "tempo": "Tempo", "forge": "Forge", "roam": "Roam", "scout": "Scout"}
PEER_ZONES = {
    "alex": "Europe/London", "lin": "Asia/Tokyo", "伦敦": "Europe/London", "london": "Europe/London",
    "东京": "Asia/Tokyo", "tokyo": "Asia/Tokyo", "纽约": "America/New_York", "new york": "America/New_York",
    "美西": "America/Los_Angeles", "旧金山": "America/Los_Angeles", "san francisco": "America/Los_Angeles",
    "柏林": "Europe/Berlin", "berlin": "Europe/Berlin", "悉尼": "Australia/Sydney", "sydney": "Australia/Sydney",
    "新加坡": "Asia/Singapore", "singapore": "Asia/Singapore",
}
DATE_RE = r"^\d{4}-\d{2}-\d{2}$"
TIME_RE = r"^([01]\d|2[0-3]):[0-5]\d$"


def bump() -> None:
    _revision["n"] += 1


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _tz(value: str | None) -> str | None:
    if value is not None and not timezones.valid_tz(value):
        raise ValueError("unknown timezone")
    return value


class Credentials(Body):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=40)
    locale: str = Field(default="zh", pattern="^(zh|en)$")
    timezone: str = Field(default="Asia/Shanghai")

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, value):
        return _tz(value)


class Preferences(Body):
    locale: str | None = Field(default=None, pattern="^(zh|en)$")
    theme: str | None = Field(default=None, pattern="^(light|dark)$")
    focus_dnd: bool | None = None
    home_timezone: str | None = None
    secondary_timezone: str | None = None

    @field_validator("home_timezone", "secondary_timezone")
    @classmethod
    def check_tz(cls, value):
        return _tz(value)


class ProjectCreate(Body):
    name: str = Field(min_length=1, max_length=60)
    domain: str = Field(default="work", pattern="^(work|trip|life)$")
    timezone: str = Field(default="Asia/Shanghai")
    start_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    end_date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    destination: str = Field(default="", max_length=60)

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, value):
        return _tz(value)


class MemberInvite(Body):
    username: str = Field(min_length=3, max_length=32)
    role: str = Field(default="editor", pattern="^(editor|viewer)$")


class TaskCreate(Body):
    project_id: int
    title: str = Field(min_length=1, max_length=120)
    priority: str = Field(default="P2", pattern="^P[012]$")


class TaskPatch(Body):
    status: str | None = Field(default=None, pattern="^(backlog|in_progress|review|done)$")
    priority: str | None = Field(default=None, pattern="^P[012]$")
    appetite_blocks: int | None = Field(default=None, ge=1, le=20)


class TripItemCreate(Body):
    day_index: int = Field(default=1, ge=0, le=60)
    kind: str = Field(default="activity", pattern="^(activity|checklist)$")
    title: str = Field(min_length=1, max_length=120)
    start_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")


class TripItemPatch(Body):
    checked: bool | None = None
    start_time: str | None = Field(default=None, pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end_time: str | None = Field(default=None, pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")


class BookingParseReq(Body):
    text: str = Field(default="", max_length=3000)
    filename: str = Field(default="", max_length=120)
    image_data_url: str = Field(default="", max_length=2_500_000)


class BookingCommitReq(Body):
    kind: str = Field(pattern="^(transit|stay|activity)$")
    day_index: int = Field(default=1, ge=1, le=60)
    badge: str = Field(default="", max_length=24)
    title_zh: str = Field(min_length=1, max_length=120)
    title_en: str = Field(default="", max_length=120)
    start_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    end_time: str = Field(default="", pattern=r"^(([01]\d|2[0-3]):[0-5]\d)?$")
    origin_tz: str = Field(default="")
    dest_tz: str = Field(default="")
    day_offset: int = Field(default=0, ge=0, le=3)
    meta_zh: str = Field(default="", max_length=160)
    meta_en: str = Field(default="", max_length=160)

    @field_validator("origin_tz", "dest_tz")
    @classmethod
    def check_opt_tz(cls, value):
        if value and not timezones.valid_tz(value):
            raise ValueError("unknown timezone")
        return value


class FlightSearchReq(Body):
    origin: str = Field(min_length=1, max_length=40)
    destination: str = Field(min_length=1, max_length=40)
    date: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")


class Decision(Body):
    action: str = Field(pattern="^(approve|snooze|dismiss)$")


class BlockCreate(Body):
    title: str = Field(min_length=1, max_length=120)
    start: str = Field(pattern=TIME_RE)
    end: str = Field(pattern=TIME_RE)
    task_id: int | None = None


class AgentPatch(Body):
    autonomy_gear: str | None = Field(default=None, pattern="^(shadow|copilot|autopilot)$")
    animal_id: str | None = None
    avatar_style: str | None = Field(default=None, pattern="^(matte|print|planar)$")

    @field_validator("animal_id")
    @classmethod
    def _animal(cls, value):
        if value is not None and value not in mascots.ANIMALS:
            raise ValueError("unknown animal")
        return value


class ChannelPatch(Body):
    enabled: bool | None = None
    respect_focus_dnd: bool | None = None


class ChatSend(Body):
    message: str = Field(min_length=1, max_length=2000)
    mode: str = Field(default="router", pattern="^(router|direct|roundtable)$")
    cabin: str = Field(default="triage", pattern="^(triage|schedule|work|trips|life|agents)$")
    project_id: int | None = None
    target: str = Field(default="scout", pattern="^(navi|tempo|forge|roam|scout)$")


# ---------- auth plumbing ----------
def _session(request: Request, db):
    raw = request.cookies.get(config.SESSION_COOKIE)
    if not raw:
        raise HTTPException(401, "not authenticated")
    row = db.execute(
        "SELECT s.*, u.username FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>?",
        (token_hash(raw), int(time.time())),
    ).fetchone()
    if not row:
        raise HTTPException(401, "session expired")
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(config.CSRF_HEADER) != row["csrf_token"]:
        raise HTTPException(403, "csrf check failed")
    return row


def auth(request: Request) -> dict:
    with get_db() as db:
        row = _session(request, db)
        user = db.execute("SELECT * FROM users WHERE id=?", (row["user_id"],)).fetchone()
        return {"user": dict(user), "csrf": row["csrf_token"]}


def _start_session(db, response: Response, user_id: int) -> str:
    token, csrf = new_token(), new_token()
    now = int(time.time())
    db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (token_hash(token), user_id, csrf, now + config.SESSION_TTL, now))
    response.set_cookie(config.SESSION_COOKIE, token, max_age=config.SESSION_TTL, httponly=True, samesite="strict",
                        secure=config.cookie_secure(), path="/")
    return csrf


def _public_user(u) -> dict:
    return {"id": u["id"], "username": u["username"], "display_name": u["display_name"], "locale": u["locale"],
            "theme": u["theme"], "focus_dnd": bool(u["focus_dnd"]), "daily_capacity_hours": u["daily_capacity_hours"],
            "home_timezone": u["home_timezone"], "secondary_timezone": u["secondary_timezone"],
            "quiet_hours": u["quiet_hours"], "ics_path": f"/api/calendar/{u['ics_token']}.ics"}


def _today(user) -> str:
    return timezones.today_in(user["home_timezone"])


def _role(db, project_id: int, user_id: int):
    row = db.execute("SELECT role FROM project_members WHERE project_id=? AND user_id=?", (project_id, user_id)).fetchone()
    return row["role"] if row else None


def _need_role(db, project_id: int, user_id: int, write: bool) -> str:
    role = _role(db, project_id, user_id)
    if role is None:
        raise HTTPException(404, "project not found")  # do not reveal other users' projects
    if write and role not in ROLES_WRITE:
        raise HTTPException(403, "read-only member")
    return role


# ---------- app ----------
@asynccontextmanager
async def lifespan(_app):
    init_db()
    if config.demo_enabled():
        with get_db() as db:
            seed.seed_demo(db)
    yield


app = FastAPI(title="doubleh Orbit", lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; "
        "font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/api/health")
def health():
    return {"ok": True, "demo": config.demo_enabled()}


# ---- auth ----
@app.post("/api/auth/register")
def register(body: Credentials, response: Response):
    if throttled("register"):
        raise HTTPException(429, "too many attempts")
    with get_db() as db:
        if db.execute("SELECT 1 FROM users WHERE username=?", (body.username.lower(),)).fetchone():
            raise HTTPException(409, "username taken")
        uid = seed.new_user(db, body.username.lower(), body.display_name or body.username, body.password, body.locale, body.timezone)
        seed.seed_starter(db, uid, body.timezone)
        csrf = _start_session(db, response, uid)
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return {"user": _public_user(user), "csrf": csrf}


@app.post("/api/auth/login")
def login(body: Credentials, response: Response):
    if throttled("login:" + body.username.lower()):
        raise HTTPException(429, "too many attempts")
    with get_db() as db:
        user = db.execute("SELECT * FROM users WHERE username=?", (body.username.lower(),)).fetchone()
        if not user or not verify_password(body.password, user["password_hash"]):
            raise HTTPException(401, "invalid credentials")
        csrf = _start_session(db, response, user["id"])
    return {"user": _public_user(user), "csrf": csrf}


@app.post("/api/auth/demo")
def demo_login(response: Response):
    if not config.demo_enabled():
        raise HTTPException(404, "not found")
    with get_db() as db:
        uid = seed.seed_demo(db)
        csrf = _start_session(db, response, uid)
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return {"user": _public_user(user), "csrf": csrf}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, ctx=Depends(auth)):
    raw = request.cookies.get(config.SESSION_COOKIE, "")
    with get_db() as db:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(raw),))
    response.delete_cookie(config.SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/me")
def me(ctx=Depends(auth)):
    return {"user": _public_user(ctx["user"]), "csrf": ctx["csrf"], "demo": config.demo_enabled()}


@app.patch("/api/me/preferences")
def preferences(body: Preferences, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = {k: (int(v) if isinstance(v, bool) else v) for k, v in body.model_dump().items() if v is not None}
    with get_db() as db:
        for key, value in changes.items():
            db.execute(f"UPDATE users SET {key}=? WHERE id=?", (value, uid))  # keys come from the closed model
        user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return {"user": _public_user(user)}


# ---- state ----
def _task_row(r) -> dict:
    return {"id": r["id"], "project_id": r["project_id"], "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "status": r["status"], "priority": r["priority"], "assignee_kind": r["assignee_kind"],
            "assignee": r["assignee"], "appetite_blocks": r["appetite_blocks"], "due_date": r["due_date"],
            "artifact": {"zh": r["artifact_label_zh"], "en": r["artifact_label_en"]} if r["artifact_label_zh"] else None,
            "is_milestone": bool(r["is_milestone"])}


def _trip_row(r, project, home_tz: str) -> dict:
    day = date.fromisoformat(project["start_date"]) + timedelta(days=max(r["day_index"] - 1, 0)) if project["start_date"] else None
    item = {"id": r["id"], "project_id": r["project_id"], "day": r["day_index"], "kind": r["kind"], "start": r["start_time"],
            "end": r["end_time"], "origin_tz": r["origin_tz"], "dest_tz": r["dest_tz"], "day_offset": r["day_offset"],
            "badge": r["code_badge"], "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "meta": {"zh": r["meta_zh"], "en": r["meta_en"]}, "checked": bool(r["checked"]), "assignee": r["assignee"],
            "date": day.isoformat() if day else "", "duration_min": None, "home_hint": None}
    if r["kind"] == "transit" and day and r["origin_tz"] and r["dest_tz"] and r["start_time"] and r["end_time"]:
        h1, m1 = (int(x) for x in r["start_time"].split(":"))
        h2, m2 = (int(x) for x in r["end_time"].split(":"))
        depart = timezones.datetime.combine(day, timezones.time(h1, m1), tzinfo=ZoneInfo(r["origin_tz"]))
        arrive = timezones.datetime.combine(day + timedelta(days=r["day_offset"]), timezones.time(h2, m2), tzinfo=ZoneInfo(r["dest_tz"]))
        item["duration_min"] = int((arrive - depart).total_seconds() // 60)
    elif r["kind"] == "activity" and day and r["dest_tz"] and r["start_time"] and r["dest_tz"] != home_tz:
        local, delta = timezones.convert_hhmm(r["start_time"], r["dest_tz"], home_tz, day)
        item["home_hint"] = {"time": local, "day_delta": delta, "city": timezones.city_code(home_tz)}
    return item


@app.get("/api/state")
def state(project_id: int | None = None, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    today = _today(user)
    home = user["home_timezone"]
    now_utc = timezones.datetime.now(timezones.UTC)
    with get_db() as db:
        rows = db.execute(
            "SELECT p.*, m.role FROM projects p JOIN project_members m ON m.project_id=p.id WHERE m.user_id=? ORDER BY p.id", (uid,)
        ).fetchall()
        projects, team = [], {}
        for p in rows:
            members = []
            for m in db.execute(
                "SELECT u.username,u.display_name,u.home_timezone,m.role FROM project_members m JOIN users u ON u.id=m.user_id "
                "WHERE m.project_id=? ORDER BY m.joined_at,u.id", (p["id"],)).fetchall():
                snap = timezones.tz_snapshot(m["home_timezone"], now_utc)
                members.append({"username": m["username"], "display_name": m["display_name"], "role": m["role"], "timezone": snap})
                if p["domain"] == "work" and m["username"] != user["username"]:
                    team[m["username"]] = {"username": m["username"], "display_name": m["display_name"], "timezone": snap}
            projects.append({"id": p["id"], "slug": p["slug"], "domain": p["domain"], "name": {"zh": p["name_zh"], "en": p["name_en"]},
                             "description": {"zh": p["description_zh"], "en": p["description_en"]},
                             "visibility": "shared" if len(members) > 1 else "private", "cycle": p["cycle_label"],
                             "timezone": p["timezone"], "start_date": p["start_date"], "end_date": p["end_date"],
                             "destination": {"zh": p["destination_zh"], "en": p["destination_en"]},
                             "role": p["role"], "members": members})
        ids = [p["id"] for p in projects if project_id is None or p["id"] == project_id]
        if project_id is not None and not ids:
            raise HTTPException(404, "project not found")
        tasks, trip_items = [], []
        by_id = {p["id"]: p for p in rows}
        if ids:
            marks = ",".join("?" * len(ids))
            tasks = [_task_row(r) for r in db.execute(f"SELECT * FROM tasks WHERE project_id IN ({marks}) ORDER BY id", ids).fetchall()]
            trip_ids = [i for i in ids if by_id[i]["domain"] == "trip"]
            if trip_ids:
                marks = ",".join("?" * len(trip_ids))
                trip_items = [_trip_row(r, by_id[r["project_id"]], home) for r in db.execute(
                    f"SELECT * FROM trip_items WHERE project_id IN ({marks}) ORDER BY day_index,start_time,id", trip_ids).fetchall()]
        blocks = [{"id": b["id"], "start": b["start_time"], "end": b["end_time"],
                   "title": {"zh": b["title_zh"], "en": b["title_en"]}, "track": b["track"], "kind": b["kind"],
                   "source": b["source"], "agent": b["agent_slug"], "conflict": bool(b["conflict"])}
                  for b in db.execute("SELECT * FROM schedule_blocks WHERE user_id=? AND date=? ORDER BY start_time", (uid, today))]
        triage = []
        for t in db.execute("SELECT * FROM triage_items WHERE user_id=? AND status='pending' ORDER BY id", (uid,)):
            triage.append({"id": t["id"], "tier": t["tier"], "agent": t["source_agent"], "kind": t["kind"],
                           "project_id": t["project_id"], "title": {"zh": t["title_zh"], "en": t["title_en"]},
                           "bullets": json.loads(t["bullets_json"]), "repeat": t["repeat_count"]})
        agents = [{"id": a["id"], "slug": a["slug"], "name": a["name"], "animal_id": a["animal_id"], "avatar_style": a["avatar_style"],
                   "avatar_url": mascots.avatar_url(a["animal_id"], a["avatar_style"]),
                   "role": {"zh": a["role_zh"], "en": a["role_en"]}, "charter": {"zh": a["charter_zh"], "en": a["charter_en"]},
                   "gear": a["autonomy_gear"], "primary_model": a["primary_model"], "fallback_model": a["fallback_model"],
                   "connectors": json.loads(a["connectors_json"]), "today_cost_cny": a["today_cost_cny"],
                   "monthly_budget_cny": a["monthly_budget_cny"]}
                  for a in db.execute("SELECT * FROM personal_agents WHERE user_id=? ORDER BY id", (uid,))]
        channels = [{"id": c["id"], "provider": c["provider"], "label": c["label"], "enabled": bool(c["enabled"]),
                     "min_tier": c["min_tier"], "respect_focus_dnd": bool(c["respect_focus_dnd"])}
                    for c in db.execute("SELECT * FROM notification_channels WHERE user_id=? ORDER BY id", (uid,))]
        messages = [_message_row(m) for m in reversed(db.execute(
            "SELECT * FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,)).fetchall())]
        planned = schedule.planned_hours(db, uid, today)
    ref = date.fromisoformat(today)
    peers = [m["timezone"]["tz"] for m in team.values()]
    shield = None
    for p in projects:
        if p["domain"] == "trip" and p["end_date"] and p["end_date"] >= today:
            start = date.fromisoformat(p["start_date"])
            shield = {"project_id": p["id"], "name": p["name"], "destination": p["destination"], "timezone": p["timezone"],
                      "start_date": p["start_date"], "end_date": p["end_date"], "active": p["start_date"] <= today,
                      "days_until": max((start - ref).days, 0)}
            break
    return {"user": _public_user(user), "today": today, "projects": projects, "tasks": tasks, "trip_items": trip_items,
            "schedule": blocks, "capacity": {"planned": planned, "limit": user["daily_capacity_hours"]},
            "timezones": {"home": timezones.tz_snapshot(home, now_utc),
                          "secondary": timezones.tz_snapshot(user["secondary_timezone"], now_utc),
                          "catalog": [{"tz": z, "city": timezones.city_code(z), "offset": timezones.offset_label(z, now_utc)}
                                      for z in timezones.COMMON_TIMEZONES],
                          "overlap_secondary": timezones.golden_overlap(home, [user["secondary_timezone"]], ref),
                          "overlap_team": timezones.golden_overlap(home, peers, ref) if peers else [],
                          "team": list(team.values())},
            "travel_shield": shield, "mascots": mascots.catalog(),
            "triage": triage, "agents": agents, "channels": channels, "messages": messages, "revision": _revision["n"]}


# ---- projects ----
@app.post("/api/projects", status_code=201)
def create_project(body: ProjectCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        slug = f"p{int(time.time() * 1000)}"
        pid = seed.add_project(db, uid, slug, body.name, body.name, "", "", "", domain=body.domain, tz=body.timezone,
                               start=body.start_date, end=body.end_date, dest_zh=body.destination, dest_en=body.destination)
    bump()
    return {"id": pid}


@app.post("/api/projects/{project_id}/members", status_code=201)
def invite(project_id: int, body: MemberInvite, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        if _need_role(db, project_id, uid, write=True) != "owner":
            raise HTTPException(403, "only the owner can invite")
        target = db.execute("SELECT id FROM users WHERE username=?", (body.username.lower(),)).fetchone()
        if not target:
            raise HTTPException(404, "user not found")
        if _role(db, project_id, target["id"]):
            raise HTTPException(409, "already a member")
        db.execute("INSERT INTO project_members VALUES(?,?,?,?)", (project_id, target["id"], body.role, int(time.time())))
        db.execute("UPDATE projects SET visibility='shared', updated_at=? WHERE id=?", (int(time.time()), project_id))
    bump()
    return {"ok": True}


# ---- tasks ----
@app.post("/api/tasks", status_code=201)
def create_task(body: TaskCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        _need_role(db, body.project_id, uid, write=True)
        tid = seed.add_task(db, body.project_id, body.title, body.title, "backlog", body.priority, "human", ctx["user"]["username"])
    bump()
    return {"id": tid}


@app.patch("/api/tasks/{task_id}")
def patch_task(task_id: int, body: TaskPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    with get_db() as db:
        task = db.execute("SELECT project_id FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "task not found")
        _need_role(db, task["project_id"], uid, write=True)
        for key, value in changes.items():
            db.execute(f"UPDATE tasks SET {key}=?, updated_at=? WHERE id=?", (value, int(time.time()), task_id))
        row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    bump()
    return _task_row(row)


# ---- trips ----
@app.post("/api/trips/{project_id}/items", status_code=201)
def add_trip_item(project_id: int, body: TripItemCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        _need_role(db, project_id, uid, write=True)
        project = db.execute("SELECT domain, timezone FROM projects WHERE id=?", (project_id,)).fetchone()
        if project["domain"] != "trip":
            raise HTTPException(422, "not a trip")
        day = 0 if body.kind == "checklist" else max(body.day_index, 1)
        iid = seed.add_trip_item(db, project_id, body.kind, body.title, body.title, day, body.start_time, body.end_time,
                                 dest_tz=project["timezone"] if body.kind == "activity" else "", who=ctx["user"]["username"])
    bump()
    return {"id": iid}


@app.patch("/api/trips/items/{item_id}")
def patch_trip_item(item_id: int, body: TripItemPatch, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    changes = {k: (int(v) if isinstance(v, bool) else v) for k, v in body.model_dump().items() if v is not None}
    with get_db() as db:
        item = db.execute("SELECT project_id FROM trip_items WHERE id=?", (item_id,)).fetchone()
        if not item:
            raise HTTPException(404, "item not found")
        _need_role(db, item["project_id"], uid, write=True)
        for key, value in changes.items():
            db.execute(f"UPDATE trip_items SET {key}=? WHERE id=?", (value, item_id))
    bump()
    return {"ok": True}


@app.post("/api/trips/{project_id}/ingest/parse")
def parse_trip_booking(project_id: int, body: BookingParseReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if not body.text and not body.image_data_url:
        raise HTTPException(422, "provide booking text or an image")
    with get_db() as db:
        _need_role(db, project_id, uid, write=True)
        project = db.execute("SELECT domain, timezone, start_date, end_date FROM projects WHERE id=?", (project_id,)).fetchone()
        if project["domain"] != "trip":
            raise HTTPException(422, "not a trip")
        trip_days = 5
        if project["start_date"] and project["end_date"]:
            try:
                trip_days = max(1, (date.fromisoformat(project["end_date"]) - date.fromisoformat(project["start_date"])).days + 1)
            except ValueError:
                pass
    draft = travel.parse_booking(body.text, body.filename, body.image_data_url, project["timezone"], project["start_date"], trip_days)
    return {"draft": draft}


@app.post("/api/trips/{project_id}/ingest/commit", status_code=201)
def commit_trip_booking(project_id: int, body: BookingCommitReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        _need_role(db, project_id, uid, write=True)
        project = db.execute("SELECT domain, timezone FROM projects WHERE id=?", (project_id,)).fetchone()
        if project["domain"] != "trip":
            raise HTTPException(422, "not a trip")
        iid = seed.add_trip_item(
            db, project_id, body.kind, body.title_zh, body.title_en or body.title_zh, body.day_index,
            body.start_time, body.end_time, body.origin_tz, body.dest_tz or project["timezone"],
            body.day_offset, body.badge, body.meta_zh, body.meta_en or body.meta_zh, who=ctx["user"]["username"],
        )
    bump()
    return {"id": iid}


@app.get("/api/trips/{project_id}/radar")
def get_trip_radar(project_id: int, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        _need_role(db, project_id, uid, write=False)
        project = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        if project["domain"] != "trip":
            raise HTTPException(422, "not a trip")
        items = db.execute("SELECT * FROM trip_items WHERE project_id=? ORDER BY day_index, start_time, id", (project_id,)).fetchall()
    return travel.trip_radar(dict(project), [dict(r) for r in items])


@app.post("/api/trips/{project_id}/flights/search")
def search_trip_flights(project_id: int, body: FlightSearchReq, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        _need_role(db, project_id, uid, write=False)
        project = db.execute("SELECT domain, start_date, end_date FROM projects WHERE id=?", (project_id,)).fetchone()
        if project["domain"] != "trip":
            raise HTTPException(422, "not a trip")
    d = body.date or project["end_date"] or project["start_date"] or _today(ctx["user"])
    return travel.search_flights(body.origin, body.destination, d)


# ---- triage ----
@app.post("/api/triage/{item_id}/decide")
def decide(item_id: int, body: Decision, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    today = _today(ctx["user"])
    with get_db() as db:
        item = db.execute("SELECT * FROM triage_items WHERE id=? AND user_id=?", (item_id, uid)).fetchone()
        if not item or item["status"] != "pending":
            raise HTTPException(404, "item not found")
        status = {"approve": "approved", "snooze": "snoozed", "dismiss": "dismissed"}[body.action]
        if body.action == "approve":
            payload = json.loads(item["payload_json"])
            if item["kind"] in ("schedule_proposal", "meeting_proposal"):
                seed.add_block(db, uid, today, payload["start"], payload["end"], payload["title_zh"], payload["title_en"],
                               "human", payload.get("block_kind", "focus"), source=item["source_agent"])
                schedule.recompute_conflicts(db, uid, today)
            elif item["kind"] == "milestone_approval":
                task = db.execute("SELECT project_id FROM tasks WHERE id=?", (payload["task_id"],)).fetchone()
                if not task:
                    raise HTTPException(404, "task not found")
                _need_role(db, task["project_id"], uid, write=True)
                db.execute("UPDATE tasks SET due_date=?, updated_at=? WHERE id=?",
                           (payload["new_due"], int(time.time()), payload["task_id"]))
        db.execute("UPDATE triage_items SET status=? WHERE id=?", (status, item_id))
    bump()
    return {"status": status}


# ---- schedule ----
@app.post("/api/schedule/blocks", status_code=201)
def add_block(body: BlockCreate, ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    if schedule.minutes(body.end) <= schedule.minutes(body.start):
        raise HTTPException(422, "end must be after start")
    today = _today(ctx["user"])
    with get_db() as db:
        if body.task_id is not None:
            task = db.execute("SELECT project_id FROM tasks WHERE id=?", (body.task_id,)).fetchone()
            if not task:
                raise HTTPException(404, "task not found")
            _need_role(db, task["project_id"], uid, write=False)
        bid = seed.add_block(db, uid, today, body.start, body.end, body.title, body.title, "human", "focus", task_id=body.task_id)
        schedule.recompute_conflicts(db, uid, today)
    bump()
    return {"id": bid}


@app.post("/api/schedule/reflow")
def reflow(ctx=Depends(auth)):
    uid = ctx["user"]["id"]
    with get_db() as db:
        result = schedule.reflow(db, uid, _today(ctx["user"]))
    bump()
    return result


@app.get("/api/calendar/{token}.ics")
def calendar_feed(token: str):
    with get_db() as db:
        user = db.execute("SELECT id,username,home_timezone FROM users WHERE ics_token=?", (token,)).fetchone()
        if not user:
            raise HTTPException(404, "not found")
        rows = db.execute(
            "SELECT * FROM schedule_blocks WHERE user_id=? AND track='human' ORDER BY date,start_time", (user["id"],)).fetchall()
    return PlainTextResponse(schedule.ics_feed(rows, user["username"], user["home_timezone"]), media_type="text/calendar; charset=utf-8")


# ---- agents & channels ----
@app.patch("/api/agents/{agent_id}")
def patch_agent(agent_id: int, body: AgentPatch, ctx=Depends(auth)):
    changes = {k: v for k, v in {"autonomy_gear": body.autonomy_gear, "animal_id": body.animal_id,
                                 "avatar_style": body.avatar_style}.items() if v is not None}
    if not changes:
        raise HTTPException(422, "nothing to update")
    with get_db() as db:
        row = db.execute("SELECT id FROM personal_agents WHERE id=? AND user_id=?", (agent_id, ctx["user"]["id"])).fetchone()
        if not row:
            raise HTTPException(404, "agent not found")
        for key, value in changes.items():
            db.execute(f"UPDATE personal_agents SET {key}=? WHERE id=?", (value, agent_id))
        agent = db.execute("SELECT * FROM personal_agents WHERE id=?", (agent_id,)).fetchone()
    return {"ok": True, "avatar_url": mascots.avatar_url(agent["animal_id"], agent["avatar_style"])}


@app.patch("/api/channels/{channel_id}")
def patch_channel(channel_id: int, body: ChannelPatch, ctx=Depends(auth)):
    changes = {k: int(v) for k, v in body.model_dump().items() if v is not None}
    with get_db() as db:
        row = db.execute("SELECT id FROM notification_channels WHERE id=? AND user_id=?", (channel_id, ctx["user"]["id"])).fetchone()
        if not row:
            raise HTTPException(404, "channel not found")
        for key, value in changes.items():
            db.execute(f"UPDATE notification_channels SET {key}=? WHERE id=?", (value, channel_id))
    return {"ok": True}


# ---- chat (Phase 1: deterministic drafts; LLM routing arrives in Phase 2) ----
def _message_row(m) -> dict:
    return {"id": m["id"], "mode": m["mode"], "sender": m["sender_kind"], "speaker": m["speaker_slug"],
            "speaker_name": {"zh": m["speaker_zh"], "en": m["speaker_en"]},
            "content": {"zh": m["content_zh"], "en": m["content_en"]},
            "action": json.loads(m["action_json"]) if m["action_json"] else None, "action_state": m["action_state"]}


def _say(db, uid, pid, mode, slug, zh, en, action=None) -> None:
    name = AGENT_NAMES[slug]
    db.execute(
        "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_slug,speaker_zh,speaker_en,content_zh,content_en,action_json,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (uid, pid, mode, "agent", slug, name, name, zh, en, json.dumps(action, ensure_ascii=False) if action else "", int(time.time())))


def _parse_time(text: str) -> str | None:
    m = re.search(r"(\d{1,2}):(\d{2})\s*(am|pm)?", text, re.I)
    if m:
        hour, minute, ap = int(m[1]), int(m[2]), (m[3] or "").lower()
    else:
        m = re.search(r"(\d{1,2})\s*(am|pm|点)", text, re.I)
        if not m:
            return None
        hour, minute, ap = int(m[1]), 0, m[2].lower()
    if ap == "pm" and hour < 12:
        hour += 12
    if ap == "am" and hour == 12:
        hour = 0
    return f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None


def _pick_project(db, uid: int, domain: str):
    row = db.execute("SELECT p.id FROM projects p JOIN project_members m ON m.project_id=p.id "
                     "WHERE m.user_id=? AND p.domain=? AND m.role IN ('owner','editor') ORDER BY p.id LIMIT 1", (uid, domain)).fetchone()
    return row["id"] if row else None


@app.post("/api/chat/send")
def chat_send(body: ChatSend, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    home = user["home_timezone"]
    today = date.fromisoformat(_today(user))
    with get_db() as db:
        pid = body.project_id
        if pid is None:
            pid = _pick_project(db, uid, {"trips": "trip", "life": "life"}.get(body.cabin, "work"))
        domain = "work"
        if pid is not None:
            _need_role(db, pid, uid, write=True)
            domain = db.execute("SELECT domain FROM projects WHERE id=?", (pid,)).fetchone()["domain"]
        db.execute(
            "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_zh,speaker_en,content_zh,content_en,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)", (uid, pid, body.mode, "user", "你", "You", body.message, body.message, int(time.time())))
        text = body.message.strip()
        lowered = text.lower()
        action = None
        if pid is not None:
            action = ({"kind": "create_trip_item", "title": text[:120], "project_id": pid} if domain == "trip"
                      else {"kind": "create_task", "title": text[:120], "project_id": pid})
        peer = next((z for key, z in PEER_ZONES.items() if key in lowered), None)
        peer_time = _parse_time(lowered)
        lead = body.target if body.mode == "direct" else LEAD[body.cabin]
        trip_pid = pid if domain == "trip" else _pick_project(db, uid, "trip")
        has_flight_code = bool(re.search(r"\b([A-Z]{2}\d{2,4}|[GD]\d{2,4})\b", text.upper()))
        is_booking_paste = bool(trip_pid and ((has_flight_code and (_parse_time(lowered) or "→" in text or "->" in text)) or re.search(r"确认单|确认号|预订确认|booking confirmed", lowered)))
        is_flight_query = bool(trip_pid and re.search(r"查.*(航班|机票)|搜.*(航班|机票)|返程航班|flights?\s+from|search.*flights?", lowered) and not is_booking_paste)
        is_radar_query = bool(trip_pid and re.search(r"天气|动线|排雷|店休|weather|radar|audit.*itinerary", lowered))

        if peer and peer_time and not is_booking_paste:
            home_time, delta = timezones.convert_hhmm(peer_time, peer, home, today)
            minutes = min(schedule.minutes(home_time) + 45, 23 * 60 + 59)
            end = schedule.clock(minutes)
            block_date = (today + timedelta(days=delta)).isoformat()
            action = {"kind": "create_block", "title": text[:120], "start": home_time, "end": end, "date": block_date,
                      "peer_time": peer_time, "peer_tz": peer}
            _say(db, uid, pid, body.mode, "tempo",
                 f"按对方当地 {peer_time}（{peer}）换算，对应你这边 {home_time}（{'同一天' if delta == 0 else f'{delta:+d} 天'}），"
                 f"已起草一个 45 分钟会议块，确认后写入日程。",
                 f"{peer_time} in {peer} is {home_time} for you ({'same day' if delta == 0 else f'{delta:+d} day'}). "
                 f"I drafted a 45-minute meeting block; it lands on your schedule once you confirm.", action)
        elif is_booking_paste and trip_pid is not None:
            proj = db.execute("SELECT timezone, start_date, end_date FROM projects WHERE id=?", (trip_pid,)).fetchone()
            tdays = max(1, (date.fromisoformat(proj["end_date"]) - date.fromisoformat(proj["start_date"])).days + 1) if proj["start_date"] and proj["end_date"] else 5
            draft = travel.parse_booking(text, "", "", proj["timezone"], proj["start_date"], tdays)
            action = {"kind": "create_booking", "project_id": trip_pid, "title": draft["title_zh"], **draft}
            _say(db, uid, trip_pid, body.mode, "roam",
                 f"已识别为{'航旅交通' if draft['kind'] == 'transit' else '住宿'}订单：{draft['badge']} · {draft['title_zh']}（{draft['start_time']}–{draft['end_time']}），确认后直接写入出行舱。",
                 f"Parsed as a {draft['kind']} booking: {draft['badge']} · {draft['title_en']} ({draft['start_time']}–{draft['end_time']}). Confirm to add it to Trips.", action)
        elif is_flight_query and trip_pid is not None:
            proj = db.execute("SELECT start_date, end_date FROM projects WHERE id=?", (trip_pid,)).fetchone()
            airports = travel._extract_ordered_airports(text)
            orig = airports[0][0] if len(airports) >= 1 else "KIX"
            dest = airports[1][0] if len(airports) >= 2 else "PVG"
            if orig == dest:
                dest = "PVG" if orig != "PVG" else "KIX"
            res = travel.search_flights(orig, dest, proj["end_date"] or proj["start_date"] or _today(user))
            top = res["flights"][1] if len(res["flights"]) > 1 else res["flights"][0]
            tdays = max(1, (date.fromisoformat(proj["end_date"]) - date.fromisoformat(proj["start_date"])).days + 1) if proj["start_date"] and proj["end_date"] else 5
            lines_zh = "；".join(f"{f['badge']} {f['start_time']}→{f['end_time']}（{f['carrier']['zh']} ¥{f['price_cny']}起）" for f in res["flights"][:3])
            lines_en = "; ".join(f"{f['badge']} {f['start_time']}→{f['end_time']} ({f['carrier']['en']} CNY {f['price_cny']}+)" for f in res["flights"][:3])
            action = {
                "kind": "create_booking", "project_id": trip_pid, "title": top["title_zh"], "kind_item": "transit",
                "day_index": tdays, "badge": top["badge"], "title_zh": top["title_zh"], "title_en": top["title_en"],
                "start_time": top["start_time"], "end_time": top["end_time"], "origin_tz": top["origin_tz"],
                "dest_tz": top["dest_tz"], "day_offset": top["day_offset"], "meta_zh": top["meta_zh"], "meta_en": top["meta_en"],
            }
            _say(db, uid, trip_pid, body.mode, "roam",
                 f"为你查到 {orig} → {dest}（{res['date']}）参考直飞：{lines_zh}。已将 {top['badge']} 整理为待确认登机牌草稿，你也可以在出行舱雷达里一键跳转 Google Flights / 携程核价下单。",
                 f"Direct options for {orig} → {dest} ({res['date']}): {lines_en}. I drafted {top['badge']} below, or open Travel Radar in Trips for live Google Flights / Trip.com links.", action)
        elif is_radar_query and trip_pid is not None:
            proj = dict(db.execute("SELECT * FROM projects WHERE id=?", (trip_pid,)).fetchone())
            items = [dict(r) for r in db.execute("SELECT * FROM trip_items WHERE project_id=?", (trip_pid,)).fetchall()]
            radar = travel.trip_radar(proj, items)
            w0 = radar["weather"][0]
            tips_zh = " ".join(a["title"]["zh"] for a in radar["alerts"][:2])
            tips_en = " ".join(a["title"]["en"] for a in radar["alerts"][:2])
            _say(db, uid, trip_pid, body.mode, "scout",
                 f"{radar['city']['zh']}未来 5 日预报（{w0['min_c']}–{w0['max_c']}°C，{w0['label']['zh']}）。巡检发现：{tips_zh}。详情已同步到出行舱的「出行雷达」卡片。",
                 f"{radar['city']['en']} 5-day forecast ({w0['min_c']}–{w0['max_c']}°C, {w0['label']['en']}). Audit: {tips_en}. Full details are in Trips → Travel Radar.")
        elif body.mode == "roundtable":
            third = "roam" if body.cabin in ("trips", "life") else "forge"
            _say(db, uid, pid, "roundtable", "navi", "先拆成可交付的最小版本，再排期。", "Ship the smallest deliverable first, then schedule.")
            _say(db, uid, pid, "roundtable", "tempo", "本周容量有限，建议拆成两个专注块，并避开对方深夜。",
                 "Capacity is tight this week; split into two focus blocks and avoid your collaborators' night hours.")
            if third == "roam":
                _say(db, uid, pid, "roundtable", "roam", "按目的地当地时间排行程，起降日留出倒时差缓冲。",
                     "Plan in destination local time and leave a jet-lag buffer on travel days.", action)
            else:
                _say(db, uid, pid, "roundtable", "forge", "技术上可行；先别动移动端手势。",
                     "Technically feasible; leave mobile gestures for later.", action)
        else:
            _say(db, uid, pid, body.mode, lead, "已整理成一张待确认的草稿，确认后才会生效。",
                 "I turned that into a draft awaiting your confirmation.", action)
        rows = db.execute("SELECT * FROM agent_messages WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,)).fetchall()
    bump()
    return {"messages": [_message_row(m) for m in reversed(rows)]}


@app.post("/api/chat/messages/{message_id}/action")
def chat_action(message_id: int, body: Decision, ctx=Depends(auth)):
    uid, user = ctx["user"]["id"], ctx["user"]
    if body.action not in ("approve", "dismiss"):
        raise HTTPException(422, "use approve (apply) or dismiss (undo)")
    with get_db() as db:
        m = db.execute("SELECT * FROM agent_messages WHERE id=? AND user_id=?", (message_id, uid)).fetchone()
        if not m or not m["action_json"]:
            raise HTTPException(404, "action not found")
        action = json.loads(m["action_json"])
        kind = action["kind"]
        if body.action == "approve":
            if m["action_state"] == "applied":
                raise HTTPException(409, "already applied")
            if kind == "create_block":
                ref = seed.add_block(db, uid, action["date"], action["start"], action["end"], action["title"], action["title"],
                                     "human", "meeting", source=m["speaker_slug"])
                schedule.recompute_conflicts(db, uid, action["date"])
            else:
                _need_role(db, action["project_id"], uid, write=True)
                if kind == "create_trip_item":
                    ref = seed.add_trip_item(db, action["project_id"], "activity", action["title"], action["title"], 1,
                                             who=m["speaker_slug"])
                elif kind == "create_booking":
                    item_kind = action.get("kind_item") or ("stay" if action.get("origin_tz", "") == "" and str(action.get("badge", "")).startswith("#") else "transit")
                    ref = seed.add_trip_item(
                        db, action["project_id"], item_kind, action.get("title_zh", action["title"]),
                        action.get("title_en", action["title"]), int(action.get("day_index", 1)),
                        action.get("start_time", ""), action.get("end_time", ""),
                        action.get("origin_tz", ""), action.get("dest_tz", ""), int(action.get("day_offset", 0)),
                        action.get("badge", ""), action.get("meta_zh", ""), action.get("meta_en", ""), who=m["speaker_slug"],
                    )
                else:
                    ref = seed.add_task(db, action["project_id"], action["title"], action["title"], "backlog", "P2", "agent",
                                        m["speaker_slug"])
            db.execute("UPDATE agent_messages SET action_state='applied', applied_task_id=? WHERE id=?", (ref, message_id))
            state_name = "applied"
        else:
            if m["action_state"] != "applied":
                raise HTTPException(409, "nothing to undo")
            table = {"create_block": "schedule_blocks", "create_trip_item": "trip_items", "create_booking": "trip_items", "create_task": "tasks"}[kind]
            db.execute(f"DELETE FROM {table} WHERE id=?", (m["applied_task_id"],))  # table name from a closed map
            db.execute("UPDATE agent_messages SET action_state='undone', applied_task_id=NULL WHERE id=?", (message_id,))
            state_name = "undone"
    bump()
    return {"action_state": state_name}


# ---- live sync ----
@app.get("/api/events/stream")
async def events(request: Request, ctx=Depends(auth)):
    async def gen():
        last = -1
        last_bundle = -1
        while not await request.is_disconnected():
            index = config.WEB_DIST / "index.html"
            bundle = index.stat().st_mtime_ns if index.is_file() else 0
            if _revision["n"] != last or bundle != last_bundle:
                last = _revision["n"]
                last_bundle = bundle
                yield f"data: {json.dumps({'revision': last, 'bundle': bundle})}\n\n"
            else:
                yield ": ping\n\n"
            await asyncio.sleep(2)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


# ---- SPA ----
if (config.WEB_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=config.WEB_DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "not found")
    target = (config.WEB_DIST / path).resolve()
    if path and target.is_file() and config.WEB_DIST.resolve() in target.parents:
        return FileResponse(target)
    index = config.WEB_DIST / "index.html"
    if index.is_file():
        return FileResponse(index)
    return JSONResponse({"detail": "frontend not built: run `npm run build` in web/"}, status_code=503)
