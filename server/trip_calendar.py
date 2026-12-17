"""Translate local calendar dates into trip-relative days without moving existing bookings."""

import time
from datetime import date, timedelta


class TripCalendarError(ValueError):
    pass


def _day(value):
    if not value:
        return None
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value:
            return result
    except (ValueError, TypeError):
        pass
    raise TripCalendarError("Use a valid trip date in YYYY-MM-DD format.")


def _add_days(day, offset):
    try:
        return day + timedelta(days=offset)
    except OverflowError as exc:
        raise TripCalendarError("Trip dates are outside the supported calendar.") from exc


def _extent(db, pid):
    return db.execute(
        "SELECT min(min(day_index,day_index+min(day_offset,0))), "
        "max(max(day_index+max(day_offset,0),end_day)) FROM trip_items "
        "WHERE project_id=? AND kind!='checklist' AND day_index>0", (pid,),
    ).fetchone()


def set_trip_window(db, project, start_date, end_date):
    start, end = _day(start_date), _day(end_date)
    old = _day(project["start_date"])
    if start and end and end < start:
        raise TripCalendarError("Trip end date must be on or after its start date.")
    first, last = _extent(db, project["id"])
    delta = (old - start).days if old and start else 0
    if first is not None:
        if old and not start:
            raise TripCalendarError("The trip has dated itinerary items. Keep a start date.")
        if first + delta < 1 or (start and end and _add_days(start, last + delta - 1) > end):
            raise TripCalendarError("The requested trip dates exclude an existing booking. Adjust that booking first.")
        if delta > 0 and last + delta > max(60, last):
            raise TripCalendarError("Existing bookings would fall outside the supported trip-day range.")
    if delta:
        db.execute(
            "UPDATE trip_items SET day_index=day_index+?, end_day=CASE WHEN end_day>0 THEN end_day+? ELSE 0 END "
            "WHERE project_id=? AND kind!='checklist' AND day_index>0", (delta, delta, project["id"]),
        )
    db.execute("UPDATE projects SET start_date=?,end_date=?,updated_at=? WHERE id=?",
               (start_date, end_date, int(time.time()), project["id"]))


def booking_window(db, project, iso_day, *, duration_days=0):
    """Check a proposed date range without mutating the trip during a preview."""
    departure = _day(iso_day)
    if not project or not departure:
        raise TripCalendarError("A dated booking needs a trip and a valid departure date.")
    arrival = _add_days(departure, duration_days)
    old_start, old_end = _day(project["start_date"]), _day(project["end_date"])
    start = min(old_start or departure, departure, arrival)
    end = max(old_end or departure, departure, arrival)
    if (end - start).days >= 60:
        raise TripCalendarError("Dated bookings must fit within a 60-day trip window.")
    if (project["start_date"], project["end_date"]) != (start.isoformat(), end.isoformat()):
        # Historical relative-day rows can extend beyond the old end date or belong to an undated trip.
        _, last = _extent(db, project["id"])
        if last:
            end = max(end, _add_days(old_start or start, last - 1))
        if (end - start).days >= 60:
            raise TripCalendarError("Dated bookings must fit within a 60-day trip window.")
    return start.isoformat(), end.isoformat(), (departure - start).days + 1


def ensure_trip_date(db, project_id, iso_day, *, duration_days=0):
    """In the caller's transaction, include the item and checkout/arrival in the group window."""
    project = db.execute("SELECT id,start_date,end_date FROM projects WHERE id=? AND domain='trip'",
                         (project_id,)).fetchone()
    start, end, day_index = booking_window(db, project, iso_day, duration_days=duration_days)
    if (project["start_date"], project["end_date"]) != (start, end):
        set_trip_window(db, project, start, end)
    return day_index


def align_for_merge(db, target, source):
    """Align both calendars, keeping the target rows' absolute dates and each source item's day offset."""
    source_start, target_start = _day(source["start_date"]), _day(target["start_date"])
    if not source_start and not target_start:
        return 0
    first = min(d for d in (source_start, target_start) if d)
    last = first
    for project in (source, target):
        _, item_end = _extent(db, project["id"])
        anchor = _day(project["start_date"]) or first
        last = max(last, _day(project["end_date"]) or anchor, _add_days(anchor, max(0, (item_end or 1) - 1)))
    if (last - first).days >= 60:
        raise TripCalendarError("These trips do not fit in one 60-day calendar.")
    set_trip_window(db, target, first.isoformat(), last.isoformat())
    return ((source_start or first) - first).days
