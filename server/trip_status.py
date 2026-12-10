"""Per-traveler departure and return boundaries in the booking's local time zone."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from . import timezones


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
        depart = _instant(local_day, item["start_time"], origin)
        arrive = _instant(arrival_day, item["end_time"], dest) if item["end_time"] else _after_day(arrival_day, dest)
        codes = travel.infer_transit_codes(item["title_zh"], item["title_en"], item["meta_zh"])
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
        if project["domain"] != "trip" or not project["end_date"]:
            continue
        window = personal_window(db, project, user["username"], user["home_timezone"])
        if window and now < window.until:
            candidates.append((window.departure.astimezone(UTC), project["id"], project, window))
    if not candidates:
        return None
    _, _, project, window = min(candidates, key=lambda c: (c[0] > now, c[0], c[1]))
    return {"project_id": project["id"], "name": project["name"], "destination": project["destination"],
            "timezone": project["timezone"], **window.status(now)}
