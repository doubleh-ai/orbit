"""Resume the scheduling half of a Navi task request in an isolated, keyless demo.

Use web/dist or ORBIT_ACCEPTANCE_DIST. Set ORBIT_ACCEPTANCE_DIR to keep screenshots.
"""
from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import GEOMETRIC_AUDIT_JS
from verify_assistant_tools import disable_web_search
from verify_history_sync import register
from verify_work_actions import STYLES, capture
from verify_workspace_sync import ROOT, server


def exercise(ctx, base, database, width, lang, theme, skin):
    label = f"continuation-{width}-{lang}-{theme}-{skin}"
    zh = lang == "zh"
    title = "整理票据" if zh else "Sort receipts"
    prompt = ("先建整理票据的任务，明天9点到9点半之间帮我找30分钟，空不出来就保留任务。" if zh else
              "Create task: Sort receipts and schedule it tomorrow for 30 minutes")
    api = register(ctx, base, "continuation", lang)
    api("me/preferences", "PATCH", home_timezone="Asia/Shanghai", theme=theme, skin=skin)
    state = api("state")
    uid = state["user"]["id"]
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    nav = next(a["id"] for a in state["agents"] if a["slug"] == "navi")
    api(f"agents/{nav}", "PATCH", autonomy_gear="copilot")
    tomorrow = date.fromisoformat(state["today"]) + timedelta(days=1)
    day = tomorrow.isoformat()
    errors, failures, posts = [], [], []
    stream = base + "/api/chat/stream"
    messages = base + "/api/chat/messages/"

    def local(route):
        req = route.request
        if not req.url.startswith(base + "/"):
            errors.append("outbound request")
            return route.abort()
        if req.method != "GET" and (req.url == stream or req.url.startswith(messages)):
            posts.append((req.method, req.url))
        route.continue_()

    def console(message):
        if message.type == "error" and not (message.location.get("url", "").endswith("/schedule/retry")
                                            and message.text.startswith("Failed to load resource:")):
            errors.append(message.text)

    def press(target):
        target.tap() if width < 500 else target.click()

    def open_chat():
        press(page.locator(".perch-stage:visible").first)
        expect(page.locator(".dock-composer textarea")).to_be_visible()

    def card(mid):
        return page.locator(f'.msg.agent[data-message-id="{mid}"] .orbit-plan-card')

    def snap(target, stage):
        target.evaluate("el => el.scrollIntoView({block:'center'})")
        expect(target).to_be_in_viewport(ratio=.95)
        bounds = target.bounding_box()
        assert bounds and bounds["x"] >= -1 and bounds["x"] + bounds["width"] <= width + 1, (stage, bounds)
        assert target.evaluate("""el => el.scrollWidth <= el.clientWidth + 1 &&
            [...el.querySelectorAll("input,button")].every(control => {
              const box = control.getBoundingClientRect();
              if (!box.width || !box.height) return true;
              const hit = document.elementFromPoint(box.x+box.width/2, box.y+box.height/2);
              return box.left >= -1 && box.right <= innerWidth+1 && control.contains(hit);
            })"""), stage
        audit = page.evaluate(GEOMETRIC_AUDIT_JS)
        for key in ("docOverflowPx", "viewportClip", "cardClip", "crushedText", "wrappedPills",
                    "misalignedSelects", "dockOverlap"):
            assert not audit[key], (stage, key, audit[key])
        capture(page, label, stage)

    def stored(task=None, blocks=(), receipts=()):
        # Query all dates, including any stray writes on the currently displayed day.
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            tasks = db.execute("SELECT id FROM tasks WHERE project_id=? AND title_zh=?", (pid, title)).fetchall()
            actual = db.execute("""SELECT id, task_id, date, start_time, end_time FROM schedule_blocks
                WHERE user_id=? AND track='human' ORDER BY id""", (uid,)).fetchall()
            actions = db.execute("""SELECT id,action_state FROM agent_messages
                WHERE user_id=? AND sender_kind='agent' AND action_json!='' ORDER BY id""", (uid,)).fetchall()
        assert tasks == ([(task,)] if task else []), tasks
        assert actual == list(blocks), actual
        assert actions == list(receipts), actions

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("console", console)
    page.on("response", lambda r: failures.append((r.url, r.status)) if r.status >= 400 else None)
    page.add_init_script("sessionStorage.setItem('orbit.follow_enabled','0')")
    page.goto(base + "/#work")
    open_chat()
    assert page.evaluate("document.documentElement.dataset.skin") == skin
    assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
    disable_web_search(page)
    page.locator(".dock-composer textarea").fill(prompt)
    with page.expect_request(stream) as sent:
        press(page.locator(".dock-send-circle"))
    body = sent.value.post_data_json
    assert body["single_agent"] and body["cabin"] == "work" and not body["web_search"]
    assert body["project_id"] == pid and body["target"] == "navi"
    proposal = page.locator(".orbit-plan-card").filter(has_text=title)
    expect(proposal).to_have_attribute("data-state", "pending")
    mid = int(page.locator(".msg.agent").filter(has=proposal).get_attribute("data-message-id"))
    path = f"chat/messages/{mid}"
    action = base + f"/api/{path}/action"
    retry = base + f"/api/{path}/schedule/retry"
    queued = api(path)
    assert queued["meta"]["engine"]["mode"] == "local_planner"
    assert [r["status"] for r in queued["action_results"]] == ["queued", "queued"]
    slot = queued["action_results"][-1]
    assert (slot["focus_date"], slot["start"], slot["end"]) == (day, "09:00", "09:30")
    stored(receipts=[(mid, "")])

    # Another device takes the proposed slot after the preview and before approval.
    busy = api("schedule/blocks", "POST", date=day, start="09:00", end="09:30", title="Peer booking")["id"]
    occupied = [(busy, None, day, "09:00", "09:30")]
    original = card(mid)
    with page.expect_response(action) as approval:
        press(original.locator(".orbit-plan-cta"))
    assert approval.value.ok
    expect(original).to_have_attribute("data-state", "applied")
    created, skipped = api(path)["action_results"]
    assert (created["type"], created["status"]) == ("create_task", "applied")
    assert (skipped["type"], skipped["status"]) == ("create_block", "skipped")
    task = created["id"]
    partial = [(mid, "applied")]
    stored(task, occupied, partial)
    snap(original, "partial")

    # Start from persisted history. A failed retry must leave both the task and the other event alone.
    page.reload()
    open_chat()
    toggle = original.locator(".schedule-receipt-toggle")
    expect(toggle).to_be_enabled()
    press(toggle)
    form = original.locator(".schedule-receipt-editor")
    when = form.locator("input[type=date]")
    start = form.locator("input[type=time]")
    duration = form.locator("input[type=number]")
    submit = form.locator("button[type=submit]")
    expect(when).to_have_value(day)
    expect(start).to_have_value("09:00")
    expect(duration).to_have_value("30")
    expect(submit).to_be_enabled()
    with page.expect_response(retry) as blocked:
        press(submit)
    assert blocked.value.status == 409
    expect(form.get_by_role("alert")).to_be_visible()
    stored(task, occupied, partial)
    snap(form, "occupied")
    api(f"schedule/blocks/{busy}", "DELETE")
    stored(task, receipts=partial)

    # Exercise the original time as well as an explicitly chosen different day.
    destination, begin, end = day, "09:00", "09:30"
    if skin == "minimal":
        destination, begin, end = (tomorrow + timedelta(days=1)).isoformat(), "15:10", "15:55"
        when.fill(destination)
        start.fill(begin)
        duration.fill("45")
    expect(submit).to_be_enabled()
    snap(form, "reschedule")
    with page.expect_response(retry) as resumed:
        press(submit)
    assert resumed.value.ok, resumed.value.status
    result = resumed.value.json()
    child = result["id"]
    assert child != mid and result["action_state"] == "applied"
    added, = result["action_results"]
    assert (added["type"], added["status"]) == ("create_block", "applied")
    block = added["id"]
    placed = [(block, task, destination, begin, end)]
    applied = [*partial, (child, "applied")]
    stored(task, placed, applied)
    scheduled = card(child)
    expect(scheduled).to_have_attribute("data-state", "applied")
    expect(scheduled.locator(".receipt-when")).to_contain_text(f"{begin}–{end}")
    expect(scheduled).to_contain_text(title)
    expect(original.locator(".orbit-plan-notice[data-partial],.schedule-receipt-toggle,.orbit-plan-undo")).to_have_count(0)
    snap(scheduled, "scheduled")

    press(scheduled.locator(".orbit-plan-locate"))
    expect(page.locator(".schedule-date-handle:visible")).to_contain_text(destination[-5:])
    target = page.locator(f'.blk[data-block-id="{block}"]')
    expect(target).to_be_in_viewport()
    expect(target).to_contain_text(title)
    capture(page, label, "calendar")
    day_blocks = api("state?schedule_date=" + destination)["schedule"]
    assert [b["id"] for b in day_blocks if b.get("task_id") == task] == [block]

    page.goto(base + "/#work")
    page.reload()
    open_chat()
    expect(scheduled.locator(".receipt-when")).to_contain_text(f"{begin}–{end}")
    stored(task, placed, applied)
    undo = messages + str(child) + "/action"
    with page.expect_response(undo) as dismissed:
        press(scheduled.locator(".orbit-plan-undo"))
    assert dismissed.value.ok and dismissed.value.request.post_data_json["action"] == "dismiss"
    expect(scheduled).to_have_attribute("data-state", "undone")
    expect(original).to_have_attribute("data-state", "applied")
    expect(original.locator(".orbit-plan-notice[data-partial]")).to_be_visible()
    expect(scheduled.locator(".orbit-plan-locate,.orbit-plan-undo")).to_have_count(0)
    snap(scheduled, "undone")
    page.reload()
    open_chat()
    expect(scheduled).to_have_attribute("data-state", "undone")
    assert api(path)["action_results"][0]["id"] == task
    stored(task, receipts=[*partial, (child, "undone")])
    assert posts == [("POST", url) for url in (stream, action, retry, retry, undo)], posts
    assert failures == [(retry, 409)] and not errors, (failures, errors)
    print(label, "occupied at approval, continued once, calendar, refresh and block-only undo OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(
        channel="chrome", args=["--disable-background-networking",
                                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
    )) as chrome:
        for lang, theme, skin in STYLES:
            for width, height in ((390, 844), (1440, 900)):
                with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, closing(
                    chrome.new_context(viewport={"width": width, "height": height},
                                       is_mobile=width < 500, has_touch=width < 500,
                                       locale="zh-CN" if lang == "zh" else "en-US", timezone_id="Asia/Shanghai",
                                       reduced_motion="reduce", service_workers="block")
                ) as context:
                    exercise(context, origin, Path(temp) / "db/orbit.db", width, lang, theme, skin)
