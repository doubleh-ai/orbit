"""Retry old trip expenses with a real ephemeral API and a temporarily invisible linked ledger.

Run .venv/bin/python scripts/verify_trip_legacy_retry.py. ORBIT_ACCEPTANCE_DIST
selects a private frontend build and ORBIT_ACCEPTANCE_DIR captures screenshots.
"""

import os
from contextlib import closing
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
    state_url = origin + "/api/state"
    data = client.get(state_url).json()
    trip = next(p for p in data["projects"] if p["domain"] == "trip")
    book = next(b for b in data["ledgers"] if b["project_id"] == trip["id"])
    legacy = f"/api/trips/{trip['id']}/expenses"
    receipt = legacy + "/receipt"
    linked = f"/api/ledgers/{book['id']}/entries"
    hide_book = True
    calls, errors = [], []
    drop = set()

    def local(route):
        url = route.request.url
        path = urlsplit(url).path
        if not url.startswith(origin + "/") or path.startswith("/api/maps/") or path.endswith("/radar"):
            return route.abort()
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
            asset = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(Path(dist).resolve())
            return route.fulfill(path=asset)
        if path == "/api/state":
            # Simulate a stale trip view. Keep server storage and APIRequestContext reads intact.
            result = route.fetch()
            assert result.ok, result.text()
            body = result.json()
            if hide_book:
                body["ledgers"] = [b for b in body["ledgers"] if b["id"] != book["id"]]
            else:
                # Roster order may change on refresh. Same people must still yield the same retry body.
                roster = next(p for p in body["projects"] if p["id"] == trip["id"])["travelers"]
                assert len(roster) >= 2
                roster.reverse()
            return route.fulfill(response=result, json=body)
        if path in (legacy, receipt, linked) and route.request.method == "POST":
            result = route.fetch()
            assert result.ok, result.text()
            calls.append((path, route.request.post_data_json, result.json()["id"]))
            if path in drop:
                # Drop only the reply, after the mutation or read-only lookup has succeeded.
                drop.remove(path)
                return route.abort("failed")
            return route.fulfill(response=result)
        route.continue_()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(6000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    form = page.locator(".expense-form")
    desc, amount = form.locator("input").first, form.locator("input[type=number]")
    save = form.locator(".btn.primary")
    options = form.locator("..").locator('[data-stage="estimate"]')
    full_book = page.locator(".trip-expense-toolbar").get_by_role(
        "button", name="完整账本" if lang == "zh" else "Full ledger", exact=True)
    rows = page.locator(".trip-expense-row")
    request_ids = set()

    def capture(name):
        if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(directory).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(directory) / f"{width}-{name}.png", animations="disabled")

    def verify_records(titles):
        actual = client.get(state_url).json()
        items = actual["trip_expenses"][str(trip["id"])]["items"]
        entries = next(b for b in actual["ledgers"] if b["id"] == book["id"])["entries"]
        assert len(items) == len(data["trip_expenses"][str(trip["id"])]["items"]) + len(titles)
        assert len(entries) == len(book["entries"]) + len(titles)
        expenses = [r for r in items if r["title"][lang] in titles]
        charges = [r for r in entries if r["title"][lang] in titles]
        for rows_added in (expenses, charges):
            assert sorted(r["title"][lang] for r in rows_added) == sorted(titles), rows_added
            assert all(r["amount"] == 83 and r["currency"] == "JPY" for r in rows_added)
        assert sorted((r["entry_id"], r["title"][lang]) for r in expenses) == sorted(
            (r["id"], r["title"][lang]) for r in charges)

    try:
        page.goto(origin + "/#trips")
        expect(page.locator(".trip-journey-title h2")).to_have_text(trip["name"][lang])
        page.get_by_role("tab", name="同行账本" if lang == "zh" else "Split & FX", exact=True).click()
        expect(form).to_be_visible()
        titles = []
        for case in ("Lookup", "Manual retry", "Book restored"):
            expect(full_book).to_have_count(0)
            expect(options).to_have_count(0)
            manual = case != "Lookup"
            title = "Test fare " + case
            titles.append(title)
            start = len(calls)
            desc.fill(title)
            amount.fill("83")
            drop.add(legacy)
            if manual:
                drop.add(receipt)
            save.click()
            if manual:
                expect(page.get_by_text("暂时无法确认是否保存" if lang == "zh" else "Save unconfirmed")).to_be_visible()
                expect(save).to_be_enabled()
                assert [path for path, _, _ in calls[start:]] == [legacy, receipt]
                verify_records(titles)
                if case == "Book restored":
                    hide_book = False
                    with page.expect_response(lambda res: urlsplit(res.url).path == "/api/state"):
                        page.evaluate("window.dispatchEvent(new Event('online'))")
                    expect(full_book).to_be_visible()
                    expect(options).to_have_count(0)
                    capture("legacy-retry")
                expect(desc).to_have_value(title)
                expect(amount).to_have_value("83")
                save.click()
            expect(desc).to_have_value("")
            expect(amount).to_have_value("")
            expect(rows.filter(has_text=title)).to_have_count(1)
            batch = calls[start:]
            assert [path for path, _, _ in batch] == [legacy, receipt] + ([legacy] if manual else []), batch
            _, body, record_id = batch[0]
            assert not drop and record_id and body["request_id"] and body["request_id"] not in request_ids
            assert len(body["beneficiaries"]) >= 2
            request_ids.add(body["request_id"])
            assert all((payload, eid) == (body, record_id) for _, payload, eid in batch), batch
            verify_records(titles)

        # An intentional identical expense after confirmation must be a fresh linked entry.
        expect(options).to_be_visible()
        start = len(calls)
        desc.fill(title)
        amount.fill("83")
        save.click()
        expect(desc).to_have_value("")
        expect(rows.filter(has_text=title)).to_have_count(2)
        assert [path for path, _, _ in calls[start:]] == [linked]
        assert calls[-1][1]["request_id"] and calls[-1][1]["request_id"] not in request_ids
        verify_records([*titles, title])
        assert not errors, errors
        capture("legacy-confirmed")
        print(width, "PASS receipt lookup, manual retry, restored book, roster reorder, intentional repeat", flush=True)
    except Exception:
        capture("legacy-failure")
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
