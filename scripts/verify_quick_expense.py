"""Verify Today → Quick Import → trip expense with two isolated accounts.

Run .venv/bin/python scripts/verify_quick_expense.py against an existing local build.
ORBIT_ACCEPTANCE_DIST selects another build. ORBIT_ACCEPTANCE_DIR keeps screenshots.
No live model, receipt service or external notification is used.
"""
from contextlib import closing
from datetime import date, timedelta
import os
import re
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, owner_ctx, origin, db, width):
    mobile = width < 500
    locale = "zh" if mobile else "en"
    name = f"buyer{width}"
    api = register(ctx, origin, name, locale)
    owner = register(owner_ctx, origin, f"lead{width}", locale)
    api("me/preferences", "PATCH", skin="companion" if mobile else "minimal", theme="light" if mobile else "dark")
    state = api("state")
    uid = state["user"]["id"]
    start = date.fromisoformat(state["today"]) - timedelta(days=3)
    first_name = "湖边漫步" if mobile else "Lakeside"
    second_name = "海边漫步" if mobile else "Seaside"

    def make(client, title):
        return client("projects", "POST", domain="trip", name=title, start_date=start.isoformat(),
                      end_date=(start + timedelta(days=7)).isoformat())["id"]

    first = make(api, first_name)
    second = make(owner, second_name)
    owner(f"projects/{second}/members", "POST", username=name, role="editor")
    failures, saves, receipts = [], [], []

    def guard(route):
        url = route.request.url
        if not url.startswith(origin + "/"):
            return route.abort()
        if "/api/notifications/test-" in url or "/api/pwa/push/" in url or ("/api/chat/" in url and route.request.method == "POST"):
            failures.append("forbidden request")
            return route.abort()
        return route.continue_()

    def observe(req):
        if req.method != "POST":
            return
        if re.search(r"/api/(?:ledgers/\d+/entries|trips/\d+/expenses)(?:/receipt)?$", req.url):
            (receipts if req.url.endswith("/receipt") else saves).append(req)

    ctx.route("**/*", guard)
    ctx.on("request", observe)
    ctx.set_default_timeout(7000)
    page = ctx.new_page()
    page.on("pageerror", lambda exc: failures.append(str(exc)))
    page.add_init_script("localStorage.setItem('orbit.map_style','vector')")
    panel = page.locator(".input-capture")
    text = panel.locator("textarea").first
    destination = panel.locator(".input-route .select-btn")
    submit = panel.locator("button.primary").last
    endpoint = origin + "/api/pwa/quick-ingest"
    review = page.locator(".quick-expense-review")
    form = review.locator(".expense-form")
    amount = form.locator("input[type=number]")
    title = form.locator("input").first
    label = "币种" if mobile else "Currency"
    currency = form.locator(f'.select-btn[aria-label="{label}"]')
    category_label = "消费分类" if mobile else "Category"
    category = form.locator(f'.select-btn[aria-label="{category_label}"]')
    save = review.locator("button[type=submit]")
    pane = page.locator(".trip-expense-view")
    manual = pane.locator(".expense-form")
    trip_label = page.locator(".trip-head")

    def press(button):
        button.tap() if mobile else button.click()

    def snap(stage):
        assert page.evaluate("""() => [...document.querySelectorAll("html,.modal,.quick-expense-review,.expense-form")]
            .every(el => !el.clientWidth || el.scrollWidth <= el.clientWidth + 1)"""), stage
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            if mobile:
                page.wait_for_timeout(220)
            page.screenshot(path=Path(folder) / f"{width}-{stage}.png", animations="disabled")

    def choose(field, label):
        press(field)
        press(page.get_by_role("option", name=label, exact=True))

    def begin(raw):
        page.goto(origin + "/#triage")
        press(page.locator(".today-heading-actions button").first)
        expect(text).to_be_enabled()
        expect(text).to_have_value("")
        text.fill(raw)
        press(submit)
        expect(destination.first).to_be_visible()

    def expense():
        choose(destination.first, "消费小票" if mobile else "Receipt")

    def target():
        choose(destination.nth(1), second_name)
        expect(destination.nth(1)).to_contain_text(second_name)

    def records():
        rows = db.execute("""
            SELECT t.project_id, t.amount, t.currency, b.project_id, e.amount, e.currency
            FROM trip_expenses t
            LEFT JOIN ledger_entries e ON e.source_trip_expense_id=t.id
            LEFT JOIN ledgers b ON b.id=e.ledger_id
            WHERE t.user_id=? ORDER BY t.id
        """, (uid,)).fetchall()
        assert all(row[0] == second and tuple(row[:3]) == tuple(row[3:]) for row in rows)
        return [(row[1], row[2]) for row in rows]

    def preview(raw, automatic=False):
        count, before = len(saves), records()
        begin(raw)
        target()
        if not automatic:
            expense()
        expect(destination.nth(1)).to_contain_text(second_name)
        with page.expect_response(endpoint) as reply:
            press(submit)
        assert reply.value.ok and reply.value.json()["review_expense"] is True
        request = reply.value.request.post_data_json
        assert request["trip_id"] == second and request["target"] == ("auto" if automatic else "expense")
        expect(form).to_be_visible()
        expect(review.locator(".quick-expense-source strong")).to_have_text(second_name)
        expect(review.locator(".quick-expense-source p")).to_have_text(raw)
        assert len(saves) == count and records() == before

    def posted(title_text, expected, retries=0):
        expect(review).to_have_count(0)
        expect(pane).to_be_visible()
        expect(trip_label).to_contain_text(second_name)
        row = pane.locator(".trip-expense-row").filter(has_text=title_text)
        expect(row).to_have_count(1)
        expect(row).to_be_visible()
        expect(row).to_be_focused()
        expect(row).to_be_in_viewport(ratio=0.95)
        position = row.evaluate("""el => {
            const r = el.getBoundingClientRect();
            return {top:Math.round(r.top), bottom:Math.round(r.bottom), height:innerHeight,
                reachable:el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)),
                scrollY:document.querySelector('.main-scroll')?.scrollTop};
        }""")
        assert position['reachable'], (title_text, position)
        assert records() == expected, records()
        assert len(saves) == len(expected) + retries
        assert all(r.url == entry_url for r in saves)
        return int(row.get_attribute("data-trip-entry"))

    def report(msg):
        print(width, "PASS", msg, flush=True)

    assert first != second and not records()
    preview("海港拉面小票")
    book = db.execute("SELECT id FROM ledgers WHERE project_id=?", (second,)).fetchone()
    assert book is not None
    entry_url = origin + f"/api/ledgers/{book[0]}/entries"
    expect(amount).to_have_value("")
    expect(currency).to_have_text(label)
    expect(save).to_be_disabled()
    title.fill("海港拉面")
    amount.fill("65.25")
    expect(save).to_be_disabled()
    snap("missing-currency")
    choose(currency, "HKD")
    amount.fill("65.255")
    if save.is_enabled():
        press(save)
    expect(form).to_be_visible()
    assert not saves and not records()
    amount.fill("65.25")
    press(review.get_by_role("button", name="返回修改原文" if mobile else "Back to original", exact=True))
    expect(text).to_have_value("海港拉面小票")
    expect(destination.nth(1)).to_contain_text(second_name)
    press(submit)
    expect(amount).to_have_value("65.25")
    expect(title).to_have_value("海港拉面")
    expect(currency).to_have_text("HKD")
    assert not saves and not records()
    report("unchanged source retained hand-corrected title, amount and currency")
    snap("manual-review")
    press(save)
    expected = [(65.25, "HKD")]
    posted("海港拉面", expected)
    if mobile:
        # Orbit renders two different docks at narrow widths, depending on
        # handset detection. A non-interactive toast can obscure either dock
        # or the amount without blocking elementFromPoint on the focused row.
        dock = ".trip-phone-nav" if width == 390 else ".trip-desktop-nav"
        expect(page.locator(dock)).to_be_visible()
        expect(page.locator(".toast")).to_be_visible()
        blockers = page.evaluate("""dock => {
            const t = document.querySelector(".toast").getBoundingClientRect();
            return [...document.querySelectorAll(dock + ",.trip-expense-row:focus,.trip-expense-view .date-pill,.topbar")].filter(el => {
                const r = el.getBoundingClientRect();
                return t.bottom > r.top && t.top < r.bottom && t.left < r.right && t.right > r.left;
            }).map(el => el.className);
        }""", dock)
    snap("saved")
    if mobile:
        assert not blockers, ("toast covers the expense, date or navigation", blockers)
        report(f"notification clear of {dock} and the new expense")
    report("no invented money, only valid cents saved, new row focused and reachable across trips")

    # An unfinished direct entry in the same trip must not be overwritten by a
    # separately reviewed receipt, or become its title, amount or retry key.
    manual_title = manual.locator("input").first
    manual_amount = manual.locator("input[type=number]")
    manual_title.fill("未保存的手工账")
    manual_amount.fill("73")
    receipt_date = start + timedelta(days=1)
    preview(f"海港车站出租车\n{receipt_date}\n合计 CNY 28.50", automatic=True)
    expect(review.locator('input[type="date"]')).to_have_value(receipt_date.isoformat())
    date_label = review.locator(".date-pill-label")
    expect(date_label).to_be_visible()
    expected_day = (f"{receipt_date.month}月{receipt_date.day}日" if mobile
                    else f"{receipt_date.strftime('%b')} {receipt_date.day}")
    expect(date_label).to_contain_text(expected_day)
    assert float(amount.input_value()) == 28.50
    expect(currency).to_contain_text("CNY")
    assert "出租车" in title.input_value()
    expect(category).to_have_text("交通" if mobile else "Transit")
    snap("date")
    press(save)
    expected.append((28.50, "CNY"))
    new_id = posted("出租车", expected)
    assert saves[-1].post_data_json["spent_date"] == receipt_date.isoformat()
    saved = next(b for b in api("state")["ledgers"] if b["id"] == book[0])
    actual = next(item for item in saved["entries"] if item["id"] == new_id)
    assert actual["spent_date"] == receipt_date.isoformat() and actual["amount"] == 28.50
    expect(manual_title).to_have_value("未保存的手工账")
    expect(manual_amount).to_have_value("73")
    report("receipt total and date displayed, submitted and read back correctly without replacing the trip draft")

    # Really commit the first request. Hold its delivery through a second tap,
    # then drop it and require the client to recover via a single read receipt.
    preview("海港茶点\n合计 CNY 19.90")
    assert float(amount.input_value()) == 19.90
    held = []

    def hold(route):
        held.append((route, route.fetch()))

    page.route(entry_url, hold, times=1)
    with page.expect_request(entry_url):
        press(save)
    expect(save).to_be_disabled()
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(30)
    assert held and held[0][1].ok
    box = save.bounding_box()
    tap = page.touchscreen.tap if mobile else page.mouse.click
    tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    snap("lost-reply")
    with page.expect_response(entry_url + "/receipt") as recovered:
        held[0][0].abort("failed")
    assert recovered.value.ok
    expected.append((19.90, "CNY"))
    posted("茶点", expected)
    assert len(receipts) == 1 and saves[-1].post_data_json == receipts[0].post_data_json
    assert saves[-1].post_data_json["request_id"]
    snap("recovered")
    report("double tap plus lost success resulted in one expense, one receipt and one ledger row")

    # If both acknowledgements are unavailable, retrying the same visible
    # expense must reuse its request ID even though the first commit succeeded.
    preview("轮渡船票\n合计 USD 8.50")
    assert float(amount.input_value()) == 8.50
    expect(category).to_have_text("交通" if mobile else "Transit")

    def lose(route):
        reply = route.fetch()
        assert reply.ok, reply.status
        route.abort("failed")

    page.route(entry_url, lose, times=1)
    page.route(entry_url + "/receipt", lambda r: r.abort("failed"), times=1)
    press(save)
    expect(review.locator("[role=alert]").first).to_be_visible()
    expected.append((8.50, "USD"))
    assert records() == expected and float(amount.input_value()) == 8.50
    expect(save).to_be_enabled()
    snap("retry")
    press(save)
    posted("轮渡", expected, retries=1)
    assert saves[-1].post_data_json == saves[-2].post_data_json
    report("lost write and read responses retained an editable review, retry reused the same request ID")

    draft = "书店小票\n合计 SGD 10.25"
    preview(draft)
    expect(save).to_be_enabled()
    owner(f"projects/{second}/members/{name}", "DELETE")
    expect(review.locator("[role=alert]")).to_be_visible(timeout=10000)
    expect(form).to_have_count(0)
    snap("access-removed")
    page.reload()
    press(page.locator(".today-heading-actions button").first)
    expect(text).to_have_value(draft)
    if not destination.count():
        press(submit)
    expect(destination.nth(1)).to_be_visible()
    expect(destination.nth(1)).not_to_contain_text(first_name)
    expect(submit).to_be_disabled()
    assert records() == expected and len(saves) == len(expected) + 1
    snap("revoked")
    report("revoked trip blocked submission, retained original receipt and did not select another trip")
    assert not failures, failures
    report("no external delivery, chat or page errors")


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(sqlite3.connect((Path(tmp) / "db/orbit.db").as_uri() + "?mode=rw", uri=True)) as db, closing(
            pw.chromium.launch(channel="chrome", args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
            ])
        ) as browser:
            db.row_factory = sqlite3.Row
            for width, height in [(1440, 900), (390, 844), (430, 860)]:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, has_touch=width < 500,
                    user_agent=pw.devices["iPhone 13"]["user_agent"] if width == 390 else None,
                    is_mobile=width == 390, service_workers="block", reduced_motion="reduce",
                    locale="zh-CN" if width < 500 else "en-US"
                )) as ctx, closing(browser.new_context(service_workers="block")) as owner_ctx:
                    exercise(ctx, owner_ctx, origin, db, width)


if __name__ == "__main__":
    main()
