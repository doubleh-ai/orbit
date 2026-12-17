"""Check anonymous views on foreground restoration against an isolated Orbit instance."""

from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import secrets
import sqlite3
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(owner, guest, base, data_dir, width):
    login = owner.post(base + "/api/auth/register", data={
        "username": f"sharehost{width}", "password": secrets.token_urlsafe(24),
        "locale": "zh", "timezone": "Asia/Shanghai",
    })
    assert login.ok, login.status
    headers = {"X-Orbit-CSRF": login.json()["csrf"]}

    def api(path, method, body=None):
        response = owner.fetch(base + "/api/" + path, method=method, data=body, headers=headers)
        assert response.ok, (path, response.status, response.text())
        return response.json()

    page = guest.new_page()
    errors, writes = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda req: writes.append(req.url) if "/api/public/" in req.url and req.method != "GET" else None)
    body = page.locator("body")
    reload_button = page.get_by_role("button", name="重新加载", exact=True)
    password = page.locator('input[type="password"]')
    title = page.locator('input[maxlength="120"]')
    name = page.locator('input[maxlength="40"]')

    def visit(kind, token, marker):
        page.goto(f"{base}/?{kind}={token}")
        expect(body).to_contain_text(marker)
        return f"{base}/api/public/{kind}/{token}*"

    def refresh(url, status, restore=False):
        # Trigger both browser lifecycle signals without doing a full reload.
        assert page.evaluate("document.visibilityState") == "visible"
        with page.expect_response(url, timeout=4000) as response:
            if restore:
                page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))")
            else:
                page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        assert response.value.status == status, response.value.status

    def unlock(code, marker):
        password.fill(code)
        password.press("Enter")
        expect(body).to_contain_text(marker)

    def denied(marker, kind):
        expect(reload_button).to_be_visible()
        expect(body).not_to_contain_text(marker)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=str(Path(folder) / f"{width}-{kind}-closed.png"))

    # Test both a new lock (200) and rotation of a previously valid code (401).
    for kind in ("project", "portal"):
        marker = f"confidential-{kind}"
        if kind == "project":
            pid = api("projects", "POST", {"name": "Demo", "description": marker})["id"]
            path, method = f"projects/{pid}/share", "PUT"
            token = api(path, method, {"enabled": True})["token"]
            disable = {"enabled": False}
        else:
            path, method = "delegation/settings", "PATCH"
            api("schedule/blocks", "POST", {"title": marker, "start": "09:30", "end": "10:00"})
            token = api(path, method, {"link_enabled": True, "allow_view_schedule": True,
                                       "allow_propose": True, "schedule_detail_tier": "full"})["link_token"]
            disable = {"link_enabled": False}
        url = visit(kind, token, marker)
        if kind == "portal":
            title.fill("Unsaved request")
            name.fill("Guest")
        api(path, method, {"passcode": "552244"})
        refresh(url, 200)
        expect(password).to_be_visible()
        expect(body).not_to_contain_text(marker)
        password.fill("552")
        refresh(url, 200, restore=True)
        expect(password).to_have_value("552")
        unlock("552244", marker)
        refresh(url, 200, restore=True)
        expect(body).to_contain_text(marker)
        api(path, method, {"passcode": "996655"})
        refresh(url, 401)
        expect(password).to_have_value("")
        expect(body).not_to_contain_text(marker)
        unlock("996655", marker)
        if kind == "portal":
            expect(title).to_have_value("Unsaved request")
            expect(name).to_have_value("Guest")
            api(path, method, {"schedule_detail_tier": "free_busy"})
            refresh(url, 200)
            expect(body).not_to_contain_text(marker)
            expect(title).to_have_value("Unsaved request")
            api(path, method, {"schedule_detail_tier": "full"})
            refresh(url, 200)
            expect(body).to_contain_text(marker)

        # An earlier successful response must never win against a later revocation.
        stale = guest.request.get(url[:-1], headers={f"X-Orbit-{kind}-Code": "996655"})
        assert stale.ok and marker in stale.text()
        held = []
        page.route(url, lambda route: held.append(route), times=1)
        with page.expect_request(url):
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        expect(body).not_to_contain_text(marker)
        api(path, method, disable)
        refresh(url, 404, restore=True)
        denied(marker, kind)
        route = held.pop()
        with page.expect_response(url):
            route.fulfill(response=stale)
        page.evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        denied(marker, kind)
        expect(title).to_have_count(0)
        print(width, kind, "new lock, code rotation, preserved drafts, revoked, ignored late response", flush=True)

    day = (date.today() + timedelta(days=15)).isoformat()
    marker = "confidential-trip"
    tid = api("projects", "POST", {"name": "Demo", "domain": "trip", "destination": marker,
                                  "start_date": day, "end_date": day})["id"]
    token = api(f"trips/{tid}/share", "POST", {"include_details": True})["token"]
    url = visit("trip", token, marker)
    page.route(url, lambda route: route.abort(), times=1)
    with page.expect_event("requestfailed", predicate=lambda req: req.url == url[:-1]):
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    denied(marker, "trip-offline")
    reload_button.click()
    expect(body).to_contain_text(marker)
    api(f"trips/{tid}/share", "DELETE")
    refresh(url, 404, restore=True)
    denied(marker, "trip")
    print(width, "trip failed closed offline, recovered, revoked", flush=True)

    marker = "confidential-meet"
    token = api("schedule/booking-links", "POST", {"title_zh": marker, "title_en": marker,
                                                  "peer_tz": "Asia/Shanghai", "target_date": day})["token"]
    url = visit("meet", token, marker)
    name.fill("Guest")
    note = page.locator('input[maxlength="160"]')
    note.fill("Draft note")
    selected = page.locator(".meet-slot").nth(1)
    selected.click()
    slot = selected.locator("strong").inner_text()
    refresh(url, 200)
    expect(name).to_have_value("Guest")
    expect(note).to_have_value("Draft note")
    expect(page.locator('.meet-slot[data-on="true"] strong')).to_have_text(slot)
    start, end = slot.split(" ")[0].split("–")
    api("schedule/blocks", "POST", {"title": "New conflict", "date": day, "start": start, "end": end})
    refresh(url, 200, restore=True)
    expect(name).to_have_value("Guest")
    expect(page.locator('.meet-slot[data-on="true"]')).to_have_count(0)
    expect(page.get_by_role("status")).to_contain_text("换个时间")
    expect(page.locator(".meet-card button.primary")).to_be_disabled()
    # There is no host-facing booking-link revoke endpoint. Deactivate only this temp fixture.
    with closing(sqlite3.connect(data_dir / "orbit.db")) as db, db:
        assert db.execute("UPDATE booking_links SET active=0 WHERE token=?", (token,)).rowcount == 1
    refresh(url, 404)
    denied(marker, "meet")
    expect(name).to_have_count(0)
    assert not writes and not errors, (writes, errors)
    print(width, "meet kept draft, lost slot not auto-substituted, revoked, no submissions", flush=True)


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, proc, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for w, h in ((390, 844), (1440, 900), (430, 860), (1120, 860)):
                with closing(browser.new_context()) as owner, closing(browser.new_context(
                    viewport={"width": w, "height": h}, is_mobile=w < 500, has_touch=w < 500,
                    service_workers="block", locale="zh-CN", reduced_motion="reduce",
                )) as context:
                    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                    verify(owner.request, context, origin, Path(directory.name), w)
    finally:
        _stop_ephemeral_orbit(proc, directory)
