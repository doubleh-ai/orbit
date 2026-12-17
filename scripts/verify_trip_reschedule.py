"""Exercise a flight change from Trips in a disposable Orbit, without a flight provider.

Build web/dist first. Set ORBIT_ACCEPTANCE_DIR for the evidence, then run
.venv/bin/python scripts/verify_trip_reschedule.py.
"""

import json
import os
import secrets
import sqlite3
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import seed

HOME, TOKYO = "Asia/Shanghai", "Asia/Tokyo"
ORIGINAL = {"zh": "大阪关西 KIX → 杭州萧山 HGH", "en": "Osaka KIX → Hangzhou HGH"}
REBOOKED = {"zh": "东京成田 NRT → 上海浦东 PVG", "en": "Tokyo NRT → Shanghai PVG"}
SEAT = {"zh": "座位 16A", "en": "Seat 16A"}


def prepare(client, origin, database, width, lang, skin, theme):
    username = f"flight{width}{lang}"
    result = client.post(origin + "/api/auth/register", data={
        "username": username, "password": secrets.token_urlsafe(24), "locale": lang, "timezone": HOME,
    })
    assert result.ok, result.status
    uid = result.json()["user"]["id"]
    saved = client.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": result.json()["csrf"]},
                         data={"theme": theme, "skin": skin})
    assert saved.ok, saved.status
    today = date.fromisoformat(client.get(origin + "/api/state").json()["today"])
    days = [(today + timedelta(days=n)).isoformat() for n in range(1, 5)]
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        pid = seed.add_project(db, uid, "flight", "日本出行", "Japan trip", "", "", "", domain="trip",
                               tz=TOKYO, start=days[0], end=days[-1], dest_zh="日本", dest_en="Japan")
        # Put the changed flight below the fold so a link to the trip alone
        # cannot pass as a deep link to the correct booking.
        for code, title, dep, arr in [("XX101", "CTS → HND", "07:00", "09:00"),
                                      ("XX102", "HND → KIX", "14:00", "15:15")]:
            seed.add_trip_item(db, pid, "transit", title, title, badge=code, start=dep, end=arr,
                               origin_tz=TOKYO, dest_tz=TOKYO, travelers_json=json.dumps([username]))
        item = seed.add_trip_item(db, pid, "transit", ORIGINAL["zh"], ORIGINAL["en"], day=2,
                                  badge="XX103", start="10:15", end="12:50", origin_tz=TOKYO, dest_tz=HOME,
                                  travelers_json=json.dumps([username]), mz=SEAT["zh"], me=SEAT["en"])
    return days, item


def verify(ctx, origin, database, width, lang, skin, theme):
    days, item = prepare(ctx.request, origin, database, width, lang, skin, theme)
    label = f"{width}-{lang}-{skin}-{theme}"
    folder = Path(os.environ["ORBIT_ACCEPTANCE_DIR"]) / label if os.environ.get("ORBIT_ACCEPTANCE_DIR") else None
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
    errors, writes, notes = [], [], {}
    url = f"{origin}/api/trips/items/{item}"
    seat = "座位 18B" if lang == "zh" else "Seat 18B"
    page = ctx.new_page()
    page.set_default_timeout(7000)
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("request", lambda req: writes.append((req.method, req.url))
            if req.method in ("POST", "PATCH", "PUT", "DELETE") and "/api/trips/" in req.url else None)
    page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/")
               and "/api/maps/" not in r.request.url else r.abort())

    ticket = page.locator(f'article.pass[data-trip-item-id="{item}"]')
    row = page.locator(f'li[data-trip-item-id="{item}"]')
    modal = page.get_by_role("dialog")
    edit = ticket.locator(".pass-actions button:not(.trip-del-btn):not(.trip-change-calendar)")
    dates = modal.locator('.trip-transit-edit input[type="date"]')
    times = modal.locator('.trip-transit-edit input[type="time"]')
    zones = modal.locator(".trip-transit-edit .select-label")
    warning = modal.locator('.trip-transit-feedback[role="alert"]')
    submit = modal.locator('button[type="submit"]')

    def capture(name):
        if folder:
            page.screenshot(path=str(folder / f"{name}.png"), animations="disabled")

    def state(day=days[2]):
        response = ctx.request.get(origin + "/api/state?schedule_date=" + day)
        assert response.ok, response.status
        return response.json()

    def booking():
        current, = [i for i in state()["trip_items"] if i["id"] == item]
        return current

    def linked(day):
        return [b for b in state(day)["schedule"] if b.get("trip_item_id") == item]

    def set_times(start, end):
        expect(times).to_have_count(2)
        times.first.fill(start)
        times.last.fill(end)

    def save(previous, count, first_day):
        expect(submit).to_be_enabled()
        assert modal.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), "Flight form overflows"
        with page.expect_response(url) as result:
            submit.click()
        response = result.value
        assert response.ok, (response.status, response.text())
        assert response.request.post_data_json["base_version"] == previous["version"]
        assert response.json()["calendar_target"] == {"day": first_day, "block_id": -item}
        expect(modal).to_be_hidden()
        expect(ticket).to_be_in_viewport(ratio=0.95)
        updated = booking()
        assert updated["version"] != previous["version"]
        assert updated["travelers"] == previous["travelers"]
        assert writes == [("PATCH", url)] * count, writes
        return updated

    def check_flight(start, end, arrival, duration, segments):
        current = booking()
        assert (current["badge"], current["date"], current["start"], current["end"],
                current["origin_tz"], current["dest_tz"], current["duration_min"]) == (
                    "XX203", days[2], start, end, TOKYO, HOME, duration), current
        expect(ticket.locator(".pass-end strong")).to_have_text(["NRT", "PVG"])
        expect(ticket.locator(".pass-end time")).to_have_text([days[2], arrival])
        for timespan in (ticket.locator(".pass-end.right"), row.locator(".when")):
            if arrival == days[3]:
                expect(timespan).to_contain_text("+1d")
            else:
                expect(timespan).not_to_contain_text("+1d")
        for surface in (ticket, row):
            for text in ("XX203", REBOOKED[lang], seat, start, end):
                expect(surface).to_contain_text(text)
        # The same item produces one segment per Shanghai day, no old or duplicate blocks.
        blocks = [block for d in days for block in linked(d)]
        assert [(b["date"], b["start"], b["end"]) for b in blocks] == segments, blocks
        for block in blocks:
            assert block["id"] == -item and block["badge"] == "XX203"
            assert REBOOKED[lang] in block["title"][lang]
            assert block["transit"] == {"departure": f"{days[2]}T{start}+09:00",
                                        "arrival": f"{arrival}T{end}+08:00"}
        notes[start] = {"ticket": ticket.inner_text(), "list": row.inner_text(), "segments": segments}
        return current

    def roundtrip(name, first_day, start, end):
        count = len(writes)
        calendar = ticket.locator(".trip-change-calendar")
        expect(calendar).to_be_in_viewport(ratio=0.98)
        calendar.click()
        expect(page.locator(".schedule-date-handle:visible")).to_have_text(first_day)
        block = page.locator(f'.blk[data-block-id="-{item}"]')
        title = block.locator(".blk-title-button")
        expect(title).to_be_focused()
        expect(block).to_be_in_viewport(ratio=0.95)
        capture(name + "-calendar")
        title.click()
        details = modal.locator(".route-details")
        expect(modal).to_contain_text("XX203")
        expect(modal).to_contain_text(REBOOKED[lang])
        for value in (start, end):
            expect(details).to_contain_text(value)
        notes[name] = modal.inner_text()
        capture(name + "-details")
        modal.get_by_role("button", name="在出行舱查看" if lang == "zh" else "Open in Trips").click()
        expect(ticket).to_be_in_viewport(ratio=0.95)
        capture(name + "-return")
        assert len(writes) == count, writes

    try:
        page.goto(origin + "/#trips")
        expect(ticket).to_contain_text("XX103")
        expect(page.locator("html")).to_have_attribute("data-skin", skin)
        original = booking()
        assert original["title"] == ORIGINAL and original["meta"] == SEAT
        assert len(linked(days[1])) == 1 and not linked(days[2])
        ticket.scroll_into_view_if_needed()
        capture("01-original")

        # Editing the local times must not overwrite the other language's title or note.
        edit.click()
        expect(dates).to_have_count(2)
        expect(dates.first).to_have_value(days[1])
        expect(dates.last).to_have_value(days[1])
        set_times("11:00", "13:40")
        capture("02-time-only")
        interim = save(original, 1, days[1])
        assert interim["title"] == ORIGINAL and interim["meta"] == SEAT, interim
        assert (interim["start"], interim["end"]) == ("11:00", "13:40")
        expect(row).to_contain_text("11:00")

        # Start from the daily list, well below the boarding pass. A successful
        # edit must place the updated ticket in view without a manual scroll.
        row.locator(".day-item-acts button:not(.trip-del-btn)").click()
        modal.locator('input[maxlength="24"]').fill("XX203")
        dates.first.fill(days[2])
        expect(dates.last).to_have_value(days[2])
        modal.locator('input[maxlength="120"]').fill(REBOOKED[lang])
        set_times("15:00", "17:30")
        modal.locator('input[maxlength="160"]').fill(seat)
        capture("03-updated-form")
        revised = save(interim, 2, days[2])
        daytime = ("15:00", "17:30", days[2], 210, [(days[2], "14:00", "17:30")])
        check_flight(*daytime)
        capture("04-just-saved")
        roundtrip("05-day", days[2], days[2] + " 14:00", days[2] + " 17:30")
        page.reload()
        assert check_flight(*daytime) == revised
        row.scroll_into_view_if_needed()
        capture("06-refreshed-list")
        edit.click()
        expect(dates.first).to_have_value(days[2])
        expect(dates.last).to_have_value(days[2])
        expect(times.first).to_have_value("15:00")
        expect(times.last).to_have_value("17:30")
        expect(zones).to_have_count(2)
        expect(zones.first).to_contain_text("UTC+9")
        expect(zones.last).to_contain_text("UTC+8")
        assert zones.evaluate_all("els => els.every(el => el.scrollWidth <= el.clientWidth + 1)")
        capture("07-reopen")
        # 14:45 in Shanghai is after 15:00 in Tokyo. Switch the destination
        # to Tokyo to make that same pair invalid, then discard both edits.
        set_times("15:00", "14:45")
        expect(submit).to_be_enabled()
        zones.last.click()
        page.get_by_role("option", name="东京" if lang == "zh" else "Tokyo").click()
        expect(warning).to_be_visible()
        expect(submit).to_be_disabled()
        page.keyboard.press("Escape")
        expect(modal).to_be_hidden()
        assert booking() == revised and len(writes) == 2

        # Leaving both local dates on the same day would result in -1,285 minutes.
        # Require an explicit user correction, then verify the two home-time segments.
        edit.click()
        set_times("23:35", "01:10")
        expect(warning).to_be_visible()
        expect(submit).to_be_disabled()
        expect(dates.last).to_have_value(days[2])
        assert len(writes) == 2 and booking() == revised
        capture("08-overnight-warning")
        modal.locator(".trip-arrive-next").click()
        expect(warning).to_be_hidden()
        expect(dates.last).to_have_value(days[3])
        capture("09-overnight-corrected")
        night = save(revised, 3, days[2])
        overnight = ("23:35", "01:10", days[3], 155,
                     [(days[2], "22:35", "24:00"), (days[3], "00:00", "01:10")])
        check_flight(*overnight)
        capture("10-overnight")
        roundtrip("11-night", days[2], days[2] + " 22:35", days[3] + " 01:10")
        page.reload()
        assert check_flight(*overnight) == night
        row.scroll_into_view_if_needed()
        capture("12-overnight-list")

        # Midnight in Tokyo can still be the previous date in the home calendar.
        edit.click()
        expect(dates.last).to_have_value(days[3])
        dates.last.fill(days[2])
        set_times("00:35", "03:05")
        early = save(night, 4, days[1])
        midnight = ("00:35", "03:05", days[2], 210,
                    [(days[1], "23:35", "24:00"), (days[2], "00:00", "03:05")])
        check_flight(*midnight)
        roundtrip("13-early", days[1], days[1] + " 23:35", days[2] + " 03:05")
        page.reload()
        assert check_flight(*midnight) == early
        assert writes == [("PATCH", url)] * 4 and not errors, (writes, errors)
        print(label, "PASS: time only, rebook, cancel, overnight, previous calendar day, round trips", flush=True)
    except Exception:
        capture("failed")
        raise
    finally:
        if folder:
            notes.update(errors=errors, write_count=len(writes))
            (folder / "report.json").write_text(json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    clean.update(PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0")
    with patch.dict(os.environ, clean, clear=True):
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
