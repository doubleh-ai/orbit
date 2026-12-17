"""Notification quiet-hours gateway, morning briefing generator, and optional webhook delivery."""

from __future__ import annotations

import json
import secrets
import socket
import sqlite3
import urllib.error
from urllib.parse import parse_qs, urlsplit
import time
import urllib.request
from datetime import date, datetime, timedelta
from hashlib import sha256
from zoneinfo import ZoneInfo

from . import heartbeat, notification_http, schedule, timezones, webpush
from .db import get_db

INGEST_TAG = "orbit-quick-import"


def ingest_access(db, uid, url, project_id):
    """Check the shortcut's original scope at dispatch, pickup and click."""
    if project_id is None:
        return url in ("/#work", "/#life")
    return url == "/#trips" and db.execute(
        "SELECT 1 FROM project_members m JOIN projects p ON p.id=m.project_id "
        "WHERE m.project_id=? AND m.user_id=? AND m.role IN ('owner','editor') AND p.domain='trip'",
        (project_id, uid),
    ).fetchone() is not None


def reconcile_life_notices(db, uid, now: datetime | None = None) -> int:
    """Retire only machine-generated reminders for obsolete or already handled signals."""
    rows = db.execute("""
        SELECT id, CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.duty_key') END AS signal
        FROM triage_items WHERE user_id=? AND kind='duty_reminder' AND status IN ('pending','snoozed')
          AND (signal GLOB 'vault:[0-9]*:????-??-??' OR signal GLOB 'habit_evening:*:????-??-??'
               OR signal GLOB 'rhythm_fatigue:*:????-??-??')
        ORDER BY status='snoozed' DESC, snooze_count DESC, id
    """, (uid,)).fetchall()
    if not rows:
        return 0
    zone = db.execute("SELECT home_timezone FROM users WHERE id=?", (uid,)).fetchone()[0]
    today = now.astimezone(ZoneInfo(zone)).date() if now else datetime.now(ZoneInfo(zone)).date()
    day = today.isoformat()
    retained, obsolete = set(), []
    for row in rows:
        key = row["signal"]
        kind, ref, stamp = key.split(":", 2)
        current = stamp == day
        if kind == "vault":
            current = stamp >= day and db.execute(
                "SELECT 1 FROM life_vault WHERE user_id=? AND id=? AND kind='document' AND expiry_date=?",
                (uid, ref, stamp),
            ).fetchone()
        elif kind == "habit_evening":
            current = current and db.execute("""
                SELECT 1 FROM habits h WHERE user_id=? AND id=? AND active=1 AND (cadence='daily' OR ?<5)
                  AND NOT EXISTS (SELECT 1 FROM habit_logs l WHERE l.user_id=h.user_id AND l.habit_id=h.id
                                  AND l.log_date=? AND l.done=1)
                  AND NOT EXISTS (SELECT 1 FROM assistant_pauses p WHERE p.user_id=h.user_id AND p.day=?)
            """, (uid, ref, today.weekday(), day, day)).fetchone()
        if current and key not in retained:
            retained.add(key)
        else:
            obsolete.append((row["id"], uid))
    db.executemany("""
        UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0,
        payload_json=json_remove(payload_json,'$.duty_key') WHERE id=? AND user_id=? AND status IN ('pending','snoozed')
    """, obsolete)
    return len(obsolete)


def _pending_count(db, uid, now: datetime | None = None):
    # A digest or a push can run before the next visit to Today.
    from . import followups
    followups.due(db, uid, now=now)
    heartbeat.reconcile_stalled(db, uid)
    heartbeat.reconcile_conflict_notices(db, uid)
    reconcile_life_notices(db, uid, now)
    return db.execute("""
        SELECT COUNT(*) FROM triage_items i WHERE user_id=? AND tier='action' AND status='pending'
        AND (project_id IS NULL OR EXISTS (SELECT 1 FROM project_members m
             WHERE m.user_id=i.user_id AND m.project_id=i.project_id))
    """, (uid,)).fetchone()[0]


def policy(db, uid):
    row = db.execute("SELECT notify_summary,notify_urgent FROM users WHERE id=?", (uid,)).fetchone()
    return {"summary_only": bool(row[0]), "urgent": row[1]}


def set_policy(db, uid, *, summary_only=None, urgent=None):
    if urgent is not None and urgent not in ("none", "travel", "all"):
        raise ValueError("unknown urgency")
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    old = policy(db, uid)
    db.execute("UPDATE users SET notify_summary=coalesce(?,notify_summary),notify_urgent=coalesce(?,notify_urgent) WHERE id=?",
               (summary_only, urgent, uid))
    if summary_only is not None and old["summary_only"] != summary_only:
        reschedule_holds(db, uid)
    return policy(db, uid)


def morning_tag(user, now=None):
    # Tie an unopened briefing to its original local date and time zone.
    zone = user["home_timezone"]
    day = now.astimezone(ZoneInfo(zone)).date().isoformat() if now else timezones.today_in(zone)
    return "orbit-morning-" + day + "-" + sha256(zone.encode()).hexdigest()[:16]


def in_quiet_hours(quiet_range: str, local_hhmm: str) -> bool:
    if "-" not in quiet_range:
        return False
    start_s, end_s = quiet_range.split("-", 1)
    try:
        s = schedule.minutes(start_s.strip())
        e = schedule.minutes(end_s.strip())
        now_m = schedule.minutes(local_hhmm)
    except Exception:
        return False
    if s <= e:
        return s <= now_m < e
    return now_m >= s or now_m < e


def _in_active_focus(db, uid: int, today_str: str, local_hhmm: str, now_ts=None) -> bool:
    # Standalone timers have no calendar entry. Expiry must work even with all tabs closed.
    if db.execute(
        "SELECT 1 FROM focus_timers WHERE user_id=? AND resumed_ms IS NOT NULL "
        "AND resumed_ms + planned_min*60000 - elapsed_ms > ?",
        (uid, (time.time() if now_ts is None else now_ts) * 1000),
    ).fetchone():
        return True
    now_m = schedule.minutes(local_hhmm)
    rows = db.execute(
        "SELECT start_time, end_time FROM schedule_blocks WHERE user_id=? AND date=? AND track='human' AND kind='focus'",
        (uid, today_str),
    ).fetchall()
    return any(schedule.minutes(r["start_time"]) <= now_m < schedule.minutes(r["end_time"]) for r in rows)


def _receipt_object(pairs):
    # json.loads normally keeps the last value, which can hide a rejection.
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("ambiguous notification receipt")
    return obj


def _webhook_receipt(provider: str, raw: bytes) -> bool | None:
    """Return None when acceptance or rejection cannot be confirmed."""
    if len(raw) > 8192:
        return None
    receipt = json.loads(raw, object_pairs_hook=_receipt_object)
    if not isinstance(receipt, dict):
        return None
    rejected = bool(receipt.get("error") or receipt.get("error_code"))
    for field in ("ok", "success"):
        if field in receipt:
            if type(receipt[field]) is not bool:
                return None
            rejected |= not receipt[field]

    codes = {"wecom": ("errcode",), "feishu": ("code", "StatusCode"), "bark": ("code",)}
    if provider in codes:
        fields = codes[provider]
        values = [receipt[key] for key in fields if key in receipt]
        if any(type(value) is not int for value in values) or len(set(values)) > 1:
            return None
        if values and values[0] != (200 if provider == "bark" else 0):
            return False
        accepted = bool(values)
        # A gateway may wrap a success code in another, contradictory status.
        if accepted and any(receipt.get(k) for k in ("errcode", "code", "StatusCode") if k not in fields):
            return None
        for key in ("errmsg", "message", "msg", "StatusMessage"):
            if accepted and key in receipt and str(receipt[key]).strip().lower() not in ("", "ok", "success"):
                return None
    elif provider == "ntfy":
        rejected |= type(receipt.get("code")) is int and receipt["code"] >= 400
        accepted = (receipt.get("event") == "message" and receipt.get("topic") == "orbit"
                    and isinstance(receipt.get("id"), str) and bool(receipt["id"].strip()))
    elif provider == "telegram":
        accepted = receipt.get("ok") is True and isinstance(receipt.get("result"), dict)
    else:
        accepted = False
    if accepted:
        return None if rejected else True
    return False if rejected else None


def _post_webhook(provider: str, url: str, title: str, body: str) -> tuple[bool, str]:
    if provider == "wecom":
        payload = {"msgtype": "markdown", "markdown": {"content": f"**{title}**\n{body}"}}
    elif provider == "feishu":
        payload = {"msg_type": "text", "content": {"text": f"{title}\n{body}"}}
    elif provider == "bark":
        payload = {"title": title, "body": body}
    elif provider == "ntfy":
        payload = {"topic": "orbit", "title": title, "message": body}
    else:
        payload = {"title": title, "text": body}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    response_started = False
    try:
        with notification_http.post(req, timeout=2.5) as resp:
            response_started = True
            if not 200 <= resp.status < 300:
                return False, f"HTTP {resp.status}"
            accepted = _webhook_receipt(provider, resp.read(8193))
            if accepted is None:
                return False, "outcome_unknown"
            return accepted, f"HTTP {resp.status}" if accepted else "provider rejected message"
    except urllib.error.HTTPError as exc:
        exc.close()
        return False, f"HTTP {exc.code}"
    except Exception as exc:
        # Only retry when no bytes could have reached a provider. Never log a webhook URL.
        if not response_started and isinstance(getattr(exc, "reason", exc), (ConnectionRefusedError, socket.gaierror)):
            return False, "not_connected"
        return False, "outcome_unknown"


def _digest_due(zone, summary, now):
    if not summary:
        return now
    local = datetime.fromtimestamp(now, ZoneInfo(zone))
    evening = local.replace(hour=19, minute=0, second=0, microsecond=0)
    if evening <= local:
        evening += timedelta(days=1)
    return int(evening.timestamp())


def reschedule_holds(db, uid):
    """Called in the transaction that changes the summary schedule or home timezone."""
    zone, summary = db.execute("SELECT home_timezone,notify_summary FROM users WHERE id=?", (uid,)).fetchone()
    now = int(time.time())
    due = _digest_due(zone, summary, now)
    db.execute("DELETE FROM notification_holds WHERE user_id=? AND expires_at<=?", (uid, now))
    # Changing a preference never extends the original freshness window.
    db.execute("UPDATE notification_holds SET due_at=min(?,expires_at) WHERE user_id=?", (due, uid))


def _hold(db, uid, zone, project, summary, now, trip_hold):
    due = _digest_due(zone, summary, now)
    if trip_hold is not None:
        topic, expires = trip_hold
        # The user may turn off summary-only while the reminder is still valid.
        # If not, wake only to discard the expired topic.
        due = min(due, expires)
    else:
        topic, expires = (f"trip:{project}" if project else "briefing"), due + 86400
    db.execute(
        "INSERT INTO notification_holds(user_id,topic,project_id,due_at,expires_at,created_at) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,topic) DO UPDATE SET "
        "expires_at=excluded.expires_at,created_at=excluded.created_at,"
        "due_at=CASE WHEN expires_at<=excluded.created_at THEN excluded.due_at ELSE min(due_at,excluded.due_at) END",
        (uid, topic, project, due, expires, now),
    )


def trip_digest(topics):
    count = len({topic.split(":")[1] for topic in topics})
    return {"zh": f"{count} 个行程有计划时间提醒，请查看最新行程并核对实际进度。",
            "en": f"Check the latest itinerary and confirm progress for {count} {'trip' if count == 1 else 'trips'}."}


def _vault_summary(db, uid, day):
    """Count current items only. One malformed date in an older vault must not suppress the briefing."""
    today = date.fromisoformat(day)
    upcoming = expired = 0
    for row in db.execute("SELECT expiry_date FROM life_vault WHERE user_id=? AND expiry_date!=''", (uid,)):
        try:
            delta = (date.fromisoformat(row[0]) - today).days
        except (ValueError, TypeError):
            continue
        if delta < 0:
            expired += 1
        elif delta <= 30:
            upcoming += 1
    zh = f"生活金库有 {upcoming} 项将在 30 天内到期。" if upcoming else ""
    en = f"{upcoming} expiring vault item{'s' if upcoming != 1 else ''} in the next 30 days." if upcoming else ""
    if expired:
        zh += f"另有 {expired} 项已过期，请核对是否需要更新。" if upcoming else f"有 {expired} 项已过期，请核对是否需要更新。"
        en += f" Review {expired} expired vault item{'s' if expired != 1 else ''}."
    return {"zh": zh, "en": en.strip()}


def _ordinary_summary(db, uid, day, hm, now):
    pending = _pending_count(db, uid, now)
    upcoming = db.execute("SELECT count(*) FROM schedule_blocks WHERE user_id=? AND date=? AND track='human' AND start_time>?",
                          (uid, day, hm)).fetchone()[0]
    line = _vault_summary(db, uid, day)
    if pending or upcoming:
        line["zh"] = f"还有 {pending} 项待确认，今天接下来有 {upcoming} 个日程。" + line["zh"]
        line["en"] = f"{pending} approvals pending and {upcoming} upcoming calendar blocks today. " + line["en"]
        line["en"] = line["en"].strip()
    return line if line["zh"] else None


def flush_holds(db, user, now: datetime | None = None):
    """Claim once, then summarize only what is still actionable. Never replay historic alerts."""
    from . import seed, trip_notifications
    uid = user["id"]
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    now_ts = int(now.timestamp()) if now is not None else int(time.time())
    due = db.execute("SELECT 1 FROM notification_holds WHERE user_id=? AND due_at<=?", (uid, now_ts)).fetchone()
    previous = db.execute("""
        SELECT id,status,bullets_json,payload_json,json_type(payload_json,'$.summary_day')='text' AS ordinary
        FROM triage_items WHERE user_id=? AND kind='notification_digest'
        AND status IN ('pending','snoozed') AND json_valid(payload_json)
        AND (ordinary OR (status='pending' AND json_type(payload_json,'$.trip_topics')='array'))
        ORDER BY id DESC
    """, (uid,)).fetchall()
    # A restored archive or an ended snooze may have resurfaced an older digest.
    # Fold its live topics into the newest open card, never into a user's snooze.
    extras = [row for row in previous if row["status"] == "pending"][1:]
    previous = [row for row in previous if row["ordinary"] and row not in extras]
    if not due and not previous and not extras:
        return False
    # A scheduler snapshot can predate a concurrent quiet-hours or timezone change.
    user = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
    if not user:
        return False
    snap = timezones.tz_snapshot(user["home_timezone"], now) if now is not None else timezones.tz_snapshot(user["home_timezone"])
    day, hm = snap["date"], snap["local_time"]
    if due and (in_quiet_hours(user["quiet_hours"], hm) or (user["focus_dnd"] and _in_active_focus(db, uid, day, hm, now_ts))):
        db.execute("DELETE FROM notification_holds WHERE user_id=? AND expires_at<=?", (uid, now_ts))
        due = False
    rows = db.execute("DELETE FROM notification_holds WHERE user_id=? AND due_at<=? RETURNING topic,project_id,expires_at",
                      (uid, now_ts)).fetchall() if due else []
    ordinary = any(project is None and expires > now_ts for _, project, expires in rows)
    held_trips = {topic for topic, project, expires in rows if project is not None and expires > now_ts}
    for extra in extras:
        data = json.loads(extra["payload_json"])
        held_trips.update(data.get("trip_topics", ()))
        ordinary |= data.get("summary_day") == day
        db.execute("UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
                   "WHERE id=? AND user_id=?", (extra["id"], uid))
    current = _ordinary_summary(db, uid, day, hm, now) if ordinary or previous else None
    changed = bool(extras)
    for row in previous:
        # Only replace the last (ordinary) line. The independently versioned trip summary comes first.
        data = json.loads(row["payload_json"])
        bullets = json.loads(row["bullets_json"])
        active = current and data["summary_day"] == day
        if active:
            ordinary = False  # One open digest per day, including a user's snoozed one.
            if all(bullets[lang][-1:] == [current[lang]] for lang in ("zh", "en")):
                continue
        else:
            data.pop("summary_day")
        for lang in ("zh", "en"):
            bullets[lang][-1:] = [current[lang]] if active else []
        if bullets["zh"]:
            db.execute("UPDATE triage_items SET bullets_json=?,payload_json=? WHERE id=? AND user_id=?",
                       (json.dumps(bullets, ensure_ascii=False), json.dumps(data), row["id"], uid))
        else:
            db.execute("UPDATE triage_items SET status='dismissed',wake_at=NULL,focus_after=NULL,missed=0 "
                       "WHERE id=? AND user_id=?", (row["id"], uid))
        changed = True
    if not (ordinary and current or held_trips):
        return changed
    # A later quiet/focus window can contain another leg of the very same trip.
    # Keep one live card. A user's explicit snooze must stay separate.
    pending = db.execute("""
        SELECT id,payload_json FROM triage_items WHERE user_id=?
        AND kind='notification_digest' AND status='pending' AND json_valid(payload_json)
        AND (json_type(payload_json,'$.trip_topics')='array' OR json_type(payload_json,'$.summary_day')='text')
        ORDER BY id LIMIT 1
    """, (uid,)).fetchone()
    payload = json.loads(pending["payload_json"]) if pending else {}
    topics = set(payload.get("trip_topics", ())) | held_trips
    if topics:
        topics &= trip_notifications.current_hold_topics(db, user, now_ts)
    if not (ordinary and current or topics & held_trips):
        return changed
    lines = []
    if topics:
        payload["trip_topics"] = sorted(topics)
        lines.append(trip_digest(topics))
    else:
        payload.pop("trip_topics", None)
    if current and (ordinary or payload.get("summary_day") == day):
        payload["summary_day"] = day
        lines.append(current)
    bullets = {lang: [line[lang] for line in lines] for lang in ("zh", "en")}
    if pending:
        db.execute("UPDATE triage_items SET bullets_json=?,payload_json=? WHERE id=? AND user_id=?",
                   (json.dumps(bullets, ensure_ascii=False), json.dumps(payload), pending["id"], uid))
    else:
        seed.add_triage(db, uid, "briefing", "navi", "notification_digest", "提醒汇总", "Notification summary",
                        bullets["zh"], bullets["en"], payload=payload)
    return True


def clear_device_deliveries(db, uid):
    """Withdraw device copies, not enrollments or independent channel deliveries."""
    # Run on the enabled side of a transition, including when an older account
    # resumes with copies created before the switch covered devices.
    devices = [(uid, key) for key, _, row in recipients(db, uid)
               if "endpoint" in row.keys() or row["provider"] == "webpush"]
    db.executemany("DELETE FROM pending_briefing_targets WHERE user_id=? AND target=?", devices)
    db.executemany("DELETE FROM trip_notification_targets WHERE user_id=? AND target=?", devices)
    db.execute("UPDATE notification_logs SET status='cancelled' WHERE user_id=? AND status IN "
               "('delivered_direct','delivered_webpush') AND id IN "
               "(SELECT test_log_id FROM direct_notification_queue WHERE user_id=? AND delivered_at IS NULL)",
               (uid, uid))
    db.execute("DELETE FROM direct_notification_queue WHERE user_id=?", (uid,))
    db.execute("DELETE FROM notification_test_runs WHERE user_id=? AND kind='push'", (uid,))


def _webhook_destination(url):
    """Match equivalent HTTP destinations without changing the request or its ownership hash."""
    url = url.partition("#")[0]
    if not url.startswith(("https://", "http://")):
        return url
    try:
        parts = urlsplit(url)
        if not parts.hostname or parts.username is not None:
            return url
        port = parts.port
    except ValueError:
        return url  # Invalid legacy settings must not stop unrelated deliveries.
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return parts.scheme, parts.hostname, port, parts.path or "/", parts.query


def recipients(db, uid):
    """Identify enabled channels without storing any endpoint or push secret in work records."""
    seen = set()
    for channel in db.execute("SELECT * FROM notification_channels WHERE user_id=? AND enabled=1 ORDER BY id", (uid,)):
        # An unconfigured Web Push row is the device switch, not an extra
        # destination. Existing custom webhooks remain independent deliveries.
        if channel["provider"] == "webpush" and not channel["webhook_url"]:
            continue
        # Freeze only one row per destination, before any target can be attempted.
        destination = (channel["provider"], _webhook_destination(channel["webhook_url"]))
        if destination[1]:
            if destination in seen:
                continue
            seen.add(destination)
        identity = ("channel", channel["id"], channel["provider"], channel["webhook_url"])
        yield sha256(json.dumps(identity).encode()).digest(), channel["label"], channel
    if not webpush.device_notifications_enabled(db, uid):
        return
    for sub in db.execute("SELECT * FROM push_subscriptions WHERE user_id=? ORDER BY id", (uid,)):
        identity = ("push", sub["id"], sub["endpoint"], sub["p256dh"], sub["auth"])
        yield sha256(json.dumps(identity).encode()).digest(), "PWA Push", sub


def claim_test(db, uid, kind):
    """Short lease survives the commit preceding provider I/O. Never replay an abandoned test."""
    token = secrets.token_hex(16)
    claimed = db.execute("""
        INSERT INTO notification_test_runs(user_id,kind,token,expires_at) VALUES(?,?,?,unixepoch()+120)
        ON CONFLICT(user_id,kind) DO UPDATE SET token=excluded.token,expires_at=excluded.expires_at
        WHERE expires_at<=unixepoch()
    """, (uid, kind, token)).rowcount
    return token if claimed else None


def test_active(db, uid, token):
    return db.execute("SELECT 1 FROM notification_test_runs r JOIN users u ON u.id=r.user_id "
                      "WHERE r.user_id=? AND r.token=? AND r.expires_at>unixepoch() AND u.is_active=1",
                      (uid, token)).fetchone() is not None


def finish_test(db, uid, token):
    db.execute("DELETE FROM notification_test_runs WHERE user_id=? AND token=?", (uid, token))


def dispatch_notification(
    db,
    user: dict,
    title: str,
    body: str,
    tier: str = "briefing",
    force: bool = False,
    url: str = "/#triage",
    tag: str | None = None,
    *,
    now: datetime | None = None,
    trip_hold: tuple[str, int] | None = None,
    only_target: bytes | None = None,
    reserved_receipt: int | None = None,
    expires_at: int | None = None,
    revalidate=None,
    audience: set[bytes] | None = None,
    ingest_project_id: int | None = None,
) -> dict:
    """A revalidation callback opts a delivery-owned transaction into unlocked network I/O."""
    uid = user["id"]
    started = time.monotonic()
    origin = now.timestamp() if now is not None else time.time()
    now_ts = int(origin)
    snap = timezones.tz_snapshot(user["home_timezone"], now) if now is not None else timezones.tz_snapshot(user["home_timezone"])
    today_str = snap["date"]
    local_hhmm = snap["local_time"]
    quiet = in_quiet_hours(user.get("quiet_hours", "23:00-08:00"), local_hhmm)
    in_focus = bool(user.get("focus_dnd")) and _in_active_focus(db, uid, today_str, local_hhmm, now_ts)
    destinations = [(key, row) for key, _, row in recipients(db, uid)
                    if (only_target is None or key == only_target) and (audience is None or key in audience)]
    channels = [(key, row) for key, row in destinations if "webhook_url" in row.keys()]
    push_subs = [(key, row) for key, row in destinations if "endpoint" in row.keys()]
    if only_target is not None and not destinations:
        return {"dispatched": 0, "results": [], "cancelled": True}
    results = []
    prefs = policy(db, uid)
    trip = parse_qs(urlsplit(url).query).get("trip_reminder", [""])[0]
    project = int(trip) if trip.isdigit() else None
    urgent = tier == "action" and (prefs["urgent"] == "all" or (prefs["urgent"] == "travel" and project is not None))
    summary = prefs["summary_only"] and not urgent
    held_at = None

    if trip_hold is not None:
        expires_at = trip_hold[1]

    def timestamp():
        return int(origin + (time.monotonic() - started))

    def delay_status(key=None):
        nonlocal held_at, quiet, in_focus, user, urgent, summary
        if revalidate is not None:
            account = db.execute("SELECT * FROM users WHERE id=? AND is_active=1", (uid,)).fetchone()
            if (not account or not revalidate() or
                    (key is not None and not any(k == key for k, _, _ in recipients(db, uid)))):
                return "cancelled", "delivery no longer current"
            user = dict(account)
            urgent = tier == "action" and (user["notify_urgent"] == "all" or
                                            (user["notify_urgent"] == "travel" and project is not None))
            summary = bool(user["notify_summary"]) and not urgent
        stamp = timestamp()
        if expires_at is not None and stamp >= expires_at:
            return "expired", "reminder window ended"
        if force or urgent:
            return None
        # A slow destination or retry can cross a minute boundary. Check the
        # actual local window before sending the next request.
        if revalidate is not None or stamp // 60 != now_ts // 60:
            local = datetime.fromtimestamp(stamp, ZoneInfo(user["home_timezone"]))
            hm = local.strftime("%H:%M")
            quiet = in_quiet_hours(user.get("quiet_hours", "23:00-08:00"), hm)
            in_focus = bool(user.get("focus_dnd")) and _in_active_focus(db, uid, local.date().isoformat(), hm, stamp)
        if summary or quiet or in_focus:
            if held_at is None:
                held_at = stamp
                _hold(db, uid, user["home_timezone"], project, summary, stamp, trip_hold)
            return "summary_queued", "summary" if summary else "quiet" if quiet else "focus"
        return None

    def log(provider, status, detail, attempts=None, queue_id=None):
        return db.execute(
            "INSERT INTO notification_logs(user_id,provider,title,status,detail,created_at,attempts,queue_id) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (uid, provider, title[:120], status, detail[:140], now_ts, attempts, queue_id),
        ).lastrowid

    def send(key, provider, deliver, device=None):
        receipt = None
        attempts = 0
        events = []
        for attempt in range(2):
            delayed = delay_status(key)
            if delayed:
                status, detail = delayed
                break
            if deliver is None:
                status, detail = "delivered_local", "local only"
                break
            if not attempt:
                # Scheduled deliveries already prepared a receipt with their claim.
                if revalidate is not None and only_target is None:
                    receipt = unknown_receipt(db, uid, provider, title, timestamp())
                if device is not None:
                    device["_reserved_receipt"] = receipt or reserved_receipt
                events.append(("attempting", ""))
            try:
                attempts += 1
                ok, info = deliver()
            except sqlite3.Error:
                raise
            except Exception:
                ok, info = False, "outcome_unknown"
            if ok:
                status = "delivered_direct" if info == "queued (direct)" else "accepted"
                detail = info
            elif info == "not_connected" and not attempt:
                events.append(("retry_pending", info))
                continue
            elif info == "outcome_unknown":
                status, detail = "delivery_unknown", info
            elif info in ("subscription changed", "notice withdrawn"):
                status, detail = "cancelled", info
            elif info == "expired":
                status, detail = "expired", "reminder window ended"
            else:
                status, detail = "failed", info
            break
        if receipt is not None:
            db.execute("DELETE FROM notification_logs WHERE id=? AND user_id=?", (receipt, uid))
        for event in events:
            log(provider, *event)
        queue_id = device.get("_queue_id") if device else None
        # A worker can fetch the notice during the unlocked provider request,
        # before this final receipt exists. Preserve that stronger evidence.
        pickup = queue_id and db.execute("SELECT handoff_status FROM direct_notification_queue "
                                         "WHERE id=? AND user_id=? AND delivered_at IS NOT NULL",
                                         (queue_id, uid)).fetchone()
        if pickup:
            status = "device_fetched"
        # Delivery policy still sees a consumed item, even if the browser declined it.
        outcome = pickup[0] if pickup and pickup[0] else status
        log_id = log(provider, outcome, detail, attempts, queue_id)
        result = {"provider": provider, "status": status, "detail": detail}
        if device is not None:
            result.update(log_id=log_id, outcome=outcome)
        results.append(result)

    def webhook(channel):
        with webpush.provider_window(db, revalidate is not None):
            return _post_webhook(channel["provider"], channel["webhook_url"], title, body)

    for key, ch in channels:
        if ch["webhook_url"].startswith(("http://", "https://")):
            send(key, ch["label"], lambda: webhook(ch))
        else:
            send(key, ch["label"], None)

    if push_subs:
        pending_count = _pending_count(db, uid, now)
        payload = {"title": title[:120], "body": body[:240], "url": url, "badge": pending_count,
                   "tag": tag or f"orbit-{tier}"}
        if tag == INGEST_TAG:
            payload.update(_ingest_user_id=uid, _ingest_project_id=ingest_project_id)

        def push(row):
            # A fallback after an ambiguous remote timeout could alert the user twice.
            row["allow_fallback"] = False
            if expires_at is not None:
                row["notification_ttl"] = lambda: expires_at - timestamp()
            ok, code, info = webpush.deliver_subscription_push(db, uid, row, payload, detached=revalidate is not None)
            if info in ("subscription changed", "notice withdrawn", "expired"):
                return False, info
            if code == 0 and not ok:
                return False, "outcome_unknown"
            return ok, "queued (direct)" if info.startswith("queued") else f"HTTP {code}"

        for key, sub in push_subs:
            row = dict(sub)
            send(key, "PWA Push", lambda: push(row), device=row)

    if not destinations:
        delay_status()
    return {"dispatched": sum(r["status"] in ("accepted", "delivered_direct", "device_fetched") for r in results),
            "held": held_at is not None,
            "cancelled": any(r["status"] == "cancelled" for r in results),
            "quiet": quiet, "in_focus": in_focus, "results": results}


def history(db, uid):
    """Show one outcome per delivery, keeping intermediate transport events for audit."""
    cutoff = int(time.time()) - 86400
    rows = db.execute("""
        SELECT l.id, l.provider, l.title, l.status, l.detail, l.created_at, l.attempts,
               l.queue_id, q.created_at AS queued_at, s.device_label
        FROM notification_logs l
        LEFT JOIN direct_notification_queue q ON q.id=l.queue_id AND q.user_id=l.user_id
        LEFT JOIN push_subscriptions s ON s.id=q.subscription_id AND s.user_id=l.user_id
        WHERE l.user_id=? AND l.status NOT IN ('attempting','retry_pending')
        ORDER BY l.id DESC LIMIT 10
    """, (uid,))
    result = []
    for row in rows:
        item = dict(row)
        queue_id, queued_at = item.pop("queue_id"), item.pop("queued_at")
        if item["provider"] == "PWA Push" and item["status"] in ("accepted", "delivered_webpush", "delivered_direct"):
            if queued_at is not None and queued_at < cutoff:
                item["status"] = "expired"
            elif queue_id is not None and queued_at is None:
                item["status"] = "cancelled" if item["created_at"] >= cutoff else "expired"
            elif queue_id is None and item["status"] != "accepted" and item["created_at"] < cutoff:
                item["status"] = "expired"
        result.append(item)
    return result


def unknown_receipt(db, uid, provider, title, timestamp):
    # This row and the corresponding claim commit together, ahead of the network call.
    return db.execute(
        "INSERT INTO notification_logs(user_id,provider,title,status,detail,created_at) VALUES(?,?,?,?,?,?)",
        (uid, provider, title[:120], "delivery_unknown", "dispatch interrupted", timestamp),
    ).lastrowid


def _briefing_targets(user, day):
    """Freeze the original audience once. A legacy day claim has no pending deliveries."""
    uid, zone = user["id"], user["home_timezone"]
    with get_db() as db:
        if user["last_briefing_date"] < day:
            db.execute("BEGIN IMMEDIATE")
            targets = [key for key, _, row in recipients(db, uid)
                       if "endpoint" in row.keys() or row["webhook_url"].startswith(("http://", "https://"))]
            if targets and db.execute(
                "UPDATE users SET last_briefing_date=? WHERE id=? AND is_active=1 AND home_timezone=? "
                "AND last_briefing_date<?", (day, uid, zone, day),
            ).rowcount:
                db.execute("DELETE FROM pending_briefing_targets WHERE user_id=?", (uid,))
                db.executemany(
                    "INSERT INTO pending_briefing_targets(user_id,local_day,home_timezone,target) VALUES(?,?,?,?)",
                    [(uid, day, zone, key) for key in targets],
                )
        return [r[0] for r in db.execute(
            "SELECT target FROM pending_briefing_targets WHERE user_id=? AND local_day=? AND home_timezone=? "
            "ORDER BY rowid", (uid, day, zone),
        )]


def _elapsed_instant(origin: datetime, started: float) -> datetime:
    # Elapsed seconds advance the instant, even across a local clock change.
    return datetime.fromtimestamp(origin.timestamp() + (time.monotonic() - started), origin.tzinfo)


def scheduled_briefing(user, local_now: datetime) -> bool:
    """Consume only unattempted destinations, including after a restart during delivery."""
    day, uid, zone = local_now.date().isoformat(), user["id"], user["home_timezone"]
    if not 8 * 60 <= local_now.hour * 60 + local_now.minute <= 10 * 60 + 30 or user["last_briefing_date"] > day:
        return False
    started = time.monotonic()
    deadline = int(local_now.replace(hour=10, minute=31, second=0, microsecond=0).timestamp())
    changed = False
    for target in _briefing_targets(user, day):
        with get_db() as db:
            # provider_window commits this claim just before external I/O.
            # A local queue write and its claim must succeed or roll back together.
            if not db.execute(
                "DELETE FROM pending_briefing_targets WHERE user_id=? AND local_day=? AND home_timezone=? AND target=?",
                (uid, day, zone, target),
            ).rowcount:
                continue
            label = next((name for key, name, _ in recipients(db, uid) if key == target), None)
            now = _elapsed_instant(local_now, started)
            if label is None or now.timestamp() >= deadline:
                continue
            title = "Morning briefing" if user["locale"] == "en" else "晨间简报"
            receipt = unknown_receipt(db, uid, label, title, int(now.timestamp()))
            current = db.execute(
                "SELECT * FROM users WHERE id=? AND is_active=1 AND home_timezone=? AND last_briefing_date=?",
                (uid, zone, day),
            ).fetchone()
            now = _elapsed_instant(local_now, started)
            if current and now.timestamp() < deadline:
                build_morning_briefing(db, dict(current), force=False, now=now, only_target=target,
                                       expires_at=deadline, reserved_receipt=receipt,
                                       revalidate=lambda: db.execute(
                                           "SELECT 1 FROM users WHERE id=? AND last_briefing_date=? AND home_timezone=?",
                                           (uid, day, zone),
                                       ).fetchone())
                changed = True
            db.execute("DELETE FROM notification_logs WHERE id=?", (receipt,))
    return changed


def morning_copy(db, user: dict, now: datetime | None = None) -> tuple[dict, dict]:
    """Rebuild both languages from currently visible records without dispatching."""
    uid = user["id"]
    today_str = now.astimezone(ZoneInfo(user["home_timezone"])).date().isoformat() if now else timezones.today_in(user["home_timezone"])
    pending = _pending_count(db, uid, now)
    blocks = db.execute("SELECT COUNT(*) FROM schedule_blocks WHERE user_id=? AND date=? AND track='human'", (uid, today_str)).fetchone()[0]
    planned = schedule.planned_hours(db, uid, today_str)
    vault = _vault_summary(db, uid, today_str)
    title_zh = f"晨间简报（{today_str}）：{blocks} 个日程、{pending} 项待确认"
    title_en = f"Morning briefing ({today_str}): {blocks} blocks, {pending} pending approvals"
    body_zh = f"今日已规划专注 {planned:.1f} 小时。" + vault["zh"]
    body_en = (f"Planned focus today: {planned:.1f}h. " + vault["en"]).strip()
    return {"zh": title_zh, "en": title_en}, {"zh": body_zh, "en": body_en}


def build_morning_briefing(db, user: dict, force: bool = True, *, now: datetime | None = None,
                           only_target: bytes | None = None, expires_at: int | None = None, revalidate=None,
                           reserved_receipt: int | None = None) -> dict:
    started = time.monotonic()
    title, body = morning_copy(db, user, now)
    if now is not None:
        now = _elapsed_instant(now, started)
    lang = "en" if user.get("locale") == "en" else "zh"
    dispatch = dispatch_notification(db, user, title[lang], body[lang], tier="briefing", force=force, now=now,
                                     tag=morning_tag(user, now) if not force else "orbit-morning-test",
                                     only_target=only_target, expires_at=expires_at, revalidate=revalidate,
                                     reserved_receipt=reserved_receipt)
    return {"title": title, "body": body, **dispatch}
