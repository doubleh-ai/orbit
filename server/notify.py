"""Notification quiet-hours gateway, morning briefing generator, and optional webhook delivery."""

from __future__ import annotations

import json
import socket
import urllib.error
from urllib.parse import parse_qs, urlsplit
import time
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import schedule, timezones, webpush


def policy(db, uid):
    row = db.execute("SELECT notify_summary,notify_urgent FROM users WHERE id=?", (uid,)).fetchone()
    return {"summary_only": bool(row[0]), "urgent": row[1]}


def set_policy(db, uid, *, summary_only=None, urgent=None):
    if urgent is not None and urgent not in ("none", "travel", "all"):
        raise ValueError("unknown urgency")
    db.execute("UPDATE users SET notify_summary=coalesce(?,notify_summary),notify_urgent=coalesce(?,notify_urgent) WHERE id=?",
               (summary_only, urgent, uid))
    return policy(db, uid)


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


def _in_active_focus(db, uid: int, today_str: str, local_hhmm: str) -> bool:
    now_m = schedule.minutes(local_hhmm)
    rows = db.execute(
        "SELECT start_time, end_time FROM schedule_blocks WHERE user_id=? AND date=? AND track='human' AND kind='focus'",
        (uid, today_str),
    ).fetchall()
    return any(schedule.minutes(r["start_time"]) <= now_m < schedule.minutes(r["end_time"]) for r in rows)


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
    try:
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            return 200 <= resp.status < 300, f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except Exception as exc:
        # Only retry when no bytes could have reached a provider. Never log a webhook URL.
        if isinstance(getattr(exc, "reason", exc), (ConnectionRefusedError, socket.gaierror)):
            return False, "not_connected"
        return False, "outcome_unknown"


def _hold(db, uid, zone, project, summary, now):
    local = datetime.fromtimestamp(now, ZoneInfo(zone))
    evening = local.replace(hour=19, minute=0, second=0, microsecond=0)
    if evening <= local:
        evening += timedelta(days=1)
    due = int(evening.timestamp()) if summary else now
    db.execute(
        "INSERT INTO notification_holds(user_id,topic,project_id,due_at,expires_at,created_at) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,topic) DO UPDATE SET "
        "expires_at=excluded.expires_at,due_at=min(due_at,excluded.due_at)",
        (uid, f"trip:{project}" if project else "briefing", project, due, due+86400, now),
    )


def flush_holds(db, user):
    """Claim once, then summarize only what is still actionable. Never replay historic alerts."""
    from . import seed
    uid, now = user["id"], int(time.time())
    if not db.execute("SELECT 1 FROM notification_holds WHERE user_id=? AND due_at<=?", (uid, now)).fetchone():
        return False
    snap = timezones.tz_snapshot(user["home_timezone"])
    day, hm = snap["date"], snap["local_time"]
    if in_quiet_hours(user["quiet_hours"], hm) or (user["focus_dnd"] and _in_active_focus(db, uid, day, hm)):
        db.execute("DELETE FROM notification_holds WHERE user_id=? AND expires_at<=?", (uid, now))
        return False
    rows = db.execute("DELETE FROM notification_holds WHERE user_id=? AND due_at<=? RETURNING project_id,expires_at",
                      (uid, now)).fetchall()
    trips, ordinary = 0, False
    for project, expires in rows:
        if expires <= now:
            continue
        if project is None:
            ordinary = True
        elif db.execute(
            "SELECT 1 FROM projects p JOIN project_members m ON p.id=m.project_id "
            "WHERE p.id=? AND m.user_id=? AND p.domain='trip' AND p.end_date>=?", (project, uid, day)
        ).fetchone():
            trips += 1
    zh, en = [], []
    if trips:
        zh.append(f"{trips} 个行程有计划时间提醒，请查看最新行程并核对实际进度。")
        en.append(f"Check the latest itinerary and confirm progress for {trips} trips.")
    if ordinary:
        pending = db.execute("SELECT count(*) FROM triage_items WHERE user_id=? AND tier='action' AND status='pending'",
                             (uid,)).fetchone()[0]
        upcoming = db.execute("SELECT count(*) FROM schedule_blocks WHERE user_id=? AND date=? AND track='human' AND start_time>?",
                              (uid, day, hm)).fetchone()[0]
        if pending or upcoming:
            zh.append(f"还有 {pending} 项待确认，今天接下来有 {upcoming} 个日程。")
            en.append(f"{pending} approvals pending and {upcoming} upcoming calendar blocks today.")
    if not zh:
        return False
    seed.add_triage(db, uid, "briefing", "navi", "notification_digest", "提醒汇总", "Notification summary", zh, en)
    return True


def dispatch_notification(
    db,
    user: dict,
    title: str,
    body: str,
    tier: str = "briefing",
    force: bool = False,
    url: str = "/#triage",
    tag: str | None = None,
) -> dict:
    uid = user["id"]
    snap = timezones.tz_snapshot(user["home_timezone"])
    today_str = snap["date"]
    local_hhmm = snap["local_time"]
    quiet = in_quiet_hours(user.get("quiet_hours", "23:00-08:00"), local_hhmm)
    in_focus = bool(user.get("focus_dnd")) and _in_active_focus(db, uid, today_str, local_hhmm)
    channels = db.execute("SELECT * FROM notification_channels WHERE user_id=? AND enabled=1 ORDER BY id", (uid,)).fetchall()
    now_ts = int(time.time())
    results = []
    prefs = policy(db, uid)
    trip = parse_qs(urlsplit(url).query).get("trip_reminder", [""])[0]
    project = int(trip) if trip.isdigit() else None
    urgent = tier == "action" and (prefs["urgent"] == "all" or (prefs["urgent"] == "travel" and project is not None))
    summary = prefs["summary_only"] and not urgent
    held = not force and not urgent and (quiet or in_focus or summary)

    def log(provider, status, detail):
        db.execute(
            "INSERT INTO notification_logs(user_id,provider,title,status,detail,created_at) VALUES(?,?,?,?,?,?)",
            (uid, provider, title[:120], status, detail[:140], now_ts),
        )

    def send(provider, deliver):
        if held:
            status, detail = "summary_queued", "summary" if summary else "quiet" if quiet else "focus"
        elif deliver is None:
            status, detail = "delivered_local", "local only"
        else:
            log(provider, "attempting", "")
            for attempt in range(2):
                try:
                    ok, info = deliver()
                except Exception:
                    ok, info = False, "outcome_unknown"
                if ok:
                    status, detail = "accepted", info
                elif info == "not_connected" and not attempt:
                    log(provider, "retry_pending", info)
                    continue
                elif info == "outcome_unknown":
                    status, detail = "delivery_unknown", info
                else:
                    status, detail = "failed", info
                break
        log(provider, status, detail)
        results.append({"provider": provider, "status": status, "detail": detail})

    for ch in channels:
        if ch["webhook_url"].startswith(("http://", "https://")):
            send(ch["label"], lambda: _post_webhook(ch["provider"], ch["webhook_url"], title, body))
        else:
            send(ch["label"], None)

    push_subs = db.execute("SELECT * FROM push_subscriptions WHERE user_id=? ORDER BY id", (uid,)).fetchall()
    if push_subs:
        pending_count = db.execute(
            "SELECT COUNT(*) FROM triage_items WHERE user_id=? AND tier='action' AND status='pending'",
            (uid,),
        ).fetchone()[0]
        payload = {"title": title[:120], "body": body[:240], "url": url, "badge": pending_count,
                   "tag": tag or f"orbit-{tier}"}

        def push(sub):
            row = dict(sub)
            # A fallback after an ambiguous remote timeout could alert the user twice.
            row["direct_client_id"] = ""
            ok, code, info = webpush.deliver_subscription_push(db, uid, row, payload)
            if code == 0 and not ok:
                return False, "outcome_unknown"
            return ok, "queued (direct)" if info.startswith("queued") else f"HTTP {code}"

        for sub in push_subs:
            send("PWA Push", lambda: push(sub))

    if held:
        _hold(db, uid, user["home_timezone"], project, summary, now_ts)
    return {"dispatched": sum(r["status"] == "accepted" for r in results), "held": held,
            "quiet": quiet, "in_focus": in_focus, "results": results}


def build_morning_briefing(db, user: dict, force: bool = True) -> dict:
    uid = user["id"]
    today_str = timezones.today_in(user["home_timezone"])
    today = date.fromisoformat(today_str)
    pending = db.execute("SELECT COUNT(*) FROM triage_items WHERE user_id=? AND tier='action' AND status='pending'", (uid,)).fetchone()[0]
    blocks = db.execute("SELECT COUNT(*) FROM schedule_blocks WHERE user_id=? AND date=? AND track='human'", (uid, today_str)).fetchone()[0]
    planned = schedule.planned_hours(db, uid, today_str)
    vault_rows = db.execute("SELECT title_zh, title_en, expiry_date FROM life_vault WHERE user_id=?", (uid,)).fetchall()
    expiring = [r for r in vault_rows if (date.fromisoformat(r["expiry_date"]) - today).days <= 30]
    title_zh = f"晨间简报（{today_str}）：{blocks} 个日程、{pending} 项待确认"
    title_en = f"Morning briefing ({today_str}): {blocks} blocks, {pending} pending approvals"
    extra_zh = f"，{len(expiring)} 项效期临近提醒" if expiring else ""
    extra_en = f", {len(expiring)} expiring vault items" if expiring else ""
    body_zh = f"今日已规划专注 {planned:.1f} 小时{extra_zh}。"
    body_en = f"Planned focus today: {planned:.1f}h{extra_en}."
    dispatch = dispatch_notification(db, user, title_zh, body_zh, tier="briefing", force=force)
    return {"title": {"zh": title_zh, "en": title_en}, "body": {"zh": body_zh, "en": body_en}, **dispatch}
