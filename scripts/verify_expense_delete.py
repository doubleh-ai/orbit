"""Exercise stale deletes and undo in both views of an isolated trip expense."""

import os
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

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
    state = client.get(origin + "/api/state").json()
    trip = next(p for p in state["projects"] if p["domain"] == "trip")
    pid = trip["id"]
    book = next(b for b in state["ledgers"] if b["project_id"] == pid)
    title = "Harbor Express"
    endpoint = f"/api/ledgers/{book['id']}/entries"
    created = client.post(origin + endpoint, headers=headers, data={
        "title": title, "amount": 87, "currency": "USD", "fx_rate_to_base": 7.31,
    })
    assert created.ok, created.text()
    eid = created.json()["id"]
    entry = f"{endpoint}/{eid}"
    before = client.get(origin + entry).json()
    trips = client.get(origin + "/api/state").json()["trip_expenses"][str(pid)]
    old = next(item for item in trips["items"] if item["entry_id"] == eid)
    expense = f"/api/trips/{pid}/expenses/{old['id']}"
    errors, held, versions = [], [], []

    def local(route):
        url = route.request.url
        path = urlsplit(url).path
        if not url.startswith(origin + "/") or path.startswith("/api/maps/") or path.endswith("/radar"):
            return route.abort()
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
            asset = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(Path(dist).resolve())
            return route.fulfill(path=asset)
        if path in (expense, entry) and route.request.method == "DELETE":
            versions.append(parse_qs(urlsplit(url).query)["version"][0])
            if len(versions) == 1:
                held.append(route)
                return
        route.continue_()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(6000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    row = page.locator(".trip-expense-row").filter(has_text=title)
    modal = page.locator(".modal").filter(has=page.locator(".trip-expense-confirm"))
    confirm = modal.locator(".trip-danger")
    undo = page.locator(".toast-undo")

    def check_visible(el, name):
        expect(el).to_be_visible()
        box = el.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= width + 1
        assert box["y"] >= 0 and box["y"] + box["height"] <= page.viewport_size["height"] + 1
        if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(directory).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(directory) / f"{width}-{name}.png", animations="disabled")

    def undo_delete(item):
        expect(item).to_have_count(0)
        check_visible(undo, "undo-" + str(len(versions)))
        assert undo.evaluate("""el => {
            const text = document.createRange();
            text.selectNodeContents(el);
            return text.getClientRects().length === 1
                && getComputedStyle(el).color === getComputedStyle(el.parentElement).color
                && (!matchMedia('(pointer: coarse)').matches || el.clientHeight >= 42);
        }""")
        assert client.get(origin + entry).status == 404
        undo.click()
        expect(item).to_contain_text("91")
        state = client.get(origin + "/api/state").json()
        restored, = (v for v in state["trip_expenses"][str(pid)]["items"] if v["entry_id"] == eid)
        assert restored["id"] == old["id"] and restored["amount_cny"] == 665.21
        ledger = next(b for b in state["ledgers"] if b["id"] == book["id"])
        purchase, = (v for v in ledger["entries"] if v["id"] == eid)
        assert purchase["amount"] == 91 and purchase["amount_base"] == restored["amount_cny"]

    try:
        page.goto(origin + "/#trips")
        expect(page.locator(".trip-journey-title h2")).to_have_text(trip["name"][lang])
        page.get_by_role("tab", name="同行账本" if lang == "zh" else "Split & FX", exact=True).click()
        row.locator(".icon-btn").click()
        expect(modal).to_contain_text("USD 87")
        check_visible(modal, "confirm")
        modal.locator(".btn:not(.trip-danger)").last.click()
        expect(modal).to_have_count(0)
        assert not versions
        row.locator(".icon-btn").click()
        confirm.click()
        expect(confirm).to_be_disabled()
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(20)
        assert held and versions == [old["delete_version"]]
        edited = client.patch(origin + entry, headers=headers, data={"amount": 91, "base_version": before["version"]})
        assert edited.ok, edited.text()
        with page.expect_response(lambda r: urlsplit(r.url).path == expense and r.request.method == "DELETE") as response:
            held[0].continue_()
        assert response.value.status == 409
        expect(page.locator(".toast")).to_contain_text("账目已变化" if lang == "zh" else "entry changed")
        expect(row).to_contain_text("91")
        row.locator(".icon-btn").click()
        expect(modal).to_contain_text("USD 91")
        confirm.click()
        undo_delete(row)
        page.get_by_role("button", name="完整账本" if lang == "zh" else "Full ledger", exact=True).click()
        purchase = page.locator(".ledger-entry-row").filter(has_text=title)
        purchase.locator(".ledger-entry-actions .icon-btn").click()
        undo_delete(purchase)
        assert len(versions) == 3 and versions[1] != versions[0] and versions[2]
        assert not errors, errors
        print(f"OK {width} {lang}: cancel, concurrent edit, trip + ledger undo, same IDs and locked FX")
    finally:
        page.close()


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
        for width, height, lang in ((390, 844, "zh"), (1440, 900, "en"), (430, 860, "en"), (1120, 860, "zh")):
            with patch.dict(os.environ, dict(clean, ORBIT_HEARTBEAT_SEC="0"), clear=True):
                origin, process, directory = _start_ephemeral_orbit()
            try:
                opts = {**(pw.devices["iPhone 13"] if width < 500 else {}),
                        "viewport": {"width": width, "height": height}, "device_scale_factor": 1,
                        "locale": "zh-CN" if lang == "zh" else "en-US",
                        "service_workers": "block", "reduced_motion": "reduce"}
                with closing(browser.new_context(**opts)) as ctx:
                    verify(ctx, origin, width, lang)
            finally:
                _stop_ephemeral_orbit(process, directory)


if __name__ == "__main__":
    main()
