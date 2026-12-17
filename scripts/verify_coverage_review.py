"""Exercise Google free/busy review in the morning dialog on a disposable local Orbit.

Run after building web/dist, or set ORBIT_ACCEPTANCE_DIST to an isolated build.
Set ORBIT_ACCEPTANCE_DIR to retain screenshots for each Chrome scenario.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_history_sync import register
from verify_ritual_review import snapshot
from verify_work_actions import STYLES, capture, visible_controls
from verify_work_timebox import morning_zone
from verify_workspace_sync import ROOT, server
from server import seed


def fixture(ctx, origin, db, label, lang, theme, skin, zone):
    api = register(ctx, origin, label, lang)
    api("me/preferences", "PATCH", skin=skin, theme=theme, home_timezone=zone)
    me = api("me")
    assert me["demo"] and me["user"]["home_timezone"] == zone
    started = api("google/begin", "POST", kind="busy", demo=True, lifetime="session")
    assert started == {"demo": True}
    grant, = api("google/status")["grants"]
    assert grant["kind"] == "busy" and grant["session"] and not grant["paused"]
    state = api("state")
    uid, day = me["user"]["id"], state["today"]
    project = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    with db:
        db.execute("UPDATE tasks SET status='done' WHERE owner_id=? AND is_sample=1", (uid,))
        tid = seed.add_task(db, project, "核对交接材料", "Review handover notes")
        db.execute("UPDATE tasks SET estimate_min=30 WHERE id=?", (tid,))
        # Local bookings leave 19:00 available. The demo calendar occupies 19:00–19:30.
        seed.add_block(db, uid, day, "09:00", "19:00", "外出培训", "Workshop", "human", "meeting")
    return api, uid, me["csrf"], tid, day


def expire_window(db, uid):
    # Expire only the checked period, keeping the same live session and grant.
    with db:
        expired = db.execute("""UPDATE google_cache SET expires=1 WHERE name='window'
            AND generation=(SELECT generation FROM google_grants WHERE uid=? AND kind='busy' AND demo=1)""", (uid,))
        assert expired.rowcount == 1


def exercise(ctx, origin, db, width, lang, theme, skin, zone):
    label = f"{width}-{lang}-{theme}-{skin}"
    api, uid, csrf, tid, day = fixture(ctx, origin, db, label, lang, theme, skin, zone)
    before = snapshot(db, uid)
    endpoint = origin + "/api/rituals/kickoff"
    preview, query = endpoint + "/preview", origin + "/api/google/day"
    page = ctx.new_page()
    page.set_default_timeout(9000)
    calls, errors = [], []

    def intercept(route):
        request = route.request
        if not request.url.startswith(origin + "/"):
            errors.append("outbound request")
            return route.abort()
        if request.url in (query, endpoint, preview):
            assert request.method == "POST" and request.headers.get("x-orbit-csrf") == csrf
            body = request.post_data_json
            calls.append(request.url)
            if request.url == query:
                assert body["day"] == day and body["zone"] == zone and body["details"] is False
                assert set(body) <= {"day", "zone", "details", "revision", "private_preview"}
                if calls.count(query) == 1:
                    return route.fulfill(status=503, json={"detail": "private-upstream-error"})
        elif request.url.startswith(origin + "/api/google/") and request.method != "GET":
            errors.append("unexpected Google operation")
            return route.abort()
        route.continue_()

    def console(msg):
        expected = msg.location.get("url") in (query, endpoint) and msg.text.startswith("Failed to load resource:")
        if msg.type == "error" and not expected:
            errors.append(msg.text)

    page.on("console", console)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400
            and (r.status, r.url) not in ((503, query), (412, endpoint)) else None)
    ctx.route("**/*", intercept)
    page.goto(origin + "/#life")
    html = page.locator("html")
    expect(html).to_have_attribute("data-skin", skin)
    expect(html).to_have_attribute("lang", "zh-CN" if lang == "zh" else "en")
    assert html.evaluate("e => e.classList.contains('dark')") == (theme == "dark")
    dialog = page.get_by_role("dialog")
    notice = dialog.locator(".calendar-check")
    check = notice.locator("button")
    confirm = dialog.locator(".ritual-footer button.primary")
    row = dialog.locator(".ritual-item")

    def press(button):
        button.tap() if width < 500 else button.click()

    def inspect(step, button):
        expect(button).to_be_enabled()
        button.scroll_into_view_if_needed()
        expect(button).to_be_in_viewport(ratio=.99)
        expect(row).to_be_in_viewport(ratio=.99)
        visible_controls(button)
        box = button.bounding_box()
        assert box and box["width"] >= 44 and box["height"] >= 30, box
        audit = page.evaluate(GEOMETRIC_AUDIT_JS)
        for key in ("docOverflowPx", "viewportClip", "cardClip", "crushedText", "wrappedPills",
                    "misalignedSelects", "dockOverlap"):
            assert not audit[key], (label, step, key, audit[key])
        expect(dialog).not_to_contain_text("Kyoto")
        expect(dialog).not_to_contain_text("private-upstream-error")
        assert snapshot(db, uid) == before, step
        capture(page, label, "coverage-" + step)

    def plan(response, reason):
        assert response.ok, response.status
        result = response.json()
        assert result["target_date"] == day and result["timezone"] == zone
        item, = result["items"]
        assert item["id"] == tid and item["reason"] == reason, item
        expect(row).to_have_attribute("data-reason", reason)
        expect(row).to_contain_text(item["title"][lang])
        if reason == "unchecked":
            assert "start" not in item and "end" not in item and not item.get("alternatives")
            expect(notice).to_contain_text("Google")
            expect(confirm).to_contain_text("暂不排期" if lang == "zh" else "without scheduling")
        else:
            assert (item["start"], item["end"]) == ("19:30", "20:00")
            expect(row).to_contain_text("19:30–20:00")
            expect(check).to_be_hidden()
        return result["version"]

    def review(step):
        with page.expect_response(preview) as refreshed, page.expect_response(query) as checked:
            press(check)
        assert checked.value.ok, checked.value.status
        result = checked.value.json()
        assert set(result) == {"start", "end", "checked", "intervals"} and result["intervals"]
        version = plan(refreshed.value, "scheduled")
        inspect(step, confirm)
        return version

    with page.expect_response(preview) as first:
        press(page.locator(".life-rituals button").first)
    original = plan(first.value, "unchecked")
    inspect("01-unchecked", check)
    assert calls == [preview]

    with page.expect_response(query) as failed:
        press(check)
    assert failed.value.status == 503
    expect(dialog.locator(".calendar-check[role=alert], .calendar-check [role=alert]")).to_be_visible()
    expect(row).to_have_attribute("data-reason", "unchecked")
    inspect("02-retry", check)
    assert calls == [preview, query]

    reviewed = review("03-preview")
    assert reviewed != original and calls == [preview, query, query, preview]
    # A real user may leave the dialog open past the snapshot's expiry.
    expire_window(db, uid)
    with page.expect_response(preview) as changed, page.expect_response(endpoint) as stale:
        press(confirm)
    assert stale.value.status == 412 and stale.value.request.post_data_json["expected_version"] == reviewed
    plan(changed.value, "unchecked")
    expect(dialog.locator(".ritual-changed")).to_be_visible()
    inspect("04-expired", check)
    assert calls == [preview, query, query, preview, endpoint, preview]

    current = review("05-refreshed")
    assert calls == [preview, query, query, preview, endpoint, preview, query, preview]
    with page.expect_response(endpoint) as saved:
        press(confirm)
    assert saved.value.ok and saved.value.json()["slotted"] == 1
    expect(dialog).to_be_hidden()
    body = saved.value.request.post_data_json
    assert body["expected_version"] == current and body["expected_date"] == day and body["task_ids"] == [tid]
    assert body["request_id"] and calls.count(endpoint) == 2 and calls.count(query) == 3
    after = snapshot(db, uid)
    assert after["tasks"] == {**before["tasks"], tid: "in_progress"}
    assert after["actions"] == [*before["actions"], ("kickoff",)]
    assert set(after["receipts"]) == {*before["receipts"], body["request_id"]}
    assert json.loads(after["receipts"][body["request_id"]]) == saved.value.json()
    added, = set(after["blocks"]) - set(before["blocks"])
    block = after["blocks"][added]
    assert block["source"] == "kickoff" and block["task_id"] == tid
    assert [block[k] for k in ("date", "start_time", "end_time")] == [day, "19:30", "20:00"]
    assert after["blocks"] == {**before["blocks"], added: block}
    replay = api("rituals/kickoff", "POST", **body)
    assert replay == saved.value.json()
    assert snapshot(db, uid) == after
    capture(page, label, "coverage-06-saved")
    assert not errors, errors
    print(label, "PASS: explicit busy checks, retry, stale preview, manual save and one reservation", flush=True)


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
                             service_workers="block", reduced_motion="reduce")) as ctx:
                    try:
                        exercise(ctx, origin, db, width, language, theme, skin, zone)
                    except Exception:
                        if ctx.pages:
                            capture(ctx.pages[-1], f"{width}-{language}-{theme}-{skin}", "coverage-failed")
                        raise
