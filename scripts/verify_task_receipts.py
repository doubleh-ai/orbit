"""Exercise task details and timeboxing when the server commits but the response is lost.

After building web/dist run .venv/bin/python scripts/verify_task_receipts.py.
Optional ORBIT_ACCEPTANCE_DIR for screenshots, ORBIT_ACCEPTANCE_DIST for another test bundle.
"""
from contextlib import closing
import os
import re
from pathlib import Path
import secrets
import sqlite3
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server
from verify_work_actions import capture
from verify_work_timebox import morning_zone


def run(ctx, origin, db, width, language, skin, zone):
    mobile = width < 500
    key = f"{width}-{language}-{skin}"
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": f"recovery{width}", "password": secrets.token_urlsafe(24), "locale": language, "timezone": zone,
    })
    assert auth.ok, auth.status
    uid = auth.json()["user"]["id"]
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}
    assert ctx.request.patch(origin + "/api/me/preferences", headers=headers,
                             data={"skin": skin, "theme": "light" if mobile else "dark"}).ok
    page = ctx.new_page()
    page.set_default_timeout(6400)
    errors, problems = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    writes, lookups, committed = [], [], []
    endpoint = ""
    lose_read = malformed = False

    def intercept(route):
        request = route.request
        if not request.url.startswith(origin + "/"):
            return route.abort()
        path = urlsplit(request.url).path
        if request.method != "POST" or not endpoint:
            return route.continue_()
        if path == endpoint + "/receipt":
            lookups.append(request.post_data_json)
            if lose_read:
                return route.abort("connectionreset")
            if malformed:
                # A nonempty but wrong-account acknowledgement isn't proof of absence.
                return route.fulfill(json={**committed[0], "user_id": str(uid + 1)})
            return route.continue_()
        if path != endpoint:
            return route.continue_()
        writes.append(request.post_data_json or {})
        if len(writes) != 1:
            return route.continue_()
        # Apply the actual mutation in the isolated server before cutting the response.
        result = route.fetch()
        assert result.status == (200 if path.endswith("/ai-subtasks") else 201), (endpoint, result.status)
        committed.append(result.json())
        return route.abort("connectionreset")

    page.route("**/*", intercept)
    page.goto(origin + "/#work")
    drawer = page.locator(".work-task-drawer")

    def press(btn):
        if mobile:
            btn.tap()
        else:
            btn.click()

    def new_task(title):
        field = page.locator(".proj-quick-add input")
        field.fill(title)
        with page.expect_response("**/api/tasks") as result:
            if mobile:
                press(page.locator(".proj-quick-add button"))
            else:
                field.press("Enter")
        return result.value.json()["id"]

    def reopen(tid):
        press(page.locator(f'.work-task[data-task-id="{tid}"] .work-task-title'))
        expect(drawer.locator(".td-crumb-id")).to_have_text(f"#{tid}")
        expect(drawer.locator("[name=subtask]")).to_be_enabled()

    def rows(table):
        return [r[0] for r in db.execute("SELECT id FROM " + table + " WHERE task_id=? AND user_id=?", (tid, uid))]

    def start(path):
        nonlocal endpoint
        endpoint = path
        writes.clear()
        lookups.clear()
        committed.clear()

    def audit(action, flags):
        print(key, action, "writes", len(writes), "lookups", len(lookups), flags, flush=True)
        if not all(flags.values()):
            problems.append((key, action, [k for k, v in flags.items() if not v]))

    tid = new_task("Review one")
    reopen(tid)
    for kind, field_selector, button_selector, item_selector in (
        ("subtasks", "[name=subtask]", ".td-inline-add button", ".td-subtasks li"),
        ("comments", ".td-composer textarea", ".td-composer button", ".td-comments li"),
    ):
        start(f"/api/tasks/{tid}/{kind}")
        table = "task_" + kind
        value = f"Follow-up {kind}"
        field = drawer.locator(field_selector)
        submit = drawer.locator(button_selector)
        items = drawer.locator(item_selector).filter(has_text=value)
        field.fill(value)
        with page.expect_event("requestfailed", predicate=lambda req: req.url == origin + endpoint):
            press(submit)
        expect(field).to_be_enabled()
        first = committed[0]["id"]
        assert rows(table) == [first], rows(table)
        visible = items.count() == 1 and field.input_value() == ""
        same = bool(writes[0].get("request_id")) and lookups == writes
        capture(page, key, kind)
        if not visible and field.input_value() == value:
            # Regression evidence. A user can only retry when the UI still shows an unsaved draft.
            press(submit)
            expect(field).to_be_enabled()
        ids = rows(table)
        audit(kind, dict(recovered=visible, receipt=same, single_write=len(writes) == 1,
                         one_row=ids == [first], one_visible=items.count() == 1))
        if visible and same:
            # A fresh, deliberate submission of identical text must still be possible.
            field.fill(value)
            press(submit)
            expect(items).to_have_count(2)
            expect(field).to_have_value("")
            ids = rows(table)
            assert first in ids and len(set(ids)) == 2
            assert len(writes) == 2 and writes[-1]["request_id"] != writes[0]["request_id"]

        # The server persists the second action too, but even its read-only confirmation
        # cannot get through. A retry must preserve the first request ID and row.
        start(f"/api/tasks/{tid}/{kind}")
        value = f"Interrupted twice {kind}"
        before = set(rows(table))
        items = drawer.locator(item_selector).filter(has_text=value)
        lose_read = True
        field.fill(value)
        with page.expect_event("requestfailed", predicate=lambda req: req.url == origin + endpoint):
            press(submit)
        expect(field).to_be_enabled()
        expect(field).to_have_value(value)
        lose_read = False
        row_id = committed[0]["id"]
        assert set(rows(table)) == before | {row_id}
        expect(submit).to_contain_text("核对并重试" if mobile else "Check & retry")
        capture(page, key, kind + "-pending")
        page.keyboard.press("Escape")
        expect(drawer).to_be_hidden()
        reopen(tid)
        expect(field).to_have_value(value)
        expect(items).to_have_count(1)
        press(submit)
        expect(field).to_have_value("")
        expect(items).to_have_count(1)
        page.keyboard.press("Escape")
        expect(drawer).to_be_hidden()
        reopen(tid)
        audit(kind + "-double-loss", dict(receipt=len(lookups) == 2, single_write=len(writes) == 1, same_request=bool(writes[0].get("request_id"))
                                            and all(r == writes[0] for r in writes + lookups),
                                            one_row=set(rows(table)) == before | {row_id}, one_visible=items.count() == 1))

    # A restored attempt must keep the original key even if another tab dismisses
    # the browser's shared record before the next manual receipt check.
    start(f"/api/tasks/{tid}/comments")
    field = drawer.locator(".td-composer textarea")
    submit = drawer.locator(".td-composer button")
    before = set(rows("task_comments"))
    value = "Reconcile across tabs"
    lose_read = True
    field.fill(value)
    press(submit)
    expect(submit).to_contain_text("核对并重试" if mobile else "Check & retry")
    page.reload()
    recovery = '.save-recovery[data-kind="taskComment"][data-result="saved"]'
    expect(page.locator(recovery)).to_be_visible()
    reopen(tid)
    field.fill(value)
    press(submit)
    expect(submit).to_contain_text("核对并重试" if mobile else "Check & retry")
    with closing(ctx.new_page()) as other:
        other.route("**/*", intercept)
        other.goto(origin + "/#work")
        press(other.locator(recovery + " button").last)
        expect(other.locator(recovery)).to_be_hidden()
        expect(page.locator(recovery)).to_have_count(0)
    lose_read = False
    press(submit)
    expect(field).to_have_value("")
    audit("comments-cross-tab", dict(receipt=len(lookups) == 3, single_write=len(writes) == 1,
                                     same_request=all(r == writes[0] for r in writes + lookups),
                                     one_row=set(rows("task_comments")) == before | {committed[0]["id"]}))

    for mode in ("malformed", "temporary"):
        start(f"/api/tasks/{tid}/comments")
        value = "Verify before resending " + mode
        field = drawer.locator(".td-composer textarea")
        submit = drawer.locator(".td-composer button")
        before = set(rows("task_comments"))
        if mode == "temporary":
            page.evaluate("localStorage.setItem('orbit.device.no-cache', '1')")
        lose_read = True
        field.fill(value)
        press(submit)
        expect(submit).to_contain_text("核对并重试" if mobile else "Check & retry")
        lose_read = False
        if mode == "malformed":
            malformed = True
            press(submit)
            expect(field).to_be_enabled()
            malformed = False
            assert field.input_value() == value and len(writes) == 1, ("invalid receipt caused resend", len(writes))
        press(submit)
        expect(field).to_have_value("")
        expected = 3 if mode == "malformed" else 2
        audit("comments-" + mode, dict(receipt=len(lookups) == expected, single_write=len(writes) == 1,
                                      same_request=all(r == writes[0] for r in writes + lookups),
                                      one_row=set(rows("task_comments")) == before | {committed[0]["id"]}))
        if mode == "temporary":
            page.evaluate("localStorage.removeItem('orbit.device.no-cache')")

    start(f"/api/tasks/{tid}/ai-subtasks")
    previous = set(rows("task_subtasks"))
    generate = drawer.locator(".td-forge")
    with page.expect_event("requestfailed", predicate=lambda req: req.url == origin + endpoint):
        press(generate)
    expect(generate).to_be_enabled()
    assert committed[0]["source"] == "local"
    generated = committed[0]["subtasks"]
    assert generated and len(set(rows("task_subtasks")) - previous) == len(generated)
    audit("breakdown", dict(single_write=len(writes) == 1,
                            receipt=bool(writes[0].get("request_id")) and lookups == writes,
                            visible=all(drawer.locator(".td-subtasks li").filter(has_text=row["title"]).count() == 1
                                        for row in generated)))
    page.keyboard.press("Escape")
    expect(drawer).to_be_hidden()
    drag_task = new_task("Task at ten")
    reopen(tid)
    start("/api/schedule/timebox")
    with page.expect_event("requestfailed", predicate=lambda req: req.url == origin + endpoint):
        press(drawer.locator(".td-timebox"))
    scheduled = drawer.locator(".td-scheduled")
    expect(scheduled).to_be_visible()
    block = committed[0]
    capture(page, key, "timebox")
    audit("timebox", dict(single_write=len(writes) == 1, receipt=bool(writes[0].get("request_id")) and lookups == writes,
                          one_row=rows("schedule_blocks") == [block["id"]], slot=block["start"] in scheduled.inner_text()))
    press(scheduled)
    expect(page.locator(f'.blk[data-block-id="{block["id"]}"]')).to_contain_text("Review one")
    assert len(writes) == 1
    if not mobile:
        tid = drag_task
        start("/api/schedule/timebox")
        press(page.locator(".calendar-context button[aria-expanded]"))
        source = page.locator(".pool-item").filter(has_text="Task at ten")
        tracks = page.locator(".tl-tracks")
        hour = page.locator(".tl-hour-btn", has_text="10:00")
        y = hour.evaluate("el => parseFloat(el.style.top)")
        with page.expect_event("requestfailed", predicate=lambda req: req.url == origin + endpoint):
            source.drag_to(tracks, target_position={"x": 100, "y": round(y + 1)})
        block = committed[0]
        restored = page.locator(f'.blk[data-block-id="{block["id"]}"]')
        expect(restored).to_contain_text("Task at ten")
        assert writes[0]["start"] == block["start"] == "10:00", (writes, committed)
        capture(page, key, "explicit")
        audit("explicit", dict(single_write=len(writes) == 1,
                               receipt=bool(writes[0].get("request_id")) and lookups == writes,
                               one_row=rows("schedule_blocks") == [block["id"]],
                               slot=block["start"] in restored.locator(".blk-title-button").get_attribute("aria-label")))
    # Never use the system clipboard. Exercise both a denied permission and a missing API.
    page.evaluate("""() => {
        window.copyAttempts = [];
        Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {
            writeText: async value => {
                window.copyAttempts.push(value);
                throw new DOMException('Denied in this test','NotAllowedError');
            }
        }});
    }""")
    press(page.locator('button[aria-controls="calendar-tools"]:visible'))
    press(page.locator(".calendar-options").get_by_role("button", name=re.compile("World scrubber|跨国滑块")))
    create = page.get_by_role("button", name=re.compile("Create booking link|生成免登录选时链接"))
    start("/api/schedule/booking-links")
    with page.expect_event("requestfailed", predicate=lambda req: req.url == origin + endpoint):
        press(create)
    expect(create).to_be_enabled()
    expected = origin + committed[0]["path"]
    links = db.execute("SELECT token FROM booking_links WHERE user_id=? AND active=1", (uid,)).fetchall()
    assert links == [(committed[0]["token"],)]
    fallback = page.locator("input[readonly]:visible,textarea[readonly]:visible")
    false_success = page.locator(".toast").filter(has_text=re.compile("copied|已复制|并复制", re.I))
    if lookups:
        expect(fallback).to_have_count(1)
        expect(fallback).to_have_value(expected)
        expect(false_success).to_have_count(0)
        capture(page, key, "manual-link")
    audit("link", dict(single_write=len(writes) == 1,
                       receipt=bool(writes[0].get("request_id")) and lookups == writes,
                       manual=fallback.count() == 1 and fallback.input_value() == expected,
                       tried=page.evaluate("window.copyAttempts") == [expected]))
    row = page.locator(".list-row").filter(has=page.locator('a[href*="?meet="]')).first
    page.evaluate("Object.defineProperty(navigator, 'clipboard', {configurable: true, value: undefined})")
    press(row.locator("button").first)
    expect(row).to_be_visible()
    audit("existing-link", dict(no_false_success=false_success.count() == 0,
                                manual=fallback.count() == 1 and fallback.input_value() == expected,
                                no_extra_write=len(writes) == 1))
    page.evaluate("""() => {
        window.copyAttempts = [];
        Object.defineProperty(navigator,'clipboard',{configurable: true, value:{
            writeText: async value => window.copyAttempts.push(value)
        }});
    }""")
    press(row.locator("button").first)
    expect(false_success).to_be_visible()
    assert page.evaluate("window.copyAttempts") == [expected] and len(writes) == 1
    assert not errors, errors
    return problems


def main():
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    zone = morning_zone()
    with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, \
            closing(sqlite3.connect((Path(temp) / "db/orbit.db").as_uri() + "?mode=ro", uri=True)) as db, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height, language, skin in ((1440, 900, "en", "minimal"), (390, 844, "zh", "companion")):
            with closing(browser.new_context(viewport={"width": width, "height": height}, timezone_id=zone,
                         is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                         service_workers="block")) as ctx:
                failures.extend(run(ctx, origin, db, width, language, skin, zone))
    assert not failures, failures


if __name__ == "__main__":
    main()
