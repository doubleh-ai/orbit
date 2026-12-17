"""Exercise stale daily plans and lost acknowledgements in disposable Orbit + Chrome.

Run after building web/dist, or point ORBIT_ACCEPTANCE_DIST at an isolated build.
Set ORBIT_ACCEPTANCE_DIR to keep the review and confirmation screenshots.
"""
from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_work_actions import STYLES, capture
from verify_work_timebox import morning_zone
from verify_workspace_sync import ROOT, server
from server import schedule, seed


def register(ctx, peer, origin, name, lang, zone):
    # Separate sessions let a second device book a proposed slot during review.
    credentials = dict(username=name, password=secrets.token_urlsafe(24), locale=lang, timezone=zone)
    first = ctx.request.post(origin + "/api/auth/register", data=credentials)
    assert first.ok, first.status
    login = peer.request.post(origin + "/api/auth/login", data=credentials)
    assert login.ok and login.json()["csrf"] != first.json()["csrf"]
    assert login.json()["user"]["id"] == first.json()["user"]["id"]
    headers = {"X-Orbit-CSRF": login.json()["csrf"]}

    def other(path, method="GET", **body):
        res = peer.request.fetch(origin + "/api/" + path, method=method, headers=headers, data=body or None)
        assert res.ok, (path, res.status)
        return res.json()

    return other


def fixture(db, uid, pid, today):
    with db:
        db.execute("UPDATE tasks SET status='done' WHERE owner_id=? AND is_sample=1", (uid,))
        booked = seed.add_task(db, pid, "核对行程", "Check itinerary", "in_progress")
        pending = seed.add_task(db, pid, "整理项目交接材料", "Prepare project handover")
        db.execute("UPDATE tasks SET estimate_min=90 WHERE id=?", (pending,))
        seed.add_block(db, uid, today, "14:00", "15:00", "核对行程", "Check itinerary", "human", "focus", task_id=booked)
        move = seed.add_block(db, uid, today, "11:00", "12:00", "整理票据", "Sort receipts", "human", "focus")
        seed.add_block(db, uid, today, "11:00", "12:00", "团队会议", "Team meeting", "human", "meeting")
        one = seed.add_block(db, uid, today, "16:00", "17:00", "准备周报", "Weekly report", "human", "focus")
        two = seed.add_block(db, uid, today, "16:15", "17:15", "核对预算", "Budget review", "human", "focus")
        assert schedule.recompute_conflicts(db, uid, today) == 1
    return {move: "scheduled", one: "manual", two: "manual"}, {booked: "already", pending: "scheduled"}


def snapshot(db, uid):
    def rows(query):
        return [tuple(row) for row in db.execute(query, (uid,))]

    return {
        "blocks": {r["id"]: dict(r) for r in db.execute("SELECT * FROM schedule_blocks WHERE user_id=?", (uid,))},
        "settings": rows("SELECT daily_capacity_hours,focus_dnd FROM users WHERE id=?")[0],
        "tasks": dict(rows("SELECT id,status FROM tasks WHERE owner_id=?")),
        "notes": rows("SELECT entry_date,body FROM journal_entries WHERE user_id=? AND source='shutdown'"),
        "actions": rows("SELECT kind FROM triage_items WHERE user_id=? AND kind IN ('shutdown','kickoff') ORDER BY id"),
        "receipts": dict(rows("SELECT request_id,result_json FROM ritual_receipts WHERE user_id=?")),
    }


def inspect_plan(page, label, step, response, reasons, today, target):
    assert response.ok and response.request.method == "POST", response.status
    plan = response.json()
    assert plan["date"] == today and plan["target_date"] == target and plan["version"], plan
    assert {item["id"]: item["reason"] for item in plan["items"]} == reasons, plan
    dialog = page.get_by_role("dialog")
    panel = dialog.locator(".ritual-plan")
    rows = panel.locator(".ritual-item")
    expect(rows).to_have_count(len(reasons))
    expect(dialog.locator("button.primary")).to_be_enabled()
    expect(panel.locator(".ritual-head")).to_contain_text(target)
    expect(panel.locator(".ritual-head")).to_contain_text(plan["timezone"])
    language = page.locator("html").get_attribute("lang").split("-")[0]
    for item in plan["items"]:
        row = panel.locator(f'.ritual-item[data-reason="{item["reason"]}"]').filter(has_text=item["title"][language])
        expect(row).to_be_visible()
        if "old_start" in item:
            expect(row).to_contain_text(f'{item["old_start"]}–{item["old_end"]}')
        if "start" in item:
            expect(row.locator("span.tnum")).to_have_text(f'{item["start"]}–{item["end"]}')
    panel.scroll_into_view_if_needed()
    expect(dialog).to_be_in_viewport(ratio=.99)
    audit = page.evaluate(GEOMETRIC_AUDIT_JS)
    for check in ("docOverflowPx", "viewportClip", "cardClip", "crushedText", "wrappedPills",
                  "misalignedSelects", "dockOverlap"):
        assert not audit[check], (label, step, check, audit[check])
    for option in dialog.locator("label.list-row.check").all():
        box = option.locator(".box").bounding_box()
        text = option.locator(".grow").bounding_box()
        assert box and text and text["x"] >= box["x"] + box["width"], (label, step, box, text)
        assert abs(box["y"] + box["height"] / 2 - text["y"] - text["height"] / 2) <= 2, (label, step, box, text)
    clipped = dialog.locator(".chips button, .ritual-footer button, .badge").evaluate_all("""controls =>
        controls.filter(el => {
            const text = document.createRange();
            text.selectNodeContents(el);
            const lines = Array.from(text.getClientRects(), r => r.top + r.height / 2);
            return lines.some(y => Math.abs(y - lines[0]) > 2) || el.scrollWidth > el.clientWidth + 1;
        }).map(el => el.innerText)""")
    assert not clipped, (label, step, clipped)
    bounds = dialog.bounding_box()
    for el in [panel, *rows.all(), dialog.locator("button.primary")]:
        box = el.bounding_box()
        assert bounds and box and box["x"] >= bounds["x"] - 1 and box["width"] >= 44, box
        assert box["x"] + box["width"] <= bounds["x"] + bounds["width"] + 1, box
        assert el.evaluate("e => e.scrollWidth <= e.clientWidth + 1"), step
    capture(page, label, step)
    return plan


def exercise(ctx, peer, origin, db, width, lang, theme, skin, zone):
    label = f"{width}-{lang}-{theme}-{skin}"
    other = register(ctx, peer, origin, label, lang, zone)
    other("me/preferences", "PATCH", skin=skin, theme=theme, focus_dnd=False)
    state = other("state")
    uid, today = state["user"]["id"], state["today"]
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    shutdown, kickoff = fixture(db, uid, pid, today)
    draft = "明天复核报销凭证。" if lang == "zh" else "Review the expense receipts tomorrow."
    page = ctx.new_page()
    page.set_default_timeout(9000)
    endpoints = {origin + "/api/rituals/" + name for name in ("shutdown", "kickoff")}
    requests, errors = [], []

    def intercept(route):
        request = route.request
        if not request.url.startswith(origin + "/"):
            return route.abort()
        if request.url.removesuffix("/receipt") in endpoints:
            assert request.method == "POST"
            requests.append(request)
        route.continue_()

    def lose_response(route):
        # Commit to SQLite, then reset only the response to the browser.
        requests.append(route.request)
        saved = route.fetch()
        assert saved.ok, saved.status
        route.abort("connectionreset")

    def press(button):
        button.tap() if width < 500 else button.click()

    def console(msg):
        expected = msg.location.get("url") in endpoints and msg.text.startswith("Failed to load resource:")
        if msg.type == "error" and not expected:
            errors.append(msg.text)

    page.on("console", console)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400
            and not (r.status == 412 and r.url in endpoints) else None)
    page.route("**/*", intercept)
    page.goto(origin + "/#life")
    expect(page.locator("html")).to_have_attribute("data-skin", skin)
    expect(page.locator("html")).to_have_attribute("lang", "zh-CN" if lang == "zh" else "en")
    assert page.locator("html").evaluate("e => e.classList.contains('dark')") == (theme == "dark")
    openers = page.locator(".life-rituals button")
    dialog = page.get_by_role("dialog")
    submit = dialog.locator("button.primary")
    note = dialog.locator("textarea")
    changed = dialog.locator(".ritual-changed")
    caps = dialog.locator(".chips button")

    for mode, reasons, target in (("shutdown", shutdown, tomorrow), ("kickoff", kickoff, today)):
        evening = mode == "shutdown"
        endpoint = origin + "/api/rituals/" + mode
        preview, receipt = endpoint + "/preview", endpoint + "/receipt"
        before = snapshot(db, uid)
        with page.expect_response(preview) as first:
            press(openers.last if evening else openers.first)
        original = inspect_plan(page, label, mode + "-preview", first.value, reasons, today, target)
        expect(changed).to_be_hidden()
        if evening:
            note.fill(draft)
            dialog.locator('input[type="checkbox"]').last.press("Space")
        else:
            # Three hours are booked. A 90-minute task cannot fit a four-hour budget.
            with page.expect_response(preview) as tight:
                press(caps.first)
            limited = {key: "capacity" if reason == "scheduled" else reason for key, reason in reasons.items()}
            inspect_plan(page, label, "kickoff-capacity", tight.value, limited, today, target)
            with page.expect_response(preview) as larger:
                press(caps.last)
            original = inspect_plan(page, label, "kickoff-expanded", larger.value, reasons, today, target)
        assert snapshot(db, uid) == before and not requests

        proposed, = [item for item in original["items"] if item["reason"] == "scheduled"]
        taken = other("schedule/blocks", "POST", title="临时预约" if lang == "zh" else "New appointment",
                      date=target, start=proposed["start"], end=proposed["end"])["id"]
        booked = snapshot(db, uid)
        assert set(booked["blocks"]) == {*before["blocks"], taken}
        with page.expect_response(preview) as refreshed, page.expect_response(endpoint) as stale:
            press(submit)
        assert stale.value.status == 412 and stale.value.request.post_data_json["expected_version"] == original["version"]
        expect(changed).to_be_visible()
        replacement = inspect_plan(page, label, mode + "-changed", refreshed.value, reasons, today, target)
        assert replacement["version"] != original["version"]
        updated, = [item for item in replacement["items"] if item["reason"] == "scheduled"]
        assert updated["start"] != proposed["start"] and updated["id"] == proposed["id"]
        if evening:
            expect(note).to_have_value(draft)
            expect(dialog.locator('input[type="checkbox"]').last).to_be_checked()
        else:
            expect(caps.last).to_have_attribute("data-on", "true")
        assert snapshot(db, uid) == booked and [r.url for r in requests] == [endpoint]

        page.route(endpoint, lose_response, times=1)
        with page.expect_response(receipt) as recovered:
            press(submit)
        assert recovered.value.ok and recovered.value.request.method == "POST"
        expect(dialog).to_be_hidden()
        assert [r.url for r in requests] == [endpoint, endpoint, receipt]
        sent = requests[1].post_data_json
        assert sent["expected_version"] == replacement["version"] and sent["expected_date"] == today
        assert sent["request_id"] and recovered.value.request.post_data_json == sent
        after = snapshot(db, uid)
        assert after["actions"] == [*before["actions"], (mode,)]
        assert set(after["receipts"]) == {*before["receipts"], sent["request_id"]}
        result = recovered.value.json()
        assert json.loads(after["receipts"][sent["request_id"]]) == result
        assert after["notes"] == [(today, draft)]
        blocks = booked["blocks"]
        if evening:
            assert result == {"ok": True, "rolled": 1, "remaining": 2, "focus_dnd": True}
            assert after["settings"] == (before["settings"][0], 1) and after["tasks"] == before["tasks"]
            blocks[updated["id"]].update(date=tomorrow, start_time=updated["start"], end_time=updated["end"], conflict=0)
        else:
            assert result == {"ok": True, "slotted": 1, "already": 1, "skipped": [], "capacity_hours": 7}
            assert after["settings"] == (7, 1) and after["tasks"] == {**before["tasks"], updated["id"]: "in_progress"}
            added, = set(after["blocks"]) - set(blocks)
            row = after["blocks"][added]
            assert row["source"] == "kickoff" and row["task_id"] == updated["id"]
            assert [row[k] for k in ("date", "start_time", "end_time")] == [today, updated["start"], updated["end"]]
            blocks[added] = row
        assert after["blocks"] == blocks
        capture(page, label, mode + "-recovered")
        requests.clear()
    assert not errors, errors
    print(label, "PASS: reviewed slots, stale plans, drafts, lost responses and single writes", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    zone = morning_zone()
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser, closing(
            sqlite3.connect((Path(tmp) / "db/orbit.db").as_uri() + "?mode=rw", uri=True)) as db:
        db.row_factory = sqlite3.Row
        for width, height in ((1440, 900), (390, 844)):
            for language, theme, skin in STYLES:
                with closing(browser.new_context(viewport={"width": width, "height": height}, locale=language,
                             timezone_id=zone, is_mobile=width < 500, has_touch=width < 500,
                             service_workers="block", reduced_motion="reduce")) as ctx, closing(browser.new_context()) as peer:
                    try:
                        exercise(ctx, peer, origin, db, width, language, theme, skin, zone)
                    except Exception:
                        if ctx.pages:
                            capture(ctx.pages[-1], f"{width}-{language}-{theme}-{skin}", "failed")
                        raise
