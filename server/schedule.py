"""Schedule helpers: conflicts, reflow, ICS."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo


def minutes(value: str) -> int:
    h, m = value.split(":")
    return int(h) * 60 + int(m)


def clock(total: int) -> str:
    return f"{total // 60:02d}:{total % 60:02d}"


def overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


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
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", " ")


def ics_feed(rows, owner: str, tz: str = "Asia/Shanghai") -> str:
    zone = ZoneInfo(tz)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//doubleh//Orbit//EN", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:Orbit · {_ics_text(owner)}"]
    for r in rows:
        day = date.fromisoformat(r["date"])

        def utc(value: str) -> str:
            h, m = value.split(":")
            return datetime.combine(day, time(int(h), int(m)), tzinfo=zone).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

        lines += [
            "BEGIN:VEVENT",
            f"UID:orbit-block-{r['id']}@orbit.example.com",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{utc(r['start_time'])}",
            f"DTEND:{utc(r['end_time'])}",
            f"SUMMARY:{_ics_text(r['title_en'])}",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
