"""Recover only the correct record after reloading a page with an ambiguous save.
Run against the built frontend and transient SQLite on the loopback interface.
"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from verify_account_session import sign_out
from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(ctx, origin, db, lang):
    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    auth = ctx.request.post(origin + "/api/auth/demo").json()
    headers = {"X-Orbit-CSRF": auth["csrf"]}
    assert ctx.request.patch(origin + "/api/me/preferences", headers=headers, data={
        "locale": lang, "theme": "light" if lang == "zh" else "dark",
        "skin": "minimal" if lang == "zh" else "companion",
    }).ok
    writes, lookups, errors = [], [], []
    drop = "response"
    deny = False

    def lose(route):
        request = route.request
        if request.method != "POST":
            return route.continue_()
        writes.append(request.post_data_json["request_id"])
        if drop == "request":
            return route.abort("connectionreset")
        if not drop:
            return route.continue_()
        response = route.fetch()
        assert response.status == 201, response.status
        return route.abort("connectionreset")

    def status(route):
        data = route.request.post_data_json
        assert set(data) <= {"request_id", "ledger_id"}
        lookups.append(data["request_id"])
        if deny:
            return route.fulfill(status=503, json={})
        return route.continue_()

    def start(cabin):
        p = ctx.new_page()
        p.set_default_timeout(8500)
        p.on("pageerror", lambda error: errors.append(str(error)))
        for api in ["tasks", "schedule/blocks", "ledgers/*/entries", "projects", "trips/*/items", "trips/*/todos"]:
            p.route("**/api/" + api, lose)
            p.route("**/api/" + api + "/receipt", lambda r: r.abort("connectionreset"))
        p.route("**/api/creation-receipts/status", status)
        p.goto(origin + "/#" + cabin)
        return p

    def create(title):
        field = page.locator(".proj-quick-add input")
        field.fill(title)
        field.press("Enter")
        expect(field).to_be_editable()

    def count(name):
        return db.execute("SELECT COUNT(*) FROM tasks WHERE title_zh=?", (name,)).fetchone()[0]

    def capture(page, tag):
        notice = page.locator(".save-recovery")
        width = page.viewport_size["width"]
        assert notice.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
        for btn in notice.locator("button").all():
            b = btn.bounding_box()
            assert b and 0 <= b["x"] and b["x"] + b["width"] <= width + 1
            assert width > 500 or b["height"] >= 40
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(out) / f"{width}-{tag}.png", animations="disabled")

    def markers():
        return page.evaluate("Object.keys(localStorage).filter(k=>k.startsWith('orbit.save.pending.'))")

    page = start("work")
    notice = page.locator(".save-recovery")
    unique = "复核合同" if lang == "zh" else "Review contract"
    title = unique + " Draft A"
    create(title)
    expect(page.locator(".proj-quick-add input")).to_have_value(title)
    assert count(title) == 1 and len(markers()) == 1
    assert not page.evaluate("""title => JSON.stringify([localStorage,sessionStorage]).includes(title)""", title)
    initial = writes[0]
    page.reload()
    expect(notice).to_have_attribute("data-result", "saved")
    expect(notice).to_contain_text(title)
    assert lookups[-1] == initial and len(writes) == 1
    capture(page, "recovered")
    # A second tab can check the same record. No repeat writes on opening.
    other = start("work")
    expect(other.locator(".save-recovery")).to_contain_text(title)
    assert len(writes) == 1
    drop = ""
    create(title)
    expect(notice).to_be_hidden()
    expect(other.locator(".save-recovery")).to_be_hidden()
    assert count(title) == 1 and writes == [initial, initial] and not markers()
    other.close()
    create(title)
    assert count(title) == 2 and writes[-1] != initial
    # Received no response. Recover after another temporary read failure.
    drop = "response"
    title = unique + " Draft B"
    create(title)
    deny = True
    page.reload()
    expect(notice).to_have_attribute("data-result", "offline")
    capture(page, "interrupted")
    deny = False
    notice.locator("button").first.click()
    expect(notice).to_contain_text(title)
    notice.locator("button").first.click()
    expect(page.locator(".work-task-drawer")).to_be_visible()
    assert count(title) == 1 and not markers()
    page.keyboard.press("Escape")
    # This one did not reach the server. Never send it on page load.
    drop = "request"
    title = unique + " Draft C"
    create(title)
    previous = len(writes)
    assert not count(title)
    page.reload()
    expect(notice).to_have_attribute("data-result", "unknown")
    capture(page, "unsent")
    assert len(writes) == previous and not count(title)
    notice.locator("button").last.click()
    expect(notice).to_be_hidden()
    assert len(markers()) == 1
    drop = ""
    create(title)
    expect(notice).to_be_hidden()
    assert writes[-1] == writes[-2] and count(title) == 1
    print(lang, "task reload, second tab, deliberate repeat, lookup outage, unsent OK", flush=True)
    drop = "response"
    page.locator(".cmd-btn").click()
    query = page.locator(".palette-in input")
    event = unique + " Calendar"
    query.fill("+ 13:40-14:00 " + event)
    query.press("Enter")
    expect(page.locator(".palette-feedback")).to_contain_text("无法确认" if lang == "zh" else "unconfirmed")
    page.reload()
    expect(notice).to_contain_text(event)
    notice.locator("button").first.click()
    expect(page.locator(".blk-title-button").filter(has_text=event)).to_be_visible()
    assert not markers()
    print(lang, "event date and schedule block located OK", flush=True)
    # Two interrupted writes in the same session stay distinct. Recovery must
    # not copy even the first note to local/session storage or the status API.
    page.goto(origin + "/#work")
    task = unique + " Draft D"
    create(task)
    name = ("差旅支出" if lang == "zh" else "Travel expenses") + " 29A" + lang
    response = ctx.request.post(origin + "/api/ledgers", headers=headers, data={
        "name": name, "kind": "personal", "base_currency": "CNY",
    })
    assert response.ok, response.text()
    book = response.json()["id"]
    page.goto(origin + "/#ledger")
    page.reload()
    expect(notice).to_contain_text(task)
    page.locator(".cmd-btn").click()
    q = page.locator(".palette-in input")
    q.fill(name)
    expect(page.locator(".palette-row[data-active] strong")).to_have_text(name)
    q.press("Enter")
    expect(page.locator(".ledger-book-toolbar")).to_be_visible()
    form = page.locator("form.ledger-panel")
    title = "会议用车" if lang == "zh" else "Airport taxi"
    secret_note = "do-not-store-001"
    form.locator("input[id$='-title']").fill(title)
    form.locator("input[id$='-amount']").fill("37.68")
    form.locator(".entry-note-toggle").click()
    form.locator("textarea").fill(secret_note)
    form.locator("button[type=submit]").click()
    expect(form.locator(".workflow-hint").first).to_be_visible()
    assert len(markers()) == 2
    assert not page.evaluate("""items=>items.some(text=>
        JSON.stringify([localStorage,sessionStorage]).includes(text))""", [title, secret_note, task, auth["csrf"]])
    last_write = len(writes)
    page.reload()
    expect(notice).to_contain_text(title)
    expect(notice).to_contain_text("2")
    capture(page, "ledger")
    notice.locator("button").first.click()
    expect(page.locator(".ledger-detail")).to_contain_text(title)
    expect(page.locator(".ledger-detail")).to_contain_text(secret_note)
    page.keyboard.press("Escape")
    expect(notice).to_contain_text(task)
    notice.locator("button").last.click()
    expect(notice).to_be_hidden()
    assert not markers() and len(writes) == last_write
    assert db.execute("SELECT COUNT(*) FROM ledger_entries WHERE ledger_id=? AND note=?",
                      (book, secret_note)).fetchone()[0] == 1
    print(lang, "two receipts, correct ledger and task, no note or title in storage OK", flush=True)

    grid = page.locator(".ledger-kpi-grid")
    cards = grid.locator(".ledger-kpi-card")
    expect(cards.nth(0)).to_contain_text("已入账 1 笔" if lang == "zh" else "Posted entries · 1")
    expect(cards.nth(1)).to_contain_text("本月净支出" if lang == "zh" else "Spent this month")
    expect(cards.nth(1)).to_contain_text("未设月度预算" if lang == "zh" else "No monthly budget")
    assert not cards.nth(0).locator(".ledger-cur-pill").count()
    assert grid.evaluate("el=>[el,...el.children].every(c=>c.scrollWidth<=c.clientWidth+1)")
    expect(grid.locator(".ledger-quote")).to_contain_text("USD ≈")
    original = cards.first.inner_text()
    refresh = grid.locator(".ledger-fx-refresh")
    def new_rates(route):
        response = route.fetch()
        data = response.json()
        data["fx_rates"].update(source="live", rates={**data["fx_rates"]["rates"], "USD": 7.45})
        route.fulfill(response=response, json=data)

    for source, fx_status in [("reference", 200), ("live", 200), ("error", 503)]:
        if source == "live":
            page.route("**/api/state*", new_rates)
        page.route("**/api/ledgers/fx/refresh",
                   lambda route: route.fulfill(status=fx_status, json={"source": source, "updated_at": 1}), times=1)
        refresh.click()
        if source == "live":
            message = "汇率已更新" if lang == "zh" else "FX updated"
            expect(grid.locator(".ledger-quote")).to_contain_text("7.45")
        else:
            message = "汇率未更新" if lang == "zh" else "No new rates"
        expect(grid.locator(".ledger-fx-status")).to_have_text(message)
        expect(page.locator(".toast")).to_be_hidden()
        expect(refresh).to_be_enabled()
        assert cards.first.inner_text() == original
    page.unroute("**/api/state*", new_rates)
    if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        page.screenshot(path=Path(out) / f"{page.viewport_size['width']}-fx.png", animations="disabled")
    print(lang, "posted count, no budget, FX success, fallback and error feedback OK", flush=True)

    page.goto(origin + "/#work")
    missing = unique + " moved"
    create(missing)
    record = db.execute("SELECT id FROM tasks WHERE title_zh=?", (missing,)).fetchone()[0]
    assert ctx.request.delete(origin + f"/api/tasks/{record}", headers=headers).ok
    page.reload()
    expect(notice).to_have_attribute("data-result", "removed")
    assert not count(missing)
    notice.locator("button").click()
    assert not markers()

    # Simulate a lost create response AND lost immediate receipt. After reopening
    # from Today, the account-bound status should locate just the new record.
    def reopen(target, submit, wait_after):
        previous = len(writes)
        submit()
        expect(wait_after).to_be_enabled()
        assert len(writes) == previous + 1 and len(markers()) == 1
        assert not page.evaluate("""v=>JSON.stringify([localStorage,sessionStorage]).includes(v)""", target)
        page.goto(origin + "/#triage")
        page.reload()
        expect(notice).to_have_attribute("data-result", "saved")
        expect(notice).to_contain_text(target)
        notice.locator("button").first.click()
        expect(notice).to_be_hidden()
        assert not markers() and len(writes) == previous + 1 and writes[-1] == lookups[-1]

    project_name = unique + " Project"
    page.locator(".work-new-proj-btn").click()
    project_form = page.locator(".work-project-form")
    project_form.locator("input[name=name]").fill(project_name)
    project_submit = project_form.locator(".primary")
    reopen(project_name, project_submit.click, project_submit)
    expect(page.locator(".work-context-bar h2")).to_have_text(project_name)

    page.goto(origin + "/#trips")
    packing = page.locator(".trip-packing-add-row input[name=title]")
    packing_title = unique + " Backpack"
    packing.fill(packing_title)
    reopen(packing_title, lambda: packing.press("Enter"), packing)
    expect(page.locator("[data-trip-item-id]").filter(has_text=packing_title)).to_be_in_viewport()
    page.get_by_role("tab", name="待办与备忘" if lang == "zh" else "Todos & Memo").click()
    todo = page.locator(".trip-todo-form input").first
    todo_title = unique + " Reservation"
    todo.fill(todo_title)
    reopen(todo_title, lambda: todo.press("Enter"), todo)
    expect(page.locator("[data-trip-todo-id]").filter(has_text=todo_title)).to_be_in_viewport()
    capture_target = page.locator("[data-trip-todo-id]").filter(has_text=todo_title)
    expect(capture_target).to_be_focused()
    page.goto(origin + "/#work")
    print(lang, "project, packing and trip to-do recovered from Today without re-posting", flush=True)

    # Sign-out purges unresolved references, even from another tab.
    create(unique + " signout")
    assert len(markers()) == 1
    other = start("triage")
    expect(other.locator(".save-recovery")).to_be_visible()
    sign_out(other)
    expect(page.locator(".proj-quick-add input")).to_have_count(0)
    assert not markers()
    other.close()
    page.evaluate("localStorage.setItem('orbit.device.no-cache','1')")
    page.get_by_role("button", name="一键进入演示空间" if lang == "zh" else "Enter the demo workspace").first.click()
    expect(page.locator(".topbar")).to_be_visible()
    page.goto(origin + "/#work")
    create(unique + " temporary")
    assert not markers()
    page.reload()
    expect(page.locator(".proj-quick-add input")).to_be_visible()
    expect(notice).to_have_count(0)
    print(lang, "deleted record, cross-tab sign-out and temporary device OK", flush=True)
    assert not errors, errors
    page.close()


def main():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, temp = _start_ephemeral_orbit()
    try:
        db_url = (Path(temp.name) / "orbit.db").as_uri() + "?mode=ro"
        with (
            closing(sqlite3.connect(db_url, uri=True)) as db,
            sync_playwright() as pw,
            closing(_launch_browser(pw)) as browser,
        ):
            for width, height, lang in ((1440, 900, "zh"), (390, 844, "en")):
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", reduced_motion="reduce", locale=lang,
                )) as ctx:
                    verify(ctx, origin, db, lang)
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
