"""Test moving an expired proposal via Today using a disposable local Orbit.

After building web/dist run .venv/bin/python scripts/verify_today_reschedule.py.
"""

import os
import secrets
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server import seed

ZONE = "Asia/Shanghai"
TITLE = {"zh": "核对交付清单", "en": "Review delivery checklist"}


def prepare(client, origin, database, width, lang, skin, theme):
    username = f"slot{width}{lang}"
    result = client.post(origin + "/api/auth/register", data={
        "username": username, "password": secrets.token_urlsafe(24), "locale": lang, "timezone": ZONE,
    })
    assert result.ok, result.status
    uid = result.json()["user"]["id"]
    headers = {"X-Orbit-CSRF": result.json()["csrf"]}
    saved = client.patch(origin + "/api/me/preferences", headers=headers, data={"theme": theme, "skin": skin})
    assert saved.ok, saved.status
    today = date.fromisoformat(client.get(origin + "/api/state").json()["today"])
    day = (today + timedelta(days=3)).isoformat()
    original = {"date": (today - timedelta(days=1)).isoformat(), "start": "10:15", "end": "11:00"}
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        pid = seed.add_project(db, uid, "handoff", "交付", "Delivery", "", "", "")
        tid = seed.add_task(db, pid, TITLE["zh"], TITLE["en"], "in_progress", who=username)
        # Force evening options on another day. Navigating to the right date
        # alone won't expose the target on a phone without scrolling to it.
        busy = seed.add_block(db, uid, day, "08:00", "18:00", "外出", "Away", "human", "external_cal")
        item = seed.add_triage(db, uid, "action", "forge", "schedule_proposal",
                               "安排 45 分钟核对交付清单", "Schedule 45 minutes for the delivery checklist",
                               ["原计划 10:15–11:00"], ["Proposed 10:15–11:00"], pid=pid, payload={
                                   **original, "task_id": tid, "block_kind": "focus",
                                   "title_zh": TITLE["zh"], "title_en": TITLE["en"],
                               })
    return headers, day, original, uid, tid, item, busy


def capture(page, name):
    if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
        path = Path(folder) / (name + ".png")
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), animations="disabled")


def check_button(button):
    expect(button).to_be_enabled()
    expect(button).to_be_in_viewport(ratio=0.98)
    button.click(trial=True)
    assert button.evaluate("""el => {
        const r = el.getBoundingClientRect();
        return el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1 &&
            el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
    }"""), f"Button blocked or clipped: {button}"


def verify(ctx, origin, database, width, lang, skin, theme):
    headers, day, original, uid, tid, item, busy = prepare(ctx.request, origin, database, width, lang, skin, theme)
    label = f"{width}-{lang}-{skin}-{theme}"
    slots_url = f"{origin}/api/triage/{item}/slots"
    decide_url = f"{origin}/api/triage/{item}/decide"

    def check_storage(expected=(), *, committed=False):
        # Check every date, so cancellation or refresh can't silently leave an
        # extra block on the original date or on today's default calendar.
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            status = db.execute("SELECT status FROM triage_items WHERE id=? AND user_id=?", (item, uid)).fetchone()
            assert status and status[0] == ("approved" if committed else "pending"), status
            rows = db.execute("SELECT id, task_id, date, start_time, end_time FROM schedule_blocks "
                              "WHERE user_id=? AND track='human' ORDER BY id", (uid,)).fetchall()
            assert rows == [(busy, None, day, "08:00", "18:00"), *expected], rows

    page = ctx.new_page()
    page.set_default_timeout(7000)
    errors, decisions = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: decisions.append(req.post_data_json) if req.url == decide_url else None)
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/") else route.abort())
    if lang == "en":
        # A previous visit may have left this user in week or month mode.
        page.goto(origin + "/#schedule")
        week = width in (390, 1120)
        page.locator(".schedule-combined-nav .seg button:visible").nth(1 if week else 2).click()
        expect(page.locator(".week-day" if week else ".month-cell").first).to_be_attached()
        page.locator('[data-cabin="triage"]:visible').click()
    else:
        page.goto(origin + "/#triage")
    card = page.locator(f"#today-item-{item}")
    expect(card.locator(".today-missed")).to_be_visible()
    expect(page.locator("html")).to_have_attribute("data-skin", skin)
    assert page.locator("html").evaluate("el => el.classList.contains('dark')") == (theme == "dark")
    form = page.locator(".today-slot-form")
    choices = form.locator(".today-slot-choice")
    submit = form.locator("button[type=submit]")
    start = form.locator('input[type="time"]')
    date_field = form.locator('input[type="date"]')

    def open_form():
        with page.expect_response(slots_url + "*") as response:
            card.locator(".today-reschedule").click()
        assert response.value.ok, response.value.status
        plan = response.value.json()
        assert plan["original"] == original and plan["duration_min"] == 45 and plan["timezone"] == ZONE
        assert plan["title"][lang] == TITLE[lang]
        expect(form).to_be_visible()
        expect(form.locator(".today-slot-info strong")).to_have_text(TITLE[lang])
        expect(form.locator(".today-slot-info small")).to_contain_text(f'{original["date"]} 10:15–11:00')
        expect(form.locator(".today-slot-label")).to_contain_text(ZONE)
        expect(submit).to_be_disabled()
        expect(date_field).to_be_enabled()
        # The options list has negative margins for the focus ring. Check the
        # scrolling modal itself and actual controls, not that decorative inset.
        modal = page.get_by_role("dialog").filter(has=form)
        assert modal.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), label
        assert form.locator("button,input").evaluate_all("""els => els.every(el => {
            const r = el.getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth + 1 && el.scrollWidth <= el.clientWidth + 1;
        })"""), label

    def pick(slot):
        choice = choices.filter(has_text=slot["start"]).filter(has_text=slot["end"])
        choice.click()
        expect(choice).to_have_attribute("aria-pressed", "true")
        expect(date_field).to_have_value(day)
        expect(start).to_have_value(slot["start"])
        expect(submit).to_be_enabled()
        return {"action": "approve", "slot": {**slot, "timezone": ZONE}}

    open_form()
    capture(page, label + "-initial")
    choices.first.click()
    expect(submit).to_be_enabled()
    form.locator(".today-slot-footer .ghost").click()
    expect(form).to_be_hidden()
    expect(card).to_be_visible()
    check_storage()
    assert not decisions, decisions

    open_form()
    with page.expect_response(slots_url + "?date=" + day) as options:
        date_field.fill(day)
    assert options.value.ok, options.value.status
    first = options.value.json()["slots"][0]
    assert first["date"] == day
    expect(start).to_be_enabled()
    start.fill("23:45")
    expect(submit).to_be_disabled()
    expect(form.get_by_role("alert")).to_be_visible()
    attempted = pick(first)
    capture(page, label + "-proposal")

    # A second client wins the selected slot after the browser has submitted
    # its choice. Both writes reach the real server, with no mocked responses.
    reserved = []

    def occupy(route):
        other = ctx.request.post(origin + "/api/schedule/blocks", headers=headers,
                                 data={"title": "Concurrent booking", **first})
        assert other.status == 201, other.status
        reserved.append((other.json()["id"], None, day, first["start"], first["end"]))
        route.continue_()

    page.route(decide_url, occupy, times=1)
    with page.expect_response(slots_url + "*") as fresh, page.expect_response(decide_url) as failed:
        submit.click()
    assert failed.value.status == 409 and decisions == [attempted], decisions
    check_storage(reserved)
    expect(form).to_be_visible()
    assert fresh.value.ok, fresh.value.status
    alternatives = fresh.value.json()["slots"]
    assert alternatives and first not in alternatives, alternatives
    expect(form.get_by_role("alert")).to_be_visible()
    expect(choices.filter(has_text=first["start"])).to_have_count(0)
    expect(form.locator('.today-slot-choice[aria-pressed="true"]')).to_have_count(0)
    expect(submit).to_be_disabled()
    capture(page, label + "-conflict")
    chosen = alternatives[-1]
    final = pick(chosen)
    with page.expect_response(decide_url) as approved:
        submit.click()
    response = approved.value
    assert response.ok and decisions == [attempted, final], decisions
    result = response.json()
    assert result["status"] == "approved" and all(result[k] == chosen[k] for k in ("date", "start", "end"))
    block_id = result["block_id"]
    expected = [*reserved, (block_id, tid, day, chosen["start"], chosen["end"])]
    check_storage(expected, committed=True)
    expect(form).to_be_hidden()
    expect(card).to_have_count(0)
    receipt = page.locator(".today-slot-receipt")
    expect(receipt).to_be_visible()
    expect(receipt).to_contain_text(f'{chosen["start"]}–{chosen["end"]}')
    capture(page, label + "-receipt")
    page.locator("button.today-slot-receipt, .today-slot-receipt button").click()
    page.wait_for_url("**/#schedule")
    expect(page.locator(".schedule-date-handle:visible")).to_have_text(day)
    target = page.locator(f'.blk[data-block-id="{block_id}"]')
    title_button = target.locator(".blk-title-button")
    expect(title_button).to_be_focused()
    expect(target).to_be_in_viewport(ratio=0.95)
    expect(target).to_contain_text(TITLE[lang])
    expect(target).to_have_attribute("title", f'{TITLE[lang]} ({chosen["start"]}–{chosen["end"]})')
    # IntersectionObserver alone also counts content covered by the mobile dock.
    page.wait_for_function("""id => {
        const block = document.querySelector('.blk[data-block-id="' + id + '"]');
        return block && [".blk-title-button", ".blk-focus"].every(selector => {
            const el = block.querySelector(selector);
            if (!el) return false;
            const r = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2));
        });
    }""", arg=block_id)
    expect(title_button).to_be_focused()
    check_button(target.locator(".blk-focus"))
    capture(page, label + "-calendar")
    title_button.click()
    details = page.get_by_role("dialog")
    expect(details).to_contain_text(TITLE[lang])
    check_button(details.locator(".schedule-block-later"))
    check_button(details.locator(".schedule-block-remove"))
    capture(page, label + "-details")
    page.keyboard.press("Escape")
    expect(details).to_be_hidden()
    page.reload()
    expect(page.locator(".schedule-date-handle:visible")).to_be_visible()
    page.goto(origin + "/#triage")
    expect(page.locator(".today-hero")).to_be_visible()
    expect(card).to_have_count(0)
    state = ctx.request.get(origin + "/api/state?schedule_date=" + day).json()
    assert not any(t["id"] == item for t in state["triage"] + state["snoozed"])
    assert (state.get("recommendation") or {}).get("task_id") != tid, state["recommendation"]
    block, = [b for b in state["schedule"] if b["task_id"] == tid]
    assert block["id"] == block_id and not block["conflict"] and block["title"][lang] == TITLE[lang]
    check_storage(expected, committed=True)
    assert decisions == [attempted, final], decisions

    def show_day(today):
        # Start from Today after refresh; the target can cross a month boundary.
        handle = page.locator(".schedule-date-handle:visible")
        handle.click()
        start_day = date.fromisoformat(today)
        expect(handle).to_contain_text(today[5:])
        for step in range(1, (date.fromisoformat(day) - start_day).days + 1):
            page.locator(".schedule-date-control:visible > button").last.click()
            expect(handle).to_have_text((start_day + timedelta(days=step)).isoformat())

    # Remove just the scheduled block via details, then undo in the toast.
    page.locator('[data-cabin="schedule"]:visible').click()
    show_day(state["today"])
    title_button.click()
    with page.expect_response(f"{origin}/api/schedule/blocks/{block_id}?expected_version={block['edit_version']}") as removed:
        details.locator(".schedule-block-remove").click()
    assert removed.value.request.method == "DELETE" and removed.value.ok
    expect(details).to_be_hidden()
    expect(target).to_have_count(0)
    check_storage(reserved, committed=True)
    trash = removed.value.json()["trash_id"]
    with page.expect_response(f"{origin}/api/trash/{trash}/restore") as restored:
        page.locator(".toast-undo").click()
    assert restored.value.ok
    expect(target).to_have_count(1)
    check_storage(expected, committed=True)

    # Following the task back to its future time must not trigger a new timebox.
    writes = []

    def record_write(req):
        if req.url.startswith(origin + "/api/") and req.method in ("POST", "PUT", "PATCH", "DELETE"):
            writes.append((req.method, req.url))

    page.on("request", record_write)
    title_button.click()
    details.locator(".schedule-linked-task").click()
    page.wait_for_url("**/#work")
    drawer = page.locator(".work-task-drawer")
    expect(drawer.locator(".td-crumb-id")).to_have_text(f"#{tid}")
    scheduled = drawer.locator(".td-scheduled")
    expect(scheduled).to_contain_text(day)
    expect(scheduled).to_contain_text(f'{chosen["start"]}–{chosen["end"]}')
    expect(drawer.locator(".td-timebox")).to_have_count(0)
    scheduled.scroll_into_view_if_needed()
    capture(page, label + "-linked-task")
    scheduled.click()
    page.wait_for_url("**/#schedule")
    expect(drawer).to_be_hidden()
    expect(page.locator(".schedule-date-handle:visible")).to_have_text(day)
    expect(title_button).to_be_focused()
    expect(target).to_be_in_viewport(ratio=0.95)
    check_storage(expected, committed=True)
    assert not writes, writes

    # Move both ends exactly 30 minutes on the same day, preserving the block
    # and task IDs. Reopen the day after a browser refresh to check persistence.
    latest = ctx.request.get(origin + "/api/state?schedule_date=" + day).json()
    restored_block, = [b for b in latest["schedule"] if b["id"] == block_id]
    block_url = f"{origin}/api/schedule/blocks/{block_id}?expected_version={restored_block['edit_version']}"
    shifted = {key: (datetime.strptime(chosen[key], "%H:%M") + timedelta(minutes=30)).strftime("%H:%M")
               for key in ("start", "end")}
    title_button.click()
    with page.expect_response(block_url) as moved:
        details.locator(".schedule-block-later").click()
    assert moved.value.ok, moved.value.status
    expect(details).to_be_hidden()
    label_later = f'{TITLE[lang]} ({shifted["start"]}–{shifted["end"]})'
    expect(target).to_have_attribute("title", label_later)
    assert writes == [("PATCH", block_url)], writes
    page.reload()
    refreshed = ctx.request.get(origin + "/api/state?schedule_date=" + day).json()
    show_day(refreshed["today"])
    expect(target).to_have_attribute("title", label_later)
    block, = [b for b in refreshed["schedule"] if b["task_id"] == tid]
    assert block["id"] == block_id and block["date"] == day and not block["conflict"]
    assert all(block[key] == value for key, value in shifted.items()), block
    check_storage([*reserved, (block_id, tid, day, shifted["start"], shifted["end"])], committed=True)
    assert writes == [("PATCH", block_url)], writes
    assert not errors, errors


def main():
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    clean.update(PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0")
    with patch.dict(os.environ, clean, clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height, lang, skin, theme in (
                (390, 844, "zh", "minimal", "light"), (390, 844, "en", "companion", "dark"),
                (430, 860, "zh", "companion", "light"), (430, 860, "en", "minimal", "dark"),
                (1120, 860, "zh", "companion", "dark"), (1120, 860, "en", "minimal", "light"),
                (1440, 900, "zh", "minimal", "dark"), (1440, 900, "en", "companion", "light"),
            ):
                with closing(browser.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                            is_mobile=width < 500, service_workers="block", reduced_motion="reduce")) as ctx:
                    verify(ctx, origin, Path(directory.name) / "orbit.db", width, lang, skin, theme)
                    print(width, height, lang, skin, theme, "OK", flush=True)
    finally:
        _stop_ephemeral_orbit(process, directory)


if __name__ == "__main__":
    main()
