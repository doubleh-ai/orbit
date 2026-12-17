"""Exercise the live receipt list and quiet-hours summary using a disposable, loopback-only database."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_work_actions import VIEWS, capture
from verify_workspace_sync import ROOT, server


def seed(database, uid, devices, zh):
    now = int(time.time())
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("UPDATE users SET quiet_hours='',focus_dnd=0 WHERE id=?", (uid,))
        conn.execute("INSERT INTO triage_items(user_id,tier,kind,source_agent,title_zh,title_en,created_at) "
                     "VALUES(?,'action','personal_reminder','navi','核对行程','Review itinerary',?)", (uid, now))
        conn.execute("INSERT INTO notification_holds(user_id,topic,due_at,expires_at,created_at) "
                     "VALUES(?,'ordinary',?,?,?)", (uid, now - 2, now + 1800, now - 30))
        title = "落地后与同伴汇合" if zh else "Meet after landing"
        recap = "晨间简报" if zh else "Morning briefing"
        queued = [conn.execute("INSERT INTO direct_notification_queue(user_id,client_id,title,body,created_at,"
                               "subscription_id) VALUES(?,?,?,'',?,?)", (uid, cid, title, now - 60, sid)).lastrowid
                  for cid, sid in devices]
        rows = [
            ("WeCom", "Daily recap " + "X" * 100, "failed", 1, None),
            ("Bark", recap, "delivery_unknown", 1, None),
            ("PWA Push", title, "delivered_direct", 1, queued[0]),
            ("PWA Push", title, "delivered_direct", 1, queued[1]),
            ("WeCom", recap, "attempting", None, None),
            ("WeCom", recap, "retry_pending", None, None),
            ("WeCom", recap, "accepted", 2, None),
        ]
        conn.executemany("INSERT INTO notification_logs(user_id,provider,title,status,attempts,queue_id,detail,created_at) "
                         "VALUES(?,?,?,?,?,?,'',?)", [(uid, *row, now - (240 if index < 2 else 60 if index < 4 else 30))
                                                     for index, row in enumerate(rows)])


def exercise(context, origin, database, width, lang):
    zh = lang == "zh"
    skin = "minimal" if zh == (width in (390, 1440)) else "companion"
    label = f"{width}-{lang}-{skin}"
    api = register(context, origin, f"history{width}{lang}", lang)
    api("me/preferences", "PATCH", home_timezone="Asia/Shanghai", theme="light" if zh else "dark", skin=skin)
    devices = []
    for label_name in ("Mac", "iPhone"):
        cid = f"fixture-{label_name}-{lang}-{width}"
        sub = api("pwa/push/subscribe/direct", "POST", client_id=cid, device_label=label_name)
        devices.append((cid, sub["id"]))
    seed(database, api("me")["user"]["id"], devices, zh)
    assert len(api("pwa/push/pull?client_id=" + devices[1][0])["items"]) == 1
    state = api("state")
    assert len(state["notification_logs"]) == 5
    digest, = [i for i in state["triage"] if i["kind"] == "notification_digest"]
    line, = digest["bullets"][lang]
    assert line
    errors, sends = [], []
    page = context.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))

    def local(route):
        url = route.request.url
        if not url.startswith(origin + "/"):
            return route.abort()
        if url.endswith(("/test-briefing", "/push/test")):
            sends.append(url)
            return route.abort()
        route.continue_()

    page.route("**/*", local)
    page.set_default_timeout(7000)
    page.goto(origin + "/#agents")
    page.locator(".agent-section-list .seg button").nth(1).click()
    history = page.locator(".delivery-history")
    expect(history.locator("li:visible")).to_have_count(3)
    expect(history.locator("li").first).to_contain_text("共尝试 2 次" if zh else "2 attempts")
    expect(history.locator("li").nth(1)).to_contain_text("设备已请求内容" if zh else "Device requested")
    expect(history.locator("li").nth(1)).to_contain_text("iPhone")
    expect(history.locator("li").nth(2)).to_contain_text("Mac")
    expect(history.locator(".settings-error:visible")).to_have_count(0)
    more = history.locator("summary")
    expect(more).to_contain_text("2 条需核对" if zh else "Check 2")
    history.evaluate("el => el.scrollIntoView({block:'center'})")
    capture(page, label, "history")
    more.press("Enter")
    expect(history.locator("li:visible")).to_have_count(5)
    expect(history.locator(".settings-error:visible")).to_have_count(2)
    expect(history).to_contain_text("未自动重发" if zh else "No automatic resend")
    assert not history.evaluate("el => el.scrollWidth > el.clientWidth + 1")
    history.locator("details").evaluate("el => el.scrollIntoView({block:'center'})")
    capture(page, label, "earlier")
    more.click()
    expect(history.locator("li:visible")).to_have_count(3)
    assert len(api("pwa/push/pull?client_id=" + devices[0][0])["items"]) == 1
    expect(history.locator("li").nth(2)).to_contain_text("设备已请求内容" if zh else "Device requested", timeout=16000)
    page.goto(origin + "/#triage")
    activity = page.locator("details.today-fold").filter(has_text=digest["title"][lang])
    activity.locator("summary").first.click()
    summary = activity.locator(".today-fold-row").filter(has_text=digest["title"][lang])
    expect(summary).to_contain_text(line)
    summary.evaluate("el => el.scrollIntoView({block:'center'})")
    capture(page, label, "digest")
    summary.get_by_role("button").click()
    expect(summary).to_have_count(0)
    assert not any(i["kind"] == "notification_digest" for i in api("state")["triage"])
    assert not sends and not errors, (sends, errors)
    print(label, "passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in VIEWS:
            for language in ("zh", "en"):
                with closing(browser.new_context(viewport={"width": width, "height": height}, locale=language,
                             is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                             service_workers="block")) as context:
                    try:
                        exercise(context, origin, Path(tmp) / "db" / "orbit.db", width, language)
                    except Exception:
                        if context.pages:
                            capture(context.pages[-1], f"{width}-{language}", "failed")
                        raise
