"""Check Trips navigation, safe areas and editing in an isolated local Orbit.

Set ORBIT_ACCEPTANCE_DIST for a private Vite build, ORBIT_ACCEPTANCE_DIR for
evidence, then run .venv/bin/python scripts/verify_trip_dock.py.
"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_trip_clocks import prepare


def verify(ctx, origin, db, width, height, lang, skin, solo):
    if solo:
        prepare(ctx.request, origin, db, width, lang, skin, "dark")
    else:
        auth = ctx.request.post(origin + "/api/auth/demo")
        assert auth.ok
        settings = ctx.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": auth.json()["csrf"]},
            data={"locale": lang, "theme": "dark" if lang == "en" else "light", "skin": skin})
        assert settings.ok
        data = ctx.request.get(origin + "/api/state").json()
        items = data["trip_items"]
        check = next(i for i in items if i["kind"] == "checklist" and i["packing_scope"] == "personal")
        stop = next(i for i in items if i["kind"] == "activity" and i["day"] == 2)
        # Make a real filter change, not just a change in the selection indicator.
        with closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)) as conn, conn:
            conn.execute("UPDATE trip_items SET travelers_json=? WHERE id=?", ('["lin"]', stop["id"]))

    def local(route):
        url = route.request.url
        path = urlsplit(url).path
        if not url.startswith(origin + "/") or path.startswith("/api/maps/") or path.endswith("/radar"):
            return route.abort()
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
            asset = (Path(dist) / (path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(Path(dist).resolve())
            return route.fulfill(path=asset)
        route.continue_()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    label = f"{width}-{lang}-{skin}" + ("-solo" if solo else "")

    def capture(name):
        if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(directory).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(directory) / f"{label}-{name}.png", animations="disabled")

    def exposed(element):
        expect(element).to_be_visible()
        assert element.evaluate("""el => {
          const rect = el.getBoundingClientRect();
          const node = document.elementFromPoint(rect.x + rect.width / 2, rect.y + rect.height / 2);
          const screen = window.visualViewport;
          return rect.top >= -1 && rect.bottom <= screen.height + screen.offsetTop + 1 && el.contains(node);
        }"""), (label, element.bounding_box())

    def inside(element):
        exposed(element)
        expect(element).to_be_in_viewport(ratio=0.99)

    page.goto(origin + "/#trips")
    sections = page.locator(".trip-phone-sections:visible, .trip-desktop-sections:visible")
    sections.wait_for()
    if width == 390 or width > height:
        page.add_style_tag(content="html:root {--safe-bottom: 34px; --safe-right: 8px}")
    tabs = sections.get_by_role("tab")
    scroller = page.locator(".main-scroll")
    tracks = page.locator(".trip-phone-track:visible")
    deck = page.locator(".trip-phone-nav:visible,.trip-desktop-nav:visible")
    stage = page.locator(".trips-stage")

    def geometry():
        page.wait_for_function("""() => {
            const box = sel => document.querySelector(sel)?.getBoundingClientRect();
            const footer = box('.trip-phone-nav') || box('.trip-desktop-nav');
            const main = box('.main-scroll');
            return footer && main.bottom <= footer.top + 1 && main.bottom > footer.top - 12;
        }""")
        assert stage.evaluate("el=>el.scrollWidth <= el.clientWidth + 1")
        exposed(page.locator(".perch-stage"))
        for tab in tabs.all():
            exposed(tab)
        if width < 640:
            assert deck.bounding_box()["y"] + deck.bounding_box()["height"] <= page.locator(".bottom-dock").bounding_box()["y"] + 1

    def change(index, name):
        tabs.nth(index).click()
        expect(stage).to_have_attribute("data-subtab", name)
        geometry()

    try:
        geometry()
        capture("overview")
        if solo:
            assert deck.bounding_box()["height"] <= 56
            sections.locator(".trip-phone-add").click()
            expect(page.get_by_role("dialog")).to_be_visible()
            page.keyboard.press("Escape")
            expect(page.get_by_role("dialog")).not_to_be_visible()
            assert not errors
            print(label, "PASS one-row companion entry", flush=True)
            return
        if width > height:
            assert deck.bounding_box()["height"] <= 56
        y = sections.bounding_box()["y"]
        expect(tracks).to_have_count(3)
        row = page.locator(f'li[data-trip-item-id="{stop["id"]}"]')
        expect(row).to_be_visible()
        mine = tracks.nth(1)
        mine.click()
        expect(row).not_to_be_visible()
        change(2, "memo")
        expect(tracks).to_have_count(0)
        change(0, "overview")
        expect(mine).to_have_attribute("aria-pressed", "true")
        tracks.first.click()
        expect(row).to_be_visible()
        field = page.locator(".day input[name=title]").last
        field.evaluate("el=>el.scrollIntoView({block:'end'})")
        field.focus()
        page.keyboard.type("Kyoto")
        inside(field)
        capture("editing")
        if width < height:
            # Simulate a software keyboard: the layout viewport remains unchanged.
            page.evaluate("""() => {
              const vv = visualViewport;
              Object.defineProperty(vv, 'height', { configurable: true, value: 406 });
              vv.dispatchEvent(new Event('resize'));
            }""")
            inside(field)
            expect(field).to_have_value("Kyoto")
            page.evaluate("""() => {delete visualViewport.height; visualViewport.dispatchEvent(new Event('resize'))}""")
            geometry()
        change(3, "map")
        inside(page.locator(".map-filter-groups"))
        capture("map")
        scroller.evaluate("el=>el.scrollTop=el.scrollHeight")
        change(4, "ledger")
        inside(page.locator(".trip-expense-toolbar"))
        assert abs(sections.bounding_box()["y"] - y) <= 1
        change(0, "overview")
        inside(page.locator(".trip-journey-title"))
        mine.click()
        page.locator(".trip-packing-toolbar button").nth(1).click()
        page.evaluate("""id => window.dispatchEvent(new CustomEvent("orbit:focus-trip-address",{detail:id}))""", stop["id"])
        target = page.locator(f'[data-route-item-id="{stop["id"]}"]')
        expect(target).to_be_focused()
        inside(target)
        expect(tracks.first).to_have_attribute("aria-pressed", "true")
        capture("address")
        page.evaluate("""id=>{sessionStorage.setItem("orbit.focus_trip_id",id);window.dispatchEvent(new Event("orbit:focus-trip"))}""",
                      str(stop["project_id"]))
        inside(page.locator(".trip-journey-title"))
        selected = page.locator(f'.trip-packing-row[data-trip-item-id="{check["id"]}"]')
        page.locator(".trip-packing-toolbar button").nth(1).click()
        expect(selected).not_to_be_visible()
        # Search must reveal even a filtered-out list item without session storage.
        page.evaluate("""() => Object.defineProperty(window, 'sessionStorage', {
          configurable: true, get() { throw new DOMException('Blocked', 'SecurityError'); }
        }) && true""")
        page.locator(".cmd-btn").click()
        query = check["title"][lang]
        page.locator(".palette-in input").fill(query)
        page.locator(".palette-row").filter(has_text=query).first.click()
        expect(selected).to_be_focused()
        inside(selected)
        capture("checklist")
        # Cross-cabin jump to an already landed flight must reopen its date.
        change(4, "ledger")
        page.locator('[data-cabin="triage"]:visible').first.click()
        expect(stage).to_have_count(0)
        leg = next(i for i in items if i["kind"] == "transit")
        page.clock.set_fixed_time(leg["date"] + "T05:00:00Z")
        page.locator(".cmd-btn").click()
        page.locator(".palette-in input").fill(leg["badge"])
        page.locator(".palette-row").filter(has_text=leg["title"][lang]).first.click()
        ticket = page.locator(f'article.pass[data-trip-item-id="{leg["id"]}"]')
        expect(ticket).to_be_focused()
        geometry()
        inside(ticket)
        expect(page.locator(".trip-history")).to_have_attribute("aria-expanded", "true")
        capture("flight")
        page.locator(".trip-journey-now .trip-journey-actions button").nth(1).click()
        expect(stage).to_have_attribute("data-subtab", "map")
        inside(page.locator(".map-filter-groups"))
        route = ctx.request.get(origin + f"/api/trips/{stop['project_id']}/route-map?location_schema=2").json()
        day = sum(leg["distance_km"] for leg in route["legs"] if leg["day"] == 1)
        assert route["warnings"] and all(w["day"] != 1 for w in route["warnings"])
        card = page.locator("section.card").filter(has=page.locator(".map-filter-groups"))
        expect(card.locator(".notice.warn")).to_have_count(0)
        expect(card.locator(".grow > small").first).to_contain_text(f"{round(day, 1):g} km")
        capture("quick-map")
        assert not errors, errors
        print(label, "PASS safe area, editing, tabs, filters, address, project, checklist", flush=True)
    except Exception:
        capture("failure")
        raise


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height, device, lang, skin, solo in (
                (390, 844, "iPhone 13", "zh", "minimal", False),
                (430, 860, "Pixel 7", "en", "companion", False),
                (430, 860, "", "zh", "companion", False),
                (844, 390, "iPhone 13 landscape", "zh", "companion", False),
                (390, 844, "iPhone 13", "en", "companion", True),
                (430, 860, "", "en", "minimal", True),
            ):
                opts = {**(pw.devices[device] if device else {}), "viewport": {"width": width, "height": height},
                        "has_touch": True, "is_mobile": True, "locale": "zh-CN" if lang == "zh" else "en-US",
                        "device_scale_factor": 1, "service_workers": "block", "reduced_motion": "reduce"}
                with closing(browser.new_context(**opts)) as ctx:
                    verify(ctx, origin, Path(directory.name) / "orbit.db", width, height, lang, skin, solo)
    finally:
        _stop_ephemeral_orbit(process, directory)


if __name__ == "__main__":
    main()
