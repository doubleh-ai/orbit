"""Run a lost quick-task reply and unselected receipt against an isolated Orbit build.

Use ORBIT_ACCEPTANCE_DIST for a local build and ORBIT_ACCEPTANCE_DIR for screenshots.
The server, accounts, trips and browser profiles are disposable.
"""
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, db, width):
    mobile = width < 500
    api = register(ctx, origin, f"quicktask{width}", "zh" if mobile else "en")
    api("me/preferences", "PATCH", skin="companion" if mobile else "minimal", theme="light" if mobile else "dark")
    state = api("state")
    uid = state["user"]["id"]
    day = date.fromisoformat(state["today"])
    trip_name = "湖边漫步" if mobile else "Lakeside"
    trip = api("projects", "POST", domain="trip", name=trip_name, start_date=day.isoformat(),
               end_date=(day + timedelta(days=4)).isoformat())["id"]
    title = "给小林回个电话" if mobile else "Call Robin after lunch"
    note = "问一下周五的安排" if mobile else "Check plans for Friday"
    text = f"{title}\n{note}"
    endpoint = origin + "/api/pwa/quick-ingest"
    status = origin + "/api/creation-receipts/status"
    writes, checks, errors = [], [], []

    def guard(route):
        request = route.request
        url = request.url
        if not url.startswith(origin + "/"):
            return route.abort()
        if request.method == "POST":
            if url == endpoint and request.post_data_json["target"] == "task":
                # Let the actual write commit. Keep the reply in flight for a
                # second tap, then discard it without synthesizing any response.
                writes.append((route, route.fetch()))
                return
            if url == status:
                checks.append(request.post_data_json)
            if any(path in url for path in ("/api/chat/", "/api/notifications/", "/api/pwa/push/")):
                errors.append(url)
                return route.abort()
        route.continue_()

    ctx.route("**/*", guard)
    ctx.set_default_timeout(7000)
    page = ctx.new_page()
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.add_init_script("localStorage.setItem('orbit.map_style','vector')")
    panel = page.locator(".input-capture")
    field = panel.locator("textarea").first
    options = panel.locator(".input-route .select-btn")
    submit = panel.locator("button.primary").last
    drawer = page.locator(".work-task-drawer")

    def press(button):
        button.tap() if mobile else button.click()

    def snap(stage):
        assert page.evaluate("""() => [...document.querySelectorAll('html,.modal,.input-capture')]
            .every(el => !el.clientWidth || el.scrollWidth <= el.clientWidth + 1)"""), stage
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            if mobile:
                page.wait_for_timeout(220)  # Let Chrome's tap highlight clear.
            page.screenshot(path=Path(folder) / f"{width}-{stage}.png", animations="disabled")

    def auto_detect(raw):
        press(page.locator(".today-heading-actions button").first)
        expect(field).to_be_enabled()
        expect(field).to_have_value("")
        field.fill(raw)
        press(submit)
        expect(options.first).to_have_text("自动识别" if mobile else "Auto detect")
        expect(options.nth(1)).to_have_text("暂不关联" if mobile else "No trip selected")
        expect(submit).to_be_enabled()
        with page.expect_response(endpoint) as pending:
            press(submit)
        response = pending.value
        assert response.ok, response.status
        body = response.request.post_data_json
        assert body["target"] == "auto" and body.get("trip_id") is None and body["text"] == raw
        return body, response.json()

    def task_rows():
        return db.execute("SELECT id,project_id,notes_md FROM tasks WHERE owner_id=? AND title_zh=?",
                          (uid, title)).fetchall()

    def counts():
        return tuple(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in ("tasks", "trip_expenses", "ledger_entries", "creation_receipts"))

    page.goto(origin + "/#triage")
    expect(page.locator(".today-heading-actions")).to_be_visible()
    page.evaluate("""() => {
        window.taskNotices = [];
        let current = null, last = '';
        new MutationObserver(() => {
            const el = document.querySelector('.toast[role="status"]');
            const message = el?.innerText || '';
            if (message && (el !== current || message !== last)) window.taskNotices.push(message);
            current = el;
            last = message;
        }).observe(document.body, {subtree:true, childList:true, characterData:true});
    }""")
    before = counts()
    body, result = auto_detect(text)
    assert body["review_tasks"] and result["review_task"] is True
    expect(submit).to_be_disabled()
    for _ in range(100):
        if writes:
            break
        page.wait_for_timeout(30)
    assert len(writes) == 1
    route, saved = writes[0]
    assert saved.ok, saved.status
    sent = route.request.post_data_json
    assert sent["request_id"] and sent["text"] == text and sent.get("trip_id") is None
    task_id = saved.json()["id"]
    assert task_rows() == [(task_id, None, note)]
    box = submit.bounding_box()
    tap = page.touchscreen.tap if mobile else page.mouse.click
    tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    snap("committed")
    with page.expect_response(status) as recovered:
        route.abort("failed")
    reply = recovered.value
    assert reply.ok, reply.status
    data = reply.json()
    assert data["status"] == "saved" and data["kind"] == "task" and data["id"] == task_id
    assert data.get("project_id") is None and data["title"]["zh"] == title
    expect(panel).to_have_count(0)
    expect(drawer).to_have_accessible_name(title)
    expect(drawer.locator(".td-crumb-id")).to_have_text(f"#{task_id}")
    expect(drawer).to_be_in_viewport()
    expect(page.locator(".toast")).to_have_text("已加入私人待办" if mobile else "Private task added")
    expect(page.locator(".toast")).to_have_css("pointer-events", "none")
    snap("recovered")
    assert len(page.evaluate("window.taskNotices")) == 1
    assert len(writes) == 1 and [check["request_id"] for check in checks] == [sent["request_id"]]
    assert not page.evaluate("Object.keys(localStorage).some(key => key.startsWith('orbit.save.pending.'))")
    assert counts() == (before[0] + 1, before[1], before[2], before[3] + 1)
    print(width, "lost POST reply plus double tap: one task, one status check, one notice, correct private drawer")

    # Check that the actual selected row can reopen this task as well.
    page.keyboard.press("Escape")
    expect(drawer).to_have_count(0)
    row = page.locator(f'.work-task[data-task-id="{task_id}"] .work-task-title')
    expect(row).to_have_text(title)
    press(row)
    expect(drawer.locator(".td-crumb-id")).to_have_text(f"#{task_id}")
    page.goto(origin + "/#triage")
    page.reload()
    expect(page.locator(".today-heading-actions")).to_be_visible()
    expect(page.locator(".save-recovery")).to_have_count(0)
    assert task_rows() == [(task_id, None, note)]
    before = counts()
    raw = "湖边车站出租车\n合计 CNY 28.50"
    body, result = auto_detect(raw)
    assert body["review_expenses"] and result["choose_trip"] is True
    expect(field).to_have_value(raw)
    expect(options.first).to_have_text("消费小票" if mobile else "Receipt")
    expect(options.nth(1)).to_have_text("请选择目标行程" if mobile else "Choose a trip")
    expect(submit).to_be_disabled()
    expect(page.locator(".quick-expense-review")).to_have_count(0)
    snap("choose-trip")
    press(options.nth(1))
    press(page.get_by_role("option", name=trip_name, exact=True))
    with page.expect_response(endpoint) as review:
        press(submit)
    assert review.value.ok and review.value.request.post_data_json["trip_id"] == trip
    assert review.value.json()["review_expense"] is True
    expect(page.locator(".quick-expense-source strong")).to_have_text(trip_name)
    assert counts() == before and len(writes) == len(checks) == 1
    assert not errors, errors
    print(width, "receipt held for explicit trip selection, correct preview, no extra saves or page errors")


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(sqlite3.connect((Path(tmp) / "db/orbit.db").as_uri() + "?mode=ro", uri=True)) as db, closing(
            pw.chromium.launch(channel="chrome", args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            ])
        ) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, has_touch=width < 500, is_mobile=width < 500,
                    user_agent=pw.devices["iPhone 13"]["user_agent"] if width < 500 else None,
                    service_workers="block", reduced_motion="reduce", locale="zh-CN" if width < 500 else "en-US",
                )) as ctx:
                    exercise(ctx, origin, db, width)


if __name__ == "__main__":
    main()
