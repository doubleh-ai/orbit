"""Exercise guest statements in an isolated Chrome profile and database.

ORBIT_ACCEPTANCE_DIST selects the build, ORBIT_ACCEPTANCE_DIR stores screenshots.
No real shares are generated and tokens are never included in the screenshots.
"""
from contextlib import closing
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_ledger_reports import visibility
from verify_workspace_sync import ROOT, server


def exercise(browser, origin, width, height):
    mobile = width < 500
    failures = []
    with closing(browser.new_context()) as owner, closing(browser.new_context(
            viewport={"width": width, "height": height}, locale="zh-CN" if mobile else "en-US",
            has_touch=mobile, is_mobile=mobile, service_workers="block", reduced_motion="reduce")) as guest:
        member = f"member{width}"
        call = register(owner, origin, member, "zh")
        book = call("ledgers", "POST", name="Weekend", kind="shared")["id"]
        root = f"ledgers/{book}"
        report = root + "/report"
        title, note = "Tickets 584", "For owner only"
        call(root + "/entries", "POST", amount=79.35, title=title, note=note, payer_key=member)
        tab = guest.new_page()
        tab.set_default_timeout(5000)
        tab.clock.install()
        tab.on("pageerror", lambda e: failures.append(type(e).__name__))
        public = origin + "/api/public/ledger-report"
        calls = []
        response = []
        hold = []

        def intercept(route):
            req = route.request
            if not req.url.startswith(origin + "/") or ("/api/" in req.url and req.url != public):
                failures.append("unexpected destination")
                return route.abort()
            if req.url == public:
                data = req.post_data_json
                assert req.method == "POST" and data["token"]
                calls.append("check" if data.get("check_only") else "read")
                if response:
                    status = response.pop(0)
                    if status == "hold":
                        hold.append(route)
                        return
                    return route.fulfill(status=status, json={})
            route.continue_()

        guest.route("**/*", intercept)
        view = tab.locator(".guest-statement")
        sheet = view.locator(".statement")
        alert = view.get_by_role("alert")
        gone = "已失效" if mobile else "unavailable"
        retry = alert.get_by_role("button")

        def capture(name, passed):
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                tab.screenshot(path=Path(folder) / f"{width}-{name}.png", animations="disabled")
            if not tab.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"):
                failures.append(name + " overflow")
            if not passed:
                failures.append(name)
            print(width, name, "PASS" if passed else "FAIL", flush=True)

        def hidden():
            return not view.locator(".statement-export").count() and title not in tab.locator("body").inner_text()

        def visible():
            expect(sheet).to_contain_text(title)
            expect(view).not_to_contain_text(note)
            expect(view).not_to_contain_text(member)

        def issue():
            review = call(report)
            return call(report + "/share", "POST", preview_token=review["preview_token"])["token"]

        def visit():
            token = issue()
            tab.goto("about:blank")
            calls.clear()
            tab.goto(origin + "/#ledger_report=" + token)
            visible()
            assert calls == ["read"]

        visit()
        capture("active", True)
        guest.set_offline(True)
        tab.wait_for_timeout(180)
        capture("offline", hidden() and alert.is_visible())
        guest.set_offline(False)
        tab.wait_for_timeout(330)
        visible()
        capture("resumed", calls == ["read", "read"])
        visibility(tab, "hidden")
        tab.wait_for_timeout(150)
        capture("hidden", hidden())
        before = len(calls)
        tab.clock.fast_forward(33_000)
        assert len(calls) == before
        call(report + "/share", "DELETE")
        with tab.expect_response(public) as recheck:
            visibility(tab, "visible")
        assert recheck.value.status == 404
        expect(alert).to_contain_text(gone)
        capture("return-revoked", hidden() and not retry.count())

        visit()
        tab.emulate_media(media="print")
        expect(sheet).to_be_visible()
        tab.emulate_media(media="screen")
        with tab.expect_download(timeout=10000) as saved:
            tab.locator(".statement-actions button").nth(1).click()
        with saved.value.path().open("rb") as png:
            assert png.read(8) == b"\x89PNG\r\n\x1a\n"
        download = tab.locator(".statement-downloads a").first
        link = download.get_attribute("href")
        tab.locator(".statement footer").scroll_into_view_if_needed()
        scroll = tab.evaluate("scrollY")
        tab.clock.fast_forward(31_000)
        tab.wait_for_timeout(220)
        capture("foreground-check", calls == ["read", "check"] and sheet.is_visible()
                and abs(tab.evaluate("scrollY") - scroll) < 2 and download.get_attribute("href") == link)
        call(report + "/share", "DELETE")
        tab.clock.fast_forward(31_000)
        tab.wait_for_timeout(250)
        capture("foreground-revoked", hidden() and alert.is_visible() and gone in alert.inner_text())

        visit()
        response.append(503)
        tab.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        expect(retry).to_be_visible()
        capture("transient", hidden())
        before = len(calls)
        retry.evaluate("button => {button.click(); button.click()}")
        visible()
        capture("double-retry", len(calls) == before + 1)
        response.append(410)
        tab.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        expect(alert).to_be_visible()
        capture("gone", hidden() and not retry.count() and gone in alert.inner_text())

        visit()
        tab.evaluate("window.dispatchEvent(new Event('pagehide'))")
        tab.wait_for_timeout(100)
        capture("pagehide", hidden())
        response.append("hold")
        with tab.expect_request(public):
            tab.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        tab.wait_for_timeout(120)
        assert hold and hidden()
        previous = call(report)["report"]
        call(report + "/share", "DELETE")
        visibility(tab, "hidden")
        with tab.expect_response(public) as restored:
            visibility(tab, "visible")
        assert restored.value.status == 404
        expect(alert).to_contain_text(gone)
        hold.pop().fulfill(json={"report": previous})
        tab.wait_for_timeout(150)
        capture("late-reply", hidden() and gone in alert.inner_text())
        visit()
        tab.clock.fast_forward(2_000)
        response.append(503)
        tab.evaluate("window.dispatchEvent(new Event('focus'))")
        tab.wait_for_timeout(250)
        capture("focus-interrupted", hidden() and retry.is_visible() and calls == ["read", "check"])
        if retry.count():
            retry.tap() if mobile else retry.click()
            visible()
            assert calls == ["read", "check", "read"]
        else:
            response.clear()  # Allow the unfixed build to record its remaining failures.
        guest.set_offline(True)
        call(report + "/share", "DELETE")
        guest.set_offline(False)
        tab.wait_for_timeout(350)
        capture("reconnect-revoked", hidden() and alert.is_visible() and gone in alert.inner_text())
        assert not hold and not response
    return failures


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        results = [exercise(browser, origin, *s) for s in ((1440, 900), (390, 844))]
        assert not any(results), results
