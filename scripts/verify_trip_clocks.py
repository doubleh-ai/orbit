"""Verify the two local clocks of each leg in a disposable Orbit.

Run .venv/bin/python scripts/verify_trip_clocks.py. To use a private build and
save screen captures, set ORBIT_ACCEPTANCE_DIST and ORBIT_ACCEPTANCE_DIR.
"""
import os
import secrets
import sqlite3
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import seed

HOME, TOKYO = "Asia/Shanghai", "Asia/Tokyo"


def prepare(client, origin, database, width, lang, skin, theme):
    result = client.post(origin + "/api/auth/register", data={
        "username": f"clock{width}{lang}", "password": secrets.token_urlsafe(24), "locale": lang, "timezone": HOME,
    })
    assert result.ok, result.status
    uid = result.json()["user"]["id"]
    saved = client.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": result.json()["csrf"]},
                         data={"theme": theme, "skin": skin})
    assert saved.ok, saved.status
    today = date.fromisoformat(client.get(origin + "/api/state").json()["today"])
    days = [(today + timedelta(days=n)).isoformat() for n in range(1, 6)]
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        pid = seed.add_project(db, uid, "clock", "跨时区出行", "Across time zones", "", "", "", domain="trip",
                               tz=TOKYO, start=days[0], end=days[-1], dest_zh="大阪", dest_en="Osaka")
        first = seed.add_trip_item(db, pid, "transit", "上海浦东 PVG → 大阪关西 KIX", "Shanghai PVG → Osaka KIX",
                                   badge="XX101", start="09:15", end="12:50", origin_tz=HOME, dest_tz=TOKYO)
        night = seed.add_trip_item(db, pid, "transit", "成田 NRT → 浦东 PVG", "Narita NRT → Pudong PVG",
                                   badge="XX102", day=2, start="23:35", end="01:10", offset=1, origin_tz=TOKYO, dest_tz=HOME)
        west = seed.add_trip_item(db, pid, "transit", "关西 KIX → 檀香山 HNL", "Kansai KIX → Honolulu HNL",
                                  badge="XX103", day=4, start="00:30", end="13:30", offset=-1,
                                  origin_tz=TOKYO, dest_tz="Pacific/Honolulu")
        coach = seed.add_trip_item(db, pid, "transit", "接驳车", "Shuttle", day=5, start="12:00", end="13:00", dest_tz=TOKYO)
    return days, first, night, west, coach


def verify(ctx, origin, database, width, lang, skin, theme):
    days, first, night, west, coach = prepare(ctx.request, origin, database, width, lang, skin, theme)
    folder = Path(os.environ["ORBIT_ACCEPTANCE_DIR"]) if os.environ.get("ORBIT_ACCEPTANCE_DIR") else None
    errors, writes = [], []

    def local(route):
        request = route.request
        path = urlsplit(request.url).path
        if not request.url.startswith(origin + "/") or path.startswith("/api/maps/") or path.endswith("/radar"):
            return route.abort()
        if path.startswith("/api/trips") and request.method != "GET":
            writes.append(request.method)
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
            asset = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(Path(dist).resolve())
            return route.fulfill(path=asset)
        route.continue_()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(6000)

    def capture(name):
        if folder:
            folder.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(folder / f"{width}-{lang}-{name}.png"), animations="disabled")

    def row(item):
        return page.locator(f'li[data-trip-item-id="{item}"]')

    def ticket(item):
        return page.locator(f'article.pass[data-trip-item-id="{item}"]')

    def check(item, start, end, zone1, zone2, depart, arrival, delta=""):
        line = row(item)
        clocks = line.locator(".trip-day-end")
        expect(clocks).to_have_count(2)
        for i, (clock, zone, day) in enumerate(((start, zone1, depart), (end, zone2, arrival))):
            board = ticket(item).locator(".pass-end").nth(i)
            for part in (clocks.nth(i), board):
                expect(part).to_contain_text(clock)
                expect(part).to_contain_text(zone)
            expect(board.locator("time")).to_have_attribute("datetime", day)
        if delta:
            expect(clocks.last.locator("sup")).to_have_text(delta)
            expect(clocks.last.locator("time")).to_have_attribute("datetime", arrival)
        assert line.evaluate("""el => {
            const box = sel => el.querySelector(sel).getBoundingClientRect();
            const time = box('.when'), actions = box('.day-item-acts'), title = box('.day-row-main');
            return el.scrollWidth <= el.clientWidth + 1 && time.right <= actions.left + 1
                && (innerWidth > 430 || (title.width >= el.clientWidth - 2 && time.bottom <= title.top + 1));
        }"""), (width, line.inner_text())

    page.goto(origin + "/#trips")
    upcoming = page.locator(".trip-next-stop")
    try:
        expect(upcoming.locator(".small")).to_contain_text(f"PVG {days[0]} 09:15 UTC+8")
        expect(page.locator(".trip-grid .sec-hd")).to_contain_text(["出发日" if lang == "zh" else "departure date"])
        capture("upcoming")
        check(first, "09:15", "12:50", "UTC+8", "UTC+9", days[0], days[0])
        check(night, "23:35", "01:10", "UTC+9", "UTC+8", days[1], days[2], "+1d")
        check(west, "00:30", "13:30", "UTC+9", "UTC-10", days[3], days[2], "-1d")
        unknown = row(coach).locator(".trip-day-end").first
        expect(unknown).not_to_contain_text("UTC")
        hint = "时区待定" if lang == "zh" else "Zone unknown"
        expect(unknown.locator("small")).to_have_text(hint)
        expect(ticket(coach).locator(".pass-end").first).to_contain_text(hint)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        upcoming.click()
        expect(ticket(first)).to_be_in_viewport()
        row(night).evaluate("el=>el.scrollIntoView({block:'center'})")
        capture("clocks")
        # During the first leg, show the next departure without retiring today's flight.
        page.clock.set_fixed_time(days[0] + "T02:00:00Z")
        page.reload()
        expect(upcoming.locator(".small")).to_contain_text(f"NRT {days[1]} 23:35 UTC+9")
        expect(row(first)).to_be_visible()
        # Both cities have passed midnight, but the overnight trip is still in progress.
        page.clock.set_fixed_time(days[1] + "T16:20:00Z")
        page.reload()
        expect(upcoming.locator(".small")).to_contain_text(f"KIX {days[3]} 00:30 UTC+9")
        expect(row(night)).to_be_visible()
        expect(row(first)).not_to_be_visible()
        page.clock.set_fixed_time(days[3] + "T02:00:00Z")
        page.reload()
        expect(upcoming.locator(".small")).to_contain_text(days[4] + " 12:00")
        expect(upcoming.locator(".small")).to_contain_text(hint)
        expect(upcoming.locator(".small")).not_to_contain_text("UTC")
        expect(upcoming.locator(".small")).not_to_contain_text(TOKYO)
        assert not errors and not writes, (errors, writes)
        print(width, lang, skin, theme, "PASS two clocks, overnight, date line, in-flight next stop, unknown zone", flush=True)
    except Exception:
        capture("failed")
        raise


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height, lang, skin, theme in (
                (390, 844, "zh", "minimal", "light"), (1440, 900, "zh", "companion", "light"),
                (430, 860, "en", "companion", "dark"), (1120, 860, "en", "minimal", "dark"),
            ):
                with closing(browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                            is_mobile=width < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                    verify(ctx, origin, Path(directory.name) / "orbit.db", width, lang, skin, theme)
    finally:
        _stop_ephemeral_orbit(process, directory)


if __name__ == "__main__":
    main()
