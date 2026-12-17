"""Exercise private, paged ledger history search in an isolated Chrome workspace."""

import json
import os
import secrets
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, database):
    mobile = width < 500
    locale = "zh" if mobile else "en"
    username = f"history{width}"
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": username, "password": secrets.token_urlsafe(24), "locale": locale,
    })
    assert auth.ok
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}

    def call(path, method="GET", **data):
        response = ctx.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=data or None)
        assert response.ok, (path, response.status)
        return response.json()

    call("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    lid = call("ledgers", "POST", kind="shared", name="差旅报销" if mobile else "Business travel")["id"]
    debt = call("ledgers", "POST", kind="debt", name="朋友往来" if mobile else "Friends")["id"]
    call(f"ledgers/{debt}/participants", "POST", display_name="Kai", role="viewer", require_new=True)
    guest = next(p["member_key"] for b in call("state")["ledgers"] if b["id"] == debt
                 for p in b["participants"] if p["member_key"] != username)
    call(f"ledgers/{debt}/entries", "POST", title="垫付酒店" if mobile else "Hotel advance",
         payer_key=guest, amount=200, spent_date="2023-01-01", beneficiaries=[username],
         split_mode="reimburse", fx_rate_to_base=1)
    payment = "偿还酒店款" if mobile else "Hotel repayment"
    repayment = call(f"ledgers/{debt}/entries", "POST", title=payment, entry_type="settlement",
                     payer_key=username, amount=30, spent_date="2023-01-02", beneficiaries=[guest],
                     split_mode="reimburse", fx_rate_to_base=1)["id"]
    # Reproduce the orphaned dialog that shared a React key with its book.
    if not mobile:
        assert debt == repayment
    notes = "personal-reimbursement-777"
    target = "机场摆渡车" if mobile else "Airport transfer"
    current = "机场摆渡车停车费" if mobile else "Airport transfer parking"
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,"
            "spent_date,note,created_at) VALUES(?,?,6.4,6.4,?,?,?,?,unixepoch())",
            ((lid, username, name, name, day, note) for name, day, note in [
                (target, "2023-02-02", notes),
                *((f"Commute #{i:02d}", "2023-03-03", "") for i in range(55)),
                *((f"Train #{i:03d}", "2026-04-01", "") for i in range(198)),
                (current, "2026-05-01", ""),
                ("Commute #55", "2026-05-02", ""),
            ]),
        )
        # Both the advance and repayment must fall outside the preview.
        conn.executemany(
            "INSERT INTO ledger_entries(ledger_id,payer_key,amount,amount_base,title_zh,title_en,"
            "spent_date,split_mode,beneficiaries_json,created_at) "
            "VALUES(?,?,1,1,?,?,'2024-03-03','reimburse',?,unixepoch())",
            ((debt, guest, f"午饭代付 {i}", f"Lunch advance {i}", json.dumps([username])) for i in range(215)),
        )
    books = call("state")["ledgers"]
    loan = next(b for b in books if b["id"] == debt)
    assert loan["entry_count"] == 217 and len(loan["entries"]) == 200
    assert all(e["id"] != repayment for e in loan["entries"])
    assert loan["debt_summary"] == {
        "advanced_base": 415, "repaid_base": 30, "outstanding_base": 385,
        "pairs": [{"debtor_key": username, "creditor_key": guest,
                   "advanced_base": 415, "repaid_base": 30, "outstanding_base": 385}],
    }
    preview = next(b for b in books if b["id"] == lid)
    assert len(preview["entries"]) == 200 and target not in [e["title"][locale] for e in preview["entries"]]
    endpoint = origin + "/api/ledgers/search"
    errors, queries = [], []
    page = ctx.new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("request", lambda req: queries.append(req.post_data_json["query"]) if req.url == endpoint else None)
    page.goto(origin + "/#triage")
    search = page.locator(".cmd-btn")
    q = page.locator(".palette-in input")
    rows = page.locator(".palette-row")
    active = page.locator(".palette-row[data-active]")

    def shot(slug, selector=".palette-list"):
        assert page.locator(selector).evaluate("el => el.scrollWidth <= el.clientWidth+1")
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(folder) / f"{width}-{slug}.png", animations="disabled")

    search.click()
    expect(q).to_be_focused()
    def take_held():
        for _ in range(100):
            if held:
                return held.pop()
            page.wait_for_timeout(20)
        raise AssertionError("Missing paused search")

    # A local partial match is immediately available. A remote exact match
    # beats it, but must not displace a user's explicit keyboard choice.
    held = []
    page.route(endpoint, lambda route: held.append(route), times=1)
    with page.expect_request(endpoint):
        q.fill(target)
    expect(active.locator("strong")).to_have_text(current)
    q.press("ArrowDown")
    take_held().continue_()
    expect(rows).to_have_count(2)
    expect(active.locator("strong")).to_have_text(current)
    q.press("ArrowUp")
    expect(active.locator("strong")).to_have_text(target)
    shot("history")
    q.press("Enter")
    detail = page.locator(".ledger-detail")
    expect(detail).to_contain_text(target)
    expect(detail).to_contain_text(notes)
    page.keyboard.press("Escape")
    expect(detail).to_be_hidden()

    search.click()
    with page.expect_response(endpoint) as found:
        q.fill(notes)
    assert "no-store" in found.value.headers["cache-control"] and notes not in found.value.text()
    expect(active.locator("strong")).to_have_text(target)
    expect(active.locator("small")).to_contain_text("匹配备注" if mobile else "Note match")
    assert notes not in page.locator(".palette-list").inner_text()
    shot("note")
    assert notes not in page.url
    assert not page.evaluate("text=>JSON.stringify([localStorage,sessionStorage]).includes(text)", notes)

    # One current record + 55 older records split over two server pages.
    with page.expect_response(endpoint):
        q.fill("Commute #")
    expect(rows).to_have_count(25)
    more = page.locator('[id$="-omni-more"]')
    more.click()
    expect(rows).to_have_count(49)
    expect(active.locator("strong")).to_have_text("Commute #31")
    with page.expect_response(endpoint):
        more.click()
    expect(rows).to_have_count(56)
    expect(active.locator("strong")).to_have_text("Commute #07")
    assert len(set(rows.locator("strong").all_text_contents())) == 56
    assert active.evaluate("""el=>{
        const rect=el.getBoundingClientRect(), parent=el.parentElement.getBoundingClientRect()
        return rect.top>=parent.top-1 && rect.bottom<=parent.bottom+1
            && document.activeElement.getAttribute("aria-activedescendant")===el.id
    }""")
    shot("pages")

    page.route(endpoint, lambda route: route.fulfill(status=503, json={}), times=1)
    q.fill(target)
    retry = page.locator('[id$="-omni-retry"]')
    expect(retry).to_be_visible()
    expect(active.locator("strong")).to_have_text(current)
    shot("retry")
    retry.click()
    expect(rows).to_have_count(2)
    expect(active.locator("strong")).to_have_text(target)
    expect(retry).to_be_hidden()

    before = len(queries)
    for command in ("@navi estimate", "tz Tokyo", "+ Future"):
        q.fill(command)
        page.wait_for_timeout(270)
    q.dispatch_event("compositionstart")
    q.fill("shanghai")
    q.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
    page.wait_for_timeout(300)
    assert len(queries) == before, queries
    q.dispatch_event("compositionend")
    page.route(endpoint, lambda route: held.append(route), times=1)
    with page.expect_request(endpoint):
        q.fill("held-needle")
    slow = take_held()
    with page.expect_event("requestfailed", predicate=lambda req: req.url == endpoint
                           and req.post_data_json["query"] == "held-needle"):
        q.fill("zzznothinghere")
    slow.fulfill(status=200, json={"items": [], "next": None})
    expect(page.locator(".palette-list .empty")).to_be_visible()
    expect(rows).to_have_count(0)

    # A stalled server should offer a retry, while the preview remains usable.
    if not mobile:
        page.route(endpoint, lambda route: held.append(route), times=1)
        with page.expect_request(endpoint):
            q.fill(target)
        pending = take_held()
        expect(retry).to_be_visible(timeout=9000)
        expect(active.locator("strong")).to_have_text(current)
        pending.fulfill(status=200, json={"items": [], "next": None})
    with page.expect_response(endpoint):
        q.fill(payment)
    expect(rows).to_have_count(1)
    expect(active.locator("strong")).to_have_text(payment)
    if mobile:
        active.tap()
    else:
        q.press("Enter")
    expect(detail).to_contain_text(payment)
    expect(detail).to_contain_text("CNY 385.00")
    close_detail = page.locator(".modal:has(.ledger-detail) .modal-hd button")
    if mobile:
        close_detail.tap()
    else:
        page.keyboard.press("Escape")
    expect(detail).to_be_hidden()

    history = page.locator(".ledger-history")
    totals = page.locator(".debt-total-grid .ledger-kpi-value")
    expected = ["CNY 415.00", "CNY 30.00", "CNY 385.00"]
    expect(totals).to_have_text(expected)
    history_rows = history.locator(".ledger-entry-row")
    older = history.locator(".history-older").first
    for _ in range(8):
        older.tap() if mobile else older.click()
    expect(history_rows).to_have_count(17)
    expect(history.locator(".ledger-pagination").first).to_contain_text("201–217 / 217")
    expect(older).to_be_disabled()
    expect(history_rows.nth(15)).to_contain_text(payment)
    expect(totals).to_have_text(expected)
    with page.expect_response(origin + f"/api/ledgers/{debt}/history") as filtered:
        history.locator(".history-search input").fill(payment)
    matched = filtered.value.json()
    assert matched["total"] == 1 and matched["entries"][0]["id"] == repayment
    expect(history_rows).to_have_count(1)
    expect(totals).to_have_text(expected)
    history.scroll_into_view_if_needed()
    shot("debt-search", ".ledger-history")
    with page.expect_response(origin + f"/api/ledgers/{debt}/entries/{repayment}") as opened:
        link = history_rows.locator(".ledger-entry-link")
        link.tap() if mobile else link.click()
    entry = opened.value.json()
    assert entry["id"] == repayment and entry["entry_type"] == "settlement" and entry["amount"] == 30
    expect(detail).to_contain_text(payment)
    expect(detail).to_contain_text("2023-01-02")
    expect(detail).to_contain_text("CNY 30.00")
    expect(detail).to_contain_text("CNY 385.00")
    shot("debt-detail", ".ledger-detail")
    close_detail.tap() if mobile else close_detail.click()
    expect(detail).to_be_hidden()
    expect(history.locator(".history-search input")).to_have_value(payment)
    expect(totals).to_have_text(expected)
    assert not errors, errors
    print(width, "PASS 256 entries, rank, notes, pagination, IME, cancellation, retry, "
          "217 debt entries, page 9, repayment search, detail and balances 415/30/385", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as folder, server(dist, Path(folder)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for w, h in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500,
                         has_touch=w < 500, service_workers="block", reduced_motion="reduce")) as context:
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                verify(context, origin, w, Path(folder) / "db/orbit.db")
