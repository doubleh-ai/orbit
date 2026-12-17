"""Check Shanghai/Tokyo flight times in a temporary Orbit demo using local Chrome.

Build web/dist first. Set ORBIT_ACCEPTANCE_DIR for screenshots, then run
.venv/bin/python scripts/verify_calendar_zones.py.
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
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import seed

TOKYO = "Asia/Tokyo"
SHANGHAI = "Asia/Shanghai"


def capture(page, name):
    if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
        path = Path(folder) / f"{page.viewport_size['width']}-{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), animations="disabled")


def itinerary(client, origin, database):
    user = "zonecheck"
    result = client.post(origin + "/api/auth/register", data={
        "username": user, "password": secrets.token_urlsafe(24), "locale": "zh", "timezone": SHANGHAI,
    })
    assert result.ok, result.status
    uid = result.json()["user"]["id"]
    today = date.fromisoformat(client.get(origin + "/api/state").json()["today"])
    arrival = today + timedelta(days=2)
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("UPDATE users SET secondary_timezone=? WHERE id=?", (TOKYO, uid))
        pid = seed.add_project(db, uid, "zone-test", "跨日航班核对", "Calendar check", "", "", "",
                               domain="trip", tz=TOKYO, start=today.isoformat(), end=arrival.isoformat())
        for code, day, start, end, offset, dest, title in (
            ("MM578", 1, "15:35", "17:25", 0, TOKYO, "札幌新千岁 CTS → 东京成田 NRT"),
            ("CA146", 1, "20:10", "23:20", 0, SHANGHAI, "东京成田 NRT → 杭州萧山 HGH"),
            ("QA123", 2, "22:50", "03:10", 1, SHANGHAI, "东京成田 NRT → 上海浦东 PVG"),
        ):
            seed.add_trip_item(db, pid, "transit", title, title, day=day, start=start, end=end, badge=code,
                               origin_tz=TOKYO, dest_tz=dest, offset=offset, who=user, travelers_json=json.dumps([user]))
    return today


def check_date_drag(page, view):
    page.locator(".main-scroll:visible").first.evaluate("el => el.scrollTop = 0")
    handle = page.locator(".schedule-date-handle:visible")
    preview = page.locator(".schedule-date-preview")
    handle.hover()
    original = handle.inner_text()
    button = handle.bounding_box()
    page.mouse.down()
    try:
        expect(preview).to_be_visible()
        start = preview.inner_text()
        page.mouse.move(button["x"] + button["width"] / 2 + 72, button["y"] + button["height"] / 2)
        expect(preview).not_to_have_text(start)
        assert preview.evaluate("""el => {
            const r = el.getBoundingClientRect();
            const label = el.querySelector('strong').getBoundingClientRect();
            const clip = document.querySelector('.main-scroll').getBoundingClientRect();
            const btn = el.nextElementSibling.getBoundingClientRect();
            return r.top >= clip.top && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth
                && label.left >= r.left && label.right <= r.right && label.top >= r.top && label.bottom <= r.bottom
                && (innerWidth < 640 ? r.bottom <= btn.top : r.top >= btn.top && r.bottom <= btn.bottom);
        }"""), f"clipped date preview in {view}"
        capture(page, f"{view}-drag")
    finally:
        page.mouse.up()
    expect(preview).to_have_count(0)
    expect(handle).not_to_have_text(original)
    handle.click()
    expect(handle).to_have_text(original)


def compare(page):
    header = page.locator(".tl-head")
    expect(header).to_be_visible()
    if not page.locator(".tl-gutter.sec").count():
        page.locator('button[aria-controls="calendar-tools"]:visible').first.click()
        page.locator(".calendar-compare:visible").first.click()
    expect(header.locator("span")).to_have_text(["上海", "东京"])
    page.locator(".main-scroll:visible").first.evaluate("s => s.scrollTop = s.scrollHeight")
    expect(header).to_be_in_viewport()
    assert header.evaluate("e => getComputedStyle(e).position === 'sticky'")
    hours = page.locator(".tl-hour-btn").evaluate_all("""buttons => {
        const other = document.querySelectorAll('.tl-gutter.sec > span');
        const rect = el => el.getBoundingClientRect();
        return buttons.map((el, i) => [
            el.innerText, other[i].firstChild.textContent, rect(el).top - rect(other[i]).top
        ]);
    }""")
    for home, other, gap in hours:
        assert other == f"{(int(home[:2]) + 1) % 24:02d}:00" and abs(gap) <= 1, (home, other, gap)
    assert hours[-1][:2] == ["23:00", "00:00"], hours[-1]


def ticket(page, code, start, end, note, local_start, local_end, *, continuation=False):
    block = page.locator('.blk[data-kind="trip"]').filter(has_text=code)
    expect(block).to_be_in_viewport()
    expect(block.locator(".route-clock b")).to_have_text([start, end])
    expect(block.locator(".route-note")).to_have_text(note)
    expect(block.locator(".route-note")).to_be_visible()
    assert block.evaluate("""el => {
        const view = el.getBoundingClientRect();
        const title = el.querySelector('.blk-title-button');
        const rows = title.querySelectorAll('strong, .route-clock, .route-note');
        return [...rows].every(row => {
            const r = row.getBoundingClientRect();
            return row.scrollWidth <= row.clientWidth + 1 && row.scrollHeight <= row.clientHeight + 1
                && r.bottom <= view.bottom + 1 && r.right <= view.right + 1
                && title.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
        });
    }"""), f"clipped or obscured flight {code}"
    # Check actual vertical placement on the owner's axis, separately from the ticket clock.
    offset, duration = block.evaluate("""el => {
        const grid = el.closest('.tl');
        const [a, b] = grid.querySelectorAll('.tl-hour-btn');
        const top = node => node.getBoundingClientRect().top;
        const scale = 60 / (top(b) - top(a));
        return [Number(a.innerText.slice(0, 2)) * 60 + (top(el) - top(grid)) * scale,
                el.getBoundingClientRect().height * scale];
    }""")
    hh, mm = (0, 0) if continuation else map(int, local_start.split(" ")[1].split(":"))
    assert abs(offset - (hh * 60 + mm)) <= 1, (code, offset, local_start)
    overnight = local_start[:10] != local_end[:10]
    hh, mm = (24, 0) if overnight and not continuation else map(int, local_end.split(" ")[1].split(":"))
    assert abs(offset + duration - (hh * 60 + mm)) <= 1, (code, offset, duration, local_end)
    block.locator(".blk-title-button").click()
    detail = page.locator(".route-details")
    expect(detail).to_be_visible()
    expect(detail.locator(".route-clock b")).to_have_text([start, end])
    expect(detail.locator("strong")).to_have_text(note)
    expect(detail.locator(".small")).to_contain_text(f"{local_start} → {local_end}")
    assert detail.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    capture(page, f"{code}-arrival" if continuation else code)
    page.keyboard.press("Escape")
    expect(detail).to_be_hidden()


def verify(page, origin, today):
    page.clock.set_fixed_time(f"{today}T10:26:00Z")
    page.goto(origin + "/#schedule")
    expect(page.locator(".tl-wrap")).to_be_visible()
    if page.viewport_size["width"] >= 640:
        timeline = page.locator(".tl-wrap").bounding_box()
        perch = page.locator('.companion-perch[data-hidden="false"]').bounding_box()
        assert timeline["x"] + timeline["width"] <= perch["x"], "companion overlaps timeline actions"
    check_date_drag(page, "day")
    compare(page)
    clocks = page.locator(".tl .now > span")
    expect(clocks).to_have_text(["18:26", "19:26"])
    expect(page.locator(".tl-gutter.sec sup")).to_have_text("次日")
    capture(page, "day")
    ticket(page, "MM578", "15:35", "17:25", "1 小时 50 分", f"{today} 14:35", f"{today} 16:25")
    ticket(page, "CA146", "20:10", "23:20", "4 小时 10 分 · 到达地慢 1 小时", f"{today} 19:10", f"{today} 23:20")

    page.clock.set_fixed_time(f"{today}T15:04:00Z")
    page.reload()
    compare(page)
    expect(clocks.first).to_have_text("23:04")
    expect(clocks.last).to_contain_text("00:04")
    expect(clocks.last.locator("sup")).to_have_text("次日")
    expect(page.locator(".tl-gutter.sec sup")).to_be_hidden()
    capture(page, "midnight")
    tabs = page.locator(".schedule-combined-nav .seg button:visible")
    for index, name, selector in (
        (1, "week", ".week-day[data-today=true] .week-block:visible"),
        (2, "month", ".month-mobile-agenda .week-block:visible, .month-cell .month-pill:visible"),
    ):
        tabs.nth(index).click()
        check_date_drag(page, name)
        item = page.locator(selector).filter(has_text="CA146").first
        expect(item).to_be_visible()
        expect(item).to_contain_text("20:10")
        item.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        capture(page, name)

    tabs.first.click()
    expect(page.locator(".tl-head")).to_be_visible()
    page.locator(".schedule-date-control:visible > button").last.click()
    expect(page.locator('.blk[data-kind="trip"]').filter(has_text="QA123")).to_be_visible()
    compare(page)
    capture(page, "overnight")
    tomorrow = today + timedelta(days=1)
    arrival = today + timedelta(days=2)
    ticket(page, "QA123", "22:50", f"{arrival:%m-%d} 03:10", "5 小时 20 分 · 到达地慢 1 小时",
           f"{tomorrow} 21:50", f"{arrival} 03:10")
    page.locator(".schedule-date-control:visible > button").last.click()
    expect(page.locator(".tl-hour-btn").first).to_have_text("00:00")
    expect(page.locator('.blk[data-kind="trip"]')).to_have_count(1)
    page.locator(".tl-wrap").evaluate("el => el.scrollIntoView({block:'start',behavior:'instant'})")
    capture(page, "arrival")
    ticket(page, "QA123", f"{tomorrow:%m-%d} 22:50", "03:10", "5 小时 20 分 · 到达地慢 1 小时",
           f"{tomorrow} 21:50", f"{arrival} 03:10", continuation=True)


def run(browser, origin, database, width, height):
    mobile = width < 500
    context = browser.new_context(
        viewport={"width": width, "height": height}, is_mobile=mobile, has_touch=mobile,
        locale="zh-CN", timezone_id=TOKYO, reduced_motion="reduce", service_workers="block",
    )
    errors = []
    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
    page = context.new_page()
    page.set_default_timeout(5000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
    page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None)
    try:
        today = itinerary(context.request, origin, database)
        verify(page, origin, today)
        assert not errors, errors
        print(f"{width}x{height}: clocks, tickets, day/week/month, overnight and Shanghai conversions OK")
    except Exception:
        capture(page, "failed")
        raise
    finally:
        context.close()


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    clean.update(PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        try:
            for width, height in ((390, 844), (430, 860), (1120, 860), (1440, 900)):
                with patch.dict(os.environ, clean, clear=True):
                    origin, process, directory = _start_ephemeral_orbit()
                try:
                    run(browser, origin, Path(directory.name) / "orbit.db", width, height)
                finally:
                    _stop_ephemeral_orbit(process, directory)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
