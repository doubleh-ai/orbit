"""Private trip watches, local connection plans, and replayable decisions."""

import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, Field

from . import schedule, seed, timezones, travel, trip_changes, trip_status
from .db import get_db
from .travel import FLIGHT_HINT

CHECK_SECONDS = 300
ESTIMATE_MAX_AGE = 12 * 3600
LIVE = ("active", "paused")
SCHEMA = """
CREATE TABLE IF NOT EXISTS trip_watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    traveler TEXT NOT NULL,
    arrival_item_id INTEGER NOT NULL,
    connection_item_id INTEGER,
    buffer_min INTEGER NOT NULL,
    until_at INTEGER NOT NULL,
    pause_until INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    version INTEGER NOT NULL DEFAULT 1,
    baseline_at INTEGER NOT NULL,
    baseline_zone TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    checked_at INTEGER,
    report_json TEXT,
    option_json TEXT,
    applied_id TEXT,
    signal TEXT,
    notice_id INTEGER REFERENCES triage_items(id) ON DELETE SET NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS trip_watches_live_leg
    ON trip_watches(user_id,project_id,arrival_item_id) WHERE status IN ('active','paused');
CREATE INDEX IF NOT EXISTS trip_watches_due ON trip_watches(status,checked_at);
CREATE TABLE IF NOT EXISTS trip_watch_receipts (
    watch_id INTEGER NOT NULL REFERENCES trip_watches(id) ON DELETE CASCADE,
    operation_id TEXT NOT NULL,
    request_version TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY(watch_id,operation_id)
);
CREATE TABLE IF NOT EXISTS trip_watch_signals (
    watch_id INTEGER NOT NULL REFERENCES trip_watches(id) ON DELETE CASCADE,
    signal TEXT NOT NULL,
    PRIMARY KEY(watch_id,signal)
);
"""


class WatchSelection(BaseModel):
    arrival_item_version: str | None = Field(default=None, min_length=64, max_length=64)
    connection_item_id: int | None = Field(default=None, gt=0)
    connection_item_version: str | None = Field(default=None, min_length=64, max_length=64)


class WatchSetup(WatchSelection):
    arrival_item_id: int = Field(gt=0)
    buffer_min: int = Field(default=50, ge=0, le=720)
    until_local: str = Field(default="", max_length=22)


class WatchSettings(WatchSelection):
    version: int = Field(ge=1)
    buffer_min: int = Field(ge=0, le=720)
    until_local: str = Field(min_length=16, max_length=22)


class WatchUpdate(BaseModel):
    version: int = Field(ge=1)
    source_version: str = Field(min_length=64, max_length=64)
    report_kind: Literal["estimate", "arrived", "clear"]
    arrival_local: str = Field(default="", max_length=22)


class WatchOption(BaseModel):
    version: int = Field(ge=1)
    connection_version: str = Field(min_length=64, max_length=64)
    departure_local: str = Field(max_length=22)
    arrival_local: str = Field(max_length=22)


class WatchControl(BaseModel):
    version: int = Field(ge=1)
    action: Literal["pause", "resume", "stop"]
    pause_local: str = Field(default="", max_length=22)


class WatchDecision(BaseModel):
    version: int = Field(ge=1)
    operation_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    target: str = Field(pattern=r"^[a-f0-9]{32,64}$")


def _now():
    return int(datetime.now(UTC).timestamp())


def _ensure_schema(db):
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='trip_watch_signals'").fetchone():
        for statement in SCHEMA.split(";"):
            if statement.strip():
                db.execute(statement)


def _timestamp(instant):
    return int(instant.timestamp())


def _moment(stamp, zone):
    return {"at": stamp, "zone": zone}


def _local_value(value, zone):
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?:[+-]\d{2}:\d{2})?", value):
            raise ValueError
        if len(value) == 22 and timezones.valid_tz(zone):
            supplied = datetime.fromisoformat(value)
            represented = supplied.astimezone(ZoneInfo(zone))
            if represented.isoformat(timespec="minutes") == value:
                return _timestamp(represented)
            raise ValueError
        day = date.fromisoformat(value[:10])
        instant = trip_status.scheduled_local(day, value[11:], zone)
        if instant and instant.strftime("%Y-%m-%dT%H:%M") == value:
            return _timestamp(instant)
    except (ValueError, OverflowError):
        pass
    raise HTTPException(422, "watch_time")


def _span(start, end, start_zone, end_zone):
    return {"start": _moment(start, start_zone), "end": _moment(end, end_zone)}


def _project(db, uid, pid):
    return db.execute(
        "SELECT p.* FROM projects p JOIN project_members m ON m.project_id=p.id "
        "WHERE p.id=? AND m.user_id=? AND p.domain='trip'", (pid, uid),
    ).fetchone()


def _row(db, uid, pid, wid):
    row = db.execute(
        "SELECT * FROM trip_watches WHERE id=? AND user_id=? AND project_id=?", (wid, uid, pid),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "watch_missing")
    return row


def _items(db, project, traveler):
    return [row for row in db.execute(
        "SELECT * FROM trip_items WHERE project_id=? AND kind IN ('transit','activity') AND day_index>0",
        (project["id"],),
    ) if travel.item_applies_to_traveler(dict(row), traveler)]


def _times(project, item):
    start_zone = end_zone = item["dest_tz"] or project["timezone"]
    if item["kind"] == "transit":
        title = f"{item['title_zh']} {item['title_en']}"
        if not trip_status.GROUND_TRANSIT.search(title):
            depart, arrive = trip_status.scheduled_transit(project, item)
            if (depart or arrive or item["origin_tz"] or item["dest_tz"] or FLIGHT_HINT.search(title)
                    or travel.is_flight_estimate(item["code_badge"])):
                return depart, arrive
        # An explicitly ground service is not an inferred airport leg.
        start_zone = item["origin_tz"] or project["timezone"]
    try:
        day = date.fromisoformat(project["start_date"]) + timedelta(days=item["day_index"] - 1)
        end_day = day + timedelta(days=item["day_offset"])
    except (ValueError, OverflowError):
        return None, None
    start = trip_status.scheduled_local(day, item["start_time"], start_zone)
    end = trip_status.scheduled_local(end_day, item["end_time"], end_zone)
    return start, end if start and end and _timestamp(end) > _timestamp(start) else None


def _leg(project, item):
    if item is None or item["kind"] != "transit":
        return None
    depart, arrive = _times(project, item)
    if not arrive or not depart or _timestamp(arrive) <= _timestamp(depart):
        return None
    return {
        "id": item["id"], "version": trip_changes.transit_version(item, project),
        "title": {"zh": item["title_zh"], "en": item["title_en"]},
        "basis": "estimate" if travel.is_flight_estimate(item["code_badge"]) else "itinerary",
        **_span(_timestamp(depart), _timestamp(arrive), depart.tzinfo.key, arrive.tzinfo.key),
    }


def _trip_end(project):
    try:
        last = date.fromisoformat(project["end_date"] or project["start_date"])
        tz = project["timezone"]
        if not timezones.valid_tz(tz):
            return None
        return _timestamp(datetime.combine(last + timedelta(days=1), datetime.min.time(), ZoneInfo(tz)))
    except (ValueError, OverflowError):
        return None


def _receipt(db, wid, operation_id):
    if not operation_id:
        return None
    return db.execute(
        "SELECT * FROM trip_watch_receipts WHERE watch_id=? AND operation_id=?", (wid, operation_id),
    ).fetchone()


def _receipt_result(record):
    # Decisions survive grant expiry. Pre-upgrade rows (including imports) may
    # still contain the original session's temporary availability check.
    result = json.loads(record["result_json"])
    if isinstance(result.get("conflict"), dict):
        result["conflict"].pop("google", None)
    return result


def _applied(db, row):
    record = _receipt(db, row["id"], row["applied_id"])
    return _receipt_result(record) if record else None


def _google_busy(db, uid, start, end):
    try:
        from .google_link import cached_busy
    except ModuleNotFoundError as error:
        if error.name == f"{__package__}.google_link":
            return None
        raise
    return cached_busy(db, uid, start, end)


def _collisions(db, user, project, items, start, end, excluded):
    """Summarize only overlapping occupied minutes. Never return event details."""
    home = user["home_timezone"]
    if not timezones.valid_tz(home):
        return {"local_min": 0, "local_known": False, "google": _google_busy(db, user["id"], start, end)}
    zone = ZoneInfo(home)
    first = datetime.fromtimestamp(start, zone).date().isoformat()
    last = datetime.fromtimestamp(end, zone).date().isoformat()
    periods = []
    known = True

    def add(a, b):
        if a and b:
            lo, hi = max(start, _timestamp(a)), min(end, _timestamp(b))
            if lo < hi:
                periods.append((lo, hi))

    for block in db.execute(
        "SELECT date,start_time,end_time FROM schedule_blocks "
        "WHERE user_id=? AND track='human' AND date BETWEEN ? AND ?",
        (user["id"], first, last),
    ):
        day = date.fromisoformat(block["date"])
        a = trip_status.scheduled_local(day, block["start_time"], home)
        b = schedule.block_end(day, block["end_time"], home)
        known = known and a is not None and b is not None
        add(a, b)
    for item in items:
        if item["id"] not in excluded:
            add(*_times(project, item))
    seconds = 0
    through = start
    for a, b in sorted(periods):
        seconds += max(0, b - max(a, through))
        through = max(through, b)
    return {"local_min": (seconds + 59) // 60, "local_known": known,
            "google": _google_busy(db, user["id"], start, end)}


def assistant_connections(db, user, project_id):
    """Use the same live calculation as Trips, never another traveler's private plan."""
    project = _project(db, user["id"], project_id)
    if not project or project["status"].lower() in trip_status.INACTIVE_STATUSES:
        return []

    def local(moment):
        return datetime.fromtimestamp(moment["at"], ZoneInfo(moment["zone"])).isoformat(timespec="minutes")

    now = _now()
    watches = db.execute(
        "SELECT * FROM trip_watches WHERE user_id=? AND project_id=? AND status IN ('active','paused') "
        "AND connection_item_id IS NOT NULL AND until_at>? ORDER BY baseline_at,id LIMIT 6",
        (user["id"], project_id, now),
    )
    rows = []
    for watch in watches:
        view = _snapshot(db, user, project, watch, now, timing_only=True)
        if view["status"] not in LIVE or not view["connection"] or not view["arrival"]:
            continue
        applied = view["applied"]
        personal = bool(applied and not applied["source_changed"])
        departure = (applied["after"] if personal else view["connection"])["start"]
        report = view["report"]
        rows.append({
            "arrival_item_id": view["arrival_item_id"], "connection_item_id": view["connection_item_id"],
            "arrival": local(view["effective"]), "ready": local(view["ready"]), "departure": local(departure),
            "buffer_min": view["buffer_min"], "gap_after_buffer_min": view["connection_gap_min"],
            "state": view["connection_state"], "watch_status": view["status"],
            "arrival_basis": report["kind"] if report and report["freshness"] == "current" else view["arrival"]["basis"],
            "departure_basis": "personal_plan" if personal else view["connection"]["basis"],
            "previous_plan_changed": bool(applied and applied["source_changed"]),
        })
    return rows


def rebooking_warning(db, uid, action, revision, *, pending):
    """Compute a private warning at read time, without saving a forecast in the chat."""
    pid, item_id = action.get("trip_id"), action.get("item_id")
    watch = db.execute(
        "SELECT * FROM trip_watches WHERE user_id=? AND project_id=? AND arrival_item_id=? "
        "AND status='active' AND connection_item_id IS NOT NULL", (uid, pid, item_id),
    ).fetchone()
    if not watch:
        return None
    project = _project(db, uid, pid)
    user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not project or not user:
        return None
    view = _snapshot(db, user, project, watch, _now(), timing_only=True)
    if (view["status"] != "active" or not view["connection"] or not view["arrival"]
            or view["arrival"]["version"] != revision):
        return None
    if pending:
        # Do not project a personal alternative or a live report onto a new ticket.
        preview = action["_leg_preview"]
        if (not preview.get("arrival_date") or view["applied"] or view["report"]
                or not travel.item_applies_to_traveler(action, watch["traveler"])):
            return None
        landing = trip_status.scheduled_local(
            date.fromisoformat(preview["arrival_date"]), preview["end"], preview["dest_tz"],
        )
        if not landing:
            return None
        gap = (view["connection"]["start"]["at"] - _timestamp(landing)) // 60 - view["buffer_min"]
    elif view["connection_state"] == "missed":
        gap = view["connection_gap_min"]
    else:
        return None
    if gap >= 0:
        return None
    leg = db.execute("SELECT code_badge FROM trip_items WHERE id=? AND project_id=?",
                     (watch["connection_item_id"], pid)).fetchone()
    badge = leg["code_badge"] if leg and not view["applied"] else ""
    return {"short_min": -gap, "buffer_min": view["buffer_min"], "badge": badge}


def _snapshot(db, user, project, row, now, *, timing_only=False):
    trip_end = _trip_end(project)
    deadline = min(row["until_at"], trip_end) if trip_end is not None else row["until_at"]
    status = row["status"]
    active_trip = project["status"].lower() not in trip_status.INACTIVE_STATUSES
    applies = row["traveler"] == travel.normalize_traveler_id(user["username"])
    items = _items(db, project, row["traveler"]) if applies else []
    by_id = {item["id"]: item for item in items}
    arrival = _leg(project, by_id.get(row["arrival_item_id"]))
    connection = _leg(project, by_id.get(row["connection_item_id"]))
    if status in LIVE:
        if not active_trip or not applies or row["arrival_item_id"] not in by_id:
            status = "unavailable"
        elif deadline <= now:
            status = "ended"
        elif status == "paused" and row["pause_until"] <= now:
            status = "active"
    result = {
        "id": row["id"], "version": row["version"], "status": status, "traveler": row["traveler"],
        "buffer_min": row["buffer_min"], "until_at": row["until_at"], "deadline_at": deadline,
        "pause_until": row["pause_until"] if status == "paused" else None, "checked_at": row["checked_at"],
        "baseline": _moment(row["baseline_at"], row["baseline_zone"]), "baseline_captured_at": row["created_at"],
        "arrival_item_id": row["arrival_item_id"], "connection_item_id": row["connection_item_id"],
        "arrival": arrival, "connection": connection, "report": None, "arrival_delta": None,
        "effective": None, "ready": None, "connection_gap_min": None, "connection_state": "unknown",
        "option": None, "proposal": None, "existing_conflict": None, "applied": _applied(db, row),
    }
    applied = result["applied"]
    if applied:
        applied["source_changed"] = (
            not active_trip or not arrival or not connection or applied["connection_item_id"] != connection["id"]
            or not trip_changes.matches_transit_version(applied.get("arrival_version"), by_id[arrival["id"]], project)
            or not trip_changes.matches_transit_version(applied["connection_version"], by_id[connection["id"]], project)
        )
    if not arrival:
        return result
    effective = arrival["end"]
    if row["report_json"]:
        report = json.loads(row["report_json"])
        if not trip_changes.matches_transit_version(report["source_version"], by_id[arrival["id"]], project):
            report["freshness"] = "changed"
        elif report["kind"] == "estimate" and now >= min(
            report["recorded_at"] + ESTIMATE_MAX_AGE, report["time"]["at"] + 3600,
        ):
            report["freshness"] = "old"
        else:
            report["freshness"] = "current"
            effective = report["time"]
        result["report"] = report
    ready = effective["at"] + row["buffer_min"] * 60
    result.update(effective=effective, ready=_moment(ready, effective["zone"]),
                  arrival_delta=(effective["at"] - row["baseline_at"]) // 60)
    if not connection:
        return result
    current = applied["after"] if applied and not applied["source_changed"] else connection
    gap = (current["start"]["at"] - ready) // 60
    result.update(connection_gap_min=gap, connection_state="missed" if gap < 0 else "reachable")
    if result["report"] and result["report"]["freshness"] != "current":
        result["connection_state"] = "uncertain"
    elif gap >= 0 and current["start"]["at"] <= now:
        result["connection_state"] = "departed"
    if timing_only:
        return result
    excluded = {arrival["id"], connection["id"]}
    if status == "active":
        result["existing_conflict"] = _collisions(
            db, user, project, items, current["start"]["at"], current["end"]["at"], excluded,
        )
    if not row["option_json"]:
        return result
    option = json.loads(row["option_json"])
    result["option"] = option
    if not trip_changes.matches_transit_version(option["connection_version"], by_id[connection["id"]], project):
        option["state"] = "changed"
    elif option["start"]["at"] < ready:
        option["state"] = "too_early"
    elif option["start"]["at"] <= now:
        option["state"] = "departed"
    elif trip_end is not None and option["end"]["at"] > trip_end:
        option["state"] = "changed"
    elif result["connection_state"] == "uncertain":
        option["state"] = "uncertain"
    elif result["connection_state"] != "missed":
        option["state"] = "unneeded"
    elif status != "active":
        option["state"] = "inactive"
    elif db.execute(
        "SELECT 1 FROM trip_watches WHERE user_id=? AND project_id=? AND connection_item_id=? "
        "AND id!=? AND applied_id IS NOT NULL AND status!='unavailable'",
        (row["user_id"], row["project_id"], row["connection_item_id"], row["id"]),
    ).fetchone():
        option["state"] = "other_plan"
    else:
        option["state"] = "ready"
        collision = _collisions(db, user, project, items, option["start"]["at"], option["end"]["at"], excluded)
        # Rechecking an unchanged grant keeps the proposal valid. Replacing
        # or resuming a grant requires review even if both answers match.
        from .google_link import busy_revision
        result["proposal"] = {
            "version": trip_changes.version(
                row["id"], row["version"], arrival["version"], connection["version"],
                current, effective, option, result["existing_conflict"], collision, deadline,
                busy_revision(db, user["id"]),
            ),
            "expires_at": min(deadline, option["start"]["at"]),
            "before": {"start": current["start"], "end": current["end"]},
            "after": {"start": option["start"], "end": option["end"]},
            "departure_delta": (option["start"]["at"] - current["start"]["at"]) // 60,
            "arrival_delta": (option["end"]["at"] - current["end"]["at"]) // 60,
            "conflict": collision,
        }
    return result


def _suspend_notice(db, row):
    # A temporary loss of evidence must not be treated as the user's decision.
    # Keep the original card and any snooze deadline, out of the wake-up queue.
    if not row["notice_id"]:
        return False
    return bool(db.execute(
        """UPDATE triage_items SET
           payload_json=json_set(payload_json,'$.watch_hold',json_object(
             'status',status,'wake_at',wake_at,'focus_after',focus_after,'missed',missed)),
           status='dismissed',wake_at=NULL,focus_after=NULL,missed=0
           WHERE id=? AND user_id=? AND kind='trip_watch' AND status IN ('pending','snoozed')""",
        (row["notice_id"], row["user_id"]),
    ).rowcount)


def _resume_notice(db, row):
    return bool(db.execute(
        """UPDATE triage_items SET
           status=json_extract(payload_json,'$.watch_hold.status'),
           wake_at=json_extract(payload_json,'$.watch_hold.wake_at'),
           focus_after=json_extract(payload_json,'$.watch_hold.focus_after'),
           missed=json_extract(payload_json,'$.watch_hold.missed'),
           payload_json=json_remove(payload_json,'$.watch_hold')
           WHERE id=? AND user_id=? AND kind='trip_watch' AND status='dismissed'
           AND json_extract(payload_json,'$.watch_hold.status') IN ('pending','snoozed')""",
        (row["notice_id"], row["user_id"]),
    ).rowcount)


def _risk_signal(view):
    return trip_changes.version(
        view["connection_item_id"], view["effective"]["at"], view["connection_gap_min"],
    )


def restorable_notice(db, uid, notice_id):
    """A dismissed card in Trash cannot outlive the connection that produced it."""
    row = db.execute(
        "SELECT * FROM trip_watches WHERE user_id=? AND notice_id=? AND status='active'", (uid, notice_id),
    ).fetchone()
    if not row:
        return False
    project = _project(db, uid, row["project_id"])
    user = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not project or not user:
        return False
    view = _snapshot(db, user, project, row, _now(), timing_only=True)
    return (view["status"] == "active" and view["connection_state"] == "missed"
            and row["signal"] == _risk_signal(view))


def _dismiss_notice(db, row):
    if row["notice_id"]:
        return bool(db.execute(
            "UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
            "WHERE id=? AND status IN ('pending','snoozed')",
            (row["notice_id"],),
        ).rowcount)
    return False


def _check(db, user, project, row, now, *, alert):
    if project is None:
        _dismiss_notice(db, row)
        db.execute("UPDATE trip_watches SET status='unavailable', version=version+1, option_json=NULL, notice_id=NULL "
                   "WHERE id=?", (row["id"],))
        return True
    view = _snapshot(db, user, project, row, now)
    status = view["status"]
    if status == "paused":
        return _suspend_notice(db, row)
    if status != "active":
        dismissed = _dismiss_notice(db, row)
        if status != row["status"]:
            db.execute("UPDATE trip_watches SET status=?, pause_until=NULL, option_json=NULL, "
                       "notice_id=NULL, version=version+1 WHERE id=?", (status, row["id"]))
            return True
        return dismissed
    notice = row["notice_id"]
    signal = row["signal"]
    changed = status != row["status"]
    if view["connection_state"] == "missed":
        # Use material timing, independent of polling/check timestamps or repeated identical reports.
        change = _risk_signal(view)
        if alert and signal != change:
            is_new = db.execute("INSERT OR IGNORE INTO trip_watch_signals VALUES(?,?)", (row["id"], change)).rowcount
            # A repeated estimate must not remove the only notice while the risk is still live.
            if is_new:
                _dismiss_notice(db, row)
                notice = seed.add_triage(
                    db, row["user_id"], "briefing", "roam", "trip_watch",
                    "接驳时间不足", "Connection needs review",
                    ["到达时间和预留缓冲影响原接驳。到行程的接驳跟踪查看。"],
                    ["Arrival timing and your buffer affect the connection. Review the impact in the trip watch."],
                    payload={"watch_id": row["id"]}, pid=row["project_id"],
                )
                changed = True
            signal = change
        if notice and notice == row["notice_id"] and signal == change:
            changed = _resume_notice(db, row) or changed
    elif view["connection_state"] == "uncertain":
        changed = _suspend_notice(db, row) or changed
    else:
        changed = _dismiss_notice(db, row) or changed
        notice = None
        # Deduplicate within one delay. A verified recovery ends it, so a new delay can alert again.
        if signal and view["connection_state"] == "reachable":
            db.execute("DELETE FROM trip_watch_signals WHERE watch_id=?", (row["id"],))
            signal = None
    db.execute(
        "UPDATE trip_watches SET checked_at=?, status=?, pause_until=NULL, signal=?, notice_id=?, "
        "version=version+? WHERE id=?",
        (now, status, signal, notice, int(row["status"] != status), row["id"]),
    )
    return changed


def refresh_leg(db, pid, item_id):
    """A booking edit can invalidate a live connection before its next periodic check."""
    rows = db.execute(
        "SELECT * FROM trip_watches WHERE project_id=? AND status IN ('active','paused') "
        "AND (arrival_item_id=? OR connection_item_id=?)",
        (pid, item_id, item_id),
    ).fetchall()
    _check_rows(db, rows, _now())


def tick(db) -> bool:
    """Run once per heartbeat. Return whether visible status or notices changed."""
    now = _now()
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    _ensure_schema(db)
    rows = db.execute(
        "SELECT w.* FROM trip_watches w JOIN users u ON u.id=w.user_id WHERE "
        "(w.status='active' AND (w.checked_at IS NULL OR w.checked_at<=? OR w.until_at<=?)) OR "
        "w.status='paused' OR "
        "(w.status IN ('active','paused') AND (u.is_active=0 OR NOT EXISTS "
        "(SELECT 1 FROM project_members m WHERE m.project_id=w.project_id AND m.user_id=w.user_id) OR EXISTS "
        "(SELECT 1 FROM projects p WHERE p.id=w.project_id AND lower(p.status) IN "
        "('completed','archived','cancelled','canceled')))) ORDER BY w.checked_at, w.id",
        (now - CHECK_SECONDS, now),
    ).fetchall()
    return _check_rows(db, rows, now)


def _check_rows(db, rows, now):
    changed = False
    for row in rows:
        user = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (row["user_id"],)).fetchone()
        project = _project(db, row["user_id"], row["project_id"]) if user else None
        changed = _check(db, user, project, row, now, alert=True) or changed
    return changed


def _expect(row, version):
    if row["version"] != version:
        raise HTTPException(409, "watch_stale")


def _reviewed_items(db, project, traveler, arrival_id, body: WatchSelection):
    # The picker reads /api/state revisions. A peer can edit either leg without
    # changing the private watch, including a connection not yet attached to it.
    items = {item["id"]: item for item in _items(db, project, traveler)}
    for item_id, version in ((arrival_id, body.arrival_item_version),
                             (body.connection_item_id, body.connection_item_version)):
        if version is not None and (item_id not in items or trip_changes.item_version(items[item_id], project) != version):
            raise HTTPException(409, "watch_stale")
    return items


def _settings(project, items, arrival, connection_id, until_local, home, now):
    connection = _leg(project, items.get(connection_id))
    if connection_id is not None and (
        not connection or connection["id"] == arrival["id"]
        or connection["start"]["at"] < arrival["start"]["at"]
    ):
        raise HTTPException(422, "watch_connection")
    latest = _trip_end(project)
    until = _local_value(until_local, home) if until_local else latest
    if until is None or until <= now:
        raise HTTPException(422, "watch_until")
    if latest is not None and until > latest:
        raise HTTPException(422, "watch_until")
    return until


def _mutable(db, user, project, row, version, now, *, paused=True):
    _expect(row, version)
    view = _snapshot(db, user, project, row, now)
    if view["status"] != "active" and not (paused and view["status"] == "paused"):
        raise HTTPException(409, "watch_inactive")
    return view


def _decide(db, user, project, row, body, kind, now):
    request_version = trip_changes.version(kind, body.version, body.target)
    existing = _receipt(db, row["id"], body.operation_id)
    if existing:
        if existing["request_version"] != request_version:
            raise HTTPException(409, "watch_operation")
        return _receipt_result(existing)
    if kind == "apply":
        view = _mutable(db, user, project, row, body.version, now, paused=False)
        proposal = view["proposal"]
        if not proposal or proposal["version"] != body.target or proposal["expires_at"] <= now:
            raise HTTPException(409, "watch_stale")
        result = {
            "id": body.operation_id, "kind": kind, "at": now, "watch_version": row["version"] + 1,
            "connection_item_id": view["connection"]["id"], "connection_version": view["connection"]["version"],
            "before": proposal["before"], "after": proposal["after"], "previous_id": row["applied_id"],
            "proposal_version": body.target, "arrival_version": view["arrival"]["version"],
            "conflict": {k: proposal["conflict"][k] for k in ("local_min", "local_known")},
        }
        applied_id = body.operation_id
    else:
        _expect(row, body.version)
        if row["applied_id"] != body.target:
            raise HTTPException(409, "watch_stale")
        applied = _applied(db, row)
        result = {"id": body.operation_id, "kind": kind, "at": now, "watch_version": row["version"] + 1,
                  "reversed": applied["id"], "before": applied["after"], "after": applied["before"]}
        applied_id = applied["previous_id"]
    db.execute("INSERT INTO trip_watch_receipts VALUES(?,?,?,?)",
               (row["id"], body.operation_id, request_version, json.dumps(result)))
    if kind == "apply":
        _dismiss_notice(db, row)
    db.execute("UPDATE trip_watches SET applied_id=?, version=version+1, option_json=NULL, notice_id=? WHERE id=?",
               (applied_id, None if kind == "apply" else row["notice_id"], row["id"]))
    return result


def install(app, auth):
    """Register routes and their schema guard before the frontend fallback."""
    base = "/api/trips/{project_id}/watches"

    def project_for(db, user, project_id):
        project = _project(db, user["id"], project_id)
        if project is None:
            raise HTTPException(404, "watch_missing")
        _ensure_schema(db)
        return project

    @app.get(base)
    def list_watches(project_id: int, response: Response, ctx=Depends(auth)):
        response.headers["Cache-Control"] = "no-store"
        user, now = ctx["user"], _now()
        with get_db() as db:
            db.execute("BEGIN")
            project = project_for(db, user, project_id)
            rows = db.execute(
                "SELECT * FROM trip_watches WHERE user_id=? AND project_id=? ORDER BY id DESC",
                (user["id"], project_id),
            ).fetchall()
            snapshots = [_snapshot(db, user, project, row, now) for row in rows]
            # Completed decisions remain available after the watch stops, including after reconnecting.
            for view in snapshots:
                view["last_receipt"] = None
                record = db.execute(
                    "SELECT result_json FROM trip_watch_receipts WHERE watch_id=? ORDER BY rowid DESC LIMIT 1",
                    (view["id"],),
                ).fetchone()
                if record:
                    view["last_receipt"] = _receipt_result(record)
            return {"watches": snapshots, "trip_end": _trip_end(project), "check_seconds": CHECK_SECONDS}

    @app.post(base, status_code=201)
    def create_watch(project_id: int, body: WatchSetup, ctx=Depends(auth)):
        user, now = ctx["user"], _now()
        traveler = travel.normalize_traveler_id(user["username"])
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            project = project_for(db, user, project_id)
            if project["status"].lower() in trip_status.INACTIVE_STATUSES:
                raise HTTPException(409, "watch_inactive")
            items = _reviewed_items(db, project, traveler, body.arrival_item_id, body)
            arrival = _leg(project, items.get(body.arrival_item_id))
            if not arrival:
                raise HTTPException(422, "watch_arrival")
            until = _settings(project, items, arrival, body.connection_item_id, body.until_local,
                              user["home_timezone"], now)
            existing = db.execute(
                "SELECT * FROM trip_watches WHERE user_id=? AND project_id=? AND arrival_item_id=? "
                "AND status IN ('active','paused')", (user["id"], project_id, arrival["id"]),
            ).fetchone()
            if existing and _snapshot(db, user, project, existing, now)["status"] in LIVE:
                raise HTTPException(409, "watch_exists")
            if existing:
                _check(db, user, project, existing, now, alert=False)
            wid = db.execute(
                "INSERT INTO trip_watches(user_id,project_id,traveler,arrival_item_id,connection_item_id,"
                "buffer_min,until_at,baseline_at,baseline_zone,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (user["id"], project_id, traveler, arrival["id"], body.connection_item_id, body.buffer_min,
                 until, arrival["end"]["at"], arrival["end"]["zone"], now),
            ).lastrowid
            _check(db, user, project, _row(db, user["id"], project_id, wid), now, alert=False)
            return {"id": wid}

    def edit(project_id, watch_id, ctx, body, change):
        user, now = ctx["user"], _now()
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            project = project_for(db, user, project_id)
            row = _row(db, user["id"], project_id, watch_id)
            view = _mutable(db, user, project, row, body.version, now)
            change(db, user, project, row, view, body, now)
            _check(db, user, project, _row(db, user["id"], project_id, watch_id), now, alert=False)
            return {"id": watch_id}

    @app.patch(base + "/{watch_id}")
    def edit_settings(project_id: int, watch_id: int, body: WatchSettings, ctx=Depends(auth)):
        def change(db, user, project, row, view, body, now):
            items = _reviewed_items(db, project, row["traveler"], row["arrival_item_id"], body)
            if not view["arrival"]:
                raise HTTPException(422, "watch_arrival")
            if row["applied_id"] and body.connection_item_id != row["connection_item_id"]:
                raise HTTPException(409, "watch_undo_first")
            until = _settings(project, items, view["arrival"], body.connection_item_id, body.until_local,
                              user["home_timezone"], now)
            option = row["option_json"] if body.connection_item_id == row["connection_item_id"] else None
            db.execute("UPDATE trip_watches SET connection_item_id=?, buffer_min=?, until_at=?, option_json=?, "
                       "version=version+1 WHERE id=?", (body.connection_item_id, body.buffer_min, until, option, watch_id))

        return edit(project_id, watch_id, ctx, body, change)

    @app.put(base + "/{watch_id}/arrival")
    def report_arrival(project_id: int, watch_id: int, body: WatchUpdate, ctx=Depends(auth)):
        def change(db, user, project, row, view, body, now):
            arrival = view["arrival"]
            if not arrival or body.source_version != arrival["version"]:
                raise HTTPException(409, "watch_stale")
            report = None
            if body.report_kind != "clear":
                at = _local_value(body.arrival_local, arrival["end"]["zone"])
                if at < arrival["start"]["at"] or (body.report_kind == "arrived" and at > now):
                    raise HTTPException(422, "watch_report")
                report = json.dumps({"kind": body.report_kind, "time": _moment(at, arrival["end"]["zone"]),
                                     "recorded_at": now, "source_version": arrival["version"]})
            db.execute("UPDATE trip_watches SET report_json=?, version=version+1 WHERE id=?", (report, watch_id))

        return edit(project_id, watch_id, ctx, body, change)

    @app.put(base + "/{watch_id}/option")
    def set_option(project_id: int, watch_id: int, body: WatchOption, ctx=Depends(auth)):
        def change(db, user, project, row, view, body, now):
            connection = view["connection"]
            if not connection or body.connection_version != connection["version"]:
                raise HTTPException(409, "watch_stale")
            departure_zone, arrival_zone = connection["start"]["zone"], connection["end"]["zone"]
            depart = _local_value(body.departure_local, departure_zone)
            arrive = _local_value(body.arrival_local, arrival_zone)
            trip_end = _trip_end(project)
            if not now < depart < arrive or arrive - depart > 48 * 3600 or (trip_end and arrive > trip_end):
                raise HTTPException(422, "watch_option")
            option = {**_span(depart, arrive, departure_zone, arrival_zone),
                      "connection_version": connection["version"], "recorded_at": now}
            db.execute("UPDATE trip_watches SET option_json=?, version=version+1 WHERE id=?",
                       (json.dumps(option), watch_id))

        return edit(project_id, watch_id, ctx, body, change)

    @app.post(base + "/{watch_id}/control")
    def control_watch(project_id: int, watch_id: int, body: WatchControl, ctx=Depends(auth)):
        def change(db, user, project, row, view, body, now):
            pause = None
            status = {"pause": "paused", "resume": "active", "stop": "stopped"}[body.action]
            if status == "paused":
                pause = _local_value(body.pause_local, user["home_timezone"])
                if pause <= now:
                    raise HTTPException(422, "watch_time")
            if status == "stopped":
                _dismiss_notice(db, row)
            db.execute(
                "UPDATE trip_watches SET status=?, pause_until=?, notice_id=?, "
                "option_json=CASE WHEN ?='stopped' THEN NULL ELSE option_json END, version=version+1 WHERE id=?",
                (status, pause, None if status == "stopped" else row["notice_id"], status, watch_id),
            )

        return edit(project_id, watch_id, ctx, body, change)

    @app.post(base + "/{watch_id}/{decision}")
    def decide_watch(project_id: int, watch_id: int, decision: Literal["apply", "undo"],
                     body: WatchDecision, ctx=Depends(auth)):
        user, now = ctx["user"], _now()
        with get_db() as db:
            db.execute("BEGIN IMMEDIATE")
            project = project_for(db, user, project_id)
            row = _row(db, user["id"], project_id, watch_id)
            return _decide(db, user, project, row, body, decision, now)
