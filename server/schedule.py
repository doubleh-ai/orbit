"""Schedule helpers: conflicts, reflow, free slots, inbound/outbound ICS, and trip timezone jumps."""

import hmac
import json
import re
from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import config, timezones, trip_status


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
        "WHERE m.user_id=? AND p.domain='trip' AND p.start_date!='' ORDER BY p.start_date, p.id",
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


def trip_schedule_blocks(db, user_id: int, start_iso: str, end_iso: str, home_tz: str | None = None) -> list[dict]:
    """Project timed trip transits and activities into home-timezone schedule blocks."""
    htz = home_tz if (home_tz and timezones.valid_tz(home_tz)) else _user_home_tz(db, user_id)
    home_zone = ZoneInfo(htz)
    req_start = date.fromisoformat(start_iso)
    req_end = date.fromisoformat(end_iso)
    rows = db.execute(
        "SELECT t.*, p.start_date, p.timezone AS trip_tz FROM trip_items t "
        "JOIN projects p ON p.id=t.project_id JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND p.domain='trip' AND p.start_date!='' AND t.packing_category='' "
        "AND t.kind IN ('transit','activity') ORDER BY p.start_date, t.day_index, t.start_time, t.id",
        (user_id,),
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
            offset = max(int(r["day_offset"] or 0), 0)
        except (ValueError, OverflowError):
            continue
        # A trip can start before the requested week and arrive within it.
        # Leave two extra civil days for the largest IANA zone differences.
        if (req_start - item_local_date).days > offset + 2 or (item_local_date - req_end).days > 2:
            continue
        orig_tz = r["origin_tz"] if timezones.valid_tz(r["origin_tz"]) else (r["trip_tz"] if timezones.valid_tz(r["trip_tz"]) else htz)
        dest_tz = r["dest_tz"] if timezones.valid_tz(r["dest_tz"]) else orig_tz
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
    for row in db.execute(
        "SELECT * FROM schedule_blocks WHERE user_id=? AND date BETWEEN ? AND ? ORDER BY date,start_time,id",
        (user_id, start_iso, end_iso),
    ):
        day = by_date.get(row["date"])
        if day is not None:
            day["blocks"].append({**block_row(row), "start_time": row["start_time"], "end_time": row["end_time"]})
    for t_block in trip_schedule_blocks(db, user_id, start_iso, end_iso, home_tz):
        day = by_date.get(t_block["date"])
        if day is not None:
            day["blocks"].append(t_block)
    for day in days:
        day["blocks"].sort(key=lambda b: (minutes(b["start"]), 0 if b["id"] < 0 else 1, abs(b["id"])))
        day["trip"] = banners.get(day["date"])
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
    for row in db.execute(
        "SELECT * FROM schedule_blocks WHERE user_id=? AND date BETWEEN ? AND ? ORDER BY date,start_time,id",
        (user_id, start_iso, end_iso),
    ):
        day = by_date.get(row["date"])
        if day is not None:
            day["blocks"].append({**block_row(row), "start_time": row["start_time"], "end_time": row["end_time"]})
    for t_block in trip_schedule_blocks(db, user_id, start_iso, end_iso, home_tz):
        day = by_date.get(t_block["date"])
        if day is not None:
            day["blocks"].append(t_block)
    for day in days:
        day["blocks"].sort(key=lambda b: (minutes(b["start"]), 0 if b["id"] < 0 else 1, abs(b["id"])))
        day["trip"] = banners.get(day["date"])
        human_blocks = [block for block in day["blocks"] if block["track"] == "human"]
        day["total_busy_min"] = _covered_minutes(human_blocks)
        day["focus_min"] = _covered_minutes([block for block in human_blocks if block["kind"] == "focus"])
        day["conflict_count"] = sum(1 for block in human_blocks if block["conflict"])
    return {"month": f"{year:04d}-{month:02d}", "start_date": start_iso, "end_date": end_iso, "days": days}


def utc_stamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _focus_session_row(row) -> dict:
    session = dict(row)
    for key in ("block_id", "task_id"):
        if session[key] is not None:
            session[key] = int(session[key])
    return session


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
            "recent_sessions": [_focus_session_row(row) for row in recent]}


def add_focus_session(db, user_id: int, title: str, planned_min: int, actual_min: int, status: str,
                      started_at: datetime, ended_at: datetime, block_id: int | None = None,
                      task_id: int | None = None, created_at: datetime | None = None) -> dict:
    session_id = str(uuid4())
    db.execute(
        "INSERT INTO focus_sessions(id,user_id,block_id,task_id,title,planned_min,actual_min,status,started_at,ended_at,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (session_id, user_id, block_id, task_id, title, planned_min, actual_min, status,
         utc_stamp(started_at), utc_stamp(ended_at), utc_stamp(created_at or datetime.now(UTC))),
    )
    return _focus_session_row(db.execute("SELECT * FROM focus_sessions WHERE id=? AND user_id=?", (session_id, user_id)).fetchone())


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


def blocks_for_day(db, uid: int, day: str, home: str) -> list[dict]:
    blocks = [block_row(b) for b in db.execute(
        "SELECT * FROM schedule_blocks WHERE user_id=? AND date=? ORDER BY start_time,id", (uid, day),
    )]
    blocks.extend(trip_schedule_blocks(db, uid, day, day, home))
    blocks.sort(key=lambda b: (minutes(b["start"]), 0 if b["id"] < 0 else 1, abs(b["id"])))
    return blocks


def _local_now(db, user_id: int) -> datetime:
    return datetime.now(ZoneInfo(_user_home_tz(db, user_id)))


def _first_minute(day: str, now: datetime) -> int:
    """Lower bound for automatic moves, rounded up to the next quarter hour."""
    today = now.date().isoformat()
    if day != today:
        return 1440 if day < today else 0
    return ((now.hour * 60 + now.minute) // 15 + 1) * 15


def reflow(db, user_id: int, day: str, day_end: str = "21:00", *, dry_run: bool = False) -> dict:
    """Move conflicting focus blocks to the earliest free window; keep duration and order."""
    if not dry_run:
        recompute_conflicts(db, user_id, day)
    rows = db.execute(
        "SELECT b.*,t.project_id FROM schedule_blocks b LEFT JOIN tasks t ON t.id=b.task_id "
        "WHERE b.user_id=? AND b.date=? AND b.track='human' ORDER BY b.start_time,b.id", (user_id, day)
    ).fetchall()
    fixed = [(minutes(r["start_time"]), minutes(r["end_time"])) for r in rows if r["kind"] != "focus"]
    fixed += [(minutes(b["start"]), minutes(b["end"])) for b in trip_schedule_blocks(db, user_id, day, day)]
    rules = {pid: (memory_blocked_windows(db, user_id, day, project_id=pid),
                   memory_blocked_windows(db, user_id, day, project_id=pid, soft=True))
             for pid in {r["project_id"] for r in rows if r["kind"] == "focus"}}
    conflict_ids = {
        r["id"] for r in rows
        if r["kind"] == "focus" and (r["conflict"] or any(
            overlaps(minutes(r["start_time"]), minutes(r["end_time"]), fs, fe)
            for fs, fe in fixed + rules[r["project_id"]][0]
        ))
    }
    busy = [(minutes(r["start_time"]), minutes(r["end_time"]), r["id"]) for r in rows if r["kind"] == "focus"]
    earliest = _first_minute(day, _local_now(db, user_id))
    limit = minutes(day_end)
    moved, unresolved, changes = [], [], []
    # Moving a block on the same date preserves focus minutes. Keep other reservations
    # until moved successfully, so a failed move cannot invalidate an earlier success.
    for r in rows:
        if r["id"] not in conflict_ids:
            continue
        length = minutes(r["end_time"]) - minutes(r["start_time"])
        cursor = max(earliest, minutes(r["start_time"]))
        hard, soft = rules[r["project_id"]]
        booked = fixed + hard + [(a, b) for a, b, key in busy if key != r["id"]]
        placed = None
        while cursor + length <= limit:
            hit = next((b for b in booked if overlaps(cursor, cursor + length, *b)), None)
            if hit:
                cursor = hit[1]
                continue
            preference = next((b for b in soft if overlaps(cursor, cursor + length, *b)), None)
            if preference is None:
                placed = cursor
                break
            if placed is None:
                placed = cursor
            cursor = preference[1]
        if placed is None:
            unresolved.append(r["id"])
            continue
        busy = [slot for slot in busy if slot[2] != r["id"]]
        new_start, new_end = clock(placed), clock(placed + length)
        if not dry_run:
            db.execute("UPDATE schedule_blocks SET start_time=?, end_time=?, conflict=0 WHERE id=?",
                       (new_start, new_end, r["id"]))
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
    if not dry_run:
        recompute_conflicts(db, user_id, day)
    return {"moved": moved, "unresolved": unresolved, "changes": changes, "dry_run": dry_run}


def planned_hours(db, user_id: int, day: str) -> float:
    rows = db.execute(
        "SELECT start_time,end_time FROM schedule_blocks WHERE user_id=? AND date=? AND track='human' AND kind='focus'",
        (user_id, day),
    ).fetchall()
    return round(sum(minutes(r["end_time"]) - minutes(r["start_time"]) for r in rows) / 60, 2)


def _ics_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r", " ").replace("\n", " ")


def ics_feed(rows, calendar_token: str, tz: str = "Asia/Shanghai") -> str:
    zone = ZoneInfo(tz)
    uid_key = calendar_token.encode()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//doubleh//Orbit//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:Orbit"]
    for r in rows:
        day = date.fromisoformat(r["date"])

        def utc(value: str) -> str:
            h, m = value.split(":")
            return datetime.combine(day, time(int(h), int(m)), tzinfo=zone).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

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


def _busy_windows(db, user_id: int, day: str, exclude_block_id: int | None = None, project_id=None) -> list[tuple[int, int]]:
    rows = db.execute(
        "SELECT id, start_time, end_time FROM schedule_blocks WHERE user_id=? AND date=? AND track='human'",
        (user_id, day),
    ).fetchall()
    busy = [(minutes(r["start_time"]), minutes(r["end_time"])) for r in rows if r["id"] != exclude_block_id]
    busy += [(minutes(b["start"]), minutes(b["end"])) for b in trip_schedule_blocks(db, user_id, day, day)]
    return sorted(busy + memory_blocked_windows(db, user_id, day, project_id=project_id))


def is_slot_free(db, user_id: int, day: str, start: str, end: str, exclude_block_id: int | None = None, *, project_id=None) -> bool:
    start_min, end_min = minutes(start), minutes(end)
    return 0 <= start_min < end_min <= 1440 and not any(
        overlaps(start_min, end_min, busy_start, busy_end)
        for busy_start, busy_end in _busy_windows(db, user_id, day, exclude_block_id, project_id)
    )


def find_free_slots(db, user_id: int, day: str, duration_min: int = 60, day_start: str = "09:00", day_end: str = "20:30", *, project_id=None, extra_busy=()) -> list[dict]:
    """Return non-overlapping slots avoiding personal calendar blocks and active memory rules."""
    if duration_min <= 0:
        return []
    busy = _busy_windows(db, user_id, day, project_id=project_id)
    busy.extend(extra_busy)
    cursor = minutes(day_start)
    limit = minutes(day_end)
    slots: list[dict] = []
    while cursor + duration_min <= limit:
        hit = next((b for b in busy if overlaps(cursor, cursor + duration_min, b[0], b[1])), None)
        if hit is None:
            slots.append({"start": clock(cursor), "end": clock(cursor + duration_min)})
            cursor += duration_min
        else:
            cursor = hit[1]
    preferences = memory_blocked_windows(db, user_id, day, soft=True, project_id=project_id)
    if preferences:
        slots.sort(key=lambda sl: any(overlaps(minutes(sl["start"]), minutes(sl["end"]), a, b) for a, b in preferences))
    return slots


def placement_error(db, uid, day, start, end, *, focus=True, project_id=None, local_now=None, exclude_block_id=None):
    now = local_now or _local_now(db, uid)
    if day < now.date().isoformat() or (day == now.date().isoformat() and start <= now.strftime("%H:%M")):
        return "past"
    if not is_slot_free(db, uid, day, start, end, exclude_block_id, project_id=project_id):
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
                   day_start: str = "09:00", day_end: str = "20:30", local_now: datetime | None = None, project_id=None, extra_busy=()) -> list[dict]:
    """For automatic placement. Keep manual edits and historical calendar queries possible."""
    earliest = _first_minute(day, local_now or _local_now(db, user_id))
    if earliest + duration_min > minutes(day_end):
        return []
    if capacity is not None and round(planned_hours(db, user_id, day) * 60) + duration_min > round(capacity * 60):
        return []
    return find_free_slots(db, user_id, day, duration_min, day_start=max(day_start, clock(earliest)), day_end=day_end,
                           project_id=project_id, extra_busy=extra_busy)


def _parse_ics_dt(raw: str, tzid: str | None, target_zone: ZoneInfo) -> datetime | None:
    raw = raw.strip()
    m = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})?(Z)?$", raw)
    if not m:
        return None
    y, mo, d, h, mi, sec = int(m[1]), int(m[2]), int(m[3]), int(m[4]), int(m[5]), int(m[6] or 0)
    if m[7] == "Z":
        src = datetime(y, mo, d, h, mi, sec, tzinfo=UTC)
    elif tzid and timezones.valid_tz(tzid):
        src = datetime(y, mo, d, h, mi, sec, tzinfo=ZoneInfo(tzid))
    else:
        src = datetime(y, mo, d, h, mi, sec, tzinfo=target_zone)
    return src.astimezone(target_zone)


def parse_ics_events(raw_ics: str, target_tz: str = "Asia/Shanghai") -> list[dict]:
    """Parse RFC 5545 VEVENT entries into target-timezone {date, start, end, title} dicts."""
    unfolded = re.sub(r"\r?\n[ \t]", "", raw_ics)
    zone = ZoneInfo(target_tz)
    events: list[dict] = []
    for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", unfolded, flags=re.S):
        dt_start = dt_end = None
        summary = "External event"
        uid = ""
        cancelled = False
        for line in block.splitlines():
            if ":" not in line:
                continue
            head, val = line.split(":", 1)
            parts = head.split(";")
            key = parts[0].upper()
            tzid = next((p.split("=", 1)[1] for p in parts[1:] if p.upper().startswith("TZID=")), None)
            if key == "DTSTART":
                dt_start = _parse_ics_dt(val, tzid, zone)
            elif key == "DTEND":
                dt_end = _parse_ics_dt(val, tzid, zone)
            elif key == "SUMMARY":
                summary = val.replace("\\,", ",").replace("\\;", ";").strip()[:120] or summary
            elif key == "UID":
                uid = val.strip()[:160]
            elif key == "STATUS":
                cancelled = val.strip().upper() == "CANCELLED"
        if not dt_start and not (cancelled and uid):
            continue
        if not dt_start:
            events.append({"uid": uid, "cancelled": True, "date": "", "start": "", "end": "", "title": summary})
            continue
        if not dt_end or dt_end <= dt_start:
            dt_end = dt_start + timedelta(minutes=60)
        start_s = dt_start.strftime("%H:%M")
        end_s = dt_end.strftime("%H:%M") if dt_end.date() == dt_start.date() else "23:30"
        if minutes(end_s) <= minutes(start_s):
            end_s = clock(min(minutes(start_s) + 60, 23 * 60 + 30))
        events.append({
            "uid": uid, "cancelled": cancelled,
            "date": dt_start.date().isoformat(), "start": start_s, "end": end_s, "title": summary,
        })
    return events


def day_timezone_jump(db, user_id: int, day: str) -> dict | None:
    """Detect if the user has a cross-timezone transit flight departing on `day`."""
    uname = _user_username(db, user_id)
    rows = db.execute(
        "SELECT t.*, p.start_date FROM trip_items t JOIN projects p ON p.id=t.project_id "
        "JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND p.domain='trip' AND t.kind='transit' AND t.origin_tz!='' AND t.dest_tz!='' AND t.origin_tz!=t.dest_tz",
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

    if allow_view_schedule:
        day_objs = [start_day + timedelta(days=i) for i in range(7)]
        start_iso, end_iso = day_objs[0].isoformat(), day_objs[-1].isoformat()
        raw_blocks = db.execute(
            "SELECT * FROM schedule_blocks WHERE user_id=? AND track='human' AND date BETWEEN ? AND ? ORDER BY date,start_time,id",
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
            if detail_tier == "free_busy":
                raw_win = [(minutes(r["start_time"]), minutes(r["end_time"])) for r in by_day[day_iso]]
                raw_win += [(minutes(tb["start"]), minutes(tb["end"])) for tb in trip_by_day[day_iso]]
                raw_win += memory_blocked_windows(db, host_uid, day_iso)
                for idx, (s_min, e_min) in enumerate(_merge_windows(raw_win)):
                    s_str, e_str = clock(s_min), clock(min(e_min, 23 * 60 + 59))
                    vs, delta = timezones.convert_hhmm(s_str, host_tz, vtz, day_obj)
                    ve, _ = timezones.convert_hhmm(e_str, host_tz, vtz, day_obj)
                    blocks_out.append({
                        "id": f"busy-{day_iso}-{idx}",
                        "date": day_iso,
                        "start": s_str,
                        "end": e_str,
                        "viewer_start": vs,
                        "viewer_end": ve,
                        "day_delta": delta,
                        "kind": "busy",
                        "title": {"zh": "忙碌时段", "en": "Busy"},
                    })
            else:
                for r in by_day[day_iso]:
                    vs, delta = timezones.convert_hhmm(r["start_time"], host_tz, vtz, day_obj)
                    ve, _ = timezones.convert_hhmm(r["end_time"], host_tz, vtz, day_obj)
                    blocks_out.append({
                        "id": str(r["id"]),
                        "date": day_iso,
                        "start": r["start_time"],
                        "end": r["end_time"],
                        "viewer_start": vs,
                        "viewer_end": ve,
                        "day_delta": delta,
                        "kind": r["kind"],
                        "title": {"zh": r["title_zh"], "en": r["title_en"]},
                    })
                for tb in trip_by_day[day_iso]:
                    vs, delta = timezones.convert_hhmm(tb["start"], host_tz, vtz, day_obj)
                    ve, _ = timezones.convert_hhmm(tb["end"], host_tz, vtz, day_obj)
                    blocks_out.append({
                        "id": f"trip-{tb['trip_item_id']}",
                        "date": day_iso,
                        "start": tb["start"],
                        "end": tb["end"],
                        "viewer_start": vs,
                        "viewer_end": ve,
                        "day_delta": delta,
                        "kind": "trip",
                        "title": tb["title"],
                    })
                blocks_out.sort(key=lambda b: minutes(b["start"]))

            free_raw = upcoming_slots(db, host_uid, day_iso, 60)[:6]
            free_out = []
            for sl in free_raw:
                vs, delta = timezones.convert_hhmm(sl["start"], host_tz, vtz, day_obj)
                ve, _ = timezones.convert_hhmm(sl["end"], host_tz, vtz, day_obj)
                free_out.append({
                    "start": sl["start"],
                    "end": sl["end"],
                    "viewer_start": vs,
                    "viewer_end": ve,
                    "day_delta": delta,
                })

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
                    "destination": {"zh": tr["destination_zh"] or tr["name_zh"], "en": tr["destination_en"] or tr["name_en"]},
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
