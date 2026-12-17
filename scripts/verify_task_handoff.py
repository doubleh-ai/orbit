"""Exercise task handoff, in-place scheduling, undo and calendar navigation in isolated sessions."""

import os
import secrets
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_assistant_tools import disable_web_search


def capture(page, name):
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        path = Path(folder) / f"{page.viewport_size['width']}-task-{name}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), animations="disabled")


def verify(context, origin, width):
    login = context.request.post(origin + "/api/auth/register", data={
        "username": f"taskcheck{width}", "password": secrets.token_urlsafe(24),
        "locale": "zh", "timezone": "Asia/Shanghai",
    })
    assert login.ok, login.status
    today = date.fromisoformat(context.request.get(origin + "/api/state").json()["today"])
    tomorrow = (today + timedelta(days=1)).isoformat()
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(6500)
    page.goto(origin + "/#work")
    title = "复核合同与报价"
    new_task = page.locator(".proj-quick-add input")
    new_task.fill(title)
    new_task.press("Enter")
    task = page.locator(".work-task").filter(has_text=title)
    task_id = int(task.get_attribute("data-task-id"))
    drawer = page.locator(".work-task-drawer")
    composer = page.locator(".dock-composer textarea")
    destination = page.locator(".chat-destination")

    def handoff():
        task.click()
        ask = drawer.get_by_role("button", name="交给伙伴")
        expect(ask).to_be_in_viewport()
        capture(page, "details")
        ask.click()
        expect(drawer).to_be_hidden()
        expect(composer).to_be_visible()
        expect(destination).to_contain_text(title)
        assert not destination.inner_text().strip().endswith("0"), "Empty draft rendered a stray attachment count"

    def send():
        composer.fill("把这个任务排到明天，留出 30 分钟")
        with page.expect_request("**/api/chat/stream") as request:
            page.locator(".dock-send-circle").click()
        data = request.value.post_data_json
        assert data["single_agent"] and data["mode"] == "router" and data["target"] == "navi"
        return data["page_context"]

    def linked():
        state = context.request.get(origin + "/api/state?schedule_date=" + tomorrow).json()
        return [block for block in state["schedule"] if block.get("task_id") == task_id]

    # Dismissing the chat must clear selection without changing the project.
    handoff()
    disable_web_search(page)
    close = page.locator(".dock-back-btn:visible, .dock-close-btn:visible").first
    close.click()
    page.locator(".perch-stage:visible").first.click()
    expect(destination).not_to_contain_text(title)
    assert "task_id" not in send()
    expect(page.locator(".msg.agent").last).to_contain_text("你想排哪项任务")
    assert not linked()
    close.click()

    handoff()
    capture(page, "context")
    assert send()["task_id"] == task_id
    card = page.locator(".orbit-plan-card").filter(has_text=title)
    expect(card).to_have_attribute("data-state", "pending")
    expect(card).to_contain_text(tomorrow)
    expect(card.locator(".receipt-when")).to_be_visible()
    message = page.locator(".msg.agent").filter(has=card)
    mid = message.get_attribute("data-message-id")
    url = f"{origin}/api/chat/messages/{mid}"
    headers = {"X-Orbit-CSRF": login.json()["csrf"]}

    def edit(start, duration, end, previous, now):
        card.locator(".schedule-receipt-toggle").click()
        form = card.locator(".schedule-receipt-editor")
        expect(form).to_be_visible()
        expect(card.locator(".orbit-plan-ft")).to_be_hidden()
        if now == 2:
            expect(page.locator(".copilot-follow-bar")).to_be_hidden()
            expect(page.locator(".agent-cursor-stage")).to_be_hidden()
        form.locator("input[type=time]").fill(start)
        form.locator("input[type=number]").fill(str(duration))
        assert form.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        capture(page, f"editing-{now}")
        with page.expect_response(url + "/schedule") as response:
            form.locator("button[type=submit]").click()
        assert response.value.ok, response.value.text()
        change = response.value.json()
        assert change["id"] == int(mid) and change["action_results"][-1]["schedule_version"] == now
        assert previous not in change["content"]["zh"] and previous not in change["content"]["en"]
        expect(form).to_be_hidden()
        expect(message).to_have_attribute("data-message-id", mid)
        expect(message).not_to_contain_text(previous)
        interval = f"{start}–{end}"
        expect(card.locator(".receipt-when")).to_contain_text(interval)
        assert message.inner_text().count(interval) == 1 and message.inner_text().count(title) == 1
        assert context.request.get(url).json()["action_results"] == change["action_results"]
        stale = response.value.request.post_data_json
        # Replaying even the same PATCH must never write a second time.
        assert context.request.patch(url + "/schedule", headers=headers, data=stale).status == 409

    assert not linked()
    capture(page, "preview")
    proposed = context.request.get(url).json()["action_results"][-1]
    assert date_minutes(proposed["end"]) - date_minutes(proposed["start"]) == 30
    edit("10:15", 45, "11:00", f'{proposed["start"]}–{proposed["end"]}', 1)
    assert not linked()
    assert context.request.post(url + "/action", headers=headers, data={"action": "approve"}).status == 409
    card.locator(".orbit-plan-cta").click()
    expect(card).to_have_attribute("data-state", "applied")
    block, = linked()
    assert (block["start"], block["end"]) == ("10:15", "11:00")
    expect(card).to_contain_text(f'{block["start"]}–{block["end"]}')
    capture(page, "applied")
    again = {"action": "approve", "schedule_version": 1}
    assert context.request.post(url + "/action", headers=headers, data=again).status == 409
    if width == 1440:
        # A paused jump must not obstruct the editor. Starting a replay then editing again
        # must also release the virtual pointer, without opting the user out of future jumps.
        expect(page.locator(".copilot-follow-bar")).to_be_visible()
        card.locator(".schedule-receipt-toggle").click()
        expect(page.locator(".copilot-follow-bar")).to_be_hidden()
        card.locator(".schedule-receipt-editor input[type=time]").press("Escape")
        expect(card.locator(".schedule-receipt-editor")).to_be_hidden()
        card.locator(".orbit-receipt-replay").click()
        expect(page.locator(".agent-cursor-stage")).to_be_visible()
    edit("13:10", 30, "13:40", "10:15–11:00", 2)
    assert page.evaluate("sessionStorage.getItem('orbit.follow_enabled')") != "0"
    moved, = linked()
    assert moved["id"] == block["id"] and (moved["start"], moved["end"]) == ("13:10", "13:40")
    assert date_minutes(moved["end"]) - date_minutes(moved["start"]) == 30
    card.locator(".orbit-plan-locate").click()
    expect(page.locator(".schedule-date-handle:visible")).to_have_text(tomorrow)
    target = page.locator(f'.blk[data-block-id="{block["id"]}"]')
    expect(target).to_be_in_viewport()
    expect(target).to_contain_text(title)
    expect(page.get_by_text("已暂停演示", exact=False)).not_to_be_visible()
    capture(page, "calendar")
    # Reopen from storage so the final undo uses the saved receipt, not a client-only draft.
    page.reload()
    page.locator(".perch-stage:visible").first.click()
    expect(card.locator(".receipt-when")).to_contain_text("13:10–13:40")
    expect(message).not_to_contain_text("10:15–11:00")
    card.locator(".orbit-plan-undo").click()
    expect(card).to_have_attribute("data-state", "undone")
    expect(card.locator(".schedule-receipt-toggle")).to_have_count(0)
    expect(card.locator(".orbit-plan-cta")).to_have_count(0)
    assert context.request.post(url + "/action", headers=headers, data={**again, "schedule_version": 2}).status == 409
    assert not linked()
    tasks = context.request.get(origin + "/api/state").json()["tasks"]
    assert [t["id"] for t in tasks if t["title"]["zh"] == title] == [task_id]
    assert not errors, errors
    print(width, "selection cleared, original task", task_id, "preview edited, applied, moved, located and undone once")


def date_minutes(value):
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        with patch.dict(os.environ, {k: "" for k in ("ORBIT_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY")}):
            origin, proc, tmpdir = _start_ephemeral_orbit()
        try:
            for width, height in ((1440, 900), (390, 844)):
                ctx = browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                                          has_touch=width < 500, locale="zh-CN", service_workers="block")
                verify(ctx, origin, width)
                ctx.close()
        finally:
            _stop_ephemeral_orbit(proc, tmpdir)
            browser.close()
