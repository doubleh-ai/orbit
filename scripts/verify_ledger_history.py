"""Verify paged member history, stale snapshots, refunds and error recovery in throwaway accounts."""
from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def populate(conn, lid, uid, key):
    def add(zh, en, day, category, amount, note="", stage="posted", refund_of=None):
        return conn.execute(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,category,title_zh,title_en,note,"
            "spent_date,created_at,created_by_user_id,stage,refund_of) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (lid, key, amount, amount, category, zh, en, note, day, 1, uid, stage, refund_of),
        ).lastrowid

    first = add("松林音乐节门票", "Pine festival", "2025-04-01", "tickets", 360, "桔梗纸票")
    second = add("纸鸢工坊门票", "Kite workshop", "2025-04-01", "tickets", 99)
    add("书店预订", "Book deposit", "2025-04-02", "other", 25, stage="estimate")
    for i in range(244):
        day = f"2026-{i//25+1:02}-{i%25+1:02}"
        add(f"工作午餐 {i+1:03}", f"Lunch {i+1:03}", day, "dining", 16 + i % 9)
    add("退回差价", "Price adjustment", "2026-11-03", "tickets", -25, refund_of=first)
    add("周末买菜", "Weekend market", "2026-11-04", "groceries", 64)
    add("预计地铁", "Metro fare", "2026-11-05", "transit", 6, stage="estimate")
    conn.commit()
    return first, second


def verify(ctx, origin, width, conn):
    mobile = width < 500
    zh = width in (1440, 390)
    key = "history" + str(width)
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": key, "password": secrets.token_urlsafe(24), "locale": "zh" if zh else "en",
    })
    assert auth.ok
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}

    def call(path, method="GET", **data):
        r = ctx.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=data or None)
        assert r.ok, (path, r.status)
        return r.json()

    call("me/preferences", "PATCH", skin="minimal" if zh else "companion", theme="light" if zh else "dark")
    uid = call("state")["user"]["id"]
    name = "过往消费" if zh else "Old receipts"
    lid = call("ledgers", "POST", name=name, kind="personal", base_currency="CNY")["id"]
    original, kite = populate(conn, lid, uid, key)
    state = next(row for row in call("state")["ledgers"] if row["id"] == lid)
    assert state["entry_count"] == 250 and state["posted_count"] == 248
    assert original not in {r["id"] for r in state["entries"]}
    endpoint = f"**/ledgers/{lid}/history"
    base = f"ledgers/{lid}/entries"
    page = ctx.new_page()
    page.set_default_timeout(7500)
    errors, searches = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: searches.append(r.post_data_json) if r.url.endswith("/history") else None)
    page.goto(origin + "/#ledger")
    expect(page.locator(".ledger-book-toolbar")).to_be_visible()

    def press(button):
        button.tap() if mobile else button.click()

    def open_book(title):
        press(page.locator(".cmd-btn"))
        q = page.locator(".palette-in input")
        q.fill(title)
        expect(page.locator(".palette-row[data-active] strong")).to_have_text(title)
        q.press("Enter")

    history = page.locator(".ledger-history")
    field = history.locator(".history-search input")
    rows = history.locator(".ledger-entry-row")
    titles = rows.locator(".ledger-entry-link")
    older = history.locator(".history-older").first
    newer = history.locator(".history-newer").first
    detail = page.locator(".ledger-detail")
    ticket = "松林音乐节门票" if zh else "Pine festival"
    workshop = "纸鸢工坊门票" if zh else "Kite workshop"

    def capture(tag, panel=history):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1"), tag
        assert panel.evaluate("e=>e.scrollWidth<=e.clientWidth+1"), tag
        assert panel.evaluate("""e=>[...e.querySelectorAll('button, input, .ledger-entry-row')].every(x=>{
            const r=x.getBoundingClientRect()
            return r.left>=-1 && r.right<=innerWidth+1 && x.scrollWidth<=x.clientWidth+2
        })"""), tag
        if output := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(output).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(output) / f"{width}-{tag}.png", animations="disabled")

    open_book(name)
    expect(rows).to_have_count(25)
    press(page.locator(".history-jump"))
    expect(field).to_be_focused()
    expect(history.locator(".ledger-pagination").first).to_contain_text("1–25 / 250")
    assert not searches
    capture("first")
    seen = []
    for i in range(10):
        if i:
            press(older)
        expect(history.locator(".ledger-pagination").first).to_contain_text(f"{25*i+1}–{25*i+25} / 250")
        expect(titles).to_have_count(25)
        seen.extend(title.strip() for title in titles.all_text_contents())
    assert len(set(seen)) == 250 and seen[-1] == ticket, (width, len(set(seen)), seen[-1])
    expect(older).to_be_disabled()
    assert len(searches) == 2, searches
    capture("last")
    press(newer)
    expect(history.locator(".ledger-pagination").first).to_contain_text("201–225")
    print(width, "PASS 250 unique entries / 10 pages, preview, two tail requests, back", flush=True)

    field.fill("桔梗")
    expect(titles).to_have_text([ticket])
    assert "桔梗" not in rows.inner_text()
    assert not page.evaluate("JSON.stringify([localStorage,sessionStorage,location.href]).includes('桔梗')")
    field.fill("2025-04-01")
    expect(titles).to_have_text([workshop, ticket])
    capture("old")
    field.fill(f"#{original}")
    expect(titles).to_have_text([ticket])
    field.fill("nothing matches 5291")
    expect(history.locator(".empty")).to_be_visible()
    field.press("Escape")
    expect(field).to_have_value("")
    press(history.locator(".history-controls .select-btn"))
    press(page.get_by_role("option", name="门票" if zh else "Tickets", exact=True))
    expect(rows).to_have_count(3)
    expect(titles.last).to_have_text(ticket)
    press(history.locator(".history-source"))
    expect(detail).to_contain_text(ticket)
    expect(detail).to_contain_text("桔梗纸票")
    page.keyboard.press("Escape")
    press(titles.first)
    press(detail.locator(".history-source"))
    expect(detail).to_contain_text(ticket)
    expect(detail).to_contain_text("335.00")
    expect(detail).to_contain_text("退款前" if zh else "before refunds")
    capture("original", detail)
    press(detail.locator(".history-back"))
    expect(detail).to_contain_text("退回差价" if zh else "Price adjustment")
    page.keyboard.press("Escape")
    press(history.locator(".history-controls .select-btn"))
    press(page.get_by_role("option").first)
    press(history.locator('[data-filter="estimate"]'))
    expect(rows).to_have_count(2)
    press(history.locator('[data-filter="all"]'))
    print(width, "PASS note privacy, date, ID, empty, category, old estimates, refund → original → back", flush=True)

    # A late scroll notification from shrinking results must not dismiss a
    # menu whose trigger is in the exact position at which it opened.
    press(history.locator(".history-controls .select-btn"))
    page.locator(".main-scroll").evaluate("el=>el.dispatchEvent(new Event('scroll'))")
    expect(page.get_by_role("option").first).to_be_visible()
    page.keyboard.press("Escape")
    page.route(endpoint, lambda r: r.fulfill(status=503, json={}), times=1)
    field.fill("market")
    market = "周末买菜" if zh else "Weekend market"
    expect(history.locator(".history-error")).to_be_visible()
    expect(titles).to_have_text([market])
    expect(history).to_contain_text("结果可能不全" if zh else "may be missing")
    press(history.locator(".history-error button"))
    expect(history.locator(".history-error")).to_have_count(0)
    expect(titles).to_have_text([market])
    ctx.set_offline(True)
    try:
        field.fill("weekend")
        expect(history.locator(".history-error")).to_contain_text("离线" if zh else "Reconnect")
        expect(titles).to_have_text([market])
        field.fill("Kite")
        expect(titles).to_have_count(0)
        expect(history.locator(".empty")).to_have_count(0)
    finally:
        ctx.set_offline(False)
    expect(titles).to_have_text([workshop])
    expect(history.locator(".history-error")).to_have_count(0)
    page.route(endpoint, lambda r: r.fulfill(status=403, json={}), times=1)
    field.fill("weekend")
    expect(history.locator(".history-error")).to_be_visible()
    expect(titles).to_have_count(0)
    page.route(endpoint, lambda r: r.fulfill(status=503, json={}), times=1)
    field.fill("KITE")
    expect(history.locator(".history-error")).to_be_visible()
    expect(history.locator(".empty")).to_have_count(0)
    capture("failure")
    press(history.locator(".history-error button"))
    expect(titles).to_have_text([workshop])
    held = []
    page.route(endpoint, lambda r: held.append(r), times=1)
    with page.expect_request(endpoint):
        field.fill("桔梗")
    expect(history).to_have_attribute("aria-busy", "true")
    field.fill("book deposit")
    expect(titles).to_have_text(["书店预订" if zh else "Book deposit"])
    held[0].fulfill(status=200, json={"total": 0, "version": state["history_version"], "entries": [], "has_more": False})
    expect(titles).to_have_count(1)
    field.fill("Kite")
    expect(titles).to_have_text([workshop])
    print(width, "PASS anchored menu, offline preview and reconnect, denial, 503 retry and abandoned lookup", flush=True)

    # The older purchase is not in the state preview; refreshing its version
    # must read the individual record, never reuse the outdated refund amount.
    press(titles.first)
    press(detail.locator(".history-refund"))
    form = page.locator("form").filter(has=page.locator(".ledger-refund-order"))
    form.locator("input").fill("10")
    old = call(f"{base}/{kite}")
    call(f"{base}/{kite}", "PATCH", amount=88, base_version=old["version"])
    press(form.locator("button[type=submit]"))
    expect(form.locator("[role=alert]")).to_be_visible()
    expect(form.locator(".ledger-refund-order")).to_contain_text("88.00")
    expect(form.locator("input")).to_have_count(0)
    press(form.locator("button.primary"))
    expect(form.locator("input")).to_have_value("")
    form.locator("input").fill("10")
    press(form.locator("button[type=submit]"))
    expect(form).to_be_hidden()
    assert call(f"{base}/{kite}")["refunded"] == 10
    expect(rows.filter(has_text=workshop).last).to_contain_text("10.00")
    press(page.locator(".ledger-action-bar .btn").last)
    expect(page.locator(".ledger-share-preview")).to_contain_text("200 ")
    page.keyboard.press("Escape")
    press(page.locator(".ledger-report-button").first)
    preview = page.locator(".report-dialog")
    expect(preview.locator(".statement-export")).to_be_visible(timeout=12000)
    other = conn.execute("SELECT id FROM ledger_entries WHERE ledger_id=? AND title_en='Lunch 001'", (lid,)).fetchone()[0]
    current = call(f"{base}/{other}")
    call(f"{base}/{other}", "PATCH", title="Old entry changed", base_version=current["version"])
    # Simulate a foreground refresh on return from a second tab.
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(preview.locator("[role=alert]")).to_contain_text("账目有变" if zh else "Ledger changed", timeout=15000)
    page.keyboard.press("Escape")
    assert not errors, errors
    print(width, "PASS stale refund blocked, re-entered once, 200 visible and old title invalidates report", flush=True)
    page.close()


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as folder, server(dist, Path(folder)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser, closing(sqlite3.connect(Path(folder)/"db/orbit.db")) as db:
        for width, height in ((390, 844), (1440, 900), (430, 860), (1120, 860)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as context:
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                verify(context, origin, width, db)
