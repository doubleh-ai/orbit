"""Read-only meeting proposals from Orbit's local calendars."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from . import google_link, schedule, trip_status


def local_windows(db, user, day):
    uid, zone = user['id'], user['home_timezone']
    return [
        (schedule.minutes(b['start']), schedule.minutes(b['end']))
        for b in schedule.blocks_for_day(db, uid, day, zone) if b['track'] == 'human'
    ] + schedule.memory_blocked_windows(db, uid, day) + google_link.busy_minutes(db, uid, day, zone)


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


def candidates(db, user, host, grant, day, zone, start, end, length, now, preferred=None, offset=None):
    mine = ZoneInfo(user['home_timezone'])
    peer = ZoneInfo(host['home_timezone']) if host else None
    mine_by_day, peer_by_day = {}, {}

    def available(a, b, tz, cache, shared=False):
        segments = projection(a, b, tz)
        if not segments:
            return False
        for d, lo, hi in segments:
            if lo == hi:
                continue
            if d not in cache:
                if shared:
                    view = schedule.shared_schedule_view(
                        db, host, d, str(tz), True, 'free_busy', bool(grant[0]), False, now_utc=now,
                    )
                    cache[d] = [(schedule.minutes(x['start']),
                                 1440 if x['end'] == '23:59' else schedule.minutes(x['end']))
                                for x in view['days'][0]['blocks']]
                else:
                    cache[d] = local_windows(db, user, d.isoformat())
            if any(schedule.overlaps(lo, hi, x, y) for x, y in cache[d]):
                return False
        return True

    def slot(minute, requested_offset=None):
        at = wall_time(day, schedule.clock(minute), zone, requested_offset)
        if at is None or at < now.astimezone(UTC):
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
    return suggestions


def label(slot, zone):
    a, b = (t.astimezone(ZoneInfo(zone)) for t in slot)
    end = b.strftime('%Y-%m-%d %H:%M' if a.date() != b.date() else '%H:%M')
    offset = a.strftime('%z')
    return f'{a:%Y-%m-%d %H:%M}–{end} {zone} (UTC{offset[:3]}:{offset[3:]})'
