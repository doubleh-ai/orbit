"""Exercise ledger drafts in an isolated Orbit. Receipts are synthetic, parsed by a local stub."""

import argparse
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import secrets
import subprocess
import tempfile
from urllib.parse import quote

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, args):
    mobile = width < 500
    lang = "zh" if mobile else "en"
    username = f"drafts{width}"
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": username, "password": secrets.token_urlsafe(24), "locale": lang,
    })
    assert auth.ok
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}

    def call(path, method="GET", **data):
        result = ctx.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=data or None)
        assert result.ok, (path, result.status)
        return result.json() if result.status != 204 else None

    call("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    alpha, beta = "Draft Alpha", "Draft Beta"
    a, b = [call("ledgers", "POST", name=title, kind="shared", base_currency="CNY")["id"]
            for title in (alpha, beta)]
    members = f"ledgers/{a}/participants"
    call(members, "POST", display_name="Tester", role="viewer", require_new=True)
    state = call("state")
    first = next(book for book in state["ledgers"] if book["id"] == a)
    keys = [m["member_key"] for m in first["participants"]]
    guest = next(m["member_key"] for m in first["participants"] if m["is_virtual"])
    day = (date.fromisoformat(state["today"]) - timedelta(days=3)).isoformat()
    note_text = "private-remark-" + secrets.token_hex(4)
    other_title = "incomplete-" + secrets.token_hex(4)
    receipt = {"title": "Test meal", "amount": 82, "currency": "USD", "spent_date": day,
               "category": "dining", "payer_key": guest, "split_mode": "exact", "beneficiaries": keys,
               "splits": {keys[0]: 31, keys[1]: 51}}
    page = ctx.new_page()
    page.set_default_timeout(6000)
    errors, parses, writes = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/api/ledgers/*/parse", lambda route: parses.append(route))
    page.route("**/api/ledgers/*/entries", lambda route: writes.append(route))
    page.goto(origin + "/#ledger")
    form = page.locator("form.ledger-panel")
    title = form.locator("input[id$='-title']")
    amount = form.locator("input[id$='-amount']")
    fx = form.locator("input[id$='-rate']")
    note = form.locator("textarea")
    control = form.locator("button[type=submit]")

    def wait_for_route(routes, count):
        for _ in range(100):
            if len(routes) >= count:
                break
            page.wait_for_timeout(20)
        assert len(routes) == count, (len(routes), count)

    def press(el):
        if mobile:
            el.tap()
        else:
            el.click()

    def search(text):
        if mobile:
            page.locator(".cmd-btn").tap()
        else:
            page.keyboard.press("Control+k")
        q = page.locator(".palette-in input")
        q.fill(text)
        active = page.locator(".palette-row[data-active]")
        expect(active.locator("strong")).to_have_text(text)
        if mobile:
            active.tap()
        else:
            q.press("Enter")
        expect(q).not_to_be_visible()
        expect(page.locator(".ledger-book-toolbar")).to_be_visible()

    def capture(name):
        assert form.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if args.shots:
            args.shots.mkdir(exist_ok=True, parents=True)
            for suffix, target in [("top", form.locator("textarea, .workflow-hint").first), ("bottom", control)]:
                target.evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
                page.screenshot(path=args.shots / f"ledger-{width}-{name}-{suffix}.png")

    def check_restore():
        expect(title).to_have_value("Adjusted meal")
        expect(amount).to_have_value("82")
        expect(fx).to_have_value("7.0123")
        expect(note).to_have_value(note_text)
        expect(form.locator("input[type=date]")).to_have_value(day)
        expect(form.locator(".ledger-split-row input").first).to_have_value("31")
        expect(form.locator(".ledger-split-row input").last).to_have_value("51")
        expect(page.locator(".ledger-draft-card")).to_contain_text("Test meal")
        expect(form.locator('[data-stage="itemizing"]')).to_have_attribute("aria-pressed", "true")

    # Finish a receipt on a detached form. Never apply it to the next book.
    expect(title).to_be_visible()
    search(alpha)
    with page.expect_request("**/api/ledgers/*/parse"):
        page.locator('.ledger-cabin > input[type=file]').last.set_input_files({
            "name": "receipt.png", "mimeType": "image/png", "buffer": b"synthetic"})
    wait_for_route(parses, 1)
    assert parses[0].request.url.endswith(f"/{a}/parse"), (a, parses[0].request.url)
    search(beta)
    expect(title).to_be_enabled()
    title.fill(other_title)
    parses[0].fulfill(status=200, json={"draft": receipt})
    expect(title).to_have_value(other_title)
    expect(page.locator(".ledger-draft-card")).to_have_count(0)
    search(alpha)
    expect(title).to_have_value("Test meal")
    title.fill("Adjusted meal")
    fx.fill("7.0123")
    press(form.locator(".entry-note-toggle"))
    note.fill(note_text)
    press(form.locator(".defer-shares input"))
    press(form.locator(".defer-shares input"))
    press(form.locator('[data-stage="itemizing"]'))
    check_restore()
    search(beta)
    expect(title).to_have_value(other_title)
    expect(amount).to_have_value("")
    expect(note).to_have_count(0)
    press(page.locator("[data-cabin=work]:visible").first)
    expect(page.locator(".work-view")).to_be_visible()
    search(alpha)
    check_restore()
    capture("restored")
    assert not writes
    assert not page.evaluate("""values=>values.some(s=>[localStorage,sessionStorage].some(
        storage=>Object.values(storage).some(v=>v.includes(s))))""", [note_text, other_title])

    # Drop the success response *after* the real API committed. A retry from
    # another mount must reuse exactly the same request ID and body.
    with page.expect_request("**/api/ledgers/*/entries"):
        press(control)
    wait_for_route(writes, 1)
    assert writes[0].request.url.endswith(f"/{a}/entries")
    data = writes[0].request.post_data_json
    assert data["request_id"] and data["payer_key"] == guest and data["splits"] == receipt["splits"]
    result = writes[0].fetch()
    assert result.ok, result.status
    search(beta)
    # The first read-only verification also fails. No second write until the user asks.
    page.route("**/api/ledgers/*/entries/receipt", lambda route: route.abort("failed"), times=1)
    with page.expect_request("**/api/ledgers/*/entries/receipt"):
        writes[0].fulfill(status=502, json={"detail": "simulated lost response"})
    expect(title).to_have_value(other_title)
    search(alpha)
    expect(control).to_be_enabled()
    check_restore()
    expect(form.locator(".workflow-hint[role=status]")).to_contain_text("重试" if mobile else "Retrying")
    expect(title).to_be_disabled()
    expect(amount).to_be_disabled()
    expect(note).to_be_disabled()
    expect(form.locator(".workflow-hint button")).to_have_count(2)
    expect(form.locator(".ledger-recheck")).to_be_enabled()
    expect(form.locator(".workflow-hint button").last).to_be_enabled()
    capture("retry")
    with page.expect_request("**/api/ledgers/*/entries"):
        press(control)
    wait_for_route(writes, 2)
    assert writes[1].request.post_data_json == data
    search(beta)
    expect(title).to_have_value(other_title)
    search(alpha)
    expect(control).to_be_disabled()
    writes[1].continue_()
    expect(control).to_be_enabled()
    expect(title).to_have_value("")
    expect(amount).to_have_value("")
    expect(note).to_have_count(0)
    expect(form.get_by_role("status")).to_have_count(0)
    expect(page.locator(".ledger-draft-card")).to_have_count(0)
    books = {book["id"]: book for book in call("state")["ledgers"]}
    assert not books[b]["entries"]
    saved = books[a]["entries"]
    assert len(saved) == 1 and saved[0]["title"][lang] == "Adjusted meal"

    # An ordinary lost response should now recover without a manual retry.
    title.fill("Verified once")
    amount.fill("19.80")
    press(control)
    wait_for_route(writes, 3)
    assert writes[2].request.post_data_json["request_id"] != data["request_id"]
    assert writes[2].fetch().ok
    with page.expect_response("**/api/ledgers/*/entries/receipt") as receipt_lookup:
        writes[2].fulfill(status=502, json={"detail": "simulated lost response"})
    expect(title).to_have_value("")
    verified = next(book for book in call("state")["ledgers"] if book["id"] == a)["entries"]
    assert len(verified) == 2
    assert [x["id"] for x in verified if x["title"][lang] == "Verified once"] == [receipt_lookup.value.json()["id"]]

    # A removed guest and a newly added one must not inherit each other's shares.
    title.fill("Unconfirmed")
    amount.fill("93")
    search(beta)
    call(members + "/" + quote(guest, safe=""), "DELETE")
    call(members, "POST", display_name="Fresh", role="viewer", require_new=True)
    ctx.set_offline(True)
    with page.expect_response("**/api/state*"):
        ctx.set_offline(False)
    search(alpha)
    expect(title).to_have_value("Unconfirmed")
    expect(amount).to_have_value("93")
    expect(control).to_be_disabled()
    expect(form.get_by_text("Tester", exact=True)).to_have_count(0)
    expect(form.locator(".ledger-chip.is-active", has_text="Fresh")).to_have_count(0)
    capture("review")
    press(form.locator(".workflow-hint button"))
    expect(control).to_be_enabled()
    search(beta)
    expect(title).to_have_value(other_title)
    page.reload()
    search(beta)
    expect(title).to_have_value("")
    assert len(writes) == 3 and not errors, errors
    print(width, "receipt, navigation, split, retry, roster changes and reload passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="orbit-entry-") as folder:
        tmp = Path(folder)
        output = args.dist or tmp / "web"
        if not args.dist:
            subprocess.run(["node_modules/.bin/vite", "build", "--outDir", output], check=True, cwd=ROOT / "web")
        assert (output / "index.html").is_file()
        with server(output, tmp) as origin, sync_playwright() as pw, closing(
                pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for w, h in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500,
                        has_touch=w < 500, service_workers="block", reduced_motion="reduce")) as context:
                    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                    verify(context, origin, w, args)
