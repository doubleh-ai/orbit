"""Exercise trip-linked expense stages as a regular editor in isolated Chrome.

Run from Orbit after building web/dist. ORBIT_ACCEPTANCE_DIR enables screenshots.
Neither the server nor either account is shared with an existing preview.
"""

import os
import secrets
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit


BILL = "车站购物"
NOTE = "服务台领取\n第三张收据"
ESTIMATE = "预计打车"
ACTUAL = "实际车费"
DISCARD = "取消租车"


def capture(page, name):
    if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
        path = Path(folder) / f"{page.viewport_size['width']}-{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        if page.locator(".toast:visible").count():
            page.screenshot(path=str(path.with_suffix(".toast.png")), animations="disabled")
            expect(page.locator(".toast:visible")).to_have_count(0)
        page.screenshot(path=str(path), animations="disabled")


def register(client, origin, username):
    response = client.post(origin + "/api/auth/register", data={
        "username": username, "password": secrets.token_urlsafe(24), "locale": "zh",
    })
    assert response.ok, response.status
    return {"X-Orbit-CSRF": response.json()["csrf"]}


def create_trip(browser, member, origin):
    owner = browser.new_context()
    try:
        headers = register(owner.request, origin, "tripowner")
        register(member.request, origin, "traveler")
        today = owner.request.get(origin + "/api/state").json()["today"]
        trip = owner.request.post(origin + "/api/projects", headers=headers, data={
            "domain": "trip", "name": "杭州一日游", "start_date": today, "end_date": today,
        })
        assert trip.ok, trip.status
        pid = trip.json()["id"]
        invited = owner.request.post(f"{origin}/api/projects/{pid}/members", headers=headers,
                                     data={"username": "traveler", "role": "editor"})
        assert invited.ok, invited.status
        return pid
    finally:
        owner.close()


def snapshot(page, pid, total, estimate=0):
    state = page.context.request.get(urljoin(page.url, "/api/state")).json()
    book = next(book for book in state["ledgers"] if book["project_id"] == pid)
    assert not book["is_owner"]
    assert any(p["member_key"] == "traveler" and p["role"] == "editor" for p in book["participants"])
    trip = state["trip_expenses"][str(pid)]
    totals = book["total_base"], trip["total_cny"], book["estimated_base"]
    assert totals == (total, total, estimate), totals
    assert sum(row["paid_base"] for row in book["participants"]) == total
    assert sum(book["by_category"].values()) == total
    assert book["pending_base"] == trip.get("pending_cny", 0)
    assert sum(trip["owed_cny"].values()) == total - book["pending_base"]
    for person in book["participants"]:
        assert person["net_base"] == trip["balance_cny"][person["member_key"]]
    assert sorted(row["entry_id"] for row in trip["items"]) == sorted(
        e["id"] for e in book["entries"] if e["stage"] != "estimate"
    )
    return {entry["title"]["zh"]: entry for entry in book["entries"]}


def fits(element):
    expect(element).to_be_visible()
    bounds = element.bounding_box()
    assert bounds["x"] >= -1 and bounds["x"] + bounds["width"] <= element.page.viewport_size["width"] + 1, bounds
    assert element.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), element


def check_note(container, peer):
    note = container.locator(".entry-note textarea")
    fits(note)
    note.blur()
    peer.blur()
    field_style = """el => {
        const s = getComputedStyle(el);
        return [s.borderRadius, s.borderColor, s.paddingLeft, s.backgroundColor];
    }"""
    assert note.evaluate(field_style) == peer.evaluate(field_style), (
        note.evaluate(field_style), peer.evaluate(field_style))
    assert note.evaluate("""el => {
        const s = getComputedStyle(el);
        return parseFloat(s.borderRadius) > 0 && parseFloat(s.paddingLeft) >= 8 &&
            s.resize === 'none' && (innerWidth > 520 || parseFloat(s.fontSize) >= 16) &&
            !!document.getElementById(el.getAttribute('aria-describedby'));
    }""")
    note.focus()
    assert note.evaluate("el => getComputedStyle(el).boxShadow !== 'none'")


def check_perch(page, name):
    stage = page.locator(".perch-stage:visible").first
    expect(stage).to_be_in_viewport()
    rect = stage.bounding_box()
    width, height = page.viewport_size["width"], page.viewport_size["height"]
    gap = width - rect["x"] - rect["width"]
    assert -1 <= gap <= 64 and rect["y"] + rect["height"] <= height + 1, rect
    assert stage.evaluate("""el => {
        const box = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(box.x + box.width/2, box.y + box.height/2));
    }"""), rect
    for bar in page.locator(".trip-phone-sections:visible, .trip-desktop-sections:visible").all():
        other = bar.bounding_box()
        assert (other["y"] >= rect["y"] + rect["height"] - 1 or
                other["y"] + other["height"] <= rect["y"] + 1 or
                other["x"] + other["width"] <= rect["x"] + 1), (rect, other)
    print(f"{width} {name} companion right gap {gap:.1f}px", flush=True)
    capture(page, name)


def link(page, title):
    return page.locator(".ledger-entry-link", has_text=title)


def open_entry(page, title):
    link(page, title).click()
    detail = page.locator(".ledger-detail")
    expect(detail.locator(".entry-summary")).to_contain_text(title)
    fits(detail)
    return detail


def close_entry(page):
    page.get_by_role("dialog").locator(".modal-hd button").click()
    expect(page.locator(".ledger-detail")).to_have_count(0)


def change(page, button, method):
    def matches(res):
        path = urlsplit(res.url).path
        return res.request.method == method and ("/entries" in path or path.endswith("/expenses"))

    fits(button)
    with page.expect_response(matches) as event:
        button.click()
    assert event.value.ok, (event.value.status, event.value.text())


def enter(page, title, amount, stage, note, *, trip=False):
    if trip:
        form = page.locator(".expense-form")
        workflow = form.locator("..").locator(".entry-workflow")
        form.locator("input").first.fill(title)
        form.locator("input[type=number]").first.fill(str(amount))
        form.get_by_role("button", name="币种", exact=True).click()
        page.get_by_role("option", name="CNY", exact=True).click()
        submit = form.locator("button.primary")
    else:
        form = page.locator("form.ledger-panel")
        workflow = form.locator(".entry-workflow")
        form.locator(".ledger-form-grid input").first.fill(title)
        form.locator("input[type=number]").first.fill(str(amount))
        form.get_by_role("button", name="交通", exact=True).click()
        submit = form.locator("button[type=submit]")
    fits(workflow)
    expect(workflow.locator('[data-stage="posted"]')).to_have_attribute("aria-pressed", "true")
    choice = workflow.locator(f'[data-stage="{stage}"]')
    choice.click()
    expect(choice).to_have_attribute("aria-pressed", "true")
    if stage == "itemizing":
        expect(workflow.locator(".defer-shares input")).to_be_checked()
    workflow.locator(".entry-note-toggle").click()
    workflow.locator("textarea").fill(note)
    check_note(workflow, form.locator("input[type=number]").first)
    capture(page, f"add-{stage}-{amount}")
    change(page, submit, "POST")
    if stage == "estimate":
        expect(page.locator(".toast:visible")).to_contain_text("已保存预估，暂不计入支出")
        if amount == 80:
            capture(page, "estimate-saved")
    expect(link(page, title)).to_have_count(1)


def itemize(page, label, amount):
    detail = open_entry(page, BILL)
    expect(detail).to_contain_text(NOTE)
    detail.locator("button.entry-itemize").click()
    editor = detail.locator(".item-editor")
    editor.locator("button.item-add").click()
    row = editor.locator(".item-row").last
    row.locator("input").first.fill(label)
    price = row.locator("input[inputmode=decimal]")
    submit = editor.locator("button[type=submit]")
    if amount == 120:
        row.locator(".select-btn").click()
        page.get_by_role("option", name="购物", exact=True).click()
        price.fill("120")
        expect(editor.locator('[role="status"]')).to_contain_text("180.00")
    else:
        # One cent over the remainder must stop submission without losing the first row.
        price.fill("180.01")
        expect(submit).to_be_disabled()
        expect(editor.locator('[data-over="true"]')).to_contain_text("0.01")
        price.fill("")
        row.locator("button.item-rest").click()
        expect(price).to_have_value("180.00")
    fits(editor)
    fits(row)
    capture(page, "split-" + str(amount))
    change(page, submit, "PATCH")
    expect(editor).to_have_count(0)
    expect(detail).to_contain_text(label)
    close_entry(page)


def select_filter(page, stage):
    filters = page.locator(".entry-filters")
    fits(filters)
    filters.locator(f'[data-filter="{stage}"]').click()


def trip_ledger(page, origin, *, returning=False):
    if returning:
        page.locator('button[data-cabin="trips"]:visible').click()
        expect(page.locator(".toast:visible")).to_have_count(0)
    else:
        page.goto(origin + "/#trips")
    trips = page.locator(".trips-stage")
    expect(trips).to_be_visible()
    if trips.get_attribute("data-subtab") != "ledger":
        check_perch(page, "trip")
        page.get_by_role("tab", name="同行账本", exact=True).click()
    expect(page.locator(".expense-form")).to_be_visible()
    check_perch(page, "trip-return" if returning else "trip-ledger")


def reports(page):
    for button, scope, cost in (("整本明细", "summary", 376), ("我的报表", "member", 38)):
        with page.expect_response("**/report/preview") as result:
            page.get_by_role("button", name=button, exact=True).click()
        preview = result.value.json()
        statement = page.locator(".statement")
        fits(statement)
        report = preview["report"]
        assert not preview["can_share"] and report["scope"] == scope
        assert report["entry_count"] == 2
        assert report["totals"]["pending"] == 300 and report["totals"]["paid"] == 376
        assert report["totals"]["owed"] == (76 if scope == "summary" else 38)
        expect(statement.locator(".statement-hero strong")).to_have_text(f"{cost}.00")
        expect(statement.locator("header")).to_contain_text("分摊待定")
        expect(statement.locator("header")).to_contain_text("300.00")
        expect(statement.locator(".statement-item")).to_have_count(2)
        for text in (NOTE, "等待车费小票", DISCARD, ESTIMATE, "茶叶", "零食"):
            expect(statement).not_to_contain_text(text)
        capture(page, scope)
        breakdown = {"dining": 180, "shopping": 120, "transit": 76} if scope == "summary" else {"transit": 38}
        assert report["by_category"] == breakdown, report["by_category"]
        charts = statement.locator(".statement-chart")
        expect(charts).to_have_count(2)
        expect(charts.first.locator(".statement-line strong")).to_have_text(
            [f"{amount}.00" for amount in sorted(breakdown.values(), reverse=True)]
        )
        expect(charts.last.locator(".statement-line strong")).to_have_text(f"{cost}.00")
        expect(statement.locator(".statement-day-heading b")).to_contain_text(f"{cost}.00")
        charts.first.scroll_into_view_if_needed()
        capture(page, scope + "-breakdown")
        page.get_by_role("dialog").locator(".modal-hd button").click()
        expect(statement).to_have_count(0)


def exercise(page, origin, pid):
    trip_ledger(page, origin)
    enter(page, BILL, 300, "itemizing", NOTE, trip=True)
    bill = snapshot(page, pid, 300)[BILL]
    assert (bill["note"], bill["stage"], bill["remaining"]) == (NOTE, "itemizing", 300)
    itemize(page, "茶叶", 120)
    partial = snapshot(page, pid, 300)[BILL]
    assert (partial["id"], partial["stage"], partial["remaining"]) == (bill["id"], "itemizing", 180)
    page.locator(".trip-expense-toolbar button[title]").last.click()
    expect(page.locator("form.ledger-panel")).to_be_visible()
    select_filter(page, "itemizing")
    itemize(page, "零食", 180)
    posted = snapshot(page, pid, 300)[BILL]
    assert (posted["id"], posted["stage"], posted["remaining"]) == (bill["id"], "posted", 0)
    assert [(i["title"], i["amount"]) for i in posted["items"]] == [("茶叶", 120), ("零食", 180)]
    expect(link(page, BILL)).to_have_count(0)
    select_filter(page, "all")
    enter(page, ESTIMATE, 80, "estimate", "等待车费小票")
    projected = snapshot(page, pid, 300, 80)[ESTIMATE]
    assert projected["stage"] == "estimate"
    select_filter(page, "estimate")
    expect(page.locator(".entry-filters")).to_contain_text("80.00")
    expect(link(page, BILL)).to_have_count(0)
    detail = open_entry(page, ESTIMATE)
    expect(detail).to_contain_text("等待车费小票")
    detail.locator("button.entry-confirm").click()
    editor = detail.locator(".entry-editor")
    expect(editor.locator(".defer-shares input")).to_be_checked()
    expect(editor.locator("input[inputmode=decimal]").first).to_have_value("80")
    check_note(editor, editor.locator("input").first)
    editor.locator("input").first.fill(ACTUAL)
    editor.locator("input[inputmode=decimal]").first.fill("76")
    fits(editor)
    capture(page, "confirm")
    change(page, detail.locator("button[type=submit]"), "PATCH")
    expect(detail.locator(".entry-summary")).to_contain_text("76.00")
    # A posted total already shows each person's share. Starting an itemized
    # breakdown should not require saving or changing that allocation.
    expect(detail.locator("button.entry-itemize")).to_have_count(0)
    detail.get_by_role("button", name="编辑账目").click()
    itemize_button = editor.locator("button.entry-itemize")
    expect(itemize_button).to_be_enabled()
    editor.locator("input").first.fill("Temporary change")
    expect(itemize_button).to_be_disabled()
    editor.locator("input").first.fill(ACTUAL)
    itemize_button.click()
    expect(detail.locator(".item-editor")).to_be_visible()
    fits(detail)
    detail.get_by_role("button", name="取消", exact=True).click()
    expect(itemize_button).to_be_enabled()
    detail.get_by_role("button", name="取消", exact=True).click()
    expect(detail.locator(".entry-summary")).to_contain_text("76.00")
    close_entry(page)
    entries = snapshot(page, pid, 376)
    assert set(entries) == {ACTUAL, BILL}
    paid = entries[ACTUAL]
    assert (paid["id"], paid["amount"], paid["stage"]) == (projected["id"], 76, "posted")
    assert paid["estimated_amount"] == 80 and paid["allocation_pending"]
    select_filter(page, "all")
    enter(page, DISCARD, 50, "estimate", "不再需要")
    assert snapshot(page, pid, 376, 50)[DISCARD]["stage"] == "estimate"
    trip_ledger(page, origin, returning=True)
    select_filter(page, "estimate")
    expect(link(page, ACTUAL)).to_have_count(0)
    detail = open_entry(page, DISCARD)
    expect(detail).to_contain_text("不再需要")
    detail.locator("button.entry-discard").click()
    capture(page, "cancel")
    change(page, detail.locator("button.entry-discard-confirm"), "DELETE")
    expect(link(page, DISCARD)).to_have_count(0)
    assert set(snapshot(page, pid, 376)) == {BILL, ACTUAL}
    select_filter(page, "all")
    expect(link(page, DISCARD)).to_have_count(0)
    expect(link(page, ESTIMATE)).to_have_count(0)
    expect(open_entry(page, ACTUAL).locator(".entry-summary")).to_contain_text("76.00")
    close_entry(page)
    detail = open_entry(page, BILL)
    for text in (NOTE, "茶叶", "零食"):
        expect(detail).to_contain_text(text)
    capture(page, "complete")
    close_entry(page)
    summary = page.locator(".trip-expense-summary")
    summary.scroll_into_view_if_needed()
    expect(summary).to_contain_text("分摊待定")
    expect(summary).not_to_contain_text("当前已平账")
    capture(page, "pending")
    # Confirm just the fare's allocation. The shopping bill remains pending.
    select_filter(page, "pending")
    detail = open_entry(page, ACTUAL)
    detail.get_by_role("button", name="编辑账目").click()
    detail.locator(".defer-shares input").uncheck()
    change(page, detail.locator("button[type=submit]"), "PATCH")
    expect(detail.locator(".entry-editor")).to_have_count(0)
    expect(detail).to_contain_text("每人应摊")
    expect(detail.locator("button.entry-itemize")).to_have_count(0)
    expect(detail.locator(".entry-actions button")).to_have_count(1)
    capture(page, "posted-shares")
    detail.get_by_role("button", name="编辑账目").click()
    expect(detail.get_by_role("button", name="按消费项目拆分")).to_be_enabled()
    detail.get_by_role("button", name="取消", exact=True).click()
    close_entry(page)
    expect(link(page, ACTUAL)).to_have_count(0)
    expect(link(page, BILL)).to_have_count(1)
    entries = snapshot(page, pid, 376)
    assert entries[BILL]["allocation_pending"]
    assert not entries[ACTUAL]["allocation_pending"]
    assert entries[ACTUAL]["owed"] == {"tripowner": 38, "traveler": 38}
    expect(summary).to_contain_text("300.00")
    expect(summary.locator(".trip-expense-settle")).to_contain_text("38.00")
    summary.scroll_into_view_if_needed()
    capture(page, "partial-allocation")
    reports(page)


def verify(browser, origin, width, height):
    phone = width <= 430
    context = browser.new_context(
        viewport={"width": width, "height": height}, is_mobile=phone, has_touch=phone,
        locale="zh-CN", reduced_motion="reduce", service_workers="block",
    )
    errors = []
    page = context.new_page()
    page.set_default_timeout(6500)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None)
    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    # Weather is unrelated to the expense flow and may call an external data provider.
    context.route("**/api/trips/*/radar*", lambda r: r.fulfill(json={
        "city": {"zh": "杭州", "en": "Hangzhou"}, "weather": [], "alerts": [], "weather_source": "offline",
    }))
    try:
        exercise(page, origin, create_trip(browser, context, origin))
        assert not errors, errors
        print(f"{width}x{height}: member notes, itemization, estimates and trip sync OK", flush=True)
    except Exception:
        capture(page, "failure")
        raise
    finally:
        context.close()


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        try:
            for width, height in ((390, 844), (1440, 900)):
                with patch.dict(os.environ, clean, clear=True):
                    origin, process, directory = _start_ephemeral_orbit()
                try:
                    verify(browser, origin, width, height)
                finally:
                    _stop_ephemeral_orbit(process, directory)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
