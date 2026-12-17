"""Lost responses and competing edits using only disposable accounts on loopback."""
from contextlib import closing
import os
from pathlib import Path
import secrets
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width, lang):
    root = origin + "/api/"
    zh = lang == "zh"
    auth = ctx.request.post(root + "auth/register", data={
        "username": f"personal{width}", "password": secrets.token_urlsafe(24), "locale": lang,
    })
    assert auth.ok, auth.status
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}

    def api(path, data=None, method="PATCH"):
        result = ctx.request.fetch(root + path, method=method if data is not None else "GET", headers=headers, data=data)
        assert result.ok, (path, result.status)
        return result.json()

    api("me/preferences", {"theme": "light" if zh else "dark", "skin": "minimal" if zh else "companion"})
    api("trash/settings", {"retention_days": 14})
    errors, writes = [], []
    page = ctx.new_page()
    page.set_default_timeout(9500)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page.goto(origin + "/#life")
    tabs = page.locator(".cabin-section-nav").get_by_role("tab")
    dialog = page.get_by_role("dialog")
    save = dialog.locator("button.primary")
    notice = page.locator(".save-recovery")

    def press(el):
        el.tap() if width < 500 else el.click()

    def snap(label):
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
        for region in page.locator(".modal:visible,.life-review:visible,.save-recovery:visible").all():
            assert region.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(out) / f"{width}-{lang}-{label}.png", animations="disabled")

    def lose(r):
        committed = r.fetch()
        assert r.request.method == "POST" and committed.status == 201
        writes.append(committed.json()["id"])
        r.abort("connectionreset")

    def recover(path, button, selector, secret):
        page.route(root + path, lose, times=1)
        page.route(root + path + "/receipt", lambda r: r.abort("connectionreset"), times=1)
        count = len(writes)
        with page.expect_request(root + path + "/receipt"):
            press(button)
        expect(button).to_be_enabled()
        assert not page.evaluate("s=>JSON.stringify([sessionStorage,localStorage]).includes(s)", secret)
        page.goto(origin + "/#triage")
        page.reload()
        expect(notice).to_have_attribute("data-result", "saved")
        if path == "journal":
            expect(notice).not_to_contain_text(secret)
        snap(path.split("/")[-1] + "-recovered")
        press(notice.locator("button").first)
        expect(notice).to_be_hidden()
        row = page.locator(f'[{selector}="{writes[-1]}"]')
        expect(row).to_be_in_viewport()
        expect(row).to_be_focused()
        assert len(writes) == count + 1
        return row, root + path + "/" + str(writes[-1])

    press(tabs.nth(1))
    name = "睡前阅读" if zh else "Read before bed"
    page.locator(".life-habit-name input").fill(name)
    habit, _ = recover("habits", page.locator(".life-habit-add"), "data-habit-id", name)
    expect(habit).to_contain_text(name)
    press(tabs.last)
    vault_form = page.locator(".life-vault form")
    plan = "家庭云盘" if zh else "Household storage"
    vault_form.locator("input").first.fill(plan)
    vault_form.locator('input[type="date"]').fill("2032-01-31")
    vault, vault_url = recover("life/vault", vault_form.locator("button.primary"), "data-vault-id", plan)
    expect(vault).to_contain_text(plan)
    private = "要带的书还在书架上" if zh else "Pack the books on the shelf"
    journal_form = page.locator(".life-journal form")
    journal_form.locator("textarea").fill(private)
    journal, journal_url = recover("journal", journal_form.locator("button.primary"), "data-journal-id", private)
    expect(journal).to_contain_text(private)
    print(width, "three interrupted saves recovered on the original records", flush=True)

    def competing_edit(url, change, trigger):
        # Hold the browser's PATCH until a second client has changed the row.
        def race(route):
            assert route.request.method == "PATCH"
            assert ctx.request.patch(url, data=change, headers=headers).ok
            route.continue_()
        page.route(url, race, times=1)
        with page.expect_response(url) as result:
            press(trigger)
        assert result.value.status == 412
        expect(dialog.locator(".life-review")).to_be_visible()
        expect(save).to_be_disabled()
        expect(page.locator(".toast")).to_be_hidden()
        if width < 500:
            for control in dialog.locator(".life-review button, button.primary").all():
                assert control.bounding_box()["height"] >= 43

    press(vault.locator("button.icon-btn").first)
    amount = dialog.locator('[type="number"]')
    amount.fill("18.50")
    competing_edit(vault_url, {"expiry_date": "2033-01-31"}, save)
    expect(amount).to_have_value("18.50")
    expect(dialog.locator(".life-review")).to_contain_text("2033-01-31")
    snap("compare-vault")
    press(dialog.locator(".life-review button").last)
    expect(dialog.locator('[type="date"]')).to_have_value("2033-01-31")
    press(save)
    expect(dialog).to_have_count(0)
    expect(vault).to_contain_text("18.5")
    expect(vault.locator("time")).to_have_text("2033-01-31")

    press(journal.locator("button.icon-btn").first)
    draft = "周末带两本书去露营" if zh else "Take two books for the weekend"
    remote = "周五晚上收拾行李，记得带上借来的书。" if zh else "Pack Friday evening. Remember the borrowed books."
    dialog.locator("textarea").fill(draft)
    competing_edit(journal_url, {"body": remote}, save)
    expect(dialog.locator("textarea")).to_have_value(draft)
    expect(dialog.locator(".life-review")).to_contain_text(remote)
    snap("compare-journal")
    press(dialog.locator(".life-review button").first)
    expect(dialog.locator("textarea")).to_have_value(remote)
    press(dialog.locator(".life-fieldset .btn:not(.primary)").last)
    press(journal.locator(".life-delete"))
    expect(dialog).to_contain_text("14")
    assert ctx.request.patch(journal_url, headers=headers, data={"title": "New title"}).ok
    with page.expect_response("**/api/state*"):
        page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(save).to_be_disabled()
    snap("changed-delete")
    press(dialog.locator("button.btn:not(.primary)"))
    press(journal.locator(".life-delete"))
    with page.expect_response(journal_url) as deleted:
        press(save)
    expect(journal).to_have_count(0)
    assert deleted.value.json()["trash_id"]
    undo = page.locator(".toast-undo")
    expect(undo).to_be_in_viewport()
    press(undo)
    expect(journal).to_contain_text(remote)
    page.reload()
    press(tabs.last)
    expect(journal).to_contain_text(remote)
    expect(journal).to_contain_text("New title")
    assert len(api("state")["journal_entries"]) == 1
    api("life/vault", {"kind": "subscription", "billing_cycle": "yearly", "expiry_date": "2031-03-31",
                       "amount": 10.01, "title": "Annual plan"}, "POST")
    page.reload()
    press(tabs.last)
    amounts = page.locator(".life-vault .metric-val")
    expect(amounts.nth(0)).to_have_text("¥0.83")
    expect(amounts.nth(1)).to_have_text("¥10.01")
    amounts.first.scroll_into_view_if_needed()
    snap("estimate")
    assert not errors, errors
    print(width, "vault merge, journal review, changed deletion, 14-day recovery and restoration passed", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory(prefix="orbit-personal-") as folder, server(dist, Path(folder)) as origin, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height, lang in [(1440, 900, "zh"), (390, 844, "en")]:
            with closing(browser.new_context(
                viewport={"width": width, "height": height}, locale=lang, is_mobile=width < 500,
                has_touch=width < 500, reduced_motion="reduce", service_workers="block",
            )) as context:
                verify(context, origin, width, lang)
