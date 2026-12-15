"""Regression for legacy stalled-task notices in a disposable Orbit instance.

Build web/dist, then run .venv/bin/python scripts/verify_stalled_reminders.py.
Set ORBIT_ACCEPTANCE_DIR to keep synthetic screenshots.
"""

import json
import os
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit

TASK = "核对合同"
TITLE = f"「{TASK}」已停滞 4 天"


def capture(page, name, focus=None):
    if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
        if focus is not None:
            focus.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
        path = Path(folder) / f"{page.viewport_size['width']}-{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), animations="disabled")


def add_task_with_notices(database, uid, days, title=TASK):
    """Legacy records carried only a date-suffixed key, not a separate task_id."""
    now = int(time.time())
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        pid = db.execute(
            "SELECT id FROM projects WHERE owner_id=? AND domain='work' ORDER BY id LIMIT 1", (uid,)
        ).fetchone()[0]
        task_id = db.execute(
            "INSERT INTO tasks(project_id,owner_id,title_zh,title_en,status,created_at,updated_at) "
            "VALUES(?,?,?,?,'in_progress',?,?)",
            (pid, uid, title, title, now - 5 * 86400, now - 4 * 86400 - 3600),
        ).lastrowid
        notices = []
        for day in days:
            key = f"stalled_task:{task_id}:{day.isoformat()}"
            notices.append(db.execute(
                "INSERT INTO triage_items(user_id,project_id,tier,source_agent,kind,title_zh,title_en,"
                "bullets_json,payload_json,repeat_count,created_at) "
                "VALUES(?,?,'action','forge','duty_reminder',?,?,?,?,1,?)",
                (uid, pid, f"「{title}」已停滞 4 天", f"“{title}” stalled for 4d",
                 json.dumps({"zh": ["该进行中任务连续多日无更新，建议拆分子任务或调整排期。"],
                             "en": ["Review this task."]}),
                 json.dumps({"duty_key": key}), now - (days[-1] - day).days * 86400),
            ).lastrowid)
        return task_id, notices


def state(page, origin):
    response = page.context.request.get(origin + "/api/state")
    assert response.ok, response.status
    return response.json()


def check(page, origin, active, snoozed=()):
    """Compare actual Today cards, navigation, companion, PWA calls and server state."""
    n = len(active)
    expect(page.locator(".today-page")).to_be_visible()
    badge = page.locator('button[data-cabin="triage"]:visible .tnum')
    whisper = page.locator(".perch-whisper").filter(has_text="项待确认")
    if n:
        expect(badge).to_be_visible()
        expect(badge).to_have_text(str(n))
        expect(whisper).to_contain_text(f"有 {n} 项待确认")
        if page.viewport_size["width"] >= 1000:
            expect(whisper).to_be_visible()
    else:
        expect(badge).to_have_count(0)
        expect(whisper).to_have_count(0)
    page.wait_for_function("n => window.lastBadge === n", arg=n)
    cards = page.locator(".today-decision")
    expect(cards).to_have_count(min(n, 2))
    expand = page.get_by_role("button", name=f"查看其余 {n-2} 项", exact=True)
    if n > 2:
        expect(expand).to_be_visible()
        expand.click()
        expect(cards).to_have_count(n)
    else:
        expect(page.locator(".today-section:has(.today-decision) > button[aria-expanded]")).to_have_count(0)
    observed = [int(el.get_attribute("id").removeprefix("today-item-")) for el in cards.all()]
    assert sorted(observed) == sorted(active), (observed, active)
    assert cards.evaluate_all("""els => els.every(e => {
        const b = e.getBoundingClientRect();
        return b.left >= -1 && b.right <= innerWidth + 1 && e.scrollWidth <= e.clientWidth + 1;
    })"""), "Today card overflows viewport"
    if n > 2:
        page.get_by_role("button", name="只看前两项", exact=True).click()
        expect(cards).to_have_count(2)
    current = state(page, origin)
    pending = [i["id"] for i in current["triage"] if i["tier"] == "action"]
    later = [i["id"] for i in current["snoozed"]]
    assert sorted(pending) == sorted(active), (pending, active)
    assert sorted(later) == sorted(snoozed), (later, snoozed)


def decide(page, item, name):
    waking = name == "现在处理"
    root = page.locator("details.today-fold[open]" if waking else f"#today-item-{item}")
    endpoint = "wake" if waking else "decide"
    with page.expect_response(f"**/api/triage/{item}/{endpoint}") as response:
        root.get_by_role("button", name=name, exact=True).click()
    assert response.value.ok, response.value.status


def open_source(page, item, task_id):
    link = page.locator(f"#today-item-{item} .today-task-source")
    expect(link).to_be_visible()
    expect(link).to_have_text(f"我的第一个项目 · 任务 #{task_id}")
    expect(link).to_have_attribute("href", f"?task={task_id}#work")
    link.click()
    page.wait_for_url("**/#work")
    drawer = page.get_by_role("dialog", name=TASK, exact=True)
    expect(drawer).to_be_visible()
    expect(drawer.locator(".td-crumb-id")).to_be_visible()
    expect(drawer.locator(".td-crumb-id")).to_have_text(f"#{task_id}")
    expect(drawer.locator(".td-title")).to_have_value(TASK)
    capture(page, f"task-{task_id}")
    page.go_back()
    page.wait_for_url("**/#triage")


def exercise(page, origin, database):
    registered = page.context.request.post(origin + "/api/auth/register", data={
        "username": "qa_duties", "password": secrets.token_urlsafe(24), "locale": "zh",
        "timezone": "Asia/Shanghai",
    })
    assert registered.ok, registered.status
    uid = registered.json()["user"]["id"]
    today = date.fromisoformat(state(page, origin)["today"])
    task_a, pair = add_task_with_notices(database, uid, [today - timedelta(days=1), today])
    page.goto(origin + "/#triage")
    cards = page.locator(".today-decision")
    expect(cards).to_have_count(1)
    expect(cards.locator("h4")).to_have_text(TITLE)
    first = int(cards.get_attribute("id").removeprefix("today-item-"))
    assert first in pair, (first, pair)
    check(page, origin, [first])
    capture(page, "deduplicated", cards.first)

    # Two more sources, including one with an identical title. Four raw rows
    # should now produce three decisions and the affordance to show one more.
    task_b, (second,) = add_task_with_notices(database, uid, [today])
    _, (third,) = add_task_with_notices(database, uid, [today], "预约车辆")
    assert task_a != task_b
    page.reload()
    check(page, origin, [first, second, third])
    expect(cards.locator("h4")).to_have_text([TITLE, TITLE])
    capture(page, "remaining", cards.first.locator(".."))
    for item, task_id in ((first, task_a), (second, task_b)):
        open_source(page, item, task_id)
        check(page, origin, [first, second, third])

    decide(page, first, "1 小时后提醒")
    check(page, origin, [second, third], [first])
    page.reload()
    check(page, origin, [second, third], [first])
    fold = page.locator("details.today-fold").filter(has_text="稍后提醒")
    fold.locator("summary").click()
    expect(fold.locator(".today-fold-row")).to_have_count(1)
    expect(fold.locator(".today-fold-row")).to_contain_text(TITLE)
    capture(page, "snoozed", fold)
    decide(page, first, "现在处理")
    check(page, origin, [first, second, third])
    expect(fold).to_have_count(0)

    decide(page, first, "忽略")
    check(page, origin, [second, third])
    page.reload()
    check(page, origin, [second, third])
    expect(page.locator(f"#today-item-{second} h4")).to_have_text(TITLE)
    capture(page, "dismissed", cards.first)
    decide(page, second, "忽略")
    check(page, origin, [third])
    decide(page, third, "忽略")
    check(page, origin, [])
    page.reload()
    check(page, origin, [])
    capture(page, "cleared")


def verify(browser, origin, database, width, height):
    phone = width == 390
    context = browser.new_context(
        viewport={"width": width, "height": height}, is_mobile=phone, has_touch=phone,
        locale="zh-CN", reduced_motion="reduce", service_workers="block",
    )
    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    # Observe the numeric badge argument without installing a system PWA.
    context.add_init_script("""Object.defineProperties(navigator, {
        setAppBadge: {value: async n => { window.lastBadge = n; }},
        clearAppBadge: {value: async () => { window.lastBadge = 0; }}
    })""")
    errors = []
    page = context.new_page()
    page.set_default_timeout(6500)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None)
    try:
        exercise(page, origin, database)
        assert not errors, errors
        print(f"{width}x{height}: duplicate notices, same-title task links, badges, snooze, wake and dismiss OK")
    except Exception:
        capture(page, "failure")
        raise
    finally:
        context.close()


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    clean.update(PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        try:
            for width, height in ((390, 844), (1440, 900)):
                with patch.dict(os.environ, clean, clear=True):
                    origin, process, directory = _start_ephemeral_orbit()
                try:
                    verify(browser, origin, Path(directory.name) / "orbit.db", width, height)
                finally:
                    _stop_ephemeral_orbit(process, directory)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
