"""IANA timezone helpers: snapshots, golden overlap windows and conversions."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

COMMON_TIMEZONES = [
    "Asia/Shanghai", "Asia/Tokyo", "Asia/Singapore", "Europe/London", "Europe/Berlin",
    "America/New_York", "America/Los_Angeles", "Australia/Sydney", "UTC",
]
_CITY = {
    "Asia/Shanghai": "SHA", "Asia/Tokyo": "TYO", "Asia/Singapore": "SIN", "Europe/London": "LON",
    "Europe/Berlin": "BER", "America/New_York": "NYC", "America/Los_Angeles": "LAX",
    "Australia/Sydney": "SYD", "UTC": "UTC",
}
AWAKE_START, AWAKE_END = 8 * 60, 20 * 60 + 30  # collaborative hours, local minutes


def valid_tz(name: str) -> bool:
    if not isinstance(name, str) or not name or len(name) > 40 or not all(c.isalnum() or c in "/_+-" for c in name):
        return False
    try:
        ZoneInfo(name)
    except Exception:
        return False
    return True


def city_code(tz: str) -> str:
    return _CITY.get(tz) or tz.split("/")[-1][:3].upper()


def offset_label(tz: str, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    total = int(now.astimezone(ZoneInfo(tz)).utcoffset().total_seconds() // 60)
    sign = "+" if total >= 0 else "-"
    hours, minutes = divmod(abs(total), 60)
    return f"UTC{sign}{hours}" + (f":{minutes:02d}" if minutes else "")


def tz_snapshot(tz: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    local = now.astimezone(ZoneInfo(tz))
    minute = local.hour * 60 + local.minute
    if 510 <= minute < 1170:
        state = "work"
    elif 420 <= minute < 510 or 1170 <= minute < 1380:
        state = "evening"
    else:
        state = "quiet"
    return {"tz": tz, "city": city_code(tz), "offset": offset_label(tz, now), "local_time": local.strftime("%H:%M"),
            "date": local.date().isoformat(), "state": state}


def today_in(tz: str, now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).astimezone(ZoneInfo(tz)).date().isoformat()


def convert_hhmm(hhmm: str, from_tz: str, to_tz: str, ref_date: date) -> tuple[str, int]:
    hour, minute = (int(x) for x in hhmm.split(":"))
    source = datetime.combine(ref_date, time(hour, minute), tzinfo=ZoneInfo(from_tz))
    target = source.astimezone(ZoneInfo(to_tz))
    return target.strftime("%H:%M"), (target.date() - ref_date).days


def golden_overlap(home_tz: str, peer_tzs: list[str], ref_date: date) -> list[dict]:
    """Windows (home-time HH:MM) in which home and every peer are within collaborative hours."""
    zones = [ZoneInfo(home_tz)] + [ZoneInfo(t) for t in dict.fromkeys(peer_tzs) if t != home_tz]
    base = datetime.combine(ref_date, time(0), tzinfo=ZoneInfo(home_tz)).astimezone(UTC)
    windows: list[list[int]] = []
    for slot in range(48):
        instant = base + timedelta(minutes=30 * slot)
        ok = True
        for zone in zones:
            local = instant.astimezone(zone)
            minute = local.hour * 60 + local.minute
            if not AWAKE_START <= minute <= AWAKE_END - 30:
                ok = False
                break
        if not ok:
            continue
        home_minute = instant.astimezone(zones[0]).hour * 60 + instant.astimezone(zones[0]).minute
        if windows and windows[-1][1] == home_minute:
            windows[-1][1] = home_minute + 30
        else:
            windows.append([home_minute, home_minute + 30])

    def label(total: int) -> str:
        return f"{min(total, 1440) // 60:02d}:{min(total, 1440) % 60:02d}"

    return [{"start": label(a), "end": label(b)} for a, b in windows]
