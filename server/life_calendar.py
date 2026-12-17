"""Read-only meeting proposals from Orbit's local calendars."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from . import google_link, schedule, trip_status

UNCHECKED = {
    "zh": "部分时段的 Google 忙闲尚未核实，请先查询当天的 Google 忙闲。",
    "en": "Google availability is unknown for some times. Check Google free/busy for that day.",
}


def delegation_version(row):
    if row is None:
        return "new"
    # Only permission state participates, never a contact's display name or clock.
    keys = ("host_user_id", "grantee_user_id", "created_at", "allow_view_schedule", "schedule_detail_tier",
            "include_trips", "allow_propose", "access_revision") if "grantee_user_id" in row.keys() else row.keys()
    return hashlib.sha256(json.dumps([row[k] for k in keys]).encode()).hexdigest()


def proposal_slot(slot, home, peer):
    def times(zone):
        a, b = (t.astimezone(ZoneInfo(zone)) for t in slot)
        return {"date": a.date().isoformat(), "start": a.strftime("%H:%M"), "end": b.strftime("%H:%M")}

    return {**times(home), "peer": times(peer), "utc_start": int(slot[0].timestamp())}


def _private_windows(db, user, day):
    uid, zone = user['id'], user['home_timezone']
    occupied, unchecked = google_link.private_minutes(db, uid, day, zone)
    local = [
        (schedule.minutes(b['start']), schedule.minutes(b['end']))
        for b in schedule.blocks_for_day(db, uid, day, zone) if b['track'] == 'human'
    ] + schedule.memory_blocked_windows(db, uid, day)
    return local + occupied, unchecked


def excluded_windows(db, user, day):
    """Exclude unchecked time from suggestions without marking it as a conflict."""
    busy, unchecked = _private_windows(db, user, day)
    return busy + unchecked


def projection(start, end, zone):
    """Return comparable local windows, declining slots across a clock change."""
    first, last = start.astimezone(zone), end.astimezone(zone)
    if first.utcoffset() != last.utcoffset():
        return []
    a, b = first.hour * 60 + first.minute, last.hour * 60 + last.minute
    if first.date() == last.date():
        return [(first.date(), a, b)] if a < b else []
    return [(first.date(), a, 1440), (last.date(), 0, b)]


def wall_time(day, clock, zone, offset=None):
    if offset is None:
        return trip_status.scheduled_local(day, clock, zone)
    try:
        wall = datetime.fromisoformat(f'{day}T{clock}')
    except ValueError:
        return None
    tz = ZoneInfo(zone)
    for fold in (0, 1):
        at = wall.replace(tzinfo=tz, fold=fold)
        if at.utcoffset() == offset and at.astimezone(UTC).astimezone(tz).replace(tzinfo=None) == wall:
            return at
    return None


def candidates(db, user, host, grant, day, zone, start, end, length, now, preferred=None, offset=None,
               *, unchecked_days=None):
    """A missing result means the peer permission changed and this computation must be discarded."""
    def still_shared():
        if host is None:
            return grant is None
        if grant is None:
            return False
        return db.execute(
            "SELECT 1 FROM user_delegation_grants g JOIN users h ON h.id=g.host_user_id "
            "JOIN users v ON v.id=g.grantee_user_id WHERE h.id=? AND v.id=? AND h.is_active=1 "
            "AND v.is_active=1 AND g.allow_view_schedule=1 AND g.include_trips=? "
            "AND h.home_timezone=? AND v.home_timezone=?",
            (host["id"], user["id"], grant["include_trips"], host["home_timezone"], user["home_timezone"]),
        ).fetchone() is not None

    if not still_shared():
        return None
    mine = ZoneInfo(user['home_timezone'])
    peer = ZoneInfo(host['home_timezone']) if host else None
    mine_by_day, peer_by_day = {}, {}

    def available(a, b, tz, cache, shared=False):
        segments = projection(a, b, tz)
        # Both sides of an Orbit proposal must fit an unambiguous, single local calendar day.
        if not segments or (peer and len(segments) != 1):
            return False
        if peer:
            for instant in (a, b):
                local = instant.astimezone(tz)
                if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
                    return False
        for d, lo, hi in segments:
            if lo == hi:
                continue
            if d not in cache:
                if shared:
                    cache[d] = schedule.shared_busy_windows(db, host, d, bool(grant["include_trips"])), ()
                else:
                    cache[d] = _private_windows(db, user, d.isoformat())
            busy, unchecked = cache[d]
            if any(schedule.overlaps(lo, hi, x, y) for x, y in unchecked):
                if unchecked_days is not None:
                    unchecked_days.add(d)
                return False
            if any(schedule.overlaps(lo, hi, x, y) for x, y in busy):
                return False
        return True

    def slot(minute, requested_offset=None):
        at = wall_time(day, schedule.clock(minute), zone, requested_offset)
        if at is None or at <= now.astimezone(UTC):
            return None
        a = at.astimezone(UTC)
        b = a + timedelta(minutes=length)
        end_local = b.astimezone(ZoneInfo(zone))
        if end_local.date() != day or schedule.minutes(end_local.strftime('%H:%M')) != minute + length:
            return None
        if available(a, b, mine, mine_by_day) and (not peer or available(a, b, peer, peer_by_day, True)):
            return a, b
        return None

    suggestions = []
    if preferred is not None and (requested := slot(preferred, offset)):
        suggestions.append(requested)
    cursor, until = schedule.minutes(start), schedule.minutes(end)
    if preferred is not None:
        cursor = max(cursor, preferred + (length if suggestions else 0))
    while cursor + length <= until and len(suggestions) < 3:
        fit = slot(cursor)
        if fit:
            suggestions.append(fit)
        cursor += length if fit else 1
    return suggestions if still_shared() else None


def label(slot, zone):
    a, b = (t.astimezone(ZoneInfo(zone)) for t in slot)
    end = b.strftime('%Y-%m-%d %H:%M' if a.date() != b.date() else '%H:%M')
    offset = a.strftime('%z')
    return f'{a:%Y-%m-%d %H:%M}–{end} {zone} (UTC{offset[:3]}:{offset[3:]})'
