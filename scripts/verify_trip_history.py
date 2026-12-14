"""Verify Trip overview history with a fixed clock and the isolated demo app."""

from copy import deepcopy
from datetime import datetime

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(ctx, origin):
    assert ctx.request.post(origin + "/api/auth/demo").ok
    demo = ctx.request.get(origin + "/api/state").json()
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(6000)
    mode = "ongoing"

    def itinerary(route):
        state = deepcopy(demo)
        state["travel_shield"] = None
        trip = next(p for p in state["projects"] if p["domain"] == "trip")
        trip.update(start_date="2030-04-01", end_date="2030-04-05", timezone="Asia/Tokyo")
        rows = [i for i in state["trip_items"] if i["project_id"] == trip["id"]]
        base = {i["kind"]: i for i in rows}

        def item(kind, key, day, start="", end="", **extra):
            return {**base[kind], "id": key, "day": day, "date": f"2030-04-0{day}",
                    "start": start, "end": end, "dest_tz": "Asia/Tokyo", **extra}

        state["trip_items"] = [
            item("transit", 101, 1, "09:00", "12:00", badge="HX101"),
            item("stay", 102, 1, "15:00", "11:00", end_day=3),
            item("activity", 103, 2, "10:00", "12:00"),
            item("activity", 104, 3, "06:00", "09:00"),
            item("activity", 105, 3, "09:30", "11:30"),
            item("activity", 106, 3),
            item("transit", 107, 5, "16:30", "19:00", badge="HX107"),
            base["checklist"],
        ]
        if mode == "overnight":
            # At 10:00 Tokyo it is 09:00 in Shanghai. A 09:30 arrival is still ahead.
            state["trip_items"].append(item("transit", 108, 2, "23:30", "09:30", day_offset=1,
                                            origin_tz="Asia/Tokyo", dest_tz="Asia/Shanghai"))
        if mode == "closed":
            trip["status"] = "completed"
        if mode == "undated":
            trip.update(start_date="", end_date="")
            for row in state["trip_items"]:
                row["date"] = ""
        route.fulfill(json=state)

    page.route("**/api/state*", itinerary)
    page.clock.set_fixed_time(datetime.fromisoformat("2030-04-03T10:00:00+09:00"))
    page.goto(origin + "/#trips")
    history = page.locator(".trip-history")
    overview = page.locator("#trip-overview")
    days = overview.locator(".day header")

    def entry(key):
        return overview.locator(f'[data-trip-item-id="{key}"]').first

    expect(history).to_have_attribute("aria-expanded", "false")
    expect(days.first).to_contain_text("2030-04-03")
    for key in [101, 103, 104]:
        expect(entry(key)).to_be_hidden()
    for key in [102, 105, 106, 107]:
        expect(entry(key)).to_be_visible()
    expect(overview.locator(".is-checkout")).to_be_visible()
    history.click()
    expect(days.first).to_contain_text("2030-04-01")
    expect(entry(104)).to_be_visible()
    history.click()
    expect(entry(104)).to_be_hidden()
    page.keyboard.press("Control+k")
    page.locator(".palette-in input").fill("HX101")
    page.locator(".palette-row").filter(has_text="HX101").click()
    expect(history).to_have_attribute("aria-expanded", "true")
    expect(entry(101)).to_be_in_viewport()

    mode = "overnight"
    page.reload()
    expect(entry(108)).to_be_visible()
    page.clock.set_fixed_time(datetime.fromisoformat("2030-04-03T11:00:00+09:00"))
    page.reload()
    expect(history).to_be_visible()
    expect(entry(108)).to_be_hidden()
    expect(entry(102)).to_be_hidden()
    expect(entry(105)).to_be_visible()
    mode = "closed"
    page.reload()
    expect(history).to_be_visible()
    expect(overview).to_be_hidden()
    history.click()
    expect(entry(101)).to_be_visible()
    mode = "undated"
    page.reload()
    expect(entry(101)).to_be_visible()
    expect(history).to_have_count(0)
    # Re-entering memo used to leave duplicate, inert entry cards in the DOM.
    for _ in range(3):
        page.get_by_role("tab", name="备忘").filter(visible=True).first.click()
        helper = page.locator(".entry-helper")
        expect(helper).to_have_count(1)
        helper.get_by_role("button", name="准备资料").click()
        expect(helper.locator(".entry-helper-content")).to_be_visible()
        page.get_by_role("tab", name="总览").or_(page.get_by_role("tab", name="行程与雷达")).filter(visible=True).first.click()
        expect(helper).to_have_count(0)
    assert not errors, errors


if __name__ == "__main__":
    origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as playwright:
            browser = _launch_browser(playwright)
            for width, height in [(1440, 900), (390, 844)]:
                context = browser.new_context(viewport={"width": width, "height": height},
                                              is_mobile=width < 500, has_touch=width < 500, service_workers="block")
                verify(context, origin)
                context.close()
                print(f"{width}x{height} trip history OK", flush=True)
            browser.close()
    finally:
        _stop_ephemeral_orbit(process, directory)
