"""Check calendar reflow across two independent Chrome sessions on a disposable Orbit.

Run .venv/bin/python scripts/verify_reflow_review.py after building web/dist.
Set ORBIT_ACCEPTANCE_DIR to save screenshots and the credential-free report.
"""
from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import tempfile
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_workspace_sync import ROOT, server

sys.path.insert(0, str(ROOT))
from server import schedule, seed


def exercise(reader, writer, origin, database, width, height, lang, skin, theme):
    mobile, zh = width < 500, lang == "zh"
    label = f"{width}-{lang}-{skin}-{theme}"
    credentials = dict(username=f"review{width}{lang}", password=secrets.token_urlsafe(24),
                       locale=lang, timezone="Asia/Shanghai")
    first = reader.request.post(origin + "/api/auth/register", data=credentials)
    assert first.ok, first.status
    second = writer.request.post(origin + "/api/auth/login", data=credentials)
    assert second.ok and first.json()["csrf"] != second.json()["csrf"]
    uid = first.json()["user"]["id"]
    assert second.json()["user"]["id"] == uid
    assert reader.request.patch(origin + "/api/me/preferences", headers={"X-Orbit-CSRF": first.json()["csrf"]},
                                data={"skin": skin, "theme": theme}).ok
    today = date.fromisoformat(reader.request.get(origin + "/api/state").json()["today"])
    day = (today + timedelta(days=1)).isoformat()
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.row_factory = sqlite3.Row
        work = seed.add_block(db, uid, day, "09:00", "10:00", "工作专注", "Focused work", "human", "focus")
        seed.add_block(db, uid, day, "09:00", "10:00", "固定会议", "Team meeting", "human", "meeting")
        late = seed.add_block(db, uid, day, "20:00", "21:00", "晚间复盘", "Evening review", "human", "focus")
        seed.add_block(db, uid, day, "20:00", "21:00", "课程", "Class", "human", "meeting")
        assert schedule.recompute_conflicts(db, uid, day) == 2

    def blocks():
        # Check all dates, identifiers and fields, including conflict flags.
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return {row["id"]: dict(row) for row in db.execute(
                "SELECT * FROM schedule_blocks WHERE user_id=? AND track='human'", (uid,))}

    def press(button, touch=mobile):
        button.tap() if touch else button.click()

    reflow = origin + "/api/schedule/reflow?"
    errors, applies, screenshots = [], [], []

    def is_preview(reply):
        return reply.url.startswith(reflow) and "dry_run=true" in reply.url

    def observe(reply):
        if reply.url.startswith(reflow) and not is_preview(reply):
            applies.append(reply.status)
        elif reply.status >= 400:
            errors.append((reply.status, reply.url.split("?")[0]))

    def open_calendar(context, touch):
        context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
        tab = context.new_page()
        tab.set_default_timeout(8000)
        tab.on("pageerror", lambda e: errors.append(str(e)))
        tab.on("response", observe)
        tab.on("console", lambda m: errors.append(m.text) if m.type == "error" and "status of 409" not in m.text else None)
        tab.goto(origin + "/#schedule")
        expect(tab.locator(".tl-wrap")).to_be_visible()
        press(tab.locator(".schedule-date-control:visible > button").last, touch)
        expect(tab.locator(".schedule-date-handle:visible")).to_have_text(day)
        expect(tab.locator(".calendar-conflict")).to_be_visible()
        return tab

    before = blocks()
    other = open_calendar(writer, not mobile)
    page = open_calendar(reader, mobile)
    expect(page.locator("html")).to_have_attribute("data-skin", skin)
    assert page.locator("html").evaluate("e => e.classList.contains('dark')") == (theme == "dark")
    opener = page.locator(".calendar-conflict").get_by_role("button", name="一键重排" if zh else "1-click reflow", exact=True)
    review = page.locator(".reflow-review")
    submit = review.locator(".reflow-apply")
    updated = review.locator(".reflow-updated")
    unresolved = review.locator(".reflow-unresolved")
    title = "工作专注" if zh else "Focused work"
    family = "家庭预约" if zh else "Family appointment"

    def capture(name):
        audit = page.evaluate(GEOMETRIC_AUDIT_JS)
        for check in ("docOverflowPx", "viewportClip", "cardClip", "crushedText", "wrappedPills",
                      "misalignedSelects", "dockOverlap"):
            assert not audit[check], (label, name, check, audit[check])
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            filename = f"{label}-reflow-{name}.png"
            if mobile:
                page.wait_for_timeout(300)  # Let Chrome's touch highlight fade.
            page.screenshot(path=Path(folder) / filename, animations="disabled")
            screenshots.append(filename)

    def check_preview(reply, slot):
        assert reply.ok, reply.status
        plan = reply.json()
        assert plan["dry_run"] and plan["date"] == day and plan["timezone"] == "Asia/Shanghai"
        assert plan["moved"] == [work] and plan["unresolved"] == [late]
        assert plan["remaining"][0]["reason"] == "no_slot"
        move, = plan["changes"]
        assert f'{move["new_start"]}–{move["new_end"]}' == slot
        expect(review).to_contain_text(day)
        expect(review).to_contain_text(title)
        expect(review).to_contain_text("09:00–10:00")
        expect(review).to_contain_text(slot)
        expect(unresolved).to_contain_text("晚间复盘" if zh else "Evening review")
        expect(unresolved).to_contain_text("20:00–21:00")
        expect(submit).to_be_enabled()
        expect(submit).to_be_in_viewport(ratio=.99)
        box = submit.bounding_box()
        assert box and box["width"] >= 44 and box["height"] >= (40 if mobile else 30), box
        assert review.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        return plan

    def confirm(plan):
        with page.expect_response(lambda reply: reply.url.startswith(reflow) and not is_preview(reply)) as posted:
            press(submit)
        query = parse_qs(urlsplit(posted.value.url).query)
        assert posted.value.request.method == "POST" and query["date"] == [day]
        assert query["expected_version"] == [plan["version"]]
        return posted.value

    with page.expect_response(is_preview) as preview:
        press(opener)
    original = check_preview(preview.value, "10:00–11:00")
    expect(updated).to_be_hidden()
    capture("preview")
    assert not applies and blocks() == before

    # Keep the preview open while the other device takes the proposed hour.
    press(other.locator(".calendar-actions .primary"), not mobile)
    form = other.locator(".calendar-new")
    expect(form.locator('[name="date"]')).to_have_value(day)
    for key, value in (("title", family), ("end", "11:00"), ("start", "10:00")):
        form.locator(f'[name="{key}"]').fill(value)
    with other.expect_response(origin + "/api/schedule/blocks") as created:
        press(form.locator(".primary"), not mobile)
    assert created.value.status == 201
    booking = created.value.json()["id"]
    expect(form).to_be_hidden()
    after_booking = blocks()
    assert set(after_booking) == {*before, booking}
    assert all(after_booking[k] == row for k, row in before.items())
    assert [after_booking[booking][k] for k in ("date", "start_time", "end_time")] == [day, "10:00", "11:00"]

    expect(review).to_contain_text("10:00–11:00")
    with page.expect_response(is_preview) as refreshed:
        stale = confirm(original)
        assert stale.status == 409, stale.status
    expect(updated).to_be_visible()
    replacement = check_preview(refreshed.value, "11:00–12:00")
    assert replacement["version"] != original["version"]
    expect(review).not_to_contain_text("10:00–11:00")
    capture("updated")
    assert applies == [409] and blocks() == after_booking

    saved = confirm(replacement)
    assert saved.ok, saved.status
    assert saved.json() == {**replacement, "dry_run": False}
    expect(review).to_be_hidden()
    expect(page.locator(".toast")).to_contain_text("1")
    expected = {**after_booking, work: dict(before[work], start_time="11:00", end_time="12:00", conflict=0)}
    assert blocks() == expected
    for tab in (page, other):
        target = tab.locator(f'.blk[data-block-id="{work}"]')
        expect(target).to_have_attribute("title", f"{title} (11:00–12:00)", timeout=15000)
        expect(target).to_have_attribute("data-conflict", "false")
        expect(tab.locator(f'.blk[data-block-id="{booking}"]')).to_have_attribute("title", f"{family} (10:00–11:00)")
        expect(tab.locator(f'.blk[data-block-id="{late}"]')).to_have_attribute("data-conflict", "true")
    capture("applied")

    # Only the late clash remains. Opening it again must never submit a move.
    press(opener)
    expect(unresolved).to_contain_text("20:00–21:00")
    expect(review).not_to_contain_text(title)
    expect(review.locator(".reflow-apply:enabled")).to_have_count(0)
    expect(page.locator(".toast")).to_be_hidden()
    capture("unresolved")
    press(unresolved.locator("button.reflow-line"))
    expect(review).to_be_hidden()
    target = page.locator(f'.blk[data-block-id="{late}"]')
    expect(target.locator(".blk-title-button")).to_be_focused()
    expect(target).to_be_in_viewport(ratio=.95)
    # The phone dock can obscure an otherwise in-viewport block.
    page.wait_for_function("""id => {
        const el = document.querySelector('.blk[data-block-id="' + id + '"] .blk-title-button');
        const r = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(r.left + r.width/2, r.top + r.height/2));
    }""", arg=late)
    capture("located")
    assert blocks() == expected and applies == [409, 200], applies
    assert not errors, errors
    return {"viewport": [width, height], "language": lang, "skin": skin, "theme": theme,
            "apply_status": applies, "stale_write": False, "preview": "10:00–11:00", "applied": "11:00–12:00",
            "unchanged_conflict": "20:00–21:00", "conflict_located": True,
            "both_devices_synced": True, "screenshots": screenshots}


def device(browser, width, height):
    return closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                                       has_touch=width < 500, service_workers="block", reduced_motion="reduce"))


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    results = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844), (1120, 860), (430, 860)):
            peer = (1440, 900) if width < 500 else (390, 844)
            for lang, skin, theme in (("zh", "minimal", "light"), ("en", "companion", "dark")):
                with device(browser, width, height) as reader, device(browser, *peer) as writer:
                    result = exercise(reader, writer, origin, Path(tmp) / "db/orbit.db", width, height, lang, skin, theme)
                    results.append(result)
                    print(width, lang, skin, theme, "PASS", result["apply_status"], flush=True)
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        (Path(folder) / "reflow-review.json").write_text(
            json.dumps({"ok": True, "checks": results}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
