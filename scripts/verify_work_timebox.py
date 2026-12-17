"""Run .venv/bin/python scripts/verify_work_timebox.py after building web/dist.

Exercises Work → today's calendar → the same task in a disposable local Orbit.
Set ORBIT_ACCEPTANCE_DIR to retain the four stages of each Chrome run.
"""

import os
import secrets
from contextlib import closing
from datetime import date, datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_work_actions import capture, visible_controls


def morning_zone():
    # Keep the 09:00 slot open even when the developer's work day is over.
    return next(tz for tz in ("Asia/Shanghai", "Europe/London", "America/New_York",
                              "America/Los_Angeles", "Pacific/Honolulu", "Pacific/Auckland", "Asia/Dubai")
                if datetime.now(ZoneInfo(tz)).hour < 8)


def verify(ctx, page, origin, zone, label, lang, skin):
    zh = lang == "zh"
    title = "复核跨时区发布计划与验收清单" if zh else "Review release plan and handover checklist"
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": f"review{page.viewport_size['width']}{lang}", "password": secrets.token_urlsafe(24),
        "locale": lang, "timezone": zone,
    })
    assert auth.ok, auth.status
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}
    prefs = ctx.request.patch(origin + "/api/me/preferences", headers=headers,
                              data={"skin": skin, "theme": "light" if zh else "dark"})
    assert prefs.ok, prefs.status
    today = ctx.request.get(origin + "/api/state").json()["today"]
    errors, writes = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda req: writes.append(req) if req.url.endswith("/api/schedule/timebox") else None)
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
    if zh:
        page.goto(origin + "/#work")
    else:
        # Reopen Work after leaving the calendar on another day in week/month view.
        page.goto(origin + "/#schedule")
        page.get_by_role("button", name="Next day", exact=True).click()
        nav = page.locator(".schedule-combined-nav:visible")
        expect(nav).to_contain_text((date.fromisoformat(today) + timedelta(days=1)).isoformat())
        phone = page.viewport_size["width"] < 500
        nav.get_by_text("Week" if phone else "Month", exact=True).click()
        expect(page.locator(".week-matrix" if phone else ".month-wrap")).to_be_visible()
        page.locator('button[data-cabin="work"]:visible').click()
    new = page.locator(".proj-quick-add input")
    new.fill(title)
    with page.expect_response("**/api/tasks") as created:
        new.press("Enter")
    tid = created.value.json()["id"]
    task = page.locator(f'.work-task[data-task-id="{tid}"] .work-task-title')
    expect(task).to_have_text(title)
    expect(page.locator("html")).to_have_attribute("data-skin", skin)
    task.click()
    drawer = page.locator(".work-task-drawer")
    estimate = drawer.locator(".td-prop-num")
    status = drawer.locator(".td-props .col-dot")
    place = drawer.locator(".td-timebox")
    scheduled = drawer.locator(".td-scheduled")

    def inspect(step, controls, *, screenshot=True):
        if screenshot:
            capture(page, label, step)
        try:
            visible_controls(controls)
            overflow = page.locator("html, .main-scroll, .modal, .td-body, .td-focus, .td-focus-acts").evaluate_all(
                "els => els.filter(e=>e.clientWidth && e.scrollWidth>e.clientWidth+1).map(e=>e.className || e.tagName)")
            assert not overflow, overflow
        except AssertionError as exc:
            errors.append((step, str(exc)))

    expect(drawer.locator(".td-crumb-id")).to_have_text(f"#{tid}")
    expect(status).to_have_attribute("data-col", "backlog")
    estimate.fill("90")
    with page.expect_response(f"**/api/tasks/{tid}") as saved:
        estimate.press("Enter")
    assert saved.value.json()["estimate_min"] == 90
    expect(place).to_be_enabled()
    expect(place).to_have_text("一键排入今日" if zh else "Timebox today")
    controls = drawer.locator(".td-focus button")
    inspect("01-estimate", controls)
    with page.expect_response("**/api/schedule/timebox") as result:
        place.click()
    assert result.value.status == 201
    block = result.value.json()
    assert block == {"id": block["id"], "date": today, "start": "09:00", "end": "10:30", "reused": False}
    time = "09:00–10:30"
    view = ("查看安排" if zh else "View on calendar") + " · " + time
    expect(scheduled).to_have_text(view)
    expect(place).to_have_count(0)
    expect(page.locator(".toast")).to_contain_text(time)
    expect(status).to_have_attribute("data-col", "in_progress")
    if os.environ.get("ORBIT_ACCEPTANCE_DIR"):
        expect(page.locator(".toast")).to_be_hidden()
    inspect("02-scheduled", controls)

    # A retried request must return the same block. Following the new button must only navigate.
    retry = ctx.request.post(origin + "/api/schedule/timebox", headers=headers, data=result.value.request.post_data_json)
    assert retry.status == 201 and retry.json() == {**block, "reused": True}
    slot = page.locator(f'.blk[data-block-id="{block["id"]}"]')
    open_slot = slot.locator(".blk-title-button")

    def visit():
        scheduled.click()
        page.wait_for_url("**/#schedule")
        expect(open_slot).to_be_focused()
        expect(slot).to_be_in_viewport(ratio=0.99)
        expect(open_slot).to_be_in_viewport(ratio=0.99)
        expect(open_slot).to_contain_text(title)
        expect(slot).to_contain_text(time)
        assert slot.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), "calendar block overflows"

    visit()
    capture(page, label, "03-calendar")
    open_slot.click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text(title)
    expect(dialog).to_contain_text(time)
    linked = dialog.locator(".schedule-linked-task")
    expect(linked).to_have_text("查看关联任务" if zh else "Open linked task")
    inspect("04-linked", dialog.locator(".row-gap button"))
    linked.click()
    page.wait_for_url("**/#work")
    expect(drawer.locator(".td-crumb-id")).to_have_text(f"#{tid}")
    expect(drawer.locator(".td-title")).to_have_value(title)
    expect(estimate).to_have_value("90")
    expect(status).to_have_attribute("data-col", "in_progress")
    expect(scheduled).to_have_text(view)
    expect(place).to_have_count(0)
    inspect("on return", controls, screenshot=False)
    visit()
    assert len(writes) == 1, "Viewing the schedule posted another timebox"
    state = ctx.request.get(origin + "/api/state").json()
    assert [b["id"] for b in state["schedule"] if b.get("task_id") == tid] == [block["id"]]
    assert not errors, errors


def main():
    clean = {key: os.environ[key] for key in ("PATH", "LANG", "HOME", "TMPDIR") if key in os.environ}
    clean.update(PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0")
    zone = morning_zone()
    with patch.dict(os.environ, clean, clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    failures = []
    try:
        with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for width, height, skin in ((390, 844, "minimal"), (1440, 900, "minimal"),
                                        (430, 860, "companion"), (1120, 860, "companion")):
                for lang in ("zh", "en"):
                    label = f"{width}-{lang}-{skin}"
                    with closing(browser.new_context(viewport={"width": width, "height": height}, timezone_id=zone,
                                 is_mobile=width < 500, has_touch=width < 500, service_workers="block",
                                 reduced_motion="reduce")) as ctx:
                        page = ctx.new_page()
                        page.set_default_timeout(6500)
                        try:
                            verify(ctx, page, origin, zone, label, lang, skin)
                            print(label, zone, "OK", flush=True)
                        except Exception as exc:
                            capture(page, label, "failed")
                            failures.append((label, exc))
                            print(label, type(exc).__name__, str(exc), flush=True)
    finally:
        _stop_ephemeral_orbit(process, directory)
    if failures:
        raise AssertionError([label for label, _ in failures]) from failures[0][1]


if __name__ == "__main__":
    main()
