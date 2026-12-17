"""Exercise live expense links in local Chrome with a disposable demo store.

ORBIT_ACCEPTANCE_DIST selects a build. ORBIT_ACCEPTANCE_DIR receives screenshots.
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
        member = f"guesthost{width}"
        call = register(owner, origin, member, "zh")
        pid = call("projects", "POST", name="January · Osaka", domain="trip", timezone="Asia/Tokyo",
                   destination="Osaka", start_date="2035-01-09", end_date="2035-01-13")["id"]
        trip = f"trips/{pid}"
        for i in range(12):
            call(trip + "/companions", "POST", display_name=f"Friend {i+1}", handle=f"friend{i+1}")

        def add(amount):
            call(trip + "/expenses", "POST", payer=member, title="Private ticket", amount=amount, currency="CNY")

        add(79.35)
        endpoint = trip + "/expense-summary-share"
        public = origin + "/api/public/trip-expense-summary/"
        tab = guest.new_page()
        tab.set_default_timeout(5000)
        tab.clock.install()
        tab.on("pageerror", lambda e: failures.append(type(e).__name__))
        calls, response, hold = [], [], []

        def intercept(route):
            req = route.request
            if not req.url.startswith(origin + "/") or ("/api/" in req.url and not req.url.startswith(public)):
                failures.append("unexpected destination")
                return route.abort()
            if req.url.startswith(public):
                calls.append(req.method)
                if response:
                    status = response.pop(0)
                    if status == "hold":
                        hold.append(route)
                        return
                    return route.fulfill(status=status, json={})
            route.continue_()

        guest.route("**/*", intercept)
        view = tab.locator(".trip-expense-guest")
        card = view.locator(".trip-expense-summary")
        total = card.locator(".trip-expense-totals strong")
        alert = view.get_by_role("alert")
        gone = "已撤销" if mobile else "revoked"
        retry = alert.get_by_role("button")

        def check(name, passed):
            if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                Path(folder).mkdir(parents=True, exist_ok=True)
                tab.screenshot(path=Path(folder) / f"{width}-{name}.png", animations="disabled")
            if not tab.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"):
                failures.append(name + " overflow")
            if not passed:
                failures.append(name)
            print(width, name, "PASS" if passed else "FAIL", flush=True)

        def hidden():
            return not view.locator("h1, .trip-expense-summary").count() and "Osaka" not in view.inner_text()

        def revoked():
            return hidden() and alert.is_visible() and not retry.count() and gone in alert.inner_text()

        def visit():
            link = call(endpoint, "POST")
            tab.goto("about:blank")
            calls.clear()
            tab.goto(origin + link["share_path"])
            expect(total).to_contain_text(str(link["preview"]["total_cny"]))
            expect(card.locator(".trip-expense-person")).to_have_count(13)
            expect(view).not_to_contain_text(member)
            expect(view).not_to_contain_text("Private ticket")
            assert calls == ["GET"]
            return link["preview"]

        visit()
        check("active", "79.35" in total.inner_text())
        rows = card.locator(".trip-expense-settle li")
        expect(rows).to_have_count(12)
        rows.last.scroll_into_view_if_needed()
        aligned = rows.evaluate_all("""els => {
            const boxes = els.map(el => el.lastElementChild.getBoundingClientRect());
            return boxes.every((box, i) => Math.abs(box.right - boxes[0].right) < 1 &&
                box.left > els[i].firstElementChild.getBoundingClientRect().right &&
                (!i || box.top >= boxes[i-1].bottom));
        }""")
        check("transfers", aligned)
        card.locator(".trip-expense-person").last.scroll_into_view_if_needed()
        scroll = tab.evaluate("scrollY")
        element = card.element_handle()
        add(10)
        tab.clock.fast_forward(31_000)
        tab.wait_for_timeout(300)
        check("live", calls == ["GET", "GET"] and "89.35" in total.inner_text()
              and scroll > 0 and abs(tab.evaluate("scrollY") - scroll) < 2 and element.is_visible())
        call(endpoint, "DELETE")
        tab.clock.fast_forward(31_000)
        tab.wait_for_timeout(260)
        check("foreground-revoked", revoked())

        visit()
        guest.set_offline(True)
        tab.wait_for_timeout(130)
        check("offline", hidden() and retry.is_visible() and retry.is_disabled())
        guest.set_offline(False)
        tab.wait_for_timeout(300)
        check("online", card.is_visible() and calls == ["GET", "GET"])
        visibility(tab, "hidden")
        count = len(calls)
        tab.clock.fast_forward(31_000)
        check("hidden", hidden() and len(calls) == count)
        call(endpoint, "DELETE")
        with tab.expect_response(public + "*") as recheck:
            visibility(tab, "visible")
        assert recheck.value.status == 404
        expect(alert).to_contain_text(gone)
        check("return-revoked", revoked())

        previous = visit()
        tab.evaluate("window.dispatchEvent(new Event('pagehide'))")
        tab.wait_for_timeout(100)
        check("pagehide", hidden())
        response.append("hold")
        with tab.expect_request(public + "*"):
            tab.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        tab.wait_for_timeout(100)
        assert hold and hidden()
        call(endpoint, "DELETE")
        visibility(tab, "hidden")
        visibility(tab, "visible")
        expect(alert).to_contain_text(gone)
        hold.pop().fulfill(json=previous)
        tab.wait_for_timeout(100)
        check("late-reply", revoked())

        visit()
        response.append(503)
        tab.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
        expect(retry).to_be_visible()
        check("transient", hidden() and retry.is_enabled())
        count = len(calls)
        retry.evaluate("button => {button.click(); button.click()}")
        expect(total).to_contain_text("89.35")
        check("double-retry", len(calls) == count + 1)
        response.append("hold")
        tab.clock.fast_forward(2000)
        tab.evaluate("window.dispatchEvent(new Event('focus'))")
        tab.wait_for_timeout(250)
        check("refreshing", bool(hold) and card.is_visible())
        tab.clock.fast_forward(16_000)
        tab.wait_for_timeout(200)
        check("timeout", hidden() and retry.is_visible())
        if hold:
            hold.pop().fulfill(json=previous)
            retry.tap() if mobile else retry.click()
            expect(total).to_contain_text("89.35")
        else:
            response.clear()  # The old build had no focus check.
        guest.set_offline(True)
        call(endpoint, "DELETE")
        guest.set_offline(False)
        tab.wait_for_timeout(300)
        check("reconnect-revoked", revoked())
        assert not hold and not response
    return failures


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        results = [exercise(browser, origin, *s) for s in ((1440, 900), (390, 844))]
        assert not any(results), results
