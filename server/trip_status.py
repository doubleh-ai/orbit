"""Per-traveler departure and return boundaries in the booking's local time zone."""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import timezones, trip_calendar

GROUND_TRANSIT = re.compile(
    r"高铁|动车|新干线|火车|列车|地铁|巴士|大巴|公交|轮渡|打车|出租车|接送?机|送机|接驳|机场班车|机场接送|空港バス|(?:机场|空港)快[线線]|"
    r"\b(?:rail|train|bus|ferry|shinkansen|subway|metro|taxi|cab|shuttle|airport (?:express|transfer|pick-?up))\b",
    re.I,
)

INACTIVE_STATUSES = frozenset({"completed", "archived", "cancelled", "canceled"})


@dataclass(frozen=True)
class TripWindow:
    departure: datetime
    until: datetime  # exclusive, including the final day when only dates are available
    last_date: date

    def status(self, now):
        return {"active": self.departure <= now < self.until,
                "start_date": self.departure.date().isoformat(), "end_date": self.last_date.isoformat(),
                "starts_at": self.departure.isoformat(), "ends_at": self.until.isoformat(),
                "departure_tz": self.departure.tzinfo.key,
                "days_until": max(0, (self.departure.date() - now.astimezone(self.departure.tzinfo).date()).days)}


def _instant(day, clock, zone):
    return datetime.combine(day, time.fromisoformat(clock) if clock else time.min, tzinfo=zone)


def scheduled_local(day: date, clock: str, zone_name: str) -> datetime | None:
    """Resolve a wall clock only when its IANA zone gives one valid instant."""
    if not clock or not timezones.valid_tz(zone_name):
        return None
    try:
        wall_time = time.fromisoformat(clock)
        if wall_time.tzinfo is not None:
            return None
        wall = datetime.combine(day, wall_time)
        zone = ZoneInfo(zone_name)
        local = wall.replace(tzinfo=zone)
        if local.utcoffset() != local.replace(fold=1).utcoffset():
            return None
        if local.astimezone(UTC).astimezone(zone).replace(tzinfo=None) == wall:
            return local
    except (ValueError, OverflowError):
        return None
    return None


def is_rail(item) -> bool:
    """Accept a stored row or a booking draft without depending on a new DB column."""
    from . import travel

    if not isinstance(item, dict):
        item = dict(item)
    if item.get("kind") in ("train", "rail") or item.get("transport_mode") == "rail":
        return True
    title = item.get("title") or ""
    if isinstance(title, dict):
        title = " ".join(str(title.get(lang) or "") for lang in ("zh", "en"))
    return travel.is_rail_transit(
        item.get("title_zh") or title, item.get("title_en") or "", item.get("meta_zh") or "",
        item.get("code_badge") or item.get("badge") or "",
    )


def is_ground_transit(item) -> bool:
    """Exclude the same ground transfers from flight reminders and arrival forms."""
    return bool(GROUND_TRANSIT.search(f"{item['title_zh']} {item['title_en']}")) or is_rail(item)


def transit_zones(item) -> tuple[str, str]:
    """Use each booked zone independently, then the local airport catalog."""
    from . import travel

    if not isinstance(item, dict):
        item = dict(item)
    origin_tz, dest_tz = item.get("origin_tz", ""), item.get("dest_tz", "")
    if not timezones.valid_tz(origin_tz) or not timezones.valid_tz(dest_tz):
        origin, dest = travel.infer_transit_codes(item.get("title_zh", ""), item.get("title_en", ""),
                                                  item.get("meta_zh", ""), item.get("code_badge") or item.get("badge", ""))
        if not timezones.valid_tz(origin_tz):
            origin_tz = travel.AIRPORTS.get(origin, {}).get("tz", "")
        if not timezones.valid_tz(dest_tz):
            dest_tz = travel.AIRPORTS.get(dest, {}).get("tz", "")
    return origin_tz, dest_tz


def scheduled_transit(project, item, *, validate=False) -> tuple[datetime | None, datetime | None]:
    """Keep unknown times unknown. Reject contradictory complete edits before saving."""
    try:
        if item["day_index"] < 1:
            return None, None
        day = date.fromisoformat(project["start_date"]) + timedelta(days=item["day_index"] - 1)
        arrival_day = day + timedelta(days=item["day_offset"])
    except (ValueError, TypeError, OverflowError):
        return None, None
    origin_tz, dest_tz = transit_zones(item)
    depart = scheduled_local(day, item["start_time"], origin_tz)
    arrive = scheduled_local(arrival_day, item["end_time"], dest_tz)
    if validate and origin_tz and dest_tz and item["start_time"] and item["end_time"] and not (depart and arrive):
        raise trip_calendar.TripCalendarError("Check the local flight times and time zones around daylight saving.")
    if depart is not None and arrive is not None and arrive.astimezone(UTC) <= depart.astimezone(UTC):
        if validate:
            raise trip_calendar.TripCalendarError("Arrival must be after departure. Check the arrival day and time zones.")
        arrive = None
    return depart, arrive


def _after_day(day, zone):
    if day == date.max:
        return datetime.combine(day, time.max, tzinfo=zone)
    return _instant(day + timedelta(days=1), "", zone)


def personal_window(db, project, username, home_tz):
    from . import travel  # The booking parser also imports schedule helpers at initialization.

    if not project["start_date"]:
        return None
    base = date.fromisoformat(project["start_date"])
    group_end = date.fromisoformat(project["end_date"] or project["start_date"])
    zone = ZoneInfo(project["timezone"] if timezones.valid_tz(project["timezone"]) else home_tz)
    rows = db.execute(
        "SELECT * FROM trip_items WHERE project_id=? AND kind IN ('transit','activity','stay') AND day_index>0",
        (project["id"],),
    ).fetchall()
    items = [dict(row) for row in rows if travel.item_applies_to_traveler(dict(row), username)]
    if not items:
        return None if rows else TripWindow(_instant(base, "", zone), _after_day(group_end, zone), group_end)

    # On a flight day, the scheduled departure is stronger evidence than an untimed hotel or activity.
    flights = []
    itinerary_days = []
    for item in items:
        local_day = base + timedelta(days=item["day_index"] - 1)
        last_day = base + timedelta(days=max(item["day_index"], item["end_day"]) - 1)
        itinerary_days.append((local_day, last_day))
        if item["kind"] != "transit":
            continue
        origin = ZoneInfo(item["origin_tz"]) if timezones.valid_tz(item["origin_tz"]) else zone
        dest = ZoneInfo(item["dest_tz"]) if timezones.valid_tz(item["dest_tz"]) else origin
        arrival_day = local_day + timedelta(days=item["day_offset"])
        departure, arrival = scheduled_transit(project, item)
        depart = departure or _instant(local_day, "", origin)
        arrive = arrival or _after_day(arrival_day, dest)
        codes = travel.infer_transit_codes(item["title_zh"], item["title_en"], item["meta_zh"], item["code_badge"])
        flights.append((depart, arrive, arrival_day, codes))

    first_day = min(day for day, _ in itinerary_days)
    departure = _instant(first_day, "", zone)
    last_activity = max(end for _, end in itinerary_days)
    last_date = group_end
    until = _after_day(group_end, zone)
    if flights:
        first = min(flights, key=lambda f: f[0].astimezone(UTC))
        last = max(flights, key=lambda f: f[1].astimezone(UTC))
        if first[0].date() == first_day:
            departure = first[0]
        # An outbound ticket alone does not establish a return. Keep the planning end in that case.
        same_airport = bool(first[3][0] and first[3][0] == last[3][1])
        back_in_zone = last[0].tzinfo != last[1].tzinfo and last[1].tzinfo.key == home_tz
        if len(flights) > 1 and (same_airport or back_in_zone) and last[2] >= last_activity and last[1] > departure:
            until, last_date = last[1], last[2]
    return TripWindow(departure, until, last_date)


def current_shield(db, projects, user, now):
    candidates = []
    for project in projects:
        if project["domain"] != "trip" or project["status"] in INACTIVE_STATUSES or not project["end_date"]:
            continue
        window = personal_window(db, project, user["username"], user["home_timezone"])
        if window and now < window.until:
            candidates.append((window.departure.astimezone(UTC), project["id"], project, window))
    if not candidates:
        return None
    _, _, project, window = min(candidates, key=lambda c: (c[0] > now, c[0], c[1]))
    return {"project_id": project["id"], "name": project["name"], "destination": project["destination"],
            "timezone": project["timezone"], **window.status(now)}
