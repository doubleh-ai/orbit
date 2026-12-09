"""Notification quiet-hours gateway, morning briefing generator, and optional webhook delivery."""

from __future__ import annotations

import json
import time
import urllib.request
from datetime import date

from . import schedule, timezones, webpush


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
    except Exception as exc:
        return False, str(exc)[:100]


def dispatch_notification(
    db,
    user: dict,
    title: str,
    body: str,
    tier: str = "briefing",
    force: bool = False,
    url: str = "/#triage",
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
    for ch in channels:
        if not force and ((quiet and tier != "action") or (in_focus and ch["respect_focus_dnd"] and tier != "action")):
            status = "queued_quiet_hours"
            detail = f"held ({local_hhmm} {snap['city']})"
        elif ch["webhook_url"] and ch["webhook_url"].startswith(("http://", "https://")):
            ok, info = _post_webhook(ch["provider"], ch["webhook_url"], title, body)
            status = "delivered_webhook" if ok else "webhook_error"
            detail = info
        else:
            status = "delivered_local"
            detail = f"{ch['label']} · {local_hhmm} {snap['city']}"
        db.execute(
            "INSERT INTO notification_logs(user_id,provider,title,status,detail,created_at) VALUES(?,?,?,?,?,?)",
            (uid, ch["label"], title[:120], status, detail, now_ts),
        )
        results.append({"provider": ch["label"], "status": status, "detail": detail})

    # Native PWA Web Push delivery (iOS 16.4+, Android Chrome/Edge, Desktop)
    push_subs = db.execute("SELECT * FROM push_subscriptions WHERE user_id=? ORDER BY id", (uid,)).fetchall()
    if push_subs:
        pending_count = db.execute(
            "SELECT COUNT(*) FROM triage_items WHERE user_id=? AND tier='action' AND status='pending'",
            (uid,),
        ).fetchone()[0]
        for sub in push_subs:
            if not force and ((quiet and tier != "action") or (in_focus and tier != "action")):
                status = "queued_quiet_hours"
                detail = f"{sub['device_label'] or 'PWA'} held ({local_hhmm} {snap['city']})"
            else:
                ok, _code, info = webpush.deliver_subscription_push(
                    db,
                    uid,
                    dict(sub),
                    {
                        "title": title[:120],
                        "body": body[:240],
                        "url": url,
                        "badge": int(pending_count),
                        "tag": f"orbit-{tier}",
                    },
                )
                status = "delivered_direct" if (ok and info.startswith(("queued", "direct"))) else ("delivered_webpush" if ok else "webpush_error")
                detail = f"{sub['device_label'] or 'PWA'} · {info}"
            db.execute(
                "INSERT INTO notification_logs(user_id,provider,title,status,detail,created_at) VALUES(?,?,?,?,?,?)",
                (uid, "PWA Push", title[:120], status, detail[:140], now_ts),
            )
            results.append({"provider": "PWA Push", "status": status, "detail": detail})

    return {"dispatched": len(results), "quiet": quiet, "in_focus": in_focus, "results": results}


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
