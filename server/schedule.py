"""Schedule helpers: conflicts, reflow, free slots, inbound/outbound ICS, and trip timezone jumps."""

import hashlib
import hmac
import json
import re
from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import config, google_link, timezones, trip_status


_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def minutes(value: str) -> int:
    h, m = value.split(":")
    return int(h) * 60 + int(m)


def _user_home_tz(db, user_id: int) -> str:
    row = db.execute("SELECT home_timezone FROM users WHERE id=?", (user_id,)).fetchone()
    tz = row["home_timezone"] if row else ""
    return tz if timezones.valid_tz(tz) else "Asia/Shanghai"


def _user_username(db, user_id: int) -> str:
    row = db.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
    return (row["username"] if row else "").strip().lower()


def _row_applies_to_user(row, username_low: str) -> bool:
    if not username_low:
        return True
    keys = row.keys() if hasattr(row, "keys") else ()
    raw = row["travelers_json"] if "travelers_json" in keys else "[]"
    if not raw or raw == "[]":
        return True
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return True
    if not isinstance(parsed, list) or len(parsed) == 0:
        return True
    norm = {str(x or "").strip().lstrip("@").lower() for x in parsed if str(x or "").strip()}
    return not norm or username_low in norm


def trip_day_banners(db, user_id: int, start_iso: str, end_iso: str) -> dict[str, dict]:
    """Return active trip banner metadata keyed by YYYY-MM-DD within [start_iso, end_iso]."""
    req_start = date.fromisoformat(start_iso)
    req_end = date.fromisoformat(end_iso)
    rows = db.execute(
        "SELECT DISTINCT p.* FROM projects p JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND p.domain='trip' AND p.start_date!='' "
        "AND lower(p.status) NOT IN ('cancelled','canceled') ORDER BY p.start_date, p.id",
        (user_id,),
    ).fetchall()
    banners: dict[str, dict] = {}
    username = _user_username(db, user_id)
    home_tz = _user_home_tz(db, user_id)
    for p in rows:
        try:
            trip_start = date.fromisoformat(p["start_date"])
            parsed_end = date.fromisoformat(p["end_date"]) if p["end_date"] else trip_start
        except ValueError:
            continue
        trip_end = max(trip_start, parsed_end)
        if trip_end < req_start or trip_start > req_end:
            continue
        window = trip_status.personal_window(db, p, username, home_tz)
        if window is None:
            continue
        trip_start, trip_end = window.departure.date(), window.last_date
        total_days = (trip_end - trip_start).days + 1
        tz = p["timezone"] if timezones.valid_tz(p["timezone"]) else ""
        city = timezones.city_code(tz) if tz else ""
        cur = max(trip_start, req_start)
        stop = min(trip_end, req_end)
        while cur <= stop:
            iso = cur.isoformat()
            if iso not in banners:
                banners[iso] = {
                    "trip_id": int(p["id"]),
                    "title": {"zh": p["name_zh"], "en": p["name_en"]},
                    "destination": {"zh": p["destination_zh"] or p["name_zh"], "en": p["destination_en"] or p["name_en"]},
                    "day_index": (cur - trip_start).days + 1,
                    "total_days": total_days,
                    "timezone": tz,
                    "city": city,
                }
            cur += timedelta(days=1)
    return banners


def trip_calendar_target(db, user_id: int, item, project) -> dict | None:
    """Locate the first visible segment in the user's calendar, including date-line crossings."""
    if not item["start_time"] or item["kind"] not in ("transit", "activity") or not project["start_date"]:
        return None
    try:
        day = date.fromisoformat(project["start_date"]) + timedelta(days=max(item["day_index"] - 1, 0))
    except (ValueError, OverflowError):
        return None
    first = date.fromordinal(max(1, day.toordinal() - 2))
    last = date.fromordinal(min(date.max.toordinal(), day.toordinal() + 2))
    blocks = trip_schedule_blocks(db, user_id, first.isoformat(), last.isoformat(), item_id=item["id"])
    return {"day": blocks[0]["date"], "block_id": blocks[0]["id"]} if blocks else None


def trip_schedule_blocks(db, user_id: int, start_iso: str, end_iso: str, home_tz: str | None = None,
                         *, item_id: int | None = None) -> list[dict]:
    """Project timed trip transits and activities into home-timezone schedule blocks."""
    htz = home_tz if (home_tz and timezones.valid_tz(home_tz)) else _user_home_tz(db, user_id)
    home_zone = ZoneInfo(htz)
    req_start = date.fromisoformat(start_iso)
    req_end = date.fromisoformat(end_iso)
    rows = db.execute(
        "SELECT t.*, p.start_date, p.timezone AS trip_tz FROM trip_items t "
        "JOIN projects p ON p.id=t.project_id JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND p.domain='trip' AND p.start_date!='' AND t.packing_category='' "
        "AND lower(p.status) NOT IN ('cancelled','canceled') "
        "AND t.kind IN ('transit','activity') AND (? IS NULL OR t.id=?) "
        "ORDER BY p.start_date, t.day_index, t.start_time, t.id",
        (user_id, item_id, item_id),
    ).fetchall()
    uname = _user_username(db, user_id)
    blocks: list[dict] = []
    for r in rows:
        if not _row_applies_to_user(r, uname):
            continue
        m_start = _HHMM_RE.match((r["start_time"] or "").strip())
        if not m_start:
            continue
        try:
            trip_start = date.fromisoformat(r["start_date"])
            item_local_date = trip_start + timedelta(days=max(int(r["day_index"] or 1) - 1, 0))
            offset = int(r["day_offset"] or 0)
        except (ValueError, OverflowError):
            continue
        # A trip can start before the requested week and arrive within it.
        # Leave two extra civil days for the largest IANA zone differences.
        if (req_start - item_local_date).days > max(offset, 0) + 2 or (item_local_date - req_end).days > 2:
            continue
        orig_tz, dest_tz = trip_status.transit_zones(r) if r["kind"] == "transit" else (r["origin_tz"], r["dest_tz"])
        if not timezones.valid_tz(orig_tz):
            orig_tz = r["trip_tz"] if timezones.valid_tz(r["trip_tz"]) else htz
        if not timezones.valid_tz(dest_tz):
            dest_tz = orig_tz
        sh, sm = int(m_start.group(1)), int(m_start.group(2))
        dt_start_local = datetime.combine(item_local_date, time(sh, sm), tzinfo=ZoneInfo(orig_tz))
        m_end = _HHMM_RE.match((r["end_time"] or "").strip())
        arrival = None
        if m_end:
            eh, em = int(m_end.group(1)), int(m_end.group(2))
            try:
                arr_date = item_local_date + timedelta(days=offset)
            except OverflowError:
                arr_date = item_local_date
            dt_end_local = datetime.combine(arr_date, time(eh, em), tzinfo=ZoneInfo(dest_tz))
            if dt_end_local.astimezone(UTC) > dt_start_local.astimezone(UTC):
                arrival = dt_end_local
            else:
                dt_end_local = dt_start_local + timedelta(minutes=60)
        else:
            dt_end_local = dt_start_local + timedelta(minutes=90 if r["kind"] == "transit" else 60)
        dt_start_home = dt_start_local.astimezone(home_zone)
        dt_end_home = dt_end_local.astimezone(home_zone)
        # A clock rollback can put an actual arrival before the start on
        # our single 24-hour wall-clock axis. Keep the elapsed interval visible.
        if dt_end_home <= dt_start_home:
            elapsed = dt_end_local.astimezone(UTC) - dt_start_local.astimezone(UTC)
            dt_end_home = dt_start_home + elapsed
        first = max(req_start, dt_start_home.date())
        last = min(req_end, dt_end_home.date())
        if first > last:
            continue
        if orig_tz != htz or dest_tz != htz:
            oc, dc = timezones.city_code(orig_tz), timezones.city_code(dest_tz)
            local_s = dt_start_local.strftime("%H:%M")
            local_e = dt_end_local.strftime("%H:%M")
            local_hint = f"{local_s} {oc} → {local_e} {dc}" if oc != dc else f"{local_s}–{local_e} {oc}"
        else:
            local_hint = ""
        badge = (r["code_badge"] or "").strip()
        t_zh = f"{badge} · {r['title_zh']}" if badge and badge not in r["title_zh"] else r["title_zh"]
        t_en = f"{badge} · {r['title_en']}" if badge and badge not in r["title_en"] else r["title_en"]
        item = {
            "id": -int(r["id"]),
            "task_id": None,
            "trip_id": int(r["project_id"]),
            "trip_item_id": int(r["id"]),
            "badge": badge,
            "local_hint": local_hint,
            "title": {"zh": t_zh, "en": t_en},
            "track": "human",
            "kind": "trip",
            "source": "trip",
            "agent": "roam",
            "conflict": False,
        }
        if r["kind"] == "transit":
            if trip_status.is_rail(r):
                item["transport_mode"] = "rail"
            # Each date shows the original ticket, including its true duration.
            item["transit"] = {
                "departure": dt_start_local.isoformat(timespec="minutes"),
                "arrival": arrival.isoformat(timespec="minutes") if arrival else None,
            }
        # Busy windows are half-open. Midnight ends the previous day at 24:00
        # without reserving even a minute on the day of arrival. Only the UI
        # should enlarge short segments to provide a minimum click target.
        for index in range((last - first).days + 1):
            day = first + timedelta(days=index)
            start = dt_start_home.strftime("%H:%M") if day == dt_start_home.date() else "00:00"
            end = dt_end_home.strftime("%H:%M") if day == dt_end_home.date() else "24:00"
            if start < end:
                blocks.append({**item, "date": day.isoformat(), "start": start, "end": end,
                               "start_time": start, "end_time": end})
    return blocks


def clock(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def block_row(row) -> dict:
    return {"is_sample": bool(row["is_sample"]) if "is_sample" in row.keys() else False, "id": row["id"], "date": row["date"], "start": row["start_time"], "end": row["end_time"],
            "task_id": row["task_id"], "title": {"zh": row["title_zh"], "en": row["title_en"]},
            "track": row["track"], "kind": row["kind"], "source": row["source"],
            "agent": row["agent_slug"], "conflict": bool(row["conflict"])}


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _covered_minutes(blocks: list[dict]) -> int:
    total, latest_end = 0, 0
    for block in blocks:  # Already sorted by start time.
        start, end = minutes(block["start"]), minutes(block["end"])
        if end > max(start, latest_end):
            total += end - max(start, latest_end)
            latest_end = end
    return total


def week_schedule(db, user_id: int, start: date) -> dict:
    days = [{"date": (start + timedelta(days=i)).isoformat(), "weekday": (start.weekday() + i) % 7, "blocks": [], "trip": None}
            for i in range(7)]
    by_date = {day["date"]: day for day in days}
    start_iso, end_iso = days[0]["date"], days[-1]["date"]
    home_tz = _user_home_tz(db, user_id)
    banners = trip_day_banners(db, user_id, start_iso, end_iso)
    for block in _calendar_rows(db, user_id, start_iso, end_iso, home_tz):
        if block["date"] in by_date:
            by_date[block["date"]]["blocks"].append({**block, "start_time": block["start"], "end_time": block["end"]})
    for t_block in trip_schedule_blocks(db, user_id, start_iso, end_iso, home_tz):
        day = by_date.get(t_block["date"])
        if day is not None:
            day["blocks"].append(t_block)
    for day in days:
        day["blocks"].sort(key=lambda b: (minutes(b["start"]), 0 if b["id"] < 0 else 1, abs(b["id"])))
        day["trip"] = banners.get(day["date"])
        _flag_day(db, user_id, day["date"], home_tz, day["blocks"], private_calendar=True)
        human_blocks = [block for block in day["blocks"] if block["track"] == "human"]
        day["total_busy_min"] = _covered_minutes(human_blocks)
        day["focus_min"] = _covered_minutes([block for block in human_blocks if block["kind"] == "focus"])
    return {"start_date": start_iso, "days": days}


def month_schedule(db, user_id: int, year: int, month: int) -> dict:
    first_day = date(year, month, 1)
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last_day = next_month - timedelta(days=1)
    grid_start = monday(first_day)
    grid_end = monday(last_day) + timedelta(days=6)
    total_days = (grid_end - grid_start).days + 1
    days = [
        {
            "date": (grid_start + timedelta(days=i)).isoformat(),
            "in_month": (grid_start + timedelta(days=i)).month == month,
            "weekday": (grid_start.weekday() + i) % 7,
            "blocks": [],
            "trip": None,
        }
        for i in range(total_days)
    ]
    by_date = {d["date"]: d for d in days}
    start_iso, end_iso = days[0]["date"], days[-1]["date"]
    home_tz = _user_home_tz(db, user_id)
    banners = trip_day_banners(db, user_id, start_iso, end_iso)
    for block in _calendar_rows(db, user_id, start_iso, end_iso, home_tz):
        if block["date"] in by_date:
            by_date[block["date"]]["blocks"].append({**block, "start_time": block["start"], "end_time": block["end"]})
    for t_block in trip_schedule_blocks(db, user_id, start_iso, end_iso, home_tz):
        day = by_date.get(t_block["date"])
        if day is not None:
            day["blocks"].append(t_block)
    for day in days:
        day["blocks"].sort(key=lambda b: (minutes(b["start"]), 0 if b["id"] < 0 else 1, abs(b["id"])))
        day["trip"] = banners.get(day["date"])
        _flag_day(db, user_id, day["date"], home_tz, day["blocks"], private_calendar=True)
        human_blocks = [block for block in day["blocks"] if block["track"] == "human"]
        day["total_busy_min"] = _covered_minutes(human_blocks)
        day["focus_min"] = _covered_minutes([block for block in human_blocks if block["kind"] == "focus"])
        day["conflict_count"] = sum(1 for block in human_blocks if block["conflict"])
    return {"month": f"{year:04d}-{month:02d}", "start_date": start_iso, "end_date": end_iso, "days": days}


def utc_stamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def focus_session_row(row) -> dict:
    session = dict(row)
    for key in ("block_id", "task_id"):
        if session[key] is not None:
            session[key] = int(session[key])
    return session


def focus_timer(db, user_id: int, stamp: int | None = None) -> dict:
    """The revision survives resets. Only the server clock determines billed time."""
    row = db.execute("SELECT * FROM focus_timers WHERE user_id=?", (user_id,)).fetchone()
    result = {"revision": row["revision"] if row else 0, "active": None}
    if row and row["id"]:
        now = stamp if stamp is not None else int(datetime.now(UTC).timestamp() * 1000)
        elapsed = row["elapsed_ms"]
        if row["resumed_ms"] is not None:
            elapsed += max(0, now - row["resumed_ms"])
        result["active"] = {
            "id": row["id"], "title": row["title"], "planned_min": row["planned_min"],
            "task_id": row["task_id"], "block_id": row["block_id"],
            "running": row["resumed_ms"] is not None and elapsed < row["planned_min"] * 60000,
            "remaining_ms": max(0, row["planned_min"] * 60000 - elapsed), "as_of_ms": now,
        }
    return result


def focus_summary(db, user_id: int, tz: str, now: datetime | None = None) -> dict:
    zone = ZoneInfo(tz)
    today = (now or datetime.now(UTC)).astimezone(zone).date()
    week = monday(today)
    today_start = utc_stamp(datetime.combine(today, time.min, zone))
    today_end = utc_stamp(datetime.combine(today + timedelta(days=1), time.min, zone))
    week_start = utc_stamp(datetime.combine(week, time.min, zone))
    week_end = utc_stamp(datetime.combine(week + timedelta(days=7), time.min, zone))
    totals = db.execute(
        "SELECT COALESCE(SUM(CASE WHEN ended_at>=? AND ended_at<? THEN actual_min ELSE 0 END),0), "
        "COALESCE(SUM(actual_min),0) FROM focus_sessions "
        "WHERE user_id=? AND status='completed' AND ended_at>=? AND ended_at<?",
        (today_start, today_end, user_id, week_start, week_end),
    ).fetchone()
    recent = db.execute("SELECT * FROM focus_sessions WHERE user_id=? ORDER BY created_at DESC, id DESC LIMIT 20", (user_id,))
    return {"today_focus_min": totals[0], "week_focus_min": totals[1],
            "recent_sessions": [focus_session_row(row) for row in recent]}


def add_focus_session(db, user_id: int, title: str, planned_min: int, actual_min: int, status: str,
                      started_at: datetime, ended_at: datetime, block_id: int | None = None,
                      task_id: int | None = None, created_at: datetime | None = None, *,
                      session_id: str | None = None) -> dict:
    session_id = session_id or str(uuid4())
    db.execute(
        "INSERT INTO focus_sessions(id,user_id,block_id,task_id,title,planned_min,actual_min,status,started_at,ended_at,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (session_id, user_id, block_id, task_id, title, planned_min, actual_min, status,
         utc_stamp(started_at), utc_stamp(ended_at), utc_stamp(created_at or datetime.now(UTC))),
    )
    return focus_session_row(db.execute("SELECT * FROM focus_sessions WHERE id=? AND user_id=?", (session_id, user_id)).fetchone())


def recompute_conflicts(db, user_id: int, day: str) -> int:
    """Flag focus blocks that overlap external events or meetings. Returns conflict count."""
    rows = db.execute(
        "SELECT * FROM schedule_blocks WHERE user_id=? AND date=? AND track='human'", (user_id, day)
    ).fetchall()
    fixed = [(minutes(r["start_time"]), minutes(r["end_time"])) for r in rows if r["kind"] in ("external_cal", "meeting")]
    fixed += [(minutes(b["start"]), minutes(b["end"])) for b in trip_schedule_blocks(db, user_id, day, day)]
    fixed += memory_blocked_windows(db, user_id, day)
    count = 0
    for r in rows:
        flag = 0
        if r["kind"] == "focus":
            s, e = minutes(r["start_time"]), minutes(r["end_time"])
            flag = int(any(overlaps(s, e, fs, fe) for fs, fe in fixed))
        count += flag
        if flag != r["conflict"]:
            db.execute("UPDATE schedule_blocks SET conflict=? WHERE id=?", (flag, r["id"]))
    return count


def edit_version(row, home: str) -> str:
    """Bind calendar edits to the actual reservation, not its derived conflict flag."""
    fields = ("id", "user_id", "date", "start_time", "end_time", "kind", "track", "source",
              "task_id", "title_zh", "title_en", "created_at")
    return hashlib.sha256(json.dumps([home, *(row[key] for key in fields)]).encode()).hexdigest()


def _overlapping_ids(windows, after=0):
    # Both reservations need review. There is no priority between manual blocks.
    ids = set()
    furthest, previous = after, None
    for start, end, key in sorted(windows):
        if end <= after:
            continue
        if start < furthest and previous is not None:
            ids.update((previous, key))
        if end > furthest:
            furthest, previous = end, key
    return ids


def _flag_day(db, uid, day, home, blocks, *, after=0, private_calendar=False):
    """Use live reservations for display. Never persist another device's private busy data."""
    focus, fixed = [], []
    for block in blocks:
        block["conflict"] = False
        if block["track"] != "human":
            continue
        window = minutes(block["start"]), minutes(block["end"])
        if block["kind"] == "focus":
            focus.append((*window, block))
        else:
            fixed.append(window)
    if not focus:
        return
    private = google_link.busy_minutes(db, uid, day, home) if private_calendar else ()
    pairs = _overlapping_ids(((a, b, block["id"]) for a, b, block in focus), after)
    project_rules = {}
    for a, b, block in focus:
        pid = block.pop("_project_id", None)
        if pid not in project_rules:
            project_rules[pid] = memory_blocked_windows(db, uid, day, project_id=pid)
        block["conflict"] = block["id"] in pairs or (b > after and any(
            end > after and overlaps(a, b, start, end) for start, end in fixed + project_rules[pid]
        ))
        if private_calendar:
            # Only the local result may survive in an offline snapshot.
            block["local_conflict"] = block["conflict"]
            block["conflict"] |= b > after and any(
                end > after and overlaps(a, b, start, end) for start, end in private
            )


def _calendar_rows(db, uid, start, end, home):
    for row in db.execute(
        "SELECT b.*,t.project_id FROM schedule_blocks b LEFT JOIN tasks t ON b.task_id=t.id "
        "WHERE b.user_id=? AND b.date BETWEEN ? AND ? ORDER BY b.date,b.start_time,b.id", (uid, start, end)
    ):
        block = block_row(row)
        if row["track"] == "human" and row["kind"] in ("meeting", "focus"):
            block["edit_version"] = edit_version(row, home)
            if row["kind"] == "focus":
                block["_project_id"] = row["project_id"]
        yield block


def blocks_for_day(db, uid: int, day: str, home: str, *, conflict_after=0, private_calendar=False) -> list[dict]:
    blocks = list(_calendar_rows(db, uid, day, day, home))
    blocks.extend(trip_schedule_blocks(db, uid, day, day, home))
    blocks.sort(key=lambda b: (minutes(b["start"]), 0 if b["id"] < 0 else 1, abs(b["id"])))
    _flag_day(db, uid, day, home, blocks, after=conflict_after, private_calendar=private_calendar)
    return blocks


def _local_now(db, user_id: int) -> datetime:
    return datetime.now(ZoneInfo(_user_home_tz(db, user_id)))


def _first_minute(day: str, now: datetime) -> int:
    """Lower bound for automatic moves, rounded up to the next quarter hour."""
    today = now.date().isoformat()
    if day != today:
        return 1440 if day < today else 0
    return ((now.hour * 60 + now.minute) // 15 + 1) * 15


class ReflowChanged(Exception):
    """The proposed changes no longer match the user's review."""


def protected_focus(db, uid, day):
    """Calendar reflow and evening rollover must preserve the same history."""
    protected = {r[0]: "worked" for r in db.execute(
        "SELECT b.id FROM focus_sessions f JOIN schedule_blocks b ON b.id=f.block_id "
        "WHERE f.user_id=? AND b.user_id=? AND b.date=? AND f.status='completed' AND f.actual_min>0 "
        "UNION SELECT block_id FROM focus_timers WHERE user_id=? AND id IS NOT NULL AND block_id IS NOT NULL",
        (uid, uid, day, uid))}
    # A removed task or membership takes precedence: do not echo its old title.
    for row in db.execute("""
        SELECT b.id FROM schedule_blocks b LEFT JOIN tasks t ON b.task_id=t.id
          LEFT JOIN project_members m ON m.project_id=t.project_id AND m.user_id=b.user_id
        WHERE b.user_id=? AND b.date=? AND b.track='human' AND b.kind='focus'
          AND (b.task_detached OR (b.task_id IS NOT NULL AND (
            t.id IS NULL OR t.status='done' OR
            (t.project_id IS NULL AND t.owner_id IS NOT b.user_id) OR
            (t.project_id IS NOT NULL AND m.role IS NULL)
          )))
    """, (uid, day)):
        protected[row[0]] = "unavailable"
    return protected


def focus_conflicts(db, user_id: int, day: str):
    """Read current hard conflicts once. Never persist private or project-specific busy times."""
    rows = db.execute(
        "SELECT b.*,t.project_id FROM schedule_blocks b LEFT JOIN tasks t ON t.id=b.task_id "
        "WHERE b.user_id=? AND b.date=? AND b.track='human' ORDER BY b.start_time,b.id", (user_id, day)
    ).fetchall()
    fixed = [(minutes(r["start_time"]), minutes(r["end_time"])) for r in rows if r["kind"] != "focus"]
    fixed += [(minutes(b["start"]), minutes(b["end"])) for b in trip_schedule_blocks(db, user_id, day, day)]
    zone = _user_home_tz(db, user_id)
    occupied, unchecked = google_link.private_minutes(db, user_id, day, zone)
    fixed += occupied
    rules = {pid: (memory_blocked_windows(db, user_id, day, project_id=pid),
                   memory_blocked_windows(db, user_id, day, project_id=pid, soft=True))
             for pid in {r["project_id"] for r in rows if r["kind"] == "focus"}}
    conflict_ids = {
        r["id"] for r in rows
        if r["kind"] == "focus" and any(
            overlaps(minutes(r["start_time"]), minutes(r["end_time"]), fs, fe)
            for fs, fe in fixed + rules[r["project_id"]][0]
        )
    }
    return rows, zone, fixed, rules, conflict_ids, unchecked


def reflow(db, user_id: int, day: str, day_end: str = "21:00", *, dry_run: bool = False,
           expected_version: str | None = None) -> dict:
    """Move conflicting focus blocks to the earliest free window; keep duration and order."""
    rows, zone, fixed, rules, conflict_ids, unchecked = focus_conflicts(db, user_id, day)
    busy = [(minutes(r["start_time"]), minutes(r["end_time"]), r["id"]) for r in rows if r["kind"] == "focus"]
    original = busy
    now = _local_now(db, user_id)
    earliest = _first_minute(day, now)
    limit = minutes(day_end)
    protected = protected_focus(db, user_id, day)

    def destination(r, reservations):
        """One search for the automatic plan and for each independent choice."""
        length = minutes(r["end_time"]) - minutes(r["start_time"])
        cursor = max(earliest, minutes(r["start_time"]))
        hard, soft = rules[r["project_id"]]
        booked = fixed + hard + [(a, b) for a, b, key in reservations if key != r["id"]]
        placed = None
        needs_check = False
        while cursor + length <= limit:
            hit = next((b for b in booked if overlaps(cursor, cursor + length, *b)), None)
            if hit:
                cursor = hit[1]
                continue
            if not valid_window(date.fromisoformat(day), clock(cursor), clock(cursor + length), zone):
                cursor += 1
                continue
            gap = next((b for b in unchecked if overlaps(cursor, cursor + length, *b)), None)
            if gap:
                needs_check = True
                cursor = gap[1]
                continue
            preference = next((b for b in soft if overlaps(cursor, cursor + length, *b)), None)
            if preference is None:
                placed = cursor
                break
            if placed is None:
                placed = cursor
            cursor = preference[1]
        return placed, length, needs_check

    # An automatic move must account for the other moves already in this plan.
    moved, unresolved, changes = [], [], []
    for r in rows:
        if r["id"] not in conflict_ids:
            continue
        if r["id"] in protected:
            unresolved.append(r["id"])
            continue
        placed, length, needs_check = destination(r, busy)
        if placed is None:
            if needs_check:
                protected[r["id"]] = "unchecked"
            unresolved.append(r["id"])
            continue
        busy = [slot for slot in busy if slot[2] != r["id"]]
        new_start, new_end = clock(placed), clock(placed + length)
        busy.append((placed, placed + length, r["id"]))
        moved.append(r["id"])
        changes.append({
            "id": r["id"],
            "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "old_start": r["start_time"],
            "old_end": r["end_time"],
            "new_start": new_start,
            "new_end": new_end,
        })
    # If two focus blocks still overlap, let the owner choose which one to
    # move. Never make both slide automatically or claim that the day is free.
    manual = _overlapping_ids(busy) - set(unresolved)
    remaining = [{
        "id": r["id"],
        "title": ({"zh": "原任务", "en": "Original task"} if protected.get(r["id"]) == "unavailable"
                  else {"zh": r["title_zh"], "en": r["title_en"]}),
        "start": r["start_time"], "end": r["end_time"],
        "reason": protected.get(r["id"], "choose" if r["id"] in manual else "no_slot"),
    } for r in rows if r["id"] in manual or r["id"] in unresolved]
    # Each choice moves only its own block. Never rely on an automatic
    # move freeing up space, or take an alternative as another reservation.
    by_id = {r["id"]: r for r in rows}
    today = now.date().isoformat()
    active = _overlapping_ids(original, now.hour * 60 + now.minute) if day == today else manual
    for item in remaining:
        if item["reason"] != "choose":
            continue
        if day < today or item["id"] not in active:
            continue
        placed, length, needs_check = destination(by_id[item["id"]], original)
        if placed is None:
            item["reason"] = "unchecked" if needs_check else "no_slot"
        else:
            item["suggestion"] = {"start": clock(placed), "end": clock(placed + length)}
    unresolved = [r["id"] for r in remaining]
    affected = set(moved + unresolved)
    revisions = [edit_version(row, zone) for row in rows if row["id"] in affected]
    if (changes or any("suggestion" in r for r in remaining)) and (revision := google_link.busy_revision(db, user_id)):
        revisions.append(["busy", revision])
    digest = hashlib.sha256(json.dumps(
        [user_id, day, zone, changes, remaining, revisions], sort_keys=True,
    ).encode()).hexdigest()
    if expected_version is not None and expected_version != digest:
        raise ReflowChanged
    if not dry_run:
        db.executemany(
            "UPDATE schedule_blocks SET start_time=?,end_time=?,conflict=0 WHERE id=? AND user_id=?",
            [(c["new_start"], c["new_end"], c["id"], user_id) for c in changes],
        )
        recompute_conflicts(db, user_id, day)
    return {"moved": moved, "unresolved": unresolved, "changes": changes, "dry_run": dry_run,
            "remaining": remaining, "version": digest, "timezone": zone, "date": day}


def planned_hours(db, user_id: int, day: str) -> float:
    rows = db.execute(
        "SELECT start_time,end_time FROM schedule_blocks WHERE user_id=? AND date=? AND track='human' AND kind='focus'",
        (user_id, day),
    ).fetchall()
    return round(sum(minutes(r["end_time"]) - minutes(r["start_time"]) for r in rows) / 60, 2)


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", " ").replace("\n", " ")


def block_end(day: date, value: str, tz: str) -> datetime | None:
    """An end-exclusive day boundary is the following local midnight."""
    if value == "24:00":
        if day == date.max:
            return None
        return trip_status.scheduled_local(day + timedelta(days=1), "00:00", tz)
    return trip_status.scheduled_local(day, value, tz)


def ics_feed(rows, calendar_token: str, tz: str = "Asia/Shanghai") -> str:
    zone = ZoneInfo(tz)
    uid_key = calendar_token.encode()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//doubleh//Orbit//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:Orbit"]
    for r in rows:
        day = date.fromisoformat(r["date"])

        def utc(value: str) -> str:
            local = datetime.combine(day, time.min, tzinfo=zone) + timedelta(minutes=minutes(value))
            return local.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

        event_uid = hmac.digest(uid_key, str(r["id"]).encode(), "sha256").hex()
        lines += [
            "BEGIN:VEVENT",
            f"UID:{event_uid}@{config.public_domain()}",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{utc(r['start_time'])}",
            f"DTEND:{utc(r['end_time'])}",
            f"SUMMARY:{_ics_text(r['title_en'])}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def memory_blocked_windows(db, user_id: int, day: str, *, project_id=None, soft=False) -> list[tuple[int, int]]:
    """Resolve time-bounded rules. An exception can only open a preference, never a booked slot."""
    from .agent_brain import scoped_memories
    weekday = date.fromisoformat(day).weekday()
    zone = ZoneInfo(_user_home_tz(db, user_id))
    rows = scoped_memories(db, user_id, project_id, day)
    exceptions = []
    windows = []
    for row in rows:
        if row["category"] not in ("preference", "schedule_rule"):
            continue
        try:
            rule = json.loads(row["rule_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(rule, dict):
            continue
        if day < str(rule.get("valid_from", "")) or day > str(rule.get("valid_until", "9999-12-31")):
            continue
        days = rule.get("blocked_weekdays")
        if not isinstance(days, list) or not any(type(day) is int and day == weekday for day in days):
            continue
        start, end = rule.get("start_min"), rule.get("end_min", 1440)
        if start is None and type(rule.get("after_hour")) is int:
            start = rule["after_hour"] * 60
        if type(start) is int and type(end) is int and 0 <= start < end <= 1440:
            if row["expires_at"]:
                expiry = datetime.fromtimestamp(row["expires_at"], zone)
                if day > expiry.date().isoformat():
                    continue
                if day == expiry.date().isoformat():
                    end = min(end, expiry.hour * 60 + expiry.minute)
            if start >= end:
                continue
            if row["exception"]:
                exceptions.append((start, end))
            elif bool(rule.get("soft")) == soft:
                windows.append((start, end))
    for lo, hi in exceptions:
        windows = [(a, b) for start, end in windows
                   for a, b in ((start, min(end, lo)), (max(start, hi), end)) if a < b]
    return windows


def valid_window(day, start, end, zone):
    """A local clock interval must have exactly one interpretation and preserve its duration."""
    first = trip_status.scheduled_local(day, start, zone)
    last = trip_status.scheduled_local(day, end, zone)
    return first is not None and last is not None and first.utcoffset() == last.utcoffset()


def unchecked_window(db, uid, day, start, end, zone):
    lo, hi = minutes(start), minutes(end)
    return any(overlaps(lo, hi, a, b) for a, b in google_link.unchecked_minutes(db, uid, day, zone))


def _busy_windows(db, user_id: int, day: str, exclude_block_id: int | None = None, project_id=None, *,
                  private_zone=None) -> list[tuple[int, int]]:
    rows = db.execute(
        "SELECT id, start_time, end_time FROM schedule_blocks WHERE user_id=? AND date=? AND track='human'",
        (user_id, day),
    ).fetchall()
    busy = [(minutes(r["start_time"]), minutes(r["end_time"])) for r in rows if r["id"] != exclude_block_id]
    busy += [(minutes(b["start"]), minutes(b["end"])) for b in trip_schedule_blocks(db, user_id, day, day)]
    # Public booking links and shared availability must not reveal a private snapshot.
    if private_zone:
        occupied, unchecked = google_link.private_minutes(db, user_id, day, private_zone)
        busy += occupied + unchecked
    return sorted(busy + memory_blocked_windows(db, user_id, day, project_id=project_id))


def is_slot_free(db, user_id: int, day: str, start: str, end: str, exclude_block_id: int | None = None, *,
                 project_id=None, private_calendar=False, extra_busy=()) -> bool:
    start_min, end_min = minutes(start), minutes(end)
    if not 0 <= start_min < end_min <= 1440:
        return False
    zone = _user_home_tz(db, user_id) if private_calendar else None
    if zone and not valid_window(date.fromisoformat(day), start, end, zone):
        return False
    busy = _busy_windows(db, user_id, day, exclude_block_id, project_id, private_zone=zone)
    busy.extend(extra_busy)
    return not any(overlaps(start_min, end_min, a, b) for a, b in busy)


def find_free_slots(db, user_id: int, day: str, duration_min: int = 60, day_start: str = "09:00",
                    day_end: str = "20:30", *, project_id=None, extra_busy=(), private_calendar=False) -> list[dict]:
    """Return non-overlapping slots avoiding personal calendar blocks and active memory rules."""
    if duration_min <= 0:
        return []
    zone = _user_home_tz(db, user_id) if private_calendar else None
    busy = _busy_windows(db, user_id, day, project_id=project_id, private_zone=zone)
    busy.extend(extra_busy)
    cursor = minutes(day_start)
    limit = minutes(day_end)
    slots: list[dict] = []
    while cursor + duration_min <= limit:
        hit = next((b for b in busy if overlaps(cursor, cursor + duration_min, b[0], b[1])), None)
        if hit is None:
            if zone and not valid_window(date.fromisoformat(day), clock(cursor), clock(cursor + duration_min), zone):
                cursor += 1
                continue
            slots.append({"start": clock(cursor), "end": clock(cursor + duration_min)})
            cursor += duration_min
        else:
            cursor = hit[1]
    preferences = memory_blocked_windows(db, user_id, day, soft=True, project_id=project_id)
    if preferences:
        slots.sort(key=lambda sl: any(overlaps(minutes(sl["start"]), minutes(sl["end"]), a, b) for a, b in preferences))
    return slots


def placement_error(db, uid, day, start, end, *, focus=True, project_id=None, local_now=None, exclude_block_id=None,
                    private_calendar=False):
    now = local_now or _local_now(db, uid)
    if day < now.date().isoformat() or (day == now.date().isoformat() and start <= now.strftime("%H:%M")):
        return "past"
    if not is_slot_free(db, uid, day, start, end, exclude_block_id, project_id=project_id, private_calendar=private_calendar):
        if private_calendar and unchecked_window(db, uid, day, start, end, _user_home_tz(db, uid)):
            return "unchecked"
        return "occupied"
    if focus:
        capacity = db.execute("SELECT daily_capacity_hours FROM users WHERE id=?", (uid,)).fetchone()[0]
        original = db.execute(
            "SELECT start_time,end_time FROM schedule_blocks WHERE id=? AND user_id=? AND date=? AND kind='focus'",
            (exclude_block_id, uid, day),
        ).fetchone() if exclude_block_id is not None else None
        freed = minutes(original[1]) - minutes(original[0]) if original else 0
        if round(planned_hours(db, uid, day)*60) - freed + minutes(end) - minutes(start) > round(capacity*60):
            return "capacity"
    return None


def upcoming_slots(db, user_id: int, day: str, duration_min: int, *, capacity: float | None = None,
                   day_start: str = "09:00", day_end: str = "20:30", local_now: datetime | None = None,
                   project_id=None, extra_busy=(), private_calendar=False) -> list[dict]:
    """For automatic placement. Keep manual edits and historical calendar queries possible."""
    earliest = _first_minute(day, local_now or _local_now(db, user_id))
    if earliest + duration_min > minutes(day_end):
        return []
    if capacity is not None and round(planned_hours(db, user_id, day) * 60) + duration_min > round(capacity * 60):
        return []
    return find_free_slots(db, user_id, day, duration_min, day_start=max(day_start, clock(earliest)), day_end=day_end,
                           project_id=project_id, extra_busy=extra_busy, private_calendar=private_calendar)


def _parse_ics_dt(raw: str, tzid: str | None, target_zone: ZoneInfo) -> datetime:
    value = raw.strip().upper()
    if re.fullmatch(r"\d{8}", value):
        # DATE is a floating civil day even when the user's time zone changes.
        return datetime.strptime(value, "%Y%m%d").replace(tzinfo=target_zone)
    if not re.fullmatch(r"\d{8}T\d{4}(?:\d{2})?Z?", value):
        raise ValueError("Invalid ICS date or time")
    wall = datetime.fromisoformat(value.removesuffix("Z"))
    if value.endswith("Z"):
        return wall.replace(tzinfo=UTC).astimezone(target_zone)
    if tzid and not timezones.valid_tz(tzid):
        raise ValueError("Unknown ICS time zone")
    zone = ZoneInfo(tzid) if tzid else target_zone
    instant = wall.replace(tzinfo=zone).astimezone(UTC)
    if instant.astimezone(zone).replace(tzinfo=None) != wall:
        raise ValueError("Nonexistent ICS local time")
    return instant.astimezone(target_zone)


def _ics_duration(value: str) -> tuple[timedelta, timedelta]:
    duration = re.fullmatch(r"\+?P(?:(\d+)W|(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?)", value)
    if not duration:
        raise ValueError("Invalid ICS duration")
    w, d, h, m, s = (int(n or 0) for n in duration.groups())
    return timedelta(weeks=w, days=d), timedelta(hours=h, minutes=m, seconds=s)


def _ics_components(raw: str) -> tuple[bool, list[list[str]]]:
    """Keep cancellation scoped to one complete calendar. Also accept pasted VEVENTs."""
    lines = re.sub(r"\r?\n[ \t]", "", raw.lstrip("\ufeff")).strip().splitlines()
    wrapped = bool(lines and lines[0].upper() == "BEGIN:VCALENDAR")
    if wrapped:
        if lines[-1].upper() != "END:VCALENDAR":
            raise ValueError("Incomplete ICS calendar")
        lines = lines[1:-1]
    blocks: list[list[str]] = []
    stack: list[str] = []
    method = None
    for line in lines:
        head, sep, value = line.partition(":")
        key = head.upper()
        if sep and key in ("BEGIN", "END"):
            component = value.strip().upper()
            if component == "VCALENDAR":
                raise ValueError("Expected only one ICS calendar")
            if key == "BEGIN":
                if component == "VEVENT":
                    if stack or len(blocks) >= 200:
                        raise ValueError("Nested ICS event or too many events")
                    blocks.append([])
                stack.append(component)
            elif not stack or stack.pop() != component:
                raise ValueError("Unmatched ICS component")
        elif not stack and key == "METHOD" and sep:
            if method is not None:
                raise ValueError("Multiple calendar methods")
            method = value.strip().upper()
        elif stack == ["VEVENT"]:
            blocks[-1].append(line)
    if stack or (not wrapped and not blocks):
        raise ValueError("Invalid or incomplete ICS source")
    return method == "CANCEL", blocks


def parse_ics_events(raw_ics: str, target_tz: str = "Asia/Shanghai") -> list[dict]:
    """Split each VEVENT into occupied home-calendar days. End dates are exclusive."""
    cancel_feed, blocks = _ics_components(raw_ics)
    zone = ZoneInfo(target_tz)
    events: list[dict] = []
    for index, block in enumerate(blocks):
        fields, zones = {}, {}
        for line in block:
            head, sep, val = line.partition(":")
            if not sep:
                continue
            key = head.partition(";")[0].upper()
            fields[key] = val.strip()
            for param in head.split(";")[1:]:
                if param.upper().startswith("TZID="):
                    zones[key] = param.split("=", 1)[1].strip('"')
        uid = fields.get("UID", "")
        if len(uid) > 2048:
            raise ValueError("ICS UID is too long")
        if uid and fields.get("RECURRENCE-ID"):
            recurrence = _parse_ics_dt(fields["RECURRENCE-ID"], zones.get("RECURRENCE-ID"), zone)
            uid += "\nRECURRENCE-ID:" + recurrence.astimezone(UTC).isoformat()
        summary = fields.get("SUMMARY", "").replace("\\,", ",").replace("\\;", ";")[:120] or "External event"
        if cancel_feed or fields.get("STATUS", "").upper() in ("CANCELLED", "CANCELED"):
            if uid:
                events.append({"uid": uid, "cancelled": True, "date": "", "start": "", "end": "", "title": summary,
                               "event_index": index})
            continue
        if not fields.get("DTSTART"):
            raise ValueError("Missing ICS start")
        start = _parse_ics_dt(fields["DTSTART"], zones.get("DTSTART"), zone)
        all_day = len(fields["DTSTART"]) == 8
        if "DTEND" in fields:
            if all_day != (len(fields["DTEND"]) == 8):
                raise ValueError("ICS start and end must have matching types")
            end = _parse_ics_dt(fields["DTEND"], zones.get("DTEND"), zone)
        elif "DURATION" in fields:
            days, elapsed = _ics_duration(fields["DURATION"])
            if all_day and elapsed:
                raise ValueError("All-day ICS duration must use whole days")
            source = zone
            if not all_day:
                if fields["DTSTART"].upper().endswith("Z"):
                    source = UTC
                elif zones.get("DTSTART"):
                    source = ZoneInfo(zones["DTSTART"])
            # A calendar day and 24 elapsed hours can differ at a clock change.
            boundary = start.astimezone(source) + days
            end = (boundary.astimezone(UTC) + elapsed).astimezone(zone)
        elif all_day:
            end = start + timedelta(days=1)
        else:
            # Keep the existing default for timed events without an end.
            end = (start.astimezone(UTC) + timedelta(hours=1)).astimezone(zone)
        if start.fold or end.fold or end.astimezone(UTC) <= start.astimezone(UTC) or end <= start:
            raise ValueError("Invalid or unrepresentable ICS interval")
        if end.second:
            end = end.replace(second=0) + timedelta(minutes=1)
        day = start.date()
        while day < end.date() or (day == end.date() and end.time() != time.min):
            if len(events) >= 1000:
                raise ValueError("ICS covers too many calendar blocks")
            events.append({
                "uid": uid, "cancelled": False, "title": summary, "date": day.isoformat(), "event_index": index,
                "start": start.strftime("%H:%M") if day == start.date() else "00:00",
                "end": end.strftime("%H:%M") if day == end.date() else "24:00",
            })
            day += timedelta(days=1)
    return events


def day_timezone_jump(db, user_id: int, day: str) -> dict | None:
    """Detect if the user has a cross-timezone transit flight departing on `day`."""
    uname = _user_username(db, user_id)
    rows = db.execute(
        "SELECT t.*, p.start_date FROM trip_items t JOIN projects p ON p.id=t.project_id "
        "JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND p.domain='trip' AND lower(p.status) NOT IN ('cancelled','canceled') "
        "AND t.kind='transit' AND t.origin_tz!='' AND t.dest_tz!='' AND t.origin_tz!=t.dest_tz",
        (user_id,),
    ).fetchall()
    for r in rows:
        if not r["start_date"] or not _row_applies_to_user(r, uname):
            continue
        flight_day = (date.fromisoformat(r["start_date"]) + timedelta(days=max(r["day_index"] - 1, 0))).isoformat()
        if flight_day == day:
            return {
                "badge": r["code_badge"],
                "title": {"zh": r["title_zh"], "en": r["title_en"]},
                "start": r["start_time"] or "09:00",
                "end": r["end_time"] or "12:00",
                "origin_tz": r["origin_tz"],
                "origin_city": timezones.city_code(r["origin_tz"]),
                "origin_offset": timezones.offset_label(r["origin_tz"]),
                "dest_tz": r["dest_tz"],
                "dest_city": timezones.city_code(r["dest_tz"]),
                "dest_offset": timezones.offset_label(r["dest_tz"]),
            }
    return None


def _merge_windows(windows: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(windows):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def shared_time_window(day: date, start: str, end: str, source_tz: str, target_tz: str) -> tuple[date, str, str] | None:
    """Only offer and accept ranges that both single-day forms can represent exactly."""
    a = trip_status.scheduled_local(day, start, source_tz)
    b = trip_status.scheduled_local(day, end, source_tz)
    if not a or not b or a >= b or a.utcoffset() != b.utcoffset():
        return None
    zone = ZoneInfo(target_tz)
    try:
        first, last = a.astimezone(zone), b.astimezone(zone)
    except OverflowError:
        return None
    if first.date() != last.date() or first.utcoffset() != last.utcoffset():
        return None
    if any(t.replace(fold=0).utcoffset() != t.replace(fold=1).utcoffset() for t in (first, last)):
        return None
    return first.date(), first.strftime("%H:%M"), last.strftime("%H:%M")


def _shared_clock(day, value, host_tz, viewer_tz):
    """A block ending at 24:00 lands on the next civil day, including after an offset change."""
    if value == "24:00":
        end, delta = timezones.convert_hhmm("00:00", host_tz, viewer_tz, day + timedelta(days=1))
        return end, delta + 1
    return timezones.convert_hhmm(value, host_tz, viewer_tz, day)


def _shared_windows(db, uid, day_iso, rows, trips):
    # Never infer hidden trips, private provider caches or soft preferences from slot ordering.
    windows = [(minutes(r["start_time"]), minutes(r["end_time"])) for r in rows]
    windows.extend((minutes(tb["start"]), minutes(tb["end"])) for tb in trips)
    windows.extend(memory_blocked_windows(db, uid, day_iso))
    return _merge_windows(windows)


def shared_busy_windows(db, host_user, host_day, include_trips):
    """Authorized Orbit ranges only. The caller must verify the viewer's current grant first."""
    uid, day = host_user["id"], host_day.isoformat()
    rows = db.execute(
        "SELECT start_time,end_time FROM schedule_blocks WHERE user_id=? AND date=? AND track='human'", (uid, day),
    )
    trips = trip_schedule_blocks(db, uid, day, day, host_user["home_timezone"]) if include_trips else ()
    return _shared_windows(db, uid, day, rows, trips)


def shared_slot_available(db, host_user, host_day, host_start, host_end, include_trips, *, now_utc=None):
    """Recheck a proposal in host time without disclosing conflicts outside the read grant."""
    zone = host_user["home_timezone"]
    start = trip_status.scheduled_local(host_day, host_start, zone)
    if not start or start.astimezone(UTC) <= (now_utc or datetime.now(UTC)).astimezone(UTC):
        return False
    if not shared_time_window(host_day, host_start, host_end, zone, zone):
        return False
    lo, hi = minutes(host_start), minutes(host_end)
    return not any(overlaps(lo, hi, a, b) for a, b in shared_busy_windows(db, host_user, host_day, include_trips))


def _shared_openings(day, busy, host_tz, viewer_tz, now):
    """Generate one-hour suggestions from exactly the windows the viewer can check."""
    cursor = max(9 * 60, _first_minute(day.isoformat(), now.astimezone(ZoneInfo(host_tz))))
    limit = 20 * 60 + 30
    for a, b in [*busy, (limit, limit)]:
        while cursor + 60 <= min(a, limit):
            start, end = clock(cursor), clock(cursor + 60)
            window = shared_time_window(day, start, end, host_tz, viewer_tz)
            if window:
                viewer_day, vs, ve = window
                yield {"start": start, "end": end, "viewer_start": vs, "viewer_end": ve,
                       "day_delta": (viewer_day - day).days}
            cursor += 60
        cursor = max(cursor, b)


def shared_schedule_view(
    db,
    host_user,
    start_day: date,
    viewer_tz: str,
    allow_view_schedule: bool,
    detail_tier: str,
    include_trips: bool,
    allow_propose: bool,
    now_utc: datetime | None = None,
) -> dict:
    """Build a privacy-redacted 7-day schedule + optional trip whereabouts payload."""
    now = now_utc or datetime.now(UTC)
    host_uid = host_user["id"]
    host_tz = host_user["home_timezone"]
    vtz = viewer_tz if timezones.valid_tz(viewer_tz) else host_tz
    days: list[dict] = []
    trips: list[dict] = []

    if detail_tier != "full":
        detail_tier = "free_busy"
    if allow_view_schedule:
        day_objs = [start_day + timedelta(days=i) for i in range(7)]
        start_iso, end_iso = day_objs[0].isoformat(), day_objs[-1].isoformat()
        fields = "date,start_time,end_time"
        if detail_tier == "full":
            fields += ",id,kind,title_zh,title_en"
        raw_blocks = db.execute(
            f"SELECT {fields} FROM schedule_blocks WHERE user_id=? AND track='human' "
            "AND date BETWEEN ? AND ? ORDER BY date,start_time,id",
            (host_uid, start_iso, end_iso),
        ).fetchall()
        by_day: dict[str, list] = {d.isoformat(): [] for d in day_objs}
        for row in raw_blocks:
            if row["date"] in by_day:
                by_day[row["date"]].append(row)
        trip_by_day: dict[str, list[dict]] = {d.isoformat(): [] for d in day_objs}
        if include_trips:
            for tb in trip_schedule_blocks(db, host_uid, start_iso, end_iso, host_tz):
                if tb["date"] in trip_by_day:
                    trip_by_day[tb["date"]].append(tb)

        for day_obj in day_objs:
            day_iso = day_obj.isoformat()
            blocks_out: list[dict] = []
            busy = _shared_windows(db, host_uid, day_iso, by_day[day_iso], trip_by_day[day_iso])
            if detail_tier == "free_busy":
                for idx, (s_min, e_min) in enumerate(busy):
                    s_str, e_str = clock(s_min), clock(e_min)
                    vs, delta = _shared_clock(day_obj, s_str, host_tz, vtz)
                    ve, end_delta = _shared_clock(day_obj, e_str, host_tz, vtz)
                    blocks_out.append({
                        "id": f"busy-{day_iso}-{idx}",
                        "date": day_iso,
                        "start": s_str,
                        "end": e_str,
                        "viewer_start": vs,
                        "viewer_end": ve,
                        "day_delta": delta,
                        "end_day_delta": end_delta,
                        "kind": "busy",
                        "title": {"zh": "忙碌时段", "en": "Busy"},
                    })
            else:
                for r in by_day[day_iso]:
                    vs, delta = _shared_clock(day_obj, r["start_time"], host_tz, vtz)
                    ve, end_delta = _shared_clock(day_obj, r["end_time"], host_tz, vtz)
                    blocks_out.append({
                        "id": str(r["id"]),
                        "date": day_iso,
                        "start": r["start_time"],
                        "end": r["end_time"],
                        "viewer_start": vs,
                        "viewer_end": ve,
                        "day_delta": delta,
                        "end_day_delta": end_delta,
                        "kind": r["kind"],
                        "title": {"zh": r["title_zh"], "en": r["title_en"]},
                    })
                for tb in trip_by_day[day_iso]:
                    vs, delta = _shared_clock(day_obj, tb["start"], host_tz, vtz)
                    ve, end_delta = _shared_clock(day_obj, tb["end"], host_tz, vtz)
                    blocks_out.append({
                        "id": f"trip-{tb['trip_item_id']}",
                        "date": day_iso,
                        "start": tb["start"],
                        "end": tb["end"],
                        "viewer_start": vs,
                        "viewer_end": ve,
                        "day_delta": delta,
                        "end_day_delta": end_delta,
                        "kind": "trip",
                        "title": tb["title"],
                    })
                blocks_out.sort(key=lambda b: minutes(b["start"]))

            free_out = []
            for sl in _shared_openings(day_obj, busy, host_tz, vtz, now):
                free_out.append(sl)
                if len(free_out) == 6:
                    break

            days.append({
                "date": day_iso,
                "weekday": day_obj.weekday(),
                "total_busy_min": _covered_minutes(blocks_out),
                "blocks": blocks_out,
                "free_slots": free_out,
            })

        if include_trips:
            trip_rows = db.execute(
                "SELECT DISTINCT p.* FROM projects p "
                "LEFT JOIN project_members m ON m.project_id=p.id "
                "WHERE p.domain='trip' AND (p.owner_id=? OR m.user_id=?) AND p.end_date!='' "
                "AND lower(p.status) NOT IN ('completed','archived','cancelled','canceled') "
                "ORDER BY p.start_date, p.id",
                (host_uid, host_uid),
            ).fetchall()
            for tr in trip_rows:
                window = trip_status.personal_window(db, tr, host_user["username"], host_tz)
                if not window or window.until <= now:
                    continue
                t_tz = tr["timezone"] if timezones.valid_tz(tr["timezone"]) else host_tz
                entry = {
                    "id": tr["id"],
                    "destination": {lang: tr[f"destination_{lang}"] or t_tz for lang in ("zh", "en")},
                    "timezone": t_tz,
                    "city": timezones.city_code(t_tz),
                    "offset": timezones.offset_label(t_tz, now),
                    "start_date": window.departure.date().isoformat(),
                    "end_date": window.last_date.isoformat(),
                    "active": window.departure <= now,
                    "items": [],
                }
                if detail_tier == "full":
                    entry["title"] = {"zh": tr["name_zh"], "en": tr["name_en"]}
                    start_d = date.fromisoformat(tr["start_date"]) if tr["start_date"] else None
                    it_rows = db.execute(
                        "SELECT * FROM trip_items WHERE project_id=? AND kind IN ('transit','stay','activity') "
                        "AND packing_category='' ORDER BY day_index, start_time, id LIMIT 20",
                        (tr["id"],),
                    ).fetchall()
                    host_uname = (host_user["username"] or "").strip().lower()
                    entry["items"] = [
                        {
                            "day": it["day_index"],
                            "date": (start_d + timedelta(days=max(it["day_index"] - 1, 0))).isoformat() if start_d else "",
                            "kind": it["kind"],
                            "badge": it["code_badge"],
                            "start": it["start_time"],
                            "end": it["end_time"],
                            "title": {"zh": it["title_zh"], "en": it["title_en"]},
                        }
                        for it in it_rows
                        if _row_applies_to_user(it, host_uname)
                    ][:12]
                trips.append(entry)
                if len(trips) == 3:
                    break

    return {
        "host": {
            "username": host_user["username"],
            "display_name": host_user["display_name"],
            "timezone": timezones.tz_snapshot(host_tz, now),
        },
        "viewer_tz": vtz,
        "viewer_city": timezones.city_code(vtz),
        "permissions": {
            "allow_view_schedule": bool(allow_view_schedule),
            "schedule_detail_tier": detail_tier,
            "include_trips": bool(include_trips),
            "allow_propose": bool(allow_propose),
        },
        "start_date": start_day.isoformat(),
        "days": days,
        "trips": trips,
    }
