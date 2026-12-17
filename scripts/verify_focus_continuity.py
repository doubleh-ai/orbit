"""Verify the shared focus timer in two real Chrome tabs on an isolated local Orbit.

Run .venv/bin/python scripts/verify_focus_continuity.py after building web/dist.
ORBIT_ACCEPTANCE_DIST selects another build. ORBIT_ACCEPTANCE_DIR saves screenshots.
Only timestamps in the temporary fixture are shifted. Browser and server clocks are real.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server

sys.path.insert(0, str(ROOT))
from server.notify import _in_active_focus


def exercise(ctx, origin, db, width):
    mobile = width < 500
    api = register(ctx, origin, f"focus{width}", "zh" if mobile else "en")
    # Keep the synthetic 15-minute session away from local midnight.
    home = "Asia/Shanghai" if 2 <= (datetime.now(timezone.utc).hour + 8) % 24 <= 21 else "America/New_York"
    api("me/preferences", "PATCH", home_timezone=home, skin="companion" if mobile else "minimal",
        theme="light" if mobile else "dark", focus_dnd=True)
    uid = api("me")["user"]["id"]
    path = "schedule/focus-sessions"
    endpoint = origin + "/api/schedule/focus-timer"
    errors, attempts, writes = [], [], []

    def guard(route):
        url = route.request.url
        if not url.startswith(origin + "/"):
            return route.abort()
        if "/api/notifications/test-briefing" in url or "/api/pwa/push/" in url:
            attempts.append(True)
            return route.abort()
        return route.continue_()

    ctx.route("**/*", guard)
    ctx.set_default_timeout(8000)
    ctx.on("request", lambda req: writes.append(req.post_data_json["action"])
           if req.url == endpoint and req.method == "POST" else None)
    page = ctx.new_page()
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def passed(message):
        print(width, "PASS", message, flush=True)

    def snap(tab, stage):
        if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            folder = Path(directory)
            folder.mkdir(parents=True, exist_ok=True)
            if mobile:
                tab.wait_for_timeout(250)  # allow Chrome's tap highlight to fade
            tab.screenshot(path=folder / f"{width}-{stage}.png", animations="disabled")
        assert tab.evaluate("""() => [...document.querySelectorAll("html, .focus-hud[open], .focus-actions")]
            .every(el => !el.clientWidth || el.scrollWidth <= el.clientWidth + 1)"""), stage

    def current():
        return db.execute("SELECT * FROM focus_timers WHERE user_id=? AND id IS NOT NULL", (uid,)).fetchone()

    def age(seconds):
        # Backdate both ends of the current run. On pause, resumed_ms is NULL,
        # so advancing wall time must leave accumulated time unchanged.
        with db:
            shifted = db.execute(
                "UPDATE focus_timers SET started_ms=started_ms-?, resumed_ms=resumed_ms-? "
                "WHERE user_id=? AND id IS NOT NULL", (seconds * 1000, seconds * 1000, uid))
            assert shifted.rowcount == 1

    def dnd():
        # Use a day with no calendar rows to test only the standalone timer.
        # This is a read-only predicate. No notification is dispatched.
        return _in_active_focus(db, uid, "2000-01-01", "12:00")

    def press(button):
        button.tap() if mobile else button.click()

    def dialog(tab=page):
        return tab.locator(".focus-hud")

    def action(name, tab=page):
        return dialog(tab).locator(f"button[data-focus-action='{name}']")

    def readout(tab=page):
        return dialog(tab).locator(".focus-countdown").inner_text()

    def seconds(tab=page):
        minutes, second = readout(tab).split(":")
        return int(minutes) * 60 + int(second)

    def active(tab=page):
        return tab.locator(".active-focus:visible").first

    def restore(tab=page):
        expect(active(tab)).to_be_visible()
        assert active(tab).evaluate("""el => {
            const r = el.getBoundingClientRect();
            return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight &&
                el.contains(document.elementFromPoint(r.x+r.width/2, r.y+r.height/2));
        }"""), "timer in the top bar must remain visible and directly tappable"
        press(active(tab))
        expect(dialog(tab)).to_be_visible()

    def minimize():
        if mobile:
            press(action("minimize"))
        else:
            page.keyboard.press("Escape")
        expect(dialog()).to_be_hidden()
        expect(active()).to_be_visible()

    def today(tab=page):
        tab.goto(origin + "/#triage")
        expect(tab.locator(".today-page")).to_be_visible()
        # The seed task normally owns the hero. If a recommendation changes,
        # Today offers a dedicated link next to the accumulated minutes.
        link = tab.locator(".today-focus-readout button")
        press(link if link.is_visible() else tab.locator(".today-hero-action"))
        expect(dialog(tab)).to_be_visible()

    def schedule():
        press(page.locator(".calendar-actions > button:nth-child(2)"))
        expect(dialog()).to_be_visible()

    def start(tab=page):
        press(dialog(tab).locator(".focus-presets button").filter(has_text="15").first)
        assert readout(tab) == "15:00"
        press(action("start", tab))
        expect(action("pause", tab)).to_be_enabled()
        assert dnd()
        return current()["id"]

    def totals(count, minutes):
        data = api(path)
        assert len(data["sessions"]) == count and data["today_focus_min"] == minutes, (
            len(data["sessions"]), data["today_focus_min"])
        assert data["week_focus_min"] == minutes
        return data["sessions"]

    def closed(tab=page):
        expect(dialog(tab)).to_be_hidden(timeout=10000)
        expect(active(tab)).to_have_count(0)
        assert current() is None and not dnd()

    # Start in Today. Check running and paused reboots, including a wall clock
    # jump in the pause, then continue from the calendar's own launch button.
    today()
    start_id = start()
    title = dialog().locator(".focus-target").inner_text()
    age(70)
    page.reload()
    restore()
    expect(action("pause")).to_be_enabled()
    assert 810 <= seconds() <= 830
    press(action("pause"))
    expect(action("resume")).to_be_enabled()
    assert not dnd()
    paused = readout()
    age(180)
    page.reload()
    restore()
    expect(action("resume")).to_be_enabled()
    assert readout() == paused and current()["id"] == start_id
    snap(page, "paused-reload")
    before_offline = len(writes)
    ctx.set_offline(True)
    expect(dialog().locator("[role=alert]")).to_be_visible()
    for name in ("resume", "finish", "discard"):
        expect(action(name)).to_be_disabled()
    ctx.set_offline(False)
    expect(action("resume")).to_be_enabled(timeout=10000)
    assert readout() == paused and current()["id"] == start_id and len(writes) == before_offline
    passed("offline pause stayed readable, locked writes and recovered with no replay")
    minimize()
    press(page.locator('button[data-cabin="schedule"]:visible'))
    expect(page.locator(".calendar-actions")).to_be_visible()
    snap(page, "minimized")
    schedule()
    expect(action("resume")).to_be_enabled()
    assert readout() == paused and dialog().locator(".focus-target").inner_text() == title
    press(action("resume"))
    expect(action("pause")).to_be_enabled()
    assert dnd()
    minimize()
    age(65)
    page.reload()
    restore()
    assert 740 <= seconds() <= 765
    snap(page, "resumed")
    press(action("finish"))
    closed()
    first = totals(1, 2)[0]
    assert first["actual_min"] == 2 and first["title"] == title
    expect(page.locator(".calendar-context span").first).to_contain_text("2")
    passed("Today → reload → pause → calendar → resume logged two active minutes, excluded three paused")

    # Let the server commit, then lose the response. No second click should be
    # required when the state refresh is reachable.
    schedule()
    start()
    age(125)
    page.reload()
    restore()
    committed = []

    def lose_success(route):
        committed.append(route.fetch().status)
        route.abort("failed")

    page.route(endpoint, lose_success, times=1)
    before_loss = len(writes)
    press(action("finish"))
    closed()
    assert writes[before_loss:] == ["finish"]
    assert len(committed) == 1 and 200 <= committed[0] < 300
    totals(2, 4)
    expect(page.locator(".calendar-context span").first).to_contain_text("4")
    snap(page, "recovered")
    passed("lost success response recovered without user retry or double counting")

    # A failed, uncommitted finish leaves one recoverable timer.
    schedule()
    retry_id = start()
    age(70)
    page.reload()
    restore()
    page.route(endpoint, lambda r: r.fulfill(status=503, json={"detail": "unavailable"}), times=1)
    press(action("finish"))
    expect(dialog().locator("[role=alert]")).to_be_visible()
    expect(action("finish")).to_be_enabled()
    assert current()["id"] == retry_id
    totals(2, 4)
    snap(page, "rejected")
    press(action("finish"))
    closed()
    totals(3, 5)
    passed("503 retained the timer and its retry logged once")

    # Expiry releases DND even without an open timer. Logging is explicit and
    # its duration ends at the planned deadline, not the later button click.
    schedule()
    start()
    minimize()
    age(970)
    assert not dnd()
    page.reload()
    restore()
    assert readout() == "00:00"
    totals(3, 5)
    snap(page, "due")
    press(action("finish"))
    closed()
    recent = totals(4, 20)[0]
    assert recent["actual_min"] == 15
    assert datetime.fromisoformat(recent["ended_at"]) - datetime.fromisoformat(
        recent["started_at"]) == timedelta(minutes=15)
    passed("expiry released DND and capped elapsed time and end stamp before manual save")

    # Open the same interval in a second tab and pause it there.
    schedule()
    shared = start()
    age(70)
    page.reload()
    restore()
    peer = ctx.new_page()
    peer.on("pageerror", lambda exc: errors.append(str(exc)))
    today(peer)
    expect(action("pause", peer)).to_be_enabled()
    assert abs(seconds(peer) - seconds()) <= 2
    assert dialog(peer).locator(".focus-target").inner_text() == dialog().locator(".focus-target").inner_text()
    press(action("pause", peer))
    expect(action("resume", peer)).to_be_enabled()
    expect(action("resume")).to_be_enabled(timeout=10000)
    assert readout(peer) == readout() and current()["id"] == shared
    snap(peer, "other-tab")
    passed("both launch paths opened one timer and a remote pause updated the open dialog")

    # Hold the first finish request until the other tab has finished the same
    # interval AND started a replacement. Replaying the old finish is harmless.
    held = []
    page.route(endpoint, lambda route: held.append(route), times=1)
    with page.expect_request(endpoint):
        press(action("finish"))
    assert held and held[0].request.post_data_json["id"] == shared
    press(action("finish", peer))
    closed(peer)
    assert totals(5, 21)[0]["id"] == shared
    today(peer)
    replacement = start(peer)
    assert replacement != shared
    with page.expect_response(endpoint) as replayed:
        held[0].continue_()
    assert replayed.value.ok
    totals(5, 21)
    assert current()["id"] == replacement
    expect(dialog()).to_be_hidden()
    restore()
    expect(action("pause")).to_be_enabled(timeout=10000)
    assert dialog().locator(".focus-target").inner_text() == dialog(peer).locator(".focus-target").inner_text()
    passed("delayed duplicate finish preserved the replacement timer and total")

    # First request to discard is only a confirmation. Another tab must not
    # keep a live finish button for an interval that has now been discarded.
    press(action("discard"))
    expect(action("confirm-discard")).to_be_visible()
    assert current()["id"] == replacement
    snap(page, "confirm-discard")
    if mobile:
        press(dialog().locator(".focus-actions button").first)
    else:
        page.keyboard.press("Escape")
    expect(action("pause")).to_be_enabled()
    assert current()["id"] == replacement
    press(action("discard"))
    press(action("confirm-discard"))
    closed()
    expect(active(peer)).to_have_count(0, timeout=10000)
    expect(dialog(peer).locator("button[data-focus-action='finish']:enabled")).to_have_count(0)
    totals(5, 21)
    peer.close()
    passed("confirmed discard cleared both tabs without adding time")

    press(page.locator('button[data-cabin="triage"]:visible'))
    expect(page.locator(".today-focus-readout span").first).to_contain_text("21")
    snap(page, "today-total")
    assert not errors and not attempts, (errors, attempts)
    passed(f"Today and calendar totals agree, {len(writes)} timer writes, no notifications or browser errors")


def offline_timer(ctx, origin, width, worker):
    """Exercise the worker's offline shell and the page-only snapshot fallback."""
    phone = width < 500
    api = register(ctx, origin, f"clock{width}{int(worker)}", "zh" if phone else "en")
    state = api("state")
    timer = api("schedule/focus-timer", "POST", action="start", revision=state["focus_timer"]["revision"],
                title="Offline countdown", planned_min=15)["timer"]["active"]
    disconnected = False
    blocked, writes = [], []

    def guard(route):
        url = route.request.url
        if not url.startswith(origin + "/") or "/api/pwa/push/" in url or "/api/notifications/test-" in url:
            return route.abort()
        if disconnected and "/api/" in url:
            blocked.append(url)
            return route.abort("internetdisconnected")
        return route.continue_()

    ctx.route("**/*", guard)
    ctx.set_default_timeout(8000)
    page = ctx.new_page()
    page.on("request", lambda req: writes.append(True)
            if req.method == "POST" and req.url.endswith("/api/schedule/focus-timer") else None)
    page.goto(origin + "/#triage")
    if worker:
        assert page.evaluate("""Promise.race([navigator.serviceWorker.ready.then(() => true),
            new Promise(resolve => setTimeout(() => resolve(false), 8000))])""")
        page.reload()
    active = page.locator(".active-focus:visible").first
    expect(active).to_be_visible()
    assert page.evaluate("!!navigator.serviceWorker.controller") == worker
    # With a worker, boot even the page shell from the actual offline cache.
    # Without one, let static assets load while all API requests fail.
    disconnected = True
    if worker:
        ctx.set_offline(True)
    anchor, remaining = page.evaluate("""async id => {
        const cache = await caches.open("orbit-offline-data-v1");
        for (let i = 0; i < 80; ++i) {
            const hit = await cache.match("/api/state");
            if (hit) {
                const data = await hit.clone().json();
                const active = data.focus_timer?.active;
                if (active?.id === id && active.running) {
                    const headers = new Headers(hit.headers);
                    const at = Number(headers.get("X-Orbit-Cached-At"));
                    if (!at) throw new Error("Missing offline snapshot timestamp");
                    headers.set("X-Orbit-Cached-At", String(at - 120000));
                    await cache.put("/api/state", new Response(hit.body, {status: hit.status, headers}));
                    return [at - 120000, active.remaining_ms];
                }
            }
            await new Promise(resolve => setTimeout(resolve, 50));
        }
        throw new Error("Running timer missing from /api/state snapshot");
    }""", timer["id"])
    if worker:
        with page.expect_response(origin + "/api/state") as served:
            page.reload()
        assert served.value.from_service_worker and served.value.headers.get("x-orbit-offline") == "1"
        assert int(served.value.headers["x-orbit-cached-at"]) == anchor
    else:
        page.reload()
    expect(active).to_be_visible()
    if not worker:
        assert origin + "/api/state" in blocked
    active.tap() if phone else active.click()
    dialog = page.locator(".focus-hud")
    expect(dialog.locator("[role=alert]")).to_be_visible()
    expect(dialog.locator("[data-focus-action=finish]")).to_be_disabled()
    minute, second = map(int, dialog.locator(".focus-countdown").inner_text().split(":"))
    expected = page.evaluate("([at, ms]) => Math.ceil((at + ms - Date.now()) / 1000)", [anchor, remaining])
    assert abs(minute * 60 + second - expected) <= 2 and 750 <= expected <= 780, (minute, second, expected)
    assert not writes
    if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        folder = Path(directory)
        folder.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=folder / f"{width}-offline-{'worker' if worker else 'page'}.png", animations="disabled")
    print(width, f"PASS SW={worker} cached timer retained two minutes of elapsed time, "
          f"expected remaining={expected}s observed={minute*60+second}s", flush=True)


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(sqlite3.connect((Path(tmp) / "db/orbit.db").as_uri() + "?mode=rw", uri=True)) as db, closing(
            pw.chromium.launch(channel="chrome", args=[
                "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"
            ])
        ) as browser:
            db.row_factory = sqlite3.Row
            for width, height in [(1440, 900), (390, 844)]:
                for worker in (False, True):
                    with closing(browser.new_context(
                        viewport={"width": width, "height": height}, has_touch=width < 500,
                        is_mobile=width < 500, service_workers="allow" if worker else "block", reduced_motion="reduce"
                    )) as ctx:
                        offline_timer(ctx, origin, width, worker)
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, has_touch=width < 500,
                    is_mobile=width < 500, service_workers="block", reduced_motion="reduce",
                    locale="zh-CN" if width < 500 else "en-US"
                )) as ctx:
                    exercise(ctx, origin, db, width)


if __name__ == "__main__":
    main()
