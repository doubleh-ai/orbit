"""Check a live, open schedule against a second member's edits in isolated Chrome contexts.

Run .venv/bin/python scripts/verify_live_trip_schedule.py after building the web app.
ORBIT_ACCEPTANCE_DIST selects a separate build. ORBIT_ACCEPTANCE_DIR saves evidence.
"""

from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def setup(reader, writer, origin, width, suffix=""):
    mobile = width < 500
    user, owner = f"traveler{width}{suffix}", f"organizer{width}{suffix}"
    client = register(reader, origin, user, "zh" if mobile else "en")
    own = register(writer, origin, owner, "en")
    client("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    today = date.fromisoformat(client("state")["today"])
    tomorrow = today + timedelta(days=1)
    pid = own("projects", "POST", name="Night journey", domain="trip", timezone="Asia/Tokyo",
              start_date=today.isoformat(), end_date=(today + timedelta(days=5)).isoformat())["id"]
    members = f"projects/{pid}/members"
    own(members, "POST", username=user, role="editor")

    def ticket(badge, day):
        return own(f"trips/{pid}/items", "POST", title="Tokyo to Shanghai", badge=badge, kind="transit",
                   date=day.isoformat(), origin_tz="Asia/Tokyo", dest_tz="Asia/Shanghai",
                   start_time="15:10", end_time="17:00", travelers=[owner, user])["id"]

    item = ticket("XX100", today)
    other = ticket("XX809", tomorrow)
    return user, client, own, today, tomorrow, pid, members, item, other


def exercise(reader, writer, origin, width):
    mobile = width < 500
    user, client, own, today, tomorrow, pid, members, item, other = setup(reader, writer, origin, width)

    def version():
        return next(i["version"] for i in own("state")["trip_items"] if i["id"] == item)

    page = reader.new_page()
    page.set_default_timeout(9000)
    page.add_init_script("""{
        const save = Storage.prototype.setItem;
        Storage.prototype.setItem = function(key, value) {
            if (this === sessionStorage && key.startsWith("orbit.focus_trip")) throw new Error("Unavailable");
            return save.call(this, key, value);
        };
        window.addEventListener("orbit:offline-served", e => {
            if (e.detail.path.startsWith("/api/schedule/")) window.cachedRange = e.detail.path;
        });
    }""")
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    # No real weather provider. Make the radar arrive after the ticket has
    # focus, including a second pass where the reader has already scrolled.
    ticket_selector = f'article.pass[data-trip-item-id="{item}"]'
    radar_visits = set()
    manual = False

    def settle():
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")

    def delayed_radar(route):
        if manual not in radar_visits:
            radar_visits.add(manual)
            expect(page.locator(ticket_selector)).to_be_focused()
            settle()
            if manual:
                page.keyboard.press("Home")
                expect(page.locator(".main-scroll")).to_have_js_property("scrollTop", 0)
        label = {"zh": "合成天气", "en": "Test forecast"}
        route.fulfill(json={
            "city": {"zh": "东京", "en": "Tokyo"}, "timezone": "Asia/Tokyo", "weather_source": "estimate",
            "weather": [{"date": (today + timedelta(days=i)).isoformat(), "min_c": 8, "max_c": 15,
                         "precip_pct": 30, "label": label} for i in range(5)],
            "alerts": [{"kind": str(i), "severity": "info", "title": label,
                        "detail": {"zh": "出发之前请再次核对航班日期和当地时间。",
                                   "en": "Check local departure and arrival dates before leaving."}} for i in range(3)],
        })

    page.route("**/api/trips/*/radar", delayed_radar)
    page.goto(origin + "/#schedule")
    dialog = page.get_by_role("dialog")

    def press(button):
        button.tap() if mobile else button.click()

    def block(iid):
        return page.locator(f'.blk[data-block-id="-{iid}"] .blk-title-button')

    def inspect(iid, badge):
        button = block(iid)
        expect(button).to_contain_text(badge, timeout=9000)
        press(button)
        expect(dialog).to_contain_text(badge)
        expect(dialog.locator(".route-details")).to_be_visible()

    def capture(step):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=Path(folder) / f"schedule-{width}-{step}.png")
        print(width, step, "dialog:", dialog.all_inner_texts(), flush=True)

    def gone(step, iid, badge):
        expect(block(iid)).to_have_count(0, timeout=9000)
        capture(step)
        if dialog.count():
            errors.append(f"{step}: stale dialog")
            page.keyboard.press("Escape")
        else:
            expect(page.locator(".toast", has_text="这项安排" if mobile else "This event")).to_be_visible()
        expect(dialog).to_have_count(0)
        expect(page.locator("body")).not_to_contain_text(badge)

    # The workspace knows a change occurred before slower calendar reads return.
    # The old week/month must be non-actionable during that gap and on error.
    nav = page.locator(".schedule-combined-nav:visible")
    matrix = page.locator(".week-matrix" if mobile else ".month-wrap")
    period = "week" if mobile else "month"
    switch_range = nav.get_by_text("周视图" if mobile else "Month", exact=True)
    switch_day = nav.get_by_text("日视图" if mobile else "Day", exact=True)
    press(switch_range)
    expect(matrix).to_contain_text("XX100")
    route_pattern = f"**/api/schedule/{period}?*"
    original_range = client(f"schedule/week?start_date={today - timedelta(days=today.weekday())}" if mobile else
                            f"schedule/month?month={today:%Y-%m}")

    def outage(route):
        capture(f"{period}-updating")
        if matrix.count():
            errors.append(f"old {period} still actionable while refreshing")
        if mobile:
            # The previous range is still in Cache Storage but no longer current.
            route.abort()
        else:
            route.fulfill(status=503, json={"detail": "temporary outage"})

    page.route(route_pattern, outage, times=1)
    own(f"trips/items/{item}", "PATCH", base_version=version(), badge="XX101")
    retry = page.get_by_role("button", name="重试" if mobile else "Retry", exact=True)
    expect(retry).to_be_visible(timeout=9000)
    if mobile:
        assert not page.evaluate("window.cachedRange")
        expect(page.locator("body")).not_to_contain_text("XX100")
    press(retry)
    expect(matrix).to_contain_text("XX101")
    expect(matrix).not_to_contain_text("XX100")
    press(switch_day)

    inspect(item, "XX101")
    expect(dialog).to_contain_text("15:10")
    own(f"trips/items/{item}", "PATCH", base_version=version(), badge="XX203",
        start_time="23:35", end_time="01:10", day_offset=1)
    expect(block(item)).to_contain_text("XX203", timeout=9000)
    capture("rebooked")
    details = dialog.inner_text()
    if "XX101" in details or "XX203" not in details or "23:35" not in details or (
            f"{today} 22:35 → {tomorrow} 01:10" not in details):
        errors.append("stale departure, arrival or flight number")

    # Do not rely on writing a selection into the tab's session storage.
    for manual in (False, True):
        press(dialog.get_by_role("button", name="在出行舱查看" if mobile else "Open in Trips"))
        target = page.locator(ticket_selector)
        expect(page.locator(".radar-card")).to_be_visible()
        settle()
        expect(target).to_be_focused()
        expect(target).to_contain_text("XX203")
        capture("manual-scroll" if manual else "ticket")
        if manual:
            assert page.locator(".main-scroll").evaluate("s => s.scrollTop") == 0
        else:
            expect(target).to_be_in_viewport(ratio=0.9)
        press(page.locator('button[data-cabin="schedule"]:visible'))
        inspect(item, "XX203")
    assert len(radar_visits) == 2
    own(f"trips/items/{item}", "PATCH", base_version=version(), date=tomorrow.isoformat())
    gone("moved", item, "XX203")
    press(page.locator(".schedule-date-control:visible > button").last)
    inspect(item, "XX203")
    expect(dialog).to_contain_text(f"{tomorrow} 22:35 → {tomorrow + timedelta(days=1)} 01:10")
    own(f"trips/items/{item}?base_version={version()}", "DELETE")
    gone("deleted", item, "XX203")

    inspect(other, "XX809")
    own(f"{members}/{user}", "DELETE")
    gone("revoked", other, "XX809")
    state = client(f"state?schedule_date={tomorrow}")
    assert all(p["id"] != pid for p in state["projects"])
    assert all(b.get("trip_id") != pid for b in state["schedule"])
    # A server restart may reuse the exact same revision. Replay a range from
    # before revocation and ensure no old trip banner, totals or rows leak.
    press(page.locator(".schedule-date-control:visible > button").first)
    expect(page.locator(".schedule-date-handle:visible")).to_contain_text(today.strftime("%m-%d"))
    page.route(route_pattern, lambda route: route.fulfill(json={**original_range, "revision": state["revision"]}), times=1)
    press(switch_range)
    expect(retry).to_be_visible()
    expect(matrix).to_have_count(0)
    expect(page.locator("body")).not_to_contain_text("XX100")
    capture("revoked-cache")
    press(retry)
    expect(matrix).to_be_visible()
    expect(matrix).not_to_contain_text("XX100")
    press(switch_day)
    page.reload()
    expect(page.locator(".schedule-date-control:visible")).to_be_visible()
    expect(page.locator("body")).not_to_contain_text("XX809")
    print(width, errors or "PASS same-day rebooking, moved, deleted, revoked", flush=True)
    return errors


def exercise_cached_dates(reader, writer, origin, width, worker):
    mobile = width < 500
    suffix = f"cache{int(worker)}"
    user, client, own, today, tomorrow, pid, members, item, other = setup(reader, writer, origin, width, suffix)
    page = reader.new_page()
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script("""{
        window.cachedPaths = [];
        window.addEventListener("orbit:offline-served", e => window.cachedPaths.push(e.detail.path));
    }""")
    page.goto(origin + "/#schedule")
    if worker:
        page.evaluate("navigator.serviceWorker.ready.then(()=>true)")
        page.reload()
        assert page.evaluate("!!navigator.serviceWorker.controller")
    nav = page.locator(".schedule-combined-nav:visible")
    period = "week" if mobile else "month"
    matrix = page.locator(".week-matrix" if mobile else ".month-wrap")
    switch_range = nav.get_by_text("周视图" if mobile else "Month", exact=True)
    switch_day = nav.get_by_text("日视图" if mobile else "Day", exact=True)
    dates = page.locator(".schedule-date-control:visible > button")
    missing = page.locator(".schedule-day-missing")

    def press(control):
        control.tap() if mobile else control.click()

    def block(iid):
        return page.locator(f'.blk[data-block-id="-{iid}"] .blk-title-button')

    def snapshot(day, revision):
        page.wait_for_function("""async ([day, revision]) => {
            const c = await caches.open("orbit-offline-data-v1");
            const hit = await c.match("/api/state");
            const state = hit && await hit.json();
            return state?.schedule_date === day && state.revision === revision && !!hit.headers.get("X-Orbit-Calendar");
        }""", arg=[day.isoformat(), revision])

    expect(block(item)).to_contain_text("XX100")
    before = client("state")
    snapshot(today, before["revision"])
    press(switch_range)
    expect(matrix).to_contain_text("XX100")
    press(switch_day)
    press(dates.last)
    expect(block(other)).to_contain_text("XX809")
    snapshot(tomorrow, before["revision"])
    # The initial, unqualified /state response also saves its own calendar day.
    reader.set_offline(True)
    press(dates.first)
    expect(block(item)).to_contain_text("XX100")
    press(switch_range)
    expect(matrix).to_contain_text("XX100")
    assert page.evaluate("p => cachedPaths.some(s => s.startsWith('/api/schedule/' + p))", period)
    press(switch_day)
    press(dates.last)
    expect(block(other)).to_contain_text("XX809")
    reader.set_offline(False)
    version = next(i["version"] for i in before["trip_items"] if i["id"] == item)
    own(f"trips/items/{item}", "PATCH", base_version=version, badge="XX206", start_time="17:15", end_time="19:00")
    changed = client("state")
    snapshot(tomorrow, changed["revision"])

    def stale_day(revision):
        # Simulate a previous server process whose revision happens to match.
        page.evaluate("""async state => {
            const c = await caches.open("orbit-offline-data-v1");
            await c.put("/api/state?schedule_date=" + state.schedule_date, Response.json(state));
            window.cachedPaths = [];
        }""", {**before, "revision": revision})
        reader.set_offline(True)
        press(dates.first)
        page.wait_for_function("() => cachedPaths.some(p => p.startsWith('/api/state?schedule_date='))")
        expect(missing.locator("strong")).to_be_visible()
        expect(page.locator(".schedule-date-handle:visible")).to_contain_text(today.strftime("%m-%d"))
        expect(page.locator("body")).not_to_contain_text("XX100")
        expect(block(other)).to_have_count(0)

    # The old range can also carry this revision. Its original calendar
    # fingerprint still describes the earlier ticket and times.
    page.evaluate("""async ([period, revision]) => {
        const c = await caches.open("orbit-offline-data-v1");
        const key = (await c.keys()).find(r => new URL(r.url).pathname === '/api/schedule/' + period);
        const old = await c.match(key);
        await c.put(key, Response.json({...await old.json(), revision}, {headers: old.headers}));
    }""", [period, changed["revision"]])
    stale_day(changed["revision"])
    press(switch_range)
    expect(page.get_by_role("button", name="重试" if mobile else "Retry", exact=True)).to_be_visible()
    expect(matrix).to_have_count(0)
    press(switch_day)
    reader.set_offline(False)
    expect(block(item)).to_contain_text("XX206", timeout=10000)
    expect(block(item)).to_contain_text("17:15")
    press(dates.last)
    expect(block(other)).to_contain_text("XX809")
    page.evaluate("""async pid => {
        const data = await caches.open("orbit-offline-data-v1");
        const files = await caches.open("orbit-offline-files-v1");
        await data.put('/api/trips/' + pid + '/hub', Response.json({project_id:pid}));
        await files.put('/api/trips/' + pid + '/documents/fixture/file', new Response("fixture"));
    }""", pid)
    own(f"{members}/{user}", "DELETE")
    expect(block(other)).to_have_count(0, timeout=9000)
    revoked = client("state")
    snapshot(tomorrow, revoked["revision"])
    page.wait_for_function("""async pid => {
        const data = await caches.open("orbit-offline-data-v1");
        const files = await caches.open("orbit-offline-files-v1");
        return !await data.match('/api/trips/' + pid + '/hub') &&
               !await files.match('/api/trips/' + pid + '/documents/fixture/file');
    }""", arg=pid)
    stale_day(revoked["revision"])
    if worker:
        # A delayed download completes after cleanup. The worker must not
        # serve the revoked file just because it now has a URL match.
        assert page.evaluate("""async pid => {
            const files = await caches.open("orbit-offline-files-v1");
            const path = '/api/trips/' + pid + '/documents/fixture/file';
            await files.put(path, new Response("late fixture"));
            return fetch(path).then(r => !r.ok, () => true);
        }""", pid)
        page.reload()
        expect(page.locator(".schedule-date-control:visible")).to_be_visible()
    expect(page.locator("body")).not_to_contain_text("XX809")
    expect(page.locator("body")).not_to_contain_text("XX206")
    expect(page.locator("body")).not_to_contain_text("Night journey")
    reader.set_offline(False)
    assert not errors, errors
    print(width, "worker", worker, "PASS offline day and", period, "rebook, reconnect, revoke, legacy snapshots", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844)):
            with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin:
                for case in ("live", "offline", "worker"):
                    with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                                 has_touch=width < 500, service_workers="allow" if case == "worker" else "block",
                                 reduced_motion="reduce")) as reader, closing(browser.new_context()) as writer:
                        reader.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/")
                                     and "/api/maps/" not in r.request.url else r.abort())
                        if case == "live":
                            failures.extend(exercise(reader, writer, origin, width))
                        else:
                            exercise_cached_dates(reader, writer, origin, width, case == "worker")
    assert not failures, failures
