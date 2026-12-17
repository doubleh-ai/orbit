"""Keep open history details in sync across two members of a real, isolated ledger."""

from contextlib import closing
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_ledger_history import populate
from verify_workspace_sync import ROOT, server


def register(ctx, origin, name, language):
    res = ctx.request.post(origin + "/api/auth/register", data={
        "username": name, "password": secrets.token_urlsafe(24), "locale": language,
    })
    assert res.ok
    headers = {"X-Orbit-CSRF": res.json()["csrf"]}

    def api(path, method="GET", **kwargs):
        reply = ctx.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=kwargs or None)
        assert reply.ok, (method, path, reply.status)
        return reply.json()

    return api


def exercise(reader, writer, origin, db_path, width):
    mobile = width < 500
    user = f"author{width}"
    own = register(writer, origin, f"owner{width}", "en")
    client = register(reader, origin, user, "zh" if mobile else "en")
    client("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    uid = client("state")["user"]["id"]
    name = "旅行票据" if mobile else "Receipts"
    lid = own("ledgers", "POST", kind="shared", name=name)["id"]
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("INSERT INTO ledger_participants(ledger_id,user_id,member_key,display_name,role,is_virtual,created_at) "
                   "VALUES(?,?,?,?,'editor',0,1)", (lid, uid, user, user))
        _, eid = populate(db, lid, uid, user)
    book = next(b for b in client("state")["ledgers"] if b["id"] == lid)
    assert book["entry_count"] == 250 and eid not in [e["id"] for e in book["entries"]]
    path = f"ledgers/{lid}/entries/{eid}"
    detail_url = origin + "/api/" + path
    page = reader.new_page()
    page.set_default_timeout(7000)
    writes, errors = [], []
    page.on("pageerror", lambda err: errors.append(str(err)))
    entries_url = origin + f"/api/ledgers/{lid}/entries"
    page.on("request", lambda r: writes.append(r.method) if r.url.startswith(entries_url) and r.method != "GET" else None)
    page.goto(origin + "/#ledger")

    def press(button):
        button.tap() if mobile else button.click()

    press(page.locator(".cmd-btn"))
    query = page.locator(".palette-in input")
    query.fill(name)
    expect(page.locator(".palette-row[data-active] strong")).to_have_text(name)
    query.press("Enter")
    history = page.locator(".ledger-history")
    field = history.locator(".history-search input")
    field.fill(f"#{eid}")
    row = history.locator(".ledger-entry-link")
    expect(row).to_have_count(1)
    press(row)
    detail = page.locator(".ledger-detail")
    summary = detail.locator(".entry-summary")
    expect(summary).to_contain_text("CNY 99.00")

    def capture(tag, panel=detail):
        assert panel.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
        if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(folder) / f"{width}-{tag}.png", animations="disabled")

    def change(amount):
        own(path, "PATCH", amount=amount, title=f"Kite {amount}", base_version=own(path)["version"])
        expect(row).to_have_text(f"Kite {amount}", timeout=8000)
        expect(field).to_have_value(f"#{eid}")

    def remove():
        own(path + "?version=" + own(path)["version"], "DELETE")
        expect(history.locator(".empty")).to_be_visible(timeout=8000)

    change(108)
    if os.getenv("ORBIT_OBSERVE_STALE"):
        print(width, "list changed to 108, detail:", summary.inner_text(), flush=True)
        capture("changed")
        remove()
        print(width, "list empty, detail:", summary.inner_text(), flush=True)
        capture("removed")
        return
    expect(summary).to_contain_text("CNY 108.00")
    capture("changed")
    # A network failure during revalidation cannot leave stale refund controls.
    page.route(detail_url, lambda r: r.fulfill(status=503, json={}), times=1)
    change(109)
    alert = detail.get_by_role("alert")
    expect(alert).to_be_visible()
    expect(summary).to_have_count(0)
    expect(detail.locator(".history-refund")).to_have_count(0)
    capture("interrupted")
    press(alert.locator("button"))
    expect(summary).to_contain_text("CNY 109.00")

    press(detail.locator(".entry-actions .primary"))
    title = detail.locator(".entry-editor input[maxlength='100']")
    title.fill("Unsent local draft")
    submit = detail.locator("button[type=submit]")
    expect(submit).to_be_enabled()
    # Another row changes. This draft should survive and remain editable.
    with page.expect_response(detail_url):
        own(f"ledgers/{lid}/entries", "POST", title="Extra ticket", amount=12)
    expect(submit).to_be_enabled()
    expect(title).to_have_value("Unsent local draft")
    change(112)
    expect(alert).to_be_visible()
    expect(title).to_have_value("Unsent local draft")
    expect(submit).to_be_disabled()
    expect(alert.locator("button")).to_be_in_viewport(ratio=0.99)
    capture("conflict")
    press(alert.locator("button"))
    expect(summary).to_contain_text("CNY 112.00")
    # An obsolete detail response cannot restore the entry after deletion.
    held = []
    page.route(detail_url, lambda route: held.append(route), times=1)
    change(117)
    previous = own(path)
    expect(detail.get_by_role("status")).to_be_visible()
    expect(detail.locator(".entry-actions, .history-refund")).to_have_count(0)
    remove()
    expect(alert).to_be_visible()
    held[0].fulfill(status=200, json=previous)
    expect(alert).to_be_visible()
    expect(summary).to_have_count(0)
    expect(detail.locator(".entry-actions, .history-refund")).to_have_count(0)
    capture("removed")
    press(page.locator(".modal-hd button"))
    expect(field).to_have_value(f"#{eid}")
    assert not errors and not writes, (errors, writes)
    print(width, "PASS remote change, interrupted refresh, unrelated write, draft conflict, delete, zero local writes", flush=True)

    # An old purchase outside the preview must reflect a refund to a *different*
    # row even though the source expense's original amount has not changed.
    vintage = "旧车票" if mobile else "Archive ticket"
    original = client(f"ledgers/{lid}/entries", "POST", title=vintage, amount=178.25,
                      spent_date="2024-03-21", payer_key=user)["id"]
    source = f"ledgers/{lid}/entries/{original}"
    refreshed = next(b for b in client("state")["ledgers"] if b["id"] == lid)
    assert all(e["id"] != original for e in refreshed["entries"])
    field.fill(f"#{original}")
    expect(row).to_have_text(vintage)
    press(row)
    expect(summary).to_contain_text("CNY 178.25")
    expect(detail.locator(".entry-actions .primary")).to_be_enabled()
    refund = detail.locator(".history-refund")
    expect(refund).to_be_enabled()
    capture("before-refund")
    own(source + "/refund", "POST", amount=50.75, refunded=0, base_version=own(source)["version"])
    expect(summary).to_contain_text("CNY 50.75", timeout=8000)
    expect(summary).to_contain_text("CNY 127.50")
    expect(summary).to_contain_text("CNY 178.25")
    expect(detail.locator(".entry-actions")).to_have_count(0)
    expect(refund).to_be_enabled()
    expect(field).to_have_value(f"#{original}")
    capture("refunded")
    print(width, "PASS remote refund 50.75, net 127.50, edit removed, partial refund still enabled", flush=True)

    # Revocation must clear the still-open detail without navigating or reloading.
    own(f"ledgers/{lid}/participants/{user}", "DELETE")
    expect(detail).to_have_count(0, timeout=8000)
    expect(page.locator(".ledger-book-toolbar .entity-pill-name").filter(has_text=name)).to_have_count(0)
    expect(page.locator(".entry-actions, .history-refund, .ledger-refund-order")).to_have_count(0)
    for text in (vintage, "178.25", "50.75", "127.50"):
        expect(page.locator("body")).not_to_contain_text(text)
    assert reader.request.get(origin + "/api/" + source).status == 404
    assert lid not in [b["id"] for b in client("state")["ledgers"]]
    choose = page.locator(".ledger-reselect")
    expect(choose.get_by_role("status")).to_be_in_viewport()
    expect(page.locator(".ledger-form-grid, .ledger-kpi-grid")).to_have_count(0)
    capture("revoked", choose)
    page.reload()
    expect(choose).to_be_visible()
    expect(page.locator(".ledger-form-grid")).to_have_count(0)
    press(choose.locator(".entity-pill").first)
    expect(choose).to_have_count(0)
    expect(page.locator(".ledger-form-grid")).to_be_visible()
    assert not errors and not writes, (errors, writes)
    print(width, "PASS access revoked, no old book, amounts or actions, direct read 404", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as reader, closing(
                         browser.new_context()) as writer:
                reader.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                exercise(reader, writer, origin, Path(tmp) / "db/orbit.db", width)
