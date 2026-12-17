"""Final, account-scoped validation for notification pickup and notification-center cleanup."""

import re
from datetime import datetime
from zoneinfo import ZoneInfo

from . import notify, trip_notifications, webpush

HANDLE = re.compile(r"wp\.[A-Za-z0-9_-]{32}|dp\.[1-9][0-9]{0,17}")


def _is_morning(row):
    # Pre-upgrade briefings shared a generic tag with unrelated import receipts.
    return row["tag"].startswith("orbit-morning-") or (
        row["tag"] == "orbit-briefing" and row["title"].startswith(("Morning briefing (", "晨间简报（"))
    )


def current(db, uid, rows, stamp, *, trips=None):
    """Return current copies in input order. Only mutate unconsumed envelopes under the pickup lock."""
    if not rows or not webpush.device_notifications_enabled(db, uid):
        return []
    user = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
    if not user:
        return []
    user = dict(user)
    local = datetime.fromtimestamp(stamp, ZoneInfo(user["home_timezone"]))
    day, hm = local.date().isoformat(), local.strftime("%H:%M")
    summary = bool(user["notify_summary"])
    muted = summary or notify.in_quiet_hours(user["quiet_hours"], hm) or (
        user["focus_dnd"] and notify._in_active_focus(db, uid, day, hm, stamp))
    briefing = None
    valid = []
    for row in rows:
        pending = row["delivered_at"] is None
        travel = row["tag"].startswith("orbit-trip-") or row["url"].startswith("/?trip_reminder=")
        morning = _is_morning(row)
        # Only these tags mean "replace this slot". Import receipts can
        # share the same tag and URL while describing independent actions.
        if (travel or row["tag"].startswith("orbit-morning-") or row["tag"] == "orbit-test") and db.execute(
            "SELECT 1 FROM direct_notification_queue WHERE user_id=? AND subscription_id=? "
            "AND tag=? AND id>? AND delivered_at IS NOT NULL LIMIT 1",
            (uid, row["subscription_id"], row["tag"], row["id"]),
        ).fetchone():
            continue
        if row["tag"] == notify.INGEST_TAG:
            if row["ingest_user_id"] != uid or not notify.ingest_access(db, uid, row["url"], row["ingest_project_id"]):
                continue
        elif row["tag"] == "orbit-briefing" and row["url"] in ("/#trips", "/#life", "/#work"):
            # Legacy shortcut receipts lack proof of the originating trip and token.
            continue
        elif not travel and not morning:
            valid.append(row)
            continue
        events = []
        if travel:
            if trips is None:
                trips = trip_notifications.current_push_events(db, user, stamp)
            events = trips.get((row["subscription_id"], row["tag"], row["url"]))
            if not events:
                continue
        elif morning and row["tag"] != notify.morning_tag(user, local):
            # Never reuse a queued briefing after a calendar day or time-zone change.
            continue
        if muted and not (travel and user["notify_urgent"] in ("travel", "all")):
            if pending:
                if travel:
                    for event in events:
                        notify._hold(db, uid, user["home_timezone"], event.project_id, summary, stamp,
                                     (event.hold_topic, int(event.expires.timestamp())))
                else:
                    notify._hold(db, uid, user["home_timezone"], None, summary, stamp, None)
            continue
        if morning:
            if briefing is None:
                briefing = notify.morning_copy(db, user, local)
            lang = "en" if user["locale"] == "en" else "zh"
            title, body = briefing[0][lang][:120], briefing[1][lang][:240]
            if (row["title"], row["body"]) != (title, body):
                if not pending:
                    continue  # An already visible stale preview can only be withdrawn.
                db.execute("UPDATE direct_notification_queue SET title=?,body=? WHERE user_id=? AND id=? "
                           "AND delivered_at IS NULL", (title, body, uid, row["id"]))
                row = dict(row, title=title, body=body)
        valid.append(row)
    return valid


def take_current(db, uid, rows, stamp, *, trips=None):
    visible = current(db, uid, rows, stamp, trips=trips)
    keep = {r["id"] for r in visible}
    db.executemany("DELETE FROM direct_notification_queue WHERE id=? AND user_id=? AND delivered_at IS NULL",
                   [(r["id"], uid) for r in rows if r["id"] not in keep])
    return visible


def active_handles(db, uid, handles, stamp):
    """Only return caller-provided handles for previously fetched, still authorized copies."""
    direct = [int(h[3:]) for h in handles if h.startswith("dp.")]
    web = [h for h in handles if h.startswith("wp.")]
    clauses = []
    if direct:
        marks = ",".join("?" for _ in direct)
        clauses.append(f"(q.id IN ({marks}) AND (s.direct_client_id=q.client_id "
                       "OR s.endpoint='orbit-direct://'||q.client_id))")
    if web:
        marks = ",".join("?" for _ in web)
        clauses.append(f"q.client_id IN ({marks})")
    if not clauses:
        return []
    rows = db.execute(
        "SELECT q.* FROM direct_notification_queue q JOIN push_subscriptions s "
        "ON s.id=q.subscription_id AND s.user_id=q.user_id WHERE q.user_id=? AND q.created_at>=? "
        "AND q.delivered_at IS NOT NULL AND (" + " OR ".join(clauses) + ")",
        (uid, stamp - 86400, *direct, *web),
    ).fetchall()
    active = {r["client_id"] if r["client_id"].startswith("wp.") else f"dp.{r['id']}"
              for r in current(db, uid, rows, stamp)}
    return [key for key in handles if key in active]
