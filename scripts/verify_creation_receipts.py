"""Exercise lost task and event responses against a disposable Orbit and its real SQLite DB.

Run .venv/bin/python scripts/verify_creation_receipts.py after building web/dist.
Set ORBIT_ACCEPTANCE_DIST to serve an isolated frontend build instead.
"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify_scene(ctx, origin, db, state, scene, lang):
    calendar = scene in ("calendar", "cmd-event")
    command = scene.startswith("cmd-")
    cabin = {"calendar": "schedule", "life": "life"}.get(scene, "work")
    project = next(p for p in state["projects"] if p["domain"] == ("life" if cabin == "life" else "work"))
    endpoint = origin + ("/api/schedule/blocks" if calendar else "/api/tasks")
    receipt = endpoint + "/receipt"
    writes, lookups, held, errors = [], [], [], []
    page = ctx.new_page()
    width = page.viewport_size["width"]
    mobile = width < 500
    page.set_default_timeout(7000)
    page.on("pageerror", lambda error: errors.append(str(error)))

    def check_console(msg):
        # A background state refresh may coincide with forced browser offline.
        if (case == "offline" and msg.text.endswith("net::ERR_INTERNET_DISCONNECTED")
                and msg.location.get("url", "").split("?")[0] == origin + "/api/state"):
            return
        if msg.type == "error" and not (
            msg.text.startswith("Failed to load resource:") and msg.location.get("url") in (endpoint, receipt)
        ):
            errors.append(msg.text)

    def send(route):
        request = route.request
        if request.method != "POST":
            return route.continue_()
        if request.url == receipt:
            lookups.append(request.post_data_json)
            if case == "limited":
                return route.fulfill(status=429, json={"detail": "Check later"})
            if case == "unreachable":
                return route.abort("connectionreset")
            return route.continue_()
        writes.append(request.post_data_json)
        if case == "repeat" and len(writes) == 1:
            held.append(route)
            return
        if len(writes) > 1:
            return route.continue_()
        if case == "unsent":
            return route.abort("connectionreset")
        # Commit to the real server first, then lose only its response.
        result = route.fetch()
        assert result.status == 201, result.status
        if case == "offline":
            ctx.set_offline(True)
            return route.abort("internetdisconnected")
        if case == "unreachable":
            return route.abort("connectionreset")
        route.fulfill(status=502, json={"detail": "Dropped response"})

    def records():
        if calendar:
            rows = db.execute("SELECT id,user_id,date,start_time,end_time FROM schedule_blocks "
                              "WHERE title_zh=? ORDER BY id", (title,)).fetchall()
            target = (state["user"]["id"], state["today"], "13:40", "14:00")
        else:
            rows = db.execute("SELECT id,project_id FROM tasks WHERE title_zh=? ORDER BY id", (title,)).fetchall()
            target = (project["id"],)
        assert all(row[1:] == target for row in rows), (scene, rows, target)
        return [row[0] for row in rows]

    def click(target):
        if mobile:
            target.tap()
        else:
            target.click()

    def start(use_palette):
        if use_palette:
            click(page.locator(".cmd-btn"))
            field = page.locator(".palette-in input")
        elif calendar:
            click(page.locator(".calendar-actions .primary"))
            field = page.locator(".calendar-new [name=title]")
            page.locator('.calendar-new [name="start"]').fill("13:40")
            page.locator('.calendar-new [name="end"]').fill("14:00")
        else:
            field = page.locator(".proj-quick-add input")
        prefix = "+ 13:40-14:00 " if calendar else "+ "
        query = prefix + title if use_palette else title
        field.fill(query)
        if use_palette:
            expect(page.locator(".palette-row[data-active]")).to_be_visible()
        return field, query

    def submit():
        if calendar and not using_palette:
            click(page.locator(".calendar-new .primary"))
        elif mobile:
            click(page.locator(".palette-row[data-active]" if using_palette else ".proj-quick-add button"))
        else:
            field.press("Enter")

    case = "setup"
    page.on("console", check_console)
    page.route(endpoint, send)
    page.route(receipt, send)
    page.goto(origin + "/#" + cabin)
    if command:
        expect(page.locator(".work-view")).to_be_visible()

    previous = None
    quick_task = page.locator(".proj-quick-add input")
    unconfirmed = "无法确认" if lang == "zh" else "unconfirmed"
    cases = ("unreachable", "recovered", "repeat", "unsent", "limited", "offline")
    for case in cases:
        # Repeat deliberately without a reload or a change to the task or event.
        writes.clear()
        lookups.clear()
        retry = case not in ("recovered", "repeat")
        lookup = case not in ("offline", "repeat")
        label = "复核发票" if lang == "zh" else "Review receipt"
        serial = cases.index("recovered" if case == "repeat" else case) + 1
        title = f"{label} {scene} {serial}"
        if scene == "cmd-task" and case == "recovered":
            # A same-title local draft has no receipt and must remain unchanged.
            quick_task.fill(title)
        using_palette = command
        field, query = start(using_palette)
        with page.expect_request(receipt if lookup else endpoint):
            submit()
        if case == "repeat":
            # A delayed write must guard the form even against another Enter.
            if calendar and not command:
                expect(page.locator(".calendar-new .primary")).to_be_disabled()
            else:
                expect(field).not_to_be_editable()
            page.keyboard.press("Enter")
            held.pop().continue_()
        if retry:
            expect(field).to_be_editable()
            expect(field).to_have_value(query)
            notice = page.locator(".palette-feedback" if command else ".toast")
            expect(notice).to_contain_text(unconfirmed)
            expect(notice).to_be_in_viewport()
            if case == "offline":
                assert not page.evaluate("navigator.onLine")
                ctx.set_offline(False)
                page.wait_for_function("navigator.onLine")
            if command:
                expect(page.locator(".palette-row[data-active]")).to_be_enabled()
            elif calendar:
                expect(page.locator(".calendar-new .primary")).to_be_enabled()
            assert len(records()) == (0 if case == "unsent" else 1)
            if case == "unreachable" and (folder := os.getenv("ORBIT_ACCEPTANCE_DIR")):
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.screenshot(path=Path(folder) / f"{width}-{scene}-retry.png", animations="disabled")
            if command and case == "limited":
                # Switching from the palette to the regular form must keep the
                # original request ID, even when JSON fields change order.
                page.keyboard.press("Escape")
                expect(field).to_be_hidden()
                using_palette = False
                field, query = start(using_palette)
            elif scene == "work" and case == "limited":
                # Retry a pending quick task from the palette instead.
                using_palette = True
                field, query = start(using_palette)
            with page.expect_request(endpoint):
                submit()
        if using_palette or calendar:
            expect(field).to_be_hidden()
        else:
            expect(field).to_have_value("")
        if retry:
            # Do not wait out the old toast timer after the user already succeeded.
            expect(notice.filter(has_text=unconfirmed)).to_be_hidden(timeout=450)
        ids = records()
        assert len(ids) == (2 if case == "repeat" else 1), (scene, case, ids)
        assert len(writes) == (2 if retry else 1), writes
        assert writes[0]["request_id"] and writes[0] == writes[-1]
        assert lookups == ([writes[0]] if lookup else []), (writes, lookups)
        if case == "repeat":
            assert writes[0]["request_id"] != previous["request_id"]
            assert writes[0] == {**previous, "request_id": writes[0]["request_id"]}
        previous = writes[0]
        snapshot = ctx.request.get(origin + "/api/state").json()
        saved = sorted(r["id"] for r in snapshot["schedule" if calendar else "tasks"] if r["title"][lang] == title)
        assert saved == ids, (scene, case, saved, ids)
        if using_palette and not calendar:
            expect(page.locator(".work-task-drawer .td-crumb-id")).to_have_text(f"#{ids[-1]}")
            page.keyboard.press("Escape")
            expect(page.locator(".work-task-drawer")).to_be_hidden()
            if scene == "work":
                expect(quick_task).to_have_value("")
            elif case == "recovered":
                expect(quick_task).to_have_value(title)
                quick_task.fill("")
        else:
            key = "block" if calendar else "routine" if cabin == "life" else "task"
            expect(page.locator(f'[data-{key}-id="{ids[-1]}"]').first).to_be_visible()
        assert not errors, errors
    page.close()
    print(width, lang, scene, "recovery, repeat, lost lookup, unsent, 429 and offline retries passed", flush=True)


def verify(ctx, origin, db, lang):
    def local(route):
        if not route.request.url.startswith(origin + "/"):
            return route.abort()
        path = urlsplit(route.request.url).path
        if (dist := os.getenv("ORBIT_ACCEPTANCE_DIST")) and (path == "/" or path.startswith("/assets/")):
            root = Path(dist).resolve()
            asset = (root / (path.lstrip("/") or "index.html")).resolve()
            assert asset.is_relative_to(root)
            return route.fulfill(path=asset)
        route.continue_()

    ctx.route("**/*", local)
    auth = ctx.request.post(origin + "/api/auth/demo").json()
    headers = {"X-Orbit-CSRF": auth["csrf"]}
    assert ctx.request.patch(origin + "/api/me/preferences", headers=headers, data={
        "locale": lang, "theme": "light" if lang == "zh" else "dark",
        "skin": "minimal" if lang == "zh" else "companion",
    }).ok
    state = ctx.request.get(origin + "/api/state").json()
    for scene in ("work", "life", "calendar", "cmd-task", "cmd-event"):
        verify_scene(ctx, origin, db, state, scene, lang)


def main():
    env = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(env, ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, temp = _start_ephemeral_orbit()
    try:
        db_url = (Path(temp.name) / "orbit.db").as_uri() + "?mode=ro"
        with (
            closing(sqlite3.connect(db_url, uri=True)) as db,
            sync_playwright() as pw,
            closing(_launch_browser(pw)) as browser,
        ):
            for width, height, lang in ((1440, 900, "zh"), (390, 844, "en")):
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", reduced_motion="reduce", locale=lang,
                )) as ctx:
                    verify(ctx, origin, db, lang)
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
