"""Exercise trip drafts across search, session changes and dropped receipts.

Run .venv/bin/python scripts/verify_trip_expense_draft.py. ORBIT_ACCEPTANCE_DIST
can point to a private build, ORBIT_ACCEPTANCE_DIR to a screenshot directory.
"""

import os
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(ctx, origin, width, lang):
    client = ctx.request
    auth = client.post(origin + "/api/auth/demo")
    assert auth.ok
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}
    assert client.patch(origin + "/api/me/preferences", headers=headers, data={
        "locale": lang, "theme": "dark" if lang == "en" else "light",
        "skin": "companion" if lang == "en" else "minimal",
    }).ok
    second = "Osaka Express"
    assert client.post(origin + "/api/projects", headers=headers, data={
        "name": second, "domain": "trip", "destination": "Osaka", "timezone": "Asia/Tokyo",
    }).ok
    data = client.get(origin + "/api/state").json()
    trip = next(p for p in data["projects"] if p["domain"] == "trip" and p["name"][lang] != second)
    first = trip["name"][lang]
    book = next(b for b in data["ledgers"] if b["project_id"] == trip["id"])
    endpoint = f"/api/ledgers/{book['id']}/entries"
    when = (date.fromisoformat(data["today"]) - timedelta(days=2)).isoformat()
    posts, errors, held, checks = [], [], [], []

    def local(route):
        url = route.request.url
        path = urlsplit(url).path
        if not url.startswith(origin + "/") or path.startswith("/api/maps/") or path.endswith("/radar"):
            return route.abort()
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
            asset = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(Path(dist).resolve())
            return route.fulfill(path=asset)
        if path == endpoint + "/receipt":
            checks.append(route.request.post_data_json)
            if len(checks) in (1, 3):
                return route.abort("failed")
        if path == endpoint and route.request.method == "POST":
            posts.append(route.request.post_data_json)
            if len(posts) in (1, 4):
                result = route.fetch()
                assert result.ok, result.text()
                return route.abort("failed")
            if len(posts) == 3:
                held.append(route)
                return
        route.continue_()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(6000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    stage = page.locator(".trips-stage")
    heading = page.locator(".trip-journey-title h2")
    form = page.locator(".expense-form")
    card = form.locator("..")
    desc, amount = form.locator("input").first, form.locator("input[type=number]")
    date_input = card.locator("input[type=date]")
    selects = form.locator(".select-btn")
    save = form.locator(".btn.primary")
    notes = card.locator(".entry-note textarea")
    stage_button = card.locator('[data-stage="itemizing"]')
    split = card.locator(".trip-expense-advanced")
    title, memo = "Kyoto Test Fare", "Only in draft memory"
    other = "Osaka Test Fare"

    def capture(name):
        if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(directory).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(directory) / f"{width}-{name}.png", animations="disabled")

    def ledger(name):
        expect(heading).to_have_text(name)
        if stage.get_attribute("data-subtab") != "ledger":
            page.get_by_role("tab", name="同行账本" if lang == "zh" else "Split & FX", exact=True).click()
        expect(form).to_be_visible()
        assert card.evaluate("el=>el.scrollWidth<=el.clientWidth+1")

    def search(name):
        page.locator(".cmd-btn").click()
        page.locator(".palette-in input").fill(name)
        page.locator(".palette-row").filter(has_text=name).first.click()
        expect(heading).to_have_text(name)
        expect(stage).to_have_attribute("data-subtab", "overview")
        ledger(name)

    def choose(n, index):
        selects.nth(n).click()
        page.get_by_role("option").nth(index).click()

    def check_draft():
        expect(desc).to_have_value(title)
        expect(amount).to_have_value("83.45")
        expect(date_input).to_have_value(when)
        expect(notes).to_have_value(memo)
        expect(stage_button).to_have_attribute("aria-pressed", "true")
        expect(card.locator(".defer-shares input")).not_to_be_checked()
        expect(split.locator("summary")).to_contain_text("Lin")
        expect(selects.nth(0)).to_have_text("CNY")
        expect(selects.nth(1)).to_have_text(category)
        expect(selects.nth(2)).to_have_text("Lin")

    try:
        page.goto(origin + "/#trips")
        expect(heading).to_be_visible()
        if heading.inner_text() == first:
            ledger(first)
        else:
            search(first)
        # Detect even a single intermediate render with another trip's private values.
        page.evaluate("""([first, second, title, other, memo]) => {
          window.leaks = [];
          new MutationObserver(() => {
            const name = document.querySelector('.trip-journey-title h2')?.textContent;
            const current = document.querySelector('.expense-form input')?.value;
            const note = document.querySelector('.entry-note textarea')?.value;
            if ((name === second && (current === title || note === memo))
              || (name === first && current === other)) window.leaks.push(name);
          }).observe(document.body, {subtree:true, childList:true, attributes:true, characterData:true});
        }""", [first, second, title, other, memo])
        desc.fill(title)
        amount.fill("83.45")
        choose(0, 1)
        choose(1, 1)
        category = selects.nth(1).inner_text()
        selects.nth(2).click()
        page.get_by_role("option", name="Lin", exact=True).click()
        date_input.fill(when)
        stage_button.click()
        card.locator(".defer-shares input").uncheck()
        card.locator(".entry-note-toggle").click()
        notes.fill(memo)
        split.locator("summary").click()
        split.locator(".chip").filter(has_text="Lin").click()
        check_draft()
        search(second)
        expect(desc).to_have_value("")
        expect(amount).to_have_value("")
        expect(selects.nth(0)).to_have_text("JPY")
        expect(notes).to_have_count(0)
        desc.fill(other)
        amount.fill("108")
        card.locator('[data-stage="estimate"]').click()
        page.locator('[data-cabin="triage"]:visible').first.click()
        expect(stage).to_have_count(0)
        search(first)
        check_draft()
        assert page.evaluate("""values => values.every(s =>
            !JSON.stringify([localStorage,sessionStorage]).includes(s))""", [title, memo, other])
        capture("restored")
        save.click()
        expect(save).to_be_enabled()
        check_draft()
        assert len(posts) == 1 and posts[0]["request_id"]
        # A ledger-only member changes the server precondition, with no
        # visible change to the trip's roster. Retrying must address that receipt.
        assert client.post(origin + f"/api/ledgers/{book['id']}/participants", headers=headers,
                           data={"display_name": "Extra split", "role": "viewer", "require_new": True}).ok
        with page.expect_response(lambda res: urlsplit(res.url).path == "/api/state"):
            page.evaluate("window.dispatchEvent(new Event('online'))")
        search(second)
        expect(desc).to_have_value(other)
        expect(amount).to_have_value("108")
        expect(card.locator('[data-stage="estimate"]')).to_have_attribute("aria-pressed", "true")
        search(first)
        check_draft()
        save.click()
        expect(desc).to_have_value("")
        expect(notes).to_have_count(0)
        assert posts[0] == posts[1] and len(posts) == 2, posts
        assert posts[0]["payer_key"] == "lin" and posts[0]["beneficiaries"] == ["lin"]
        assert posts[0]["note"] == memo and posts[0]["spent_date"] == when
        current = client.get(origin + "/api/state").json()
        entries = next(b["entries"] for b in current["ledgers"] if b["id"] == book["id"])
        assert len(entries) == len(book["entries"]) + 1
        desc.fill("After roster change")
        amount.fill("52")
        page.locator('[data-cabin="triage"]:visible').first.click()
        assert client.post(origin + f"/api/trips/{trip['id']}/companions", headers=headers,
                           data={"display_name": "Alex-Test"}).ok
        with page.expect_response(lambda res: urlsplit(res.url).path == "/api/state"):
            page.evaluate("window.dispatchEvent(new Event('online'))")
        search(first)
        expect(desc).to_have_value("After roster change")
        expect(save).to_be_disabled()
        warning = card.get_by_role("alert")
        expect(warning).to_be_visible()
        capture("check-members")
        warning.get_by_role("button").click()
        expect(save).to_be_enabled()
        save.click()
        expect(save).to_be_disabled()
        search(second)
        expect(desc).to_have_value(other)
        search(first)
        expect(desc).to_have_value("After roster change")
        expect(save).to_be_disabled()
        assert len(held) == 1 and posts[-1]["request_id"] != posts[0]["request_id"]
        # This time the receipt is available while the second draft is saved.
        last = held.pop()
        confirmed = last.fetch()
        assert confirmed.ok
        with page.expect_response("**/api/ledgers/*/entries/receipt") as lookup:
            last.abort("failed")
        expect(desc).to_have_value("")
        assert lookup.value.json()["id"] == confirmed.json()["id"]
        assert checks == [posts[0], posts[-1]]

        # An untitled estimate uses a translated default label. After losing
        # both responses, changing languages must not create a second expense.
        def switch_language():
            if width < 640:
                page.locator(".topbar-more-btn").click()
                page.locator('[data-action="lang"]').click()
            else:
                page.locator(".top-pill.lang").click()
        card.locator('[data-stage="estimate"]').click()
        amount.fill("61.25")
        save.click()
        expect(card.locator(".workflow-hint")).to_be_visible()
        expect(amount).to_be_disabled()
        switch_language()
        expect(save).to_have_text("Retry saving" if lang == "zh" else "重试保存")
        save.click()
        expect(amount).to_have_value("")
        assert posts[3] == posts[4] == checks[2]
        current = client.get(origin + "/api/state").json()
        entries = next(b["entries"] for b in current["ledgers"] if b["id"] == book["id"])
        assert len(entries) == len(book["entries"]) + 3
        switch_language()
        print(width, "PASS retry after locale switch kept one untitled estimate", flush=True)
        search(second)
        expect(desc).to_have_value(other)
        assert page.evaluate("window.leaks") == []
        if width < 640:
            page.locator(".topbar-more-btn").click()
            page.locator('[data-action="signout"]').click()
        else:
            page.locator(".rail-foot button").click()
        page.locator(".session-actions .danger").click()
        page.locator(".login-demo-btn").click()
        expect(page.locator(".cmd-btn")).to_be_visible()
        search(second)
        expect(desc).to_have_value("")
        expect(amount).to_have_value("")
        assert len(posts) == 5 and not errors, errors
        print(width, "PASS search, cabin, receipt loss, member review, inflight, sign-out", flush=True)
    except Exception:
        capture("failure")
        raise


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
        for width, height, lang in ((390, 844, "zh"), (1440, 900, "en")):
            with patch.dict(os.environ, dict(clean, ORBIT_HEARTBEAT_SEC="0"), clear=True):
                origin, process, directory = _start_ephemeral_orbit()
            try:
                opts = {**(pw.devices["iPhone 13"] if width == 390 else {}),
                        "viewport": {"width": width, "height": height}, "device_scale_factor": 1,
                        "locale": "zh-CN" if lang == "zh" else "en-US",
                        "service_workers": "block", "reduced_motion": "reduce"}
                with closing(browser.new_context(**opts)) as ctx:
                    verify(ctx, origin, width, lang)
            finally:
                _stop_ephemeral_orbit(process, directory)


if __name__ == "__main__":
    main()
