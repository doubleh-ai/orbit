"""Schedule helpers: conflicts, reflow, free slots, inbound/outbound ICS, and trip timezone jumps."""

import hmac
import json
import re
from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import config, timezones


def minutes(value: str) -> int:
    h, m = value.split(":")
    return int(h) * 60 + int(m)


def clock(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def block_row(row) -> dict:
    return {"id": row["id"], "date": row["date"], "start": row["start_time"], "end": row["end_time"],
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
    days = [{"date": (start + timedelta(days=i)).isoformat(), "weekday": (start.weekday() + i) % 7, "blocks": []}
            for i in range(7)]
    by_date = {day["date"]: day for day in days}
    for row in db.execute(
        "SELECT * FROM schedule_blocks WHERE user_id=? AND date BETWEEN ? AND ? ORDER BY date,start_time,id",
        (user_id, days[0]["date"], days[-1]["date"]),
    ):
        day = by_date.get(row["date"])
        if day is not None:
            day["blocks"].append({**block_row(row), "start_time": row["start_time"], "end_time": row["end_time"]})
    for day in days:
        human_blocks = [block for block in day["blocks"] if block["track"] == "human"]
        day["total_busy_min"] = _covered_minutes(human_blocks)
        day["focus_min"] = _covered_minutes([block for block in human_blocks if block["kind"] == "focus"])
    return {"start_date": days[0]["date"], "days": days}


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


def reflow(db, user_id: int, day: str, day_end: str = "21:00") -> dict:
    """Move conflicting focus blocks to the earliest free window; keep duration and order."""
    recompute_conflicts(db, user_id, day)
    rows = db.execute(
        "SELECT * FROM schedule_blocks WHERE user_id=? AND date=? AND track='human' ORDER BY start_time", (user_id, day)
    ).fetchall()
    busy = [(minutes(r["start_time"]), minutes(r["end_time"]), r["id"]) for r in rows if not r["conflict"]]
    limit = minutes(day_end)
    moved, unresolved = [], []
    for r in rows:
        if not r["conflict"]:
            continue
        length = minutes(r["end_time"]) - minutes(r["start_time"])
        cursor = minutes(r["start_time"])
        placed = None
        while cursor + length <= limit:
            hit = next((b for b in busy if overlaps(cursor, cursor + length, b[0], b[1])), None)
            if hit is None:
                placed = cursor
                break
            cursor = hit[1]
        if placed is None:
            unresolved.append(r["id"])
            continue
        db.execute("UPDATE schedule_blocks SET start_time=?, end_time=?, conflict=0 WHERE id=?",
                   (clock(placed), clock(placed + length), r["id"]))
        busy.append((placed, placed + length, r["id"]))
        moved.append(r["id"])
    recompute_conflicts(db, user_id, day)
    return {"moved": moved, "unresolved": unresolved}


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


def memory_blocked_windows(db, user_id: int, day: str) -> list[tuple[int, int]]:
    """Read active schedule rules as half-open minute windows on the user's local day."""
    weekday = date.fromisoformat(day).weekday()
    rows = db.execute(
        "SELECT rule_json FROM companion_memories WHERE user_id=? AND active=1 "
        "AND category IN ('preference','schedule_rule') AND TRIM(rule_json) NOT IN ('', '{}')",
        (user_id,),
    ).fetchall()
    windows = []
    for row in rows:
        try:
            rule = json.loads(row["rule_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(rule, dict):
            continue
        days = rule.get("blocked_weekdays")
        if not isinstance(days, list) or not any(type(day) is int and day == weekday for day in days):
            continue
        start, end = rule.get("start_min"), rule.get("end_min", 1440)
        if start is None and type(rule.get("after_hour")) is int:
            start = rule["after_hour"] * 60
        if type(start) is int and type(end) is int and 0 <= start < end <= 1440:
            windows.append((start, end))
    return windows


def _busy_windows(db, user_id: int, day: str, exclude_block_id: int | None = None) -> list[tuple[int, int]]:
    rows = db.execute(
        "SELECT id, start_time, end_time FROM schedule_blocks WHERE user_id=? AND date=? AND track='human'",
        (user_id, day),
    ).fetchall()
    busy = [(minutes(r["start_time"]), minutes(r["end_time"])) for r in rows if r["id"] != exclude_block_id]
    return sorted(busy + memory_blocked_windows(db, user_id, day))


def is_slot_free(db, user_id: int, day: str, start: str, end: str, exclude_block_id: int | None = None) -> bool:
    start_min, end_min = minutes(start), minutes(end)
    return 0 <= start_min < end_min <= 1440 and not any(
        overlaps(start_min, end_min, busy_start, busy_end)
        for busy_start, busy_end in _busy_windows(db, user_id, day, exclude_block_id)
    )


def find_free_slots(db, user_id: int, day: str, duration_min: int = 60, day_start: str = "09:00", day_end: str = "20:30") -> list[dict]:
    """Return non-overlapping slots avoiding personal calendar blocks and active memory rules."""
    if duration_min <= 0:
        return []
    busy = _busy_windows(db, user_id, day)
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
    return slots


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
        if not dt_start:
            continue
        if not dt_end or dt_end <= dt_start:
            dt_end = dt_start + timedelta(minutes=60)
        start_s = dt_start.strftime("%H:%M")
        end_s = dt_end.strftime("%H:%M") if dt_end.date() == dt_start.date() else "23:30"
        if minutes(end_s) <= minutes(start_s):
            end_s = clock(min(minutes(start_s) + 60, 23 * 60 + 30))
        events.append({"date": dt_start.date().isoformat(), "start": start_s, "end": end_s, "title": summary})
    return events


def day_timezone_jump(db, user_id: int, day: str) -> dict | None:
    """Detect if the user has a cross-timezone transit flight departing on `day`."""
    rows = db.execute(
        "SELECT t.*, p.start_date FROM trip_items t JOIN projects p ON p.id=t.project_id "
        "JOIN project_members m ON m.project_id=p.id "
        "WHERE m.user_id=? AND p.domain='trip' AND t.kind='transit' AND t.origin_tz!='' AND t.dest_tz!='' AND t.origin_tz!=t.dest_tz",
        (user_id,),
    ).fetchall()
    for r in rows:
        if not r["start_date"]:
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
