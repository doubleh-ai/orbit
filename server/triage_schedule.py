"""Resolve a pending calendar proposal without changing it or any other user's calendar."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import google_link, heartbeat, schedule, timezones
from .schedule import valid_window


KINDS = ("schedule_proposal", "meeting_proposal", "delegated_schedule")
_FOCUS_FIELDS = {"date", "start", "end", "timezone", "block_kind", "title_zh", "title_en", "task_id", "project_id"}


def valid_day(value):
    try:
        day = date.fromisoformat(value)
        return day.isoformat() == value and date.min + timedelta(days=2) <= day <= date.max - timedelta(days=2)
    except (TypeError, ValueError):
        return False


def personal_focus(item, payload):
    # Allow only ordinary focus proposals. In particular, a duty belongs to its
    # original day, and a guest's requested time must never be silently changed.
    return (item["kind"] == "schedule_proposal" and item["tier"] == "action"
            and payload.get("block_kind", "focus") == "focus" and payload.keys() <= _FOCUS_FIELDS)


@dataclass(frozen=True)
class Plan:
    original: dict
    duration: int
    zone: str
    kind: str
    project_id: int | None
    duty: bool
    scheduled_block: dict | None


def resolve(db, user, item, payload, now) -> Plan | None:
    """Check identity and task scope first, even when the original slot is already past."""
    uid, pid = user["id"], item["project_id"]
    kind = payload.get("block_kind", "focus" if item["kind"] == "schedule_proposal" else "meeting")
    duty = "duty_key" in payload
    zone = payload.get("timezone", user["home_timezone"])
    start, end = payload.get("start"), payload.get("end")
    if (not timezones.valid_tz(zone) or kind not in ("focus", "meeting")
            or not all(isinstance(v, str) and len(v) == 5 and schedule._HHMM_RE.fullmatch(v) for v in (start, end))
            or start >= end or not all(isinstance(payload.get(k), str) and payload[k].strip()
                                       for k in ("title_zh", "title_en"))):
        return None
    day = payload.get("date")
    if day in (None, ""):
        # Legacy "today" cards refer to the day they were generated, even after snoozing.
        try:
            day = datetime.fromtimestamp(item["created_at"], ZoneInfo(zone)).date().isoformat()
        except (OSError, OverflowError, TypeError, ValueError):
            return None
    if not valid_day(day) or payload.get("project_id", pid) != pid:
        return None
    if pid is not None and kind == "focus" and not db.execute(
        "SELECT 1 FROM project_members WHERE project_id=? AND user_id=? AND role IN ('owner','editor')",
        (pid, uid),
    ).fetchone():
        return None
    scheduled = None
    tid = payload.get("task_id")
    if tid is not None:
        if type(tid) is not int or not 0 < tid < 2**63:
            return None
        task = db.execute(
            "SELECT t.* FROM tasks t LEFT JOIN project_members m ON m.project_id=t.project_id AND m.user_id=? "
            "WHERE t.id=? AND t.status!='done' AND (m.role IN ('owner','editor') "
            "OR (t.project_id IS NULL AND t.owner_id=?))",
            (uid, tid, uid),
        ).fetchone()
        if not task or (pid is not None and pid != task["project_id"]):
            return None
        assigned = task["assignee"] in ("", user["username"]) or (
            task["assignee_kind"] == "cowork" and user["username"] in task["assignee"].split()
        )
        if kind == "focus" and (task["assignee_kind"] == "agent" or not assigned):
            return None
        pid = task["project_id"]
        today = now.date().isoformat()
        scheduled = db.execute(
            "SELECT id,date FROM schedule_blocks WHERE user_id=? AND task_id=? AND track='human' "
            "AND (date>? OR (date=? AND end_time>?) OR (? AND date=?)) "
            "ORDER BY date,start_time,id LIMIT 1",
            (uid, tid, today, today, now.strftime("%H:%M"), duty, day),
        ).fetchone()
    return Plan({"date": day, "start": start, "end": end}, schedule.minutes(end) - schedule.minutes(start),
                zone, kind, pid, duty, dict(scheduled) if scheduled else None)


def window_problem(db, user, day, start, end):
    """Check wall time and only this session's authorized free/busy windows."""
    zone = user["home_timezone"]
    if not valid_window(date.fromisoformat(day), start, end, zone):
        return "unavailable"
    occupied, unchecked = google_link.private_minutes(db, user["id"], day, zone)
    lo, hi = schedule.minutes(start), schedule.minutes(end)
    if any(schedule.overlaps(lo, hi, a, b) for a, b in occupied):
        return "occupied"
    if any(schedule.overlaps(lo, hi, a, b) for a, b in unchecked):
        return "unchecked"
    return None


def problem(db, user, plan, now, replacement=None):
    uid, zone = user["id"], user["home_timezone"]
    slot = replacement or plan.original
    day, start, end = slot["date"], slot["start"], slot["end"]
    if slot.get("timezone", plan.zone) != zone:
        return "unavailable"
    if not plan.duty and (day < now.date().isoformat() or
                          (day == now.date().isoformat() and start <= now.strftime("%H:%M"))):
        return "past"
    if conflict := window_problem(db, user, day, start, end):
        return conflict
    if plan.duty:
        if not heartbeat.duty_slot_available(db, user, day, start, end, local_now=now, project_id=plan.project_id):
            return "unavailable"
        return None
    return schedule.placement_error(db, uid, day, start, end, project_id=plan.project_id,
                                    local_now=now, focus=plan.kind == "focus")


def alternatives(db, user, plan, now, requested=None):
    uid, limit = user["id"], user["daily_capacity_hours"]
    first = date.fromisoformat(requested) if requested else max(now.date(), date.fromisoformat(plan.original["date"]))
    slots, reasons, check_days = [], set(), []
    for offset in range(1 if requested else 3):
        day = first + timedelta(days=offset)
        key = day.isoformat()
        if day < now.date():
            reasons.add("past")
            continue
        if not valid_day(key):
            break
        windows = schedule.upcoming_slots(db, uid, key, plan.duration, capacity=limit, local_now=now,
                                          project_id=plan.project_id, private_calendar=True)
        choices = []
        for window in windows:
            choice = {"date": key, **window}
            if choice != plan.original:
                choices.append(choice)
                if not requested and len(choices) == 3:
                    break
        if not choices:
            full = round(schedule.planned_hours(db, uid, key) * 60) + plan.duration > round(limit * 60)
            if not full and schedule.unchecked_window(db, uid, key, "09:00", "20:30", user["home_timezone"]):
                check_days.append(key)
            reasons.add("capacity" if full else "occupied")
        slots.extend(choices)
    if not slots and check_days:
        return {"slots": [], "reason": "unchecked", "check_day": check_days[0]}
    reason = next(iter(reasons)) if len(reasons) == 1 else "unavailable"
    return {"slots": slots, **({"reason": reason} if not slots else {})}
