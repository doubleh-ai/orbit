"""Test explicit timebox confirmation after a demo Google busy check on an isolated server."""
from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_work_actions import capture, visible_controls
from verify_work_timebox import morning_zone
from verify_workspace_sync import ROOT, server


def verify(ctx, origin, db, width, zone):
    phone = width < 500
    lang, theme, skin = ("zh", "light", "companion") if width == 390 else ("en", "dark", "minimal")
    label = f"{width}-{lang}-{skin}"
    title = "核对交接记录" if lang == "zh" else "Review handover"
    api = register(ctx, origin, f"busy{width}", lang)
    api("me/preferences", "PATCH", skin=skin, theme=theme, home_timezone=zone)
    assert api("me")["demo"] and api("google/begin", "POST", kind="busy", demo=True, lifetime="session") == {"demo": True}
    state = api("state")
    uid, today = state["user"]["id"], state["today"]
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    page = ctx.new_page()
    page.set_default_timeout(6800)
    errors, queries, attempts = [], [], []
    endpoint, query = origin + "/api/schedule/timebox", origin + "/api/google/day"

    def intercept(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            errors.append("external")
            return route.abort()
        if req.method == "POST":
            if req.url == query:
                data = req.post_data_json
                assert data["zone"] == zone and data["details"] is False
                queries.append(data["day"])
            elif req.url == endpoint:
                attempts.append(req.post_data_json)
            elif req.url.startswith(origin + "/api/google/"):
                errors.append("unexpected google operation")
                return route.abort()
        route.continue_()

    def press(btn):
        btn.tap() if phone else btn.click()

    def records():
        return db.execute("SELECT id, date, start_time, end_time FROM schedule_blocks "
                          "WHERE user_id=? AND task_id=?", (uid, tid)).fetchall()

    def inspect(step, btn):
        expect(btn).to_be_enabled()
        btn.scroll_into_view_if_needed()
        expect(btn).to_be_in_viewport(ratio=0.99)
        visible_controls(btn)
        assert page.evaluate("""() => [...document.querySelectorAll('html,.td-body,.calendar-check,.main-scroll')].every(
            el => !el.clientWidth || el.scrollWidth <= el.clientWidth + 1)"""), step
        assert not records(), (step, records())
        capture(page, label, step)

    ctx.route("**/*", intercept)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(origin + "/#work")
    field = page.locator(".proj-quick-add input")
    field.fill(title)
    with page.expect_response(origin + "/api/tasks") as created:
        press(page.locator(".proj-quick-add button"))
    tid = created.value.json()["id"]
    task = page.locator(f'.work-task[data-task-id="{tid}"] .work-task-title')
    expect(task).to_have_text(title)
    assert db.execute("SELECT estimate_min FROM tasks WHERE id=?", (tid,)).fetchone()[0] == 30
    review = page.locator(".timebox-review")
    notice = page.locator(".calendar-check:not(.timebox-review)")
    confirm_name = "排入空闲窗" if lang == "zh" else "Auto-slot" if phone else "Confirm slot"
    confirm = review.get_by_role("button", name=confirm_name)
    drawer = page.locator(".work-task-drawer")

    def check(day, suffix):
        with page.expect_response(endpoint) as first:
            if phone:
                press(drawer.locator(".td-timebox"))
            else:
                pool = page.locator(".calendar-context button[aria-expanded]")
                if pool.get_attribute("aria-expanded") != "true":
                    press(pool)
                source = page.locator(".pool-item").filter(has_text=title)
                tracks = page.locator(".tl-tracks")
                y = page.locator(".tl-hour-btn", has_text="10:00").evaluate("el => parseFloat(el.style.top)")
                source.drag_to(tracks, target_position={"x": 100, "y": round(y + 1)})
        assert first.value.status == 409 and "(unchecked)" in first.value.json()["detail"], first.value.text()
        request = attempts[-1]
        assert request["task_id"] == tid and request["date"] == day and request.get("request_id")
        target = ("", "") if phone else ("10:00", "10:30")
        assert (request["start"], request["end"]) == target, request
        expect(notice).to_contain_text("Google")
        expect(notice).to_contain_text(day)
        inspect(suffix + "-unchecked", notice.locator("button"))
        count = len(attempts)
        with page.expect_response(query) as checked:
            press(notice.locator("button"))
        assert checked.value.ok and checked.value.json()["checked"] and queries[-1] == day
        expect(review).to_contain_text(title)
        expect(review).to_contain_text(day)
        if not phone:
            expect(review).to_contain_text("10:00–10:30")
        inspect(suffix + "-confirm", confirm)
        assert len(attempts) == count
        return request

    if phone:
        press(task)
    else:
        press(page.locator('button[data-cabin="schedule"]:visible'))
        press(page.get_by_role("button", name="Next day", exact=True))
        nav = page.locator(".schedule-combined-nav:visible")
        expect(nav).to_contain_text(tomorrow)
        check(tomorrow, "01-tomorrow")
        press(page.get_by_role("button", name="Previous day", exact=True))
        expect(nav).not_to_contain_text(tomorrow)
        expect(review).to_have_count(0)
        expect(notice).to_have_count(0)
        assert len(attempts) == 1 and not records()
        capture(page, label, "02-date-changed")

    plan = check(today, "03-today")
    with page.expect_response(endpoint) as saved:
        press(confirm)
    assert saved.value.status == 201, saved.value.text()
    result = saved.value.json()
    expect(review).to_have_count(0)
    expected = ("09:00", "09:30") if phone else ("10:00", "10:30")
    assert (result["start"], result["end"]) == expected, result
    assert records() == [(result["id"], today, *expected)], records()
    assert all(attempts[-1][field] == plan[field] for field in ["date", "start", "end", "task_id"])
    assert len(attempts) == (2 if phone else 3) and queries == ([today] if phone else [tomorrow, today])
    if phone:
        expect(drawer.locator(".td-scheduled")).to_contain_text("09:00–09:30")
        press(drawer.locator(".td-scheduled"))
    block = page.locator(f'.blk[data-block-id="{result["id"]}"]')
    expect(block).to_contain_text(title)
    assert expected[0] in block.locator(".blk-title-button").get_attribute("aria-label")
    expect(block).to_be_in_viewport(ratio=0.95)
    gap = None
    if phone:
        nav = page.locator(".cabin-section-nav:visible")
        expect(nav).to_be_visible()
        expect(page.locator(".toast")).to_contain_text("09:00")
        gap = nav.evaluate("""nav => nav.getBoundingClientRect().top -
            document.querySelector('.toast').getBoundingClientRect().bottom""")
        assert gap >= 6, ("toast overlaps calendar control", gap)
    assert not errors, errors
    capture(page, label, "04-saved")
    print(json.dumps(dict(label=label, passed=True, calendar="demo busy only", queries=queries,
                          checked_no_mutation=True, date_change=not phone, toast_gap=gap, rows=records()), ensure_ascii=False), flush=True)


def main():
    zone = morning_zone()
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, \
            closing(sqlite3.connect((Path(temp) / "db/orbit.db").as_uri() + "?mode=ro", uri=True)) as db, \
            sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844), (430, 860)):
            with closing(browser.new_context(viewport={"width": width, "height": height},
                         timezone_id=zone, is_mobile=width < 500, has_touch=width < 500,
                         reduced_motion="reduce", service_workers="block")) as ctx:
                try:
                    verify(ctx, origin, db, width, zone)
                except Exception as exc:
                    failures.append(exc)
                    if ctx.pages:
                        capture(ctx.pages[0], str(width), "failure")
                    print(width, repr(exc), flush=True)
    if failures:
        raise failures[0]


if __name__ == "__main__":
    main()
