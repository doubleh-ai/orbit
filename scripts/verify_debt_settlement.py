"""Check repayments and settlement suggestions with real writes in a throwaway store.

Run after building web/dist or provide ORBIT_ACCEPTANCE_DIST. Set
ORBIT_ACCEPTANCE_DIR for optional screenshots of synthetic cases.
"""

import os
import secrets
import tempfile
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width):
    mobile = width < 500
    locale = "zh" if mobile else "en"
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": f"debt{width}", "password": secrets.token_urlsafe(24), "locale": locale,
    })
    assert auth.ok
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}

    def call(path, method="GET", **data):
        response = ctx.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=data or None)
        assert response.ok, (path, response.status)
        return response.json()

    def book(id_):
        return next(b for b in call("state")["ledgers"] if b["id"] == id_)

    def create(kind, name, guests):
        id_ = call("ledgers", "POST", kind=kind, name=name, base_currency="CNY")["id"]
        for who in guests:
            call(f"ledgers/{id_}/participants", "POST", display_name=who, role="viewer", require_new=True)
        return id_, [p["member_key"] for p in book(id_)["participants"]]

    def add(id_, payer, to, amount, kind="expense"):
        return call(f"ledgers/{id_}/entries", "POST", title="Transfer", entry_type=kind, payer_key=payer,
                    beneficiaries=[to], amount=amount, currency="CNY", split_mode="reimburse", fx_rate_to_base=1,
                    request_id=secrets.token_hex(16))

    call("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    debt, friends = "Camera debt", "Shared trip"
    lid, (me, kai, luna) = create("debt", debt, ("Kai", "Luna"))
    shared, (payer, guest) = create("shared", friends, ("Friend",))
    add(lid, kai, me, 100)
    add(lid, kai, luna, 100)
    add(shared, payer, guest, 45)
    errors = []
    page = ctx.new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(origin + "/#ledger")

    def press(el):
        el.tap() if mobile else el.click()

    def search(text):
        press(page.locator(".cmd-btn"))
        query = page.locator(".palette-in input")
        query.fill(text)
        active = page.locator(".palette-row[data-active]")
        expect(active.locator("strong")).to_have_text(text)
        press(active)
        expect(query).to_be_hidden()
        expect(page.locator(".ledger-book-toolbar")).to_be_visible()

    def capture(target, name):
        assert target.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(exist_ok=True, parents=True)
            target.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
            page.screenshot(path=Path(folder) / f"{width}-{name}.png", animations="disabled")

    def take(queue):
        for _ in range(200):
            if queue:
                return queue.pop(0)
            page.wait_for_timeout(15)
        raise AssertionError("Missing request")

    def debt_balance(value):
        assert book(lid)["debt_summary"]["outstanding_base"] == value

    search(debt)
    form = page.locator("form.ledger-panel")
    press(form.locator("button.ledger-chip").last)
    amount = form.locator('input[type="number"]')
    title = form.locator("input[maxlength='100']")
    submit = form.locator("button[type=submit]")
    notice = form.locator(".workflow-hint")
    person = form.locator(".ledger-field button").first
    writes, receipts = [], []
    page.route("**/api/ledgers/*/entries", lambda route: writes.append(route))
    page.route("**/api/ledgers/*/entries/receipt", lambda route: receipts.append(route))
    amount.fill("10")
    title.fill("First payment")
    # The app used to silently reassign the pending amount to the next person.
    add(lid, me, kai, 100, "settlement")
    expect(notice).to_be_visible(timeout=12000)
    expect(person).to_have_text(me)
    expect(amount).to_have_value("10")
    expect(submit).to_have_count(0)
    capture(form, "retired-pair")
    press(notice.locator("button"))
    expect(person).to_have_text("Luna")
    expect(amount).to_have_value("")
    expect(title).to_have_value("")
    assert not writes

    # A smaller payment made while the request is in flight must still invalidate it.
    amount.fill("10")
    title.fill("Lens")
    ctx.set_offline(True)
    expect(submit).to_be_disabled()
    ctx.set_offline(False)
    expect(submit).to_be_enabled()
    expect(amount).to_have_value("10")
    submit.evaluate("el => {el.click(); el.click()}")
    request = take(writes)
    expect(amount).to_be_disabled()
    expect(person).to_be_disabled()
    expect(form.locator("button.ledger-chip").first).to_be_disabled()
    add(lid, luna, kai, 10, "settlement")
    stale = request.fetch()
    assert stale.status == 409
    request.fulfill(response=stale)
    expect(notice).to_contain_text("90.00")
    expect(amount).to_have_value("10")
    debt_balance(90)
    capture(form, "partial-change")
    press(notice.locator("button"))
    expect(submit).to_be_enabled()

    # Both responses get lost. Leaving, coming back and retrying must still
    # refer to the same write even after the balance has changed.
    press(submit)
    request = take(writes)
    original = request.request.post_data_json
    committed = request.fetch()
    assert committed.status == 201
    request.abort()
    receipt = take(receipts)
    assert receipt.request.post_data_json == original
    receipt.abort()
    expect(form.locator('[role="alert"]')).to_be_visible()
    debt_balance(80)
    search(friends)
    expect(page.locator(".ledger-settle-card")).to_be_visible()
    search(debt)
    expect(amount).to_have_value("10")
    expect(title).to_have_value("Lens")
    expect(amount).to_be_disabled()
    capture(form, "payment-retry")
    press(submit)
    retry = take(writes)
    assert retry.request.post_data_json == original
    result = retry.fetch()
    assert result.json()["id"] == committed.json()["id"]
    retry.fulfill(response=result)
    expect(amount).to_have_value("")
    debt_balance(80)

    # Same amount after confirmation is a separate genuine payment.
    amount.fill("10")
    title.fill("Lens")
    press(submit)
    request = take(writes)
    assert request.request.post_data_json["request_id"] != original["request_id"]
    assert request.fetch().status == 201
    request.abort()
    take(receipts).continue_()
    expect(amount).to_have_value("")
    debt_balance(70)
    assert not writes and not receipts

    # Open the payment on both screens, then hold deletion while another
    # member joins. Only a reviewed version can be removed and undone.
    lens = page.locator(".ledger-entry-row").filter(has_text="Lens")
    expect(lens).to_have_count(2)
    press(lens.first.locator(".ledger-entry-link"))
    detail = page.locator(".ledger-detail")
    expect(detail).to_contain_text("还款人" if mobile else "Repaid by")
    expect(detail).to_contain_text("70.00")
    expect(detail.locator(".entry-actions")).to_have_count(0)
    capture(detail, "debt-detail")
    press(page.locator(".modal-hd button"))
    deletes = []
    pattern = f"**/api/ledgers/{lid}/entries/*"
    page.route(pattern, lambda route: deletes.append(route) if route.request.method == "DELETE" else route.fallback())
    delete = lens.first.locator(".ledger-entry-actions button")
    press(delete)
    removing = take(deletes)
    assert "?version=" in removing.request.url
    call(f"ledgers/{lid}/participants", "POST", display_name="New peer", role="viewer", require_new=True)
    conflict = removing.fetch()
    assert conflict.status == 409
    removing.fulfill(response=conflict)
    page.unroute(pattern)
    expect(delete).to_be_enabled()
    debt_balance(70)
    with page.expect_response(lambda r: r.request.method == "DELETE") as deleted:
        press(delete)
    assert deleted.value.ok and deleted.value.url != removing.request.url
    expect(lens).to_have_count(1)
    debt_balance(80)
    undo = page.locator(".toast-undo")
    with page.expect_response("**/api/trash/*/restore") as restored:
        press(undo)
    assert restored.value.ok
    expect(lens).to_have_count(2)
    debt_balance(70)

    # Reject stale suggestions, then recover a successful settlement after the
    # browser lost the response. Exactly one settlement must remain.
    search(friends)
    card = page.locator(".ledger-settle-card")
    payment = card.locator("button")
    expect(card).to_contain_text("45.00")
    ctx.set_offline(True)
    expect(payment).to_be_disabled()
    ctx.set_offline(False)
    expect(payment).to_be_enabled()
    press(payment)
    request = take(writes)
    add(shared, payer, guest, 13)
    stale = request.fetch()
    assert stale.status == 409
    request.fulfill(response=stale)
    expect(card).to_contain_text("58.00")
    expect(payment).to_be_enabled()
    capture(card, "payment")
    payment.evaluate("el => {el.click(); el.click()}")
    request = take(writes)
    assert request.request.post_data_json["settle_suggestion"]
    assert request.request.post_data_json["settlement_version"] == book(shared)["settlement_version"]
    assert request.fetch().status == 201
    request.abort()
    take(receipts).continue_()
    expect(card).to_have_count(0)
    final = book(shared)
    assert not final["settlements"] and len([e for e in final["entries"] if e["entry_type"] == "settlement"]) == 1
    # A replacement payment invalidates the deleted record. Neither undo
    # nor a second attempt from the recycle bin may create a duplicate.
    paid = page.locator(".ledger-entry-row.is-settlement")
    with page.expect_response(lambda r: r.request.method == "DELETE") as deleted:
        press(paid.locator(".ledger-entry-actions button"))
    assert deleted.value.ok
    trash_id = deleted.value.json()["trash_id"]
    expect(paid).to_have_count(0)
    payload = request.request.post_data_json
    payload["request_id"] = secrets.token_hex(16)
    # The old click predates the deleted settlement, even if its amount matches again.
    stale = ctx.request.post(origin + f"/api/ledgers/{shared}/entries", headers=headers, data=payload)
    assert stale.status == 409
    current = book(shared)
    assert current["settlement_version"] != payload["settlement_version"]
    assert current["settlements"] and not any(e["entry_type"] == "settlement" for e in current["entries"])
    payload["settlement_version"] = current["settlement_version"]
    payload["request_id"] = secrets.token_hex(16)
    call(f"ledgers/{shared}/entries", "POST", **payload)
    toast = page.locator(".toast")
    changed = "余额已变" if mobile else "The balance changed"
    with page.expect_response(f"**/api/trash/{trash_id}/restore") as rejected:
        press(undo)
    assert rejected.value.status == 409
    expect(toast).to_contain_text(changed)
    expect(card).to_have_count(0)
    expect(paid).to_have_count(1)
    capture(toast, "undo-conflict")
    if mobile:
        press(page.locator(".topbar-more-btn"))
        press(page.locator('[data-action="trash"]'))
    else:
        press(page.locator(".rail-utility-trash"))
    modal = page.locator(".trash-modal-body")
    restore = modal.locator(".trash-item-actions .primary")
    expect(restore).to_have_count(1)
    expect(toast).to_be_hidden()
    with page.expect_response(f"**/api/trash/{trash_id}/restore") as rejected:
        press(restore)
    assert rejected.value.status == 409
    expect(toast).to_contain_text(changed)
    expect(restore).to_be_enabled()
    capture(modal, "restore-conflict")
    final = book(shared)
    assert not final["settlements"] and len([e for e in final["entries"] if e["entry_type"] == "settlement"]) == 1
    assert not errors and not writes and not receipts, (errors, writes, receipts)
    print(width, "PASS pair change, concurrent partial, retry, same amount, details, versioned delete, undo, "
          "stale settlement and recovery, conflicting undo and restore", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as folder, server(dist, Path(folder)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for w, h in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500,
                         has_touch=w < 500, service_workers="block", reduced_motion="reduce")) as context:
                context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                verify(context, origin, w)
