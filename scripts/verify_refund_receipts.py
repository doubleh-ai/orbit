"""Check lost refund replies and changes to the source while its dialog is open.

Run .venv/bin/python scripts/verify_refund_receipts.py after building web/dist.
ORBIT_ACCEPTANCE_DIST and ORBIT_ACCEPTANCE_DIR select a private build and screenshots.
"""

from contextlib import closing
import os
from pathlib import Path
import secrets
import tempfile

from playwright.sync_api import expect, sync_playwright
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, width):
    mobile = width < 500
    zh = width in (390, 1440)
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": f"refund{width}", "password": secrets.token_urlsafe(24), "locale": "zh" if zh else "en",
    })
    assert auth.ok, auth.status
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}

    def call(path, method="GET", **data):
        response = ctx.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=data or None)
        assert response.ok, (path, response.status)
        return response.json()

    call("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if zh else "dark")
    name = "京都旅行" if zh else "Kyoto"
    rail, taxi = ("火车票", "打车") if zh else ("Train tickets", "Taxi")
    lid = call("ledgers", "POST", name=name, kind="personal", base_currency="CNY")["id"]
    base = f"ledgers/{lid}/entries"
    ticket = call(base, "POST", title=rail, amount=100.0)["id"]
    ride = call(base, "POST", title=taxi, amount=80.0)["id"]
    path, ride_path = f"{base}/{ticket}", f"{base}/{ride}"
    page = ctx.new_page()
    page.set_default_timeout(6500)
    errors, requests, checks, records = [], [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def press(button):
        if mobile:
            button.tap()
        else:
            button.click()

    def capture(scene, element):
        assert element.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        for button in element.locator("button:visible").all():
            box = button.bounding_box()
            assert box and 0 <= box["x"] <= width - box["width"] + 1, (scene, box)
            assert not mobile or box["height"] >= 44, (scene, box)
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(folder) / f"{width}-refund-{scene}.png", animations="disabled")

    page.goto(origin + "/#ledger")
    rows = page.locator(".ledger-entry-row")
    expect(page.locator(".ledger-book-toolbar")).to_be_visible()
    if not rows.filter(has_text=rail).count():
        press(page.locator(".cmd-btn"))
        q = page.locator(".palette-in input")
        q.fill(name)
        expect(page.locator(".palette-row[data-active] strong")).to_have_text(name)
        q.press("Enter")
    action = "记录退款" if zh else "Record refund"
    rail_button = rows.filter(has_text=rail).get_by_role("button", name=action)
    form = page.locator("form").filter(has=page.locator(".ledger-refund-order"))
    amount = form.locator("input")
    submit = form.locator("button[type=submit]")
    alert = form.locator("[role=alert]")

    def lose_write(route):
        requests.append(route.request.post_data_json)
        if case != "unsent":
            response = route.fetch()
            assert response.status == 201, response.status
            records.append(response.json()["id"])
        route.fulfill(status=502, json={})

    def lookup(route):
        checks.append(route.request.post_data_json)
        if case in ("both-lost", "deleted"):
            route.fulfill(status=429, json={})
        else:
            route.continue_()

    def retry(route):
        requests.append(route.request.post_data_json)
        route.continue_()

    for case, total in (("saved", 20), ("both-lost", 40), ("unsent", 60), ("deleted", 60)):
        press(rail_button)
        assert not mobile or amount.evaluate("el => parseFloat(getComputedStyle(el).fontSize) >= 16")
        amount.fill("0.001")
        expect(alert).to_be_visible()
        expect(submit).to_be_disabled()
        amount.fill("20")
        snapshot = call(path)
        page.route("**/refund", lose_write)
        page.route("**/refund/receipt", lookup)
        press(submit)
        if case == "saved":
            expect(form).to_be_hidden()
        else:
            expect(alert).to_be_visible()
            expect(amount).to_be_disabled()
            expect(amount).to_have_value("20")
            expect(submit).to_be_enabled()
            if case == "deleted":
                # The retry must never put back an intentionally deleted refund.
                call(f"{base}/{records[-1]}", "DELETE")
            assert call(path)["refunded"] == (total - 20 if case == "unsent" else total)
            capture(case, form)
            page.unroute("**/refund", lose_write)
            page.route("**/refund", retry)
            press(submit)
            if case == "deleted":
                expect(alert).to_contain_text("移走或删除" if zh else "moved or deleted")
                expect(submit).to_have_count(0)
                press(form.get_by_role("button", name="关闭" if zh else "Close"))
            expect(form).to_be_hidden()
            assert requests[-2] == requests[-1]
            page.unroute("**/refund", retry)
        page.unroute("**/refund", lose_write)
        page.unroute("**/refund/receipt", lookup)
        assert checks[-1] == requests[-1]
        receipt = call("creation-receipts/status", "POST", request_id=requests[-1]["request_id"])
        if case == "deleted":
            assert receipt == {"status": "removed"}
        else:
            assert receipt["status"] == "saved" and receipt["kind"] == "refund"
            assert receipt["ledger_id"] == lid and call(f"{base}/{receipt['entry_id']}")["refund_of"] == ticket
        assert requests[-1]["base_version"] == snapshot["version"]
        assert requests[-1]["request_id"]
        assert call(path)["refunded"] == total
        expect(rows.filter(has_text=rail).filter(has=page.get_by_role("button", name=action))).to_contain_text(
            f"CNY {total}.00")
    assert len({r["request_id"] for r in requests}) == len(checks) == 4
    assert len(requests) == 7

    press(rows.filter(has_text=taxi).get_by_role("button", name=action))
    before = call(ride_path)
    call(ride_path, "PATCH", base_version=before["version"], amount=70)
    amount.fill("10")
    press(submit)
    expect(alert).to_be_visible()
    expect(form.locator(".ledger-refund-order")).to_contain_text("70.00")
    assert call(ride_path)["refunded"] == 0
    capture("changed", form)
    press(form.get_by_role("button", name="重新填写" if zh else "Enter a new amount"))
    expect(amount).to_have_value("")
    expect(submit).to_be_disabled()
    press(form.get_by_role("button", name="退剩余全额" if zh else "Full balance"))
    expect(amount).to_have_value("70.00")
    press(submit)
    expect(form).to_be_hidden()
    page.reload()
    expect(rows.filter(has_text=taxi)).to_have_count(2)
    expect(rows.filter(has_text=rail)).to_have_count(4)
    assert call(ride_path)["refunded"] == 70.0
    assert call(path)["refunded"] == 60
    # A trusted tab can recover the saved refund after a refresh and go
    # directly to its detail. No form payload is needed for this check.
    case = "both-lost"
    press(rail_button)
    page.route("**/refund", lose_write)
    page.route("**/refund/receipt", lookup)
    amount.fill("20")
    press(submit)
    expect(alert).to_be_visible()
    assert call(path)["refunded"] == 80
    count = len(requests)
    page.reload()
    notice = page.locator(".save-recovery[data-result=saved]")
    expect(notice).to_contain_text(rail)
    capture("restored", notice)
    press(notice.get_by_role("button").first)
    expect(page.locator(".ledger-detail .entry-summary")).to_contain_text(
        ("退款 · " if zh else "Refund · ") + rail)
    expect(notice).to_be_hidden()
    assert len(requests) == count and call(path)["refunded"] == 80
    assert not errors, errors
    print(width, "PASS refund receipt, retry, distinct partials, modified original, full refund, refresh", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory(prefix="orbit-refund-") as folder:
        with server(dist, Path(folder)) as origin, sync_playwright() as pw, closing(
                pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for width, height in ((1440, 900), (390, 844), (1120, 860), (430, 860)):
                with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                        has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                    ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                    verify(ctx, origin, width)
