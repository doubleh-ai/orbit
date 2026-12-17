"""Chrome round-trip for station and airport cards in an isolated local Orbit.

After building web/dist run .venv/bin/python scripts/verify_trip_rail.py [390,1440,430,1120].
Set ORBIT_ACCEPTANCE_DIR to retain screenshots, ORBIT_ACCEPTANCE_DIST for a local build.
"""

from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_workspace_sync import ROOT, server


SIZES = {390: 844, 1440: 900, 430: 860, 1120: 860}
STATIONS = ("上海虹桥站", "杭州东站")
LONG_NAMES = ("Shanghai Hongqiao Railway Station", "Hangzhou East Railway Station")
HOME = "Asia/Shanghai"


def local(route, origin):
    req = route.request
    if not req.url.startswith(origin + "/"):
        route.abort()
    elif urlsplit(req.url).path.endswith("/radar"):
        route.fulfill(json={"weather": [], "alerts": [], "timezone": HOME,
                            "city": {"zh": "上海", "en": "Shanghai"}, "weather_source": "estimate"})
    else:
        route.continue_()


def check_inside(parent, child, width):
    bounds = parent.bounding_box()
    box = child.bounding_box()
    assert bounds and box, (bounds, box)
    for axis, size in (("x", "width"), ("y", "height")):
        assert bounds[axis] - 1 <= box[axis], (bounds, box)
        assert box[axis] + box[size] <= bounds[axis] + bounds[size] + 1, (bounds, box)
    assert -1 <= box["x"] and box["x"] + box["width"] <= width + 1, box
    # Hidden overflow can mask clipping. Check actual text fragments as well
    # as the button/label box and ensure its centre is not under another layer.
    assert child.evaluate("""el => {
        const b = el.getBoundingClientRect();
        const hit = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
        const range = document.createRange();
        range.selectNodeContents(el);
        return el.contains(hit) && el.scrollWidth <= el.clientWidth + 1 &&
            el.scrollHeight <= el.clientHeight + 1 && [...range.getClientRects()].every(r =>
                r.left >= b.left - 1 && r.right <= b.right + 1 &&
                r.top >= b.top - 2 && r.bottom <= b.bottom + 2);
    }"""), (child.inner_text(), box)


def exercise(ctx, origin, width, lang, theme):
    mobile = width < 500
    label = f"{width}-{lang}-{theme}"
    errors = []
    ctx.route("**/*", lambda route: local(route, origin))
    res = ctx.request.post(origin + "/api/auth/register", data={
        "username": "railguest", "display_name": "Lee", "password": secrets.token_urlsafe(24),
        "locale": lang, "timezone": HOME,
    })
    assert res.ok, res.status
    headers = {"X-Orbit-CSRF": res.json()["csrf"]}

    def api(path="state", method=None, **data):
        response = ctx.request.fetch(origin + "/api/" + path, headers=headers, data=data or None,
                                     method=method or ("POST" if data else "GET"))
        assert response.ok, (path, response.status)
        return response.json()

    api("me/preferences", method="PATCH", theme=theme, skin="minimal" if theme == "dark" else "companion")
    today = api()["today"]
    day = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    pid = api("projects", name="Rail and air", domain="trip", timezone=HOME,
              start_date=today, end_date=day)["id"]

    def leg(badge, names, start, end, dest=HOME):
        return api(f"trips/{pid}/items", badge=badge, title=" → ".join(names), kind="transit",
                   date=day, start_time=start, end_time=end, origin_tz=HOME, dest_tz=dest)["id"]

    first = leg("G103", STATIONS, "09:10", "10:05")
    second = leg("D281", LONG_NAMES, "12:10", "13:15")
    flight = leg("QA906", ("上海浦东 PVG", "东京成田 NRT"), "17:10", "20:40", "Asia/Tokyo")
    page = ctx.new_page()
    page.set_default_timeout(7000)
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("response", lambda r: errors.append((r.url, r.status)) if r.status >= 400 else None)

    def press(node):
        node.tap() if mobile else node.click()

    def capture(name):
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            if mobile:
                page.wait_for_timeout(260)  # Let the touch highlight disappear.
            page.screenshot(path=Path(folder) / f"{label}-{name}.png", animations="disabled")

    def card(iid):
        return page.locator(f'article.pass[data-trip-item-id="{iid}"]')

    def center(node):
        node.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        expect(node).to_be_in_viewport(ratio=.98)

    page.goto(origin + "/#trips")
    expect(page.locator("article.pass")).to_have_count(3)
    for iid, name in ((first, "short"), (second, "long"), (flight, "flight")):
        panel = card(iid)
        center(panel)
        capture(name)
        print(label, name, panel.locator(".pass-end strong").all_text_contents(), flush=True)
    # Edit the long-name train. Follow the saved receipt to the actual schedule
    # and navigate back without losing the passenger's new seat or time.
    updated = card(second)
    dialog = page.get_by_role("dialog")
    center(updated)
    press(updated.locator(".pass-actions button:not(.trip-del-btn)"))
    form = dialog.locator(".trip-transit-edit")
    expect(form).to_be_visible()
    editor = form.inner_text()
    route = form.locator("textarea.trip-rail-route")
    expect(route).to_have_value(" → ".join(LONG_NAMES))
    route.fill(" →\n".join(LONG_NAMES))
    expect(route).to_have_value(" → ".join(LONG_NAMES))
    assert route.evaluate("el => el.scrollHeight <= el.clientHeight + 1")
    capture("editor")
    form.locator('input[type="time"]').first.fill("12:15")
    seat = "车厢 05 · 8A" if lang == "zh" else "Coach 05 · 8A"
    form.locator('.trip-edit-fields input').last.fill(seat)
    save = form.locator('button[type="submit"]')
    expect(save).to_be_in_viewport(ratio=1)
    with page.expect_response(f"{origin}/api/trips/items/{second}") as saved:
        press(save)
    assert saved.value.ok, saved.value.status
    assert saved.value.json()["calendar_target"] == {"day": day, "block_id": -second}
    expect(dialog).to_be_hidden()
    expect(updated).to_contain_text(seat)
    press(updated.locator(".trip-change-calendar"))
    expect(page.locator(".schedule-date-handle:visible")).to_have_text(day)
    block = page.locator(f'.blk[data-block-id="-{second}"] .blk-title-button')
    expect(block).to_be_focused()
    expect(block).to_contain_text("D281")
    expect(block).to_be_in_viewport(ratio=.95)
    capture("schedule")
    press(block)
    expect(dialog).to_contain_text(" → ".join(LONG_NAMES))
    for clock in ("12:15", "13:15"):
        expect(dialog.locator(".route-details")).to_contain_text(clock)
    capture("detail")
    press(dialog.get_by_role("button", name="在出行舱查看" if lang == "zh" else "Open in Trips"))
    expect(updated).to_be_focused()
    page.reload()
    expect(updated).to_contain_text(seat)
    expect(updated.locator(".pass-end .big")).to_have_text(["12:15", "13:15"])
    snapshot = api("state?schedule_date=" + day)
    blocks = [b for b in snapshot["schedule"] if b.get("trip_item_id") == second]
    assert [(b["start"], b["end"]) for b in blocks] == [("12:15", "13:15")]
    assert not errors, errors
    print(label, "edit, save, calendar jump, return and reload OK", flush=True)

    items = {i["id"]: i for i in snapshot["trip_items"] if i["project_id"] == pid}
    assert len(items) == 3
    assert items[flight].get("transport_mode") != "rail"
    expect(card(flight).locator(".pass-end strong")).to_have_text(["PVG", "NRT"])
    expect(card(flight).locator(".route .lucide-train-front")).to_have_count(0)
    for iid, names in ((first, STATIONS), (second, LONG_NAMES)):
        panel = card(iid)
        row = page.locator(f'li[data-trip-item-id="{iid}"]')
        center(panel)
        item = items[iid]
        for child in panel.locator('.pass-end strong, .pass-mid .badge, .pass-actions button').all():
            check_inside(panel, child, width)
        center(row)
        check_inside(row, row.locator(".day-row-head strong"), width)
        capture("day-" + item["badge"])
        for selector in (".pass-end .big", ".pass-end time"):
            positions = panel.locator(selector).evaluate_all("items => items.map(el => el.getBoundingClientRect().top)")
            assert len(positions) == 2 and abs(positions[0] - positions[1]) <= 1, (label, selector, positions)
        observed = panel.locator(".pass-end strong").all_text_contents()
        assert observed == list(names), (label, item["badge"], observed)
        assert item.get("transport_mode") == "rail"
        assert not item.get("origin_code") and not item.get("dest_code")
        expect(panel.locator(".route svg")).to_have_count(1)
        expect(panel.locator(".route svg.lucide-train-front")).to_be_visible()
        expect(row.locator(".day-row-head strong")).to_have_text(" → ".join(names))
        for surface in (panel, row):
            for airport in ("SHA", "HGH"):
                expect(surface).not_to_contain_text(airport)
            assert surface.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
    assert ("车次" if lang == "zh" else "Train") in editor, editor
    assert ("航班" if lang == "zh" else "Flight") not in editor, editor
    assert not errors, errors
    print(label, "rail stations, icons, edit labels and flight control OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as chrome:
        for size in map(int, (sys.argv[1] if len(sys.argv) > 1 else "390,1440,430,1120").split(",")):
            language = "zh" if size in (390, 1440) else "en"
            tone = "light" if size in (390, 1120) else "dark"
            with TemporaryDirectory() as tmp, server(dist, Path(tmp)) as base, closing(chrome.new_context(
                viewport={"width": size, "height": SIZES[size]}, locale="zh-CN" if language == "zh" else "en-US",
                is_mobile=size < 500, has_touch=size < 500, service_workers="block", reduced_motion="reduce",
            )) as context:
                try:
                    exercise(context, base, size, language, tone)
                except AssertionError as exc:
                    failures.append((size, exc))
                    print(size, "failed", exc, flush=True)
    assert not failures, failures
