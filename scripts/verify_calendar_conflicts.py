"""Verify Today → conflict → Navi, stale gestures and recovery from lost responses in disposable Chrome."""

from contextlib import closing
from datetime import date, datetime, timedelta, UTC
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from zoneinfo import ZoneInfo

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_page_loading import capture
from verify_workspace_sync import ROOT, server

sys.path.insert(0, str(ROOT))
from server import seed


def exercise(context, origin, path, width):
    mobile = width < 500
    lang = "zh" if mobile else "en"
    api = register(context, origin, f"conflict{width}", lang)
    uid = api("state")["user"]["id"]
    # Keep the work and family plans ahead of the local clock even in a late CI run.
    zone = next(z for z in ("Asia/Shanghai", "Europe/London", "America/Los_Angeles", "Pacific/Auckland")
                if 4 <= datetime.now(UTC).astimezone(ZoneInfo(z)).hour <= 14)
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("UPDATE users SET home_timezone=? WHERE id=?", (zone, uid))
        db.execute("UPDATE personal_agents SET autonomy_gear='copilot' WHERE user_id=?", (uid,))
    day = api("state")["today"]
    later = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    work = api("schedule/blocks", "POST", date=day, title="Project review", start="16:00", end="17:00")["id"]
    family = api("schedule/blocks", "POST", date=day, title="Family pickup", start="16:30", end="17:30")["id"]
    api("agents/run-duty", "POST", agent_key="tempo")
    cards = [r for r in api("state")["triage"] if r.get("conflict_block")]
    assert len(cards) == 1 and cards[0]["conflict_block"]["id"] == work, cards
    page = context.new_page()
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(origin + "/#triage")

    def press(button):
        button.tap() if mobile else button.click()

    trigger = page.locator(".today-conflict")
    expect(trigger).to_contain_text("16:00–17:00")
    page.wait_for_timeout(350)
    capture(page, f"{width}-today")
    press(trigger)
    banner = page.locator(".calendar-conflict")
    press(banner.locator("button").first)
    review = page.locator(".reflow-review")
    expect(review.locator(".reflow-line")).to_have_count(2)
    expect(review.locator(".reflow-apply")).to_have_count(0)
    choices = review.locator(".reflow-move")
    expect(choices).to_have_count(2)
    expect(choices.first).to_contain_text("17:30–18:30")
    expect(choices.last).to_contain_text("17:00–18:00")
    for button in choices.all():
        box = button.bounding_box()
        assert box["height"] >= 44 and 0 <= box["x"] <= width - box["width"] + 1
    assert review.evaluate("node => node.scrollWidth <= node.clientWidth + 1")
    page.wait_for_timeout(350)
    capture(page, f"{width}-choice")
    page.keyboard.press("Escape")
    press(banner.locator("button").last)
    editor = page.locator(".dock-composer textarea")
    expect(editor).to_have_value(re.compile(day))
    assert not api("state")["messages"]
    original_tasks = {row["id"] for row in api("state")["tasks"]}
    press(page.locator(".dock-send-circle"))
    answer = page.locator(".dock-body .msg.agent").last
    expect(answer).to_be_visible(timeout=12000)
    expect(answer).to_contain_text("Project review")
    expect(answer).to_contain_text("Family pickup")
    expect(answer).to_contain_text("16:30")
    expect(answer).to_contain_text("16:00")
    capture(page, f"{width}-read-only")
    snapshot = api("state")
    assert len([r for r in snapshot["schedule"] if r["conflict"]]) == 2
    assert not snapshot["messages"][-1].get("action")
    assert {row["id"] for row in snapshot["tasks"]} == original_tasks
    close = page.locator(".dock-back-btn:visible, .dock-close-btn:visible").first
    editor.fill("keep this draft")
    press(close)
    press(banner.locator("button").last)
    expect(editor).to_have_value("keep this draft")
    press(close)
    target = page.locator(f'.blk[data-block-id="{work}"]')
    url = origin + f"/api/schedule/blocks/{work}"

    def move_elsewhere(route):
        api(f"schedule/blocks/{work}", "PATCH", date=later, start="09:30", end="10:30")
        route.continue_()

    # Another device changes the date just as A tries to drag or remove it.
    page.route(url + "?*", move_elsewhere, times=1)
    if mobile:
        press(target.locator(".blk-title-button"))
    with page.expect_response(lambda r: r.url.startswith(url + "?expected_version=")) as stale:
        if mobile:
            press(page.locator(".schedule-block-remove"))
        else:
            handle = target.locator(".blk-resize")
            handle.scroll_into_view_if_needed()
            box = handle.bounding_box()
            page.mouse.move(box["x"] + 10, box["y"] + box["height"] / 2)
            page.mouse.down()
            page.mouse.move(box["x"] + 10, box["y"] + 26, steps=6)
            page.mouse.up()
    assert stale.value.status == 409
    expect(target).to_have_count(0)
    expect(banner).to_have_count(0)
    assert not any(r.get("conflict_block") for r in api("state")["triage"])
    [new] = [r for r in api("state?schedule_date=" + later)["schedule"] if r["id"] == work]
    assert [new["start"], new["end"]] == ["09:30", "10:30"]
    # Simulate a dropped success reply from the calendar server. Retry is read-only.
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)) as db, db:
        seed.add_block(db, uid, later, "09:00", "10:30", "家庭安排", "Family", "human", "meeting")
    press(page.locator(".schedule-date-control:visible > button").last)
    expect(target).to_have_attribute("data-conflict", "true")
    opener = banner.locator("button").first
    press(opener)
    expect(review).to_contain_text("10:30–11:30")
    applied = []

    def drop_receipt(route):
        if "dry_run=true" in route.request.url:
            route.continue_()
            return
        applied.append(route.fetch().status)
        route.abort("failed")

    page.route(origin + "/api/schedule/reflow?*", drop_receipt)
    press(review.locator(".reflow-apply"))
    expect(review.get_by_role("alert")).to_be_visible()
    press(review.get_by_role("button", name="重试" if mobile else "Retry"))
    expect(review).to_be_hidden()
    expect(target).to_have_attribute("title", "Project review (10:30–11:30)")
    assert applied == [200] and not errors, (applied, errors)
    assert any(r["id"] == family and r["start"] == "16:30" for r in api("state")["schedule"])
    page.unroute(origin + "/api/schedule/reflow?*", drop_receipt)

    # A new conflict that needs more than 30 minutes. Preserve the original
    # pair when the suggested slot is taken; do not apply the new time for us.
    def book(name, start, end):
        return api("schedule/blocks", "POST", date=later, title=name, start=start, end=end)["id"]

    report = book("Prepare slides", "16:00", "17:00")
    pickup = book("School pickup", "16:30", "17:30")
    page.reload(wait_until="domcontentloaded")
    press(page.locator(".schedule-date-control:visible > button").last)
    expect(banner).to_be_visible()
    press(opener)
    expect(choices.first).to_contain_text("17:30–18:30")
    book("New call", "17:30", "18:00")
    path = origin + f"/api/schedule/blocks/{report}"
    with page.expect_response(path) as changed:
        press(choices.first)
    assert changed.value.status == 409
    expect(review.locator(".reflow-updated")).to_be_visible()
    expect(choices.first).to_contain_text("18:00–19:00")
    capture(page, f"{width}-updated")
    writes = []

    def lose_success(route):
        assert route.request.method == "PATCH"
        writes.append(route.fetch().status)
        route.abort("failed")

    page.route(path, lose_success)
    press(choices.first)
    expect(review).to_be_hidden()
    moved = page.locator(f'.blk[data-block-id="{report}"]')
    expect(moved).to_have_attribute("title", "Prepare slides (18:00–19:00)")
    expect(banner).to_be_hidden()
    expect(moved.locator(".blk-title-button")).to_be_focused()
    capture(page, f"{width}-resolved")
    assert writes == [200] and not errors, (writes, errors)
    if not mobile:
        # Future resize cannot silently overlap an existing booking.
        page.unroute(path, lose_success)
        book("Fixed call", "19:00", "20:00")
        handle = moved.locator(".blk-resize")
        handle.scroll_into_view_if_needed()
        box = handle.bounding_box()
        page.mouse.move(box["x"] + 10, box["y"] + box["height"] / 2)
        page.mouse.down()
        with page.expect_response(path + "?*") as collision:
            page.mouse.move(box["x"] + 10, box["y"] + 26, steps=6)
            page.mouse.up()
        assert collision.value.status == 409 and collision.value.json()["detail"] == "occupied"
        expect(moved).to_have_attribute("title", "Prepare slides (18:00–19:00)")
    rows = api("state?schedule_date=" + later)["schedule"]
    assert {r["id"]: (r["start"], r["end"]) for r in rows if r["id"] in (report, pickup)} == {
        report: ("18:00", "19:00"), pickup: ("16:30", "17:30")}
    print(width, "PASS Today, choose one, Navi, draft, changed slot, lost reply, no replay", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((390, 844), (1440, 900)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                exercise(ctx, origin, Path(tmp) / "db" / "orbit.db", width)
