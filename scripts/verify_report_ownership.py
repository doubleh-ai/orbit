"""Scope changes, cross-device report links and independent revocation on two viewports."""
from contextlib import closing
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def run(ctx, base, width):
    phone = width < 640
    owner = f"host{width}"
    api = register(ctx, base, owner, "zh" if phone else "en")
    api("me/preferences", "PATCH", skin="minimal" if phone else "companion", theme="light" if phone else "dark")
    lid = api("ledgers", "POST", name="Rail Weekend", kind="shared")["id"]
    path = f"ledgers/{lid}"
    participants = path + "/participants"
    def add(name):
        return api(participants, "POST", display_name=name, require_new=True, role="viewer")["member_key"]

    alex = add("Alex")
    sam = add("Sam")
    api(path + "/entries", "POST", title="Unrelated hotel", amount=625, payer_key=owner, beneficiaries=[owner])
    api(path + "/entries", "POST", title="Late train", amount=72, payer_key=sam, beneficiaries=[sam])
    page = ctx.new_page()
    page.set_default_timeout(8500)
    errors, previews, shares = [], [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def observe(r):
        if r.method == "POST" and r.url.endswith("/report/preview"):
            previews.append(r.post_data_json["member_key"])
        if r.method == "POST" and r.url.endswith("/report/share"):
            shares.append(r.post_data_json["member_key"])

    page.on("request", observe)
    page.goto(base + "/#ledger")
    dialog = page.locator(".report-dialog")
    statement = dialog.locator(".statement")
    scope = dialog.locator(".select-btn").first

    def press(el):
        el.tap() if phone else el.click()

    def choose(name):
        press(scope)
        press(page.get_by_role("option").filter(has_text=name))
        expect(statement).to_be_visible()

    def shot(label):
        assert not errors, errors
        if dest := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            page.screenshot(path=Path(dest) / f"{width}-{label}.png", animations="disabled",
                            mask=[dialog.locator("input[readonly]")])

    def refresh():
        with page.expect_response("**/api/state*"):
            page.evaluate("window.dispatchEvent(new Event('online'))")
        page.wait_for_timeout(220)

    press(page.locator(".ledger-book-toolbar .entity-pill", has_text="Rail Weekend"))
    press(page.locator(".ledger-report-button").first)
    expect(statement).to_contain_text("Unrelated hotel")
    choose("Alex")
    expect(statement).not_to_contain_text("Unrelated hotel")
    nick = dialog.locator(".report-controls > button.ghost")
    press(nick)
    fields = dialog.locator(".report-controls form input")
    fields.nth(1).fill("First guest")
    press(dialog.locator(".report-controls form button[type=submit]"))
    expect(statement).to_contain_text("First guest")
    expect(statement.locator(".statement-hero, .statement-reconciliation")).to_have_count(0)
    expect(statement).to_contain_text("还没有与这位成员相关的账目" if phone else "No entries involve this member")
    expect(dialog.locator(".report-owner-context")).to_have_count(0)
    shot("empty")
    api(participants + "/" + alex, "DELETE")
    refresh()
    expect(dialog.get_by_role("alert")).to_be_visible()
    expect(statement).to_have_count(0)
    expect(dialog.locator(".report-controls")).to_have_count(0)
    assert previews == ["", alex, alex]
    shot("removed")
    assert add("Alex") == alex
    refresh()
    expect(dialog.get_by_role("alert")).to_be_visible()
    expect(statement).to_have_count(0)
    assert previews == ["", alex, alex]
    choose("Alex")
    expect(statement).not_to_contain_text("First guest")
    expect(statement).not_to_contain_text("Unrelated hotel")
    print(width, "PASS no scope widening, no old nickname for a reused key", flush=True)

    def other(scope):
        data = api(path + "/report/preview", "POST", member_key=scope)
        return api(path + "/report/share", "POST", member_key=scope, preview_token=data["preview_token"])["token"]

    def live(token):
        return ctx.request.post(base + "/api/public/ledger-report", data={"token": token}).status

    whole = other("")
    choose("Sam")
    expect(statement).to_contain_text("Late train")
    expect(statement).not_to_contain_text("Unrelated hotel")
    panel = dialog.locator(".report-shares")
    link = dialog.locator(".report-controls input[readonly]")
    create = dialog.locator(".report-controls > .row-gap button.primary").first
    revoke = dialog.get_by_role("button", name="撤销链接" if phone else "Revoke link", exact=True)
    press(panel.locator("summary"))
    expect(panel.locator(".report-share-row")).to_have_count(1)
    press(create)
    expect(link).to_be_visible()
    old = link.input_value().split("#ledger_report=")[-1]
    assert live(old) == live(whole) == 200
    shot("managed")
    for ctl in (panel.locator("summary"), panel.locator("button"), revoke, scope):
        rect = ctl.bounding_box()
        assert rect and rect["x"] > 0 and rect["x"] + rect["width"] <= width - 1 and rect["height"] >= 26
    assert shares == [sam]
    print(width, "PASS current personal link separate from summary, one write", flush=True)
    newer = other(sam)
    assert live(old) == 404 and live(newer) == 200
    with page.expect_response("**/report/shares"):
        page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(link).to_have_count(0)
    expect(dialog.get_by_role("alert")).to_be_visible()
    expect(statement).to_have_count(0)
    shot("rotated")
    reload = dialog.get_by_role("alert").get_by_role("button").first
    press(reload)
    expect(statement).to_contain_text("Late train")
    expect(revoke).to_be_visible()
    expect(link).to_have_count(0)
    print(width, "PASS second device replaced link, stale copy gone on focus", flush=True)

    # The workspace state can catch up first. Keep the old token hidden until
    # the independent report metadata response has arrived, even on a slow link.
    press(create)
    expect(link).to_be_visible()
    before_offline = link.input_value().split("#ledger_report=")[-1]
    page.evaluate("window.dispatchEvent(new Event('offline'))")
    expect(link).to_have_count(0)
    expect(statement).to_be_visible()
    latest = other(sam)
    assert live(before_offline) == 404 and live(latest) == 200
    blocked = []
    page.route("**/report/shares", lambda route: blocked.append(route), times=1)
    refresh()
    expect(dialog.locator(".report-controls")).to_have_count(0)
    assert blocked
    blocked[0].continue_()
    expect(dialog.get_by_role("alert")).to_be_visible()
    expect(link).to_have_count(0)
    press(reload)
    expect(statement).to_contain_text("Late train")
    expect(revoke).to_be_visible()
    print(width, "PASS reconnection waits for owner link check", flush=True)

    # The next rotation happens between tapping revoke and the server receiving it.
    updates = []

    def race(route):
        updates.append(other(sam))
        route.continue_()

    page.route("**/report/share?**", race, times=1)
    with page.expect_response(lambda r: "/report/share?" in r.url and r.request.method == "DELETE") as failed:
        press(revoke)
    assert failed.value.status == 409 and updates and live(updates[0]) == live(whole) == 200
    expect(dialog.get_by_role("alert")).to_be_visible()
    press(reload)
    expect(statement).to_contain_text("Late train")
    press(panel.locator("summary"))
    press(panel.locator("button"))
    expect(panel).to_have_count(0)
    assert live(whole) == 404 and live(updates[0]) == 200
    expect(statement).not_to_contain_text("Unrelated hotel")
    press(revoke)
    expect(revoke).to_have_count(0)
    expect(statement).to_contain_text("Late train")
    assert live(updates[0]) == 404
    assert not errors, errors
    print(width, "PASS stale revoke refused, scopes revoked independently", flush=True)

    # Previous shares can still be managed after the last historical row moves to trash.
    api(participants + "/" + sam, "DELETE")
    refresh()
    expect(statement).to_have_count(0)
    expect(dialog.get_by_role("alert")).to_be_visible()
    choose("历史成员" if phone else "former member")
    expect(statement).to_contain_text("Late train")
    press(create)
    expect(link).to_be_visible()
    retired = link.input_value().split("#ledger_report=")[-1]
    expense = next(e for b in api("state")["ledgers"] if b["id"] == lid
                   for e in b["entries"] if e["title"]["zh"] == "Late train")
    api(path + "/entries/" + str(expense["id"]), "DELETE")
    refresh()
    expect(statement).to_have_count(0)
    choose("整本明细" if phone else "Full ledger report")
    expect(statement).to_contain_text("Unrelated hotel")
    press(panel.locator("summary"))
    expect(panel).to_contain_text("历史成员" if phone else "former member")
    assert live(retired) == 200
    press(panel.locator("button"))
    expect(panel).to_have_count(0)
    assert live(retired) == 404
    assert not errors, errors
    print(width, "PASS restored explicit scope, historical link remains revocable", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for w, h in ((390, 844), (1440, 900)):
            with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 640, has_touch=w < 640,
                         service_workers="block", reduced_motion="reduce")) as context:
                run(context, origin, w)
