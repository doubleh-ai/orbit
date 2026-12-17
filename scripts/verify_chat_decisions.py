"""Check Navi's action receipts against isolated local Orbit writes, conflicts and lost replies."""

from contextlib import closing
from datetime import date, timedelta
import os
from pathlib import Path
import secrets
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(ctx, base, width):
    login = ctx.request.post(base + "/api/auth/register", data={
        "username": f"receipts{width}", "password": secrets.token_urlsafe(24),
        "locale": "zh", "timezone": "Asia/Shanghai",
    })
    assert login.ok, login.status
    headers = {"X-Orbit-CSRF": login.json()["csrf"]}

    def api(path, method="GET", body=None):
        res = ctx.request.fetch(base + "/api/" + path, method=method, data=body, headers=headers)
        assert res.ok, (path, res.status, res.text())
        return res.json()

    state = api("state")
    pid = next(p["id"] for p in state["projects"] if p["domain"] == "work")
    navi = next(a["id"] for a in state["agents"] if a["slug"] == "navi")
    api(f"agents/{navi}", "PATCH", {"autonomy_gear": "copilot"})
    tomorrow = (date.fromisoformat(state["today"]) + timedelta(days=1)).isoformat()
    page = ctx.new_page()
    errors, writes = [], []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("request", lambda req: writes.append(req.post_data_json["action"])
            if req.method == "POST" and req.url.endswith("/action") else None)
    page.set_default_timeout(6000)
    page.add_init_script("sessionStorage.setItem('orbit.follow_enabled','0')")
    # Navigate as a user whose last calendar view was the monthly grid.
    page.goto(base + "/#schedule")
    page.get_by_role("tab", name="月视图").filter(visible=True).first.click()
    expect(page.get_by_role("tab", name="月视图", selected=True).first).to_be_visible()

    def capture(label):
        if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(folder) / f"receipt-{width}-{label}.png"), animations="disabled")

    def propose(title, fixed=False):
        reply = api("chat/send", "POST", {
            "message": (f"新建{title}，明天上午10点整给它排半小时，11点半前我都有空，但不要自己换时间。" if fixed else
                        f"创建任务：{title}，明天上午9点到11点之间给它排半小时，9点优先，撞会就往后找。"),
            "project_id": pid, "cabin": "work", "single_agent": True, "target": "navi", "web_search": False,
        })["messages"][-1]
        assert reply["action"] and [r["status"] for r in reply["action_results"]] == ["queued", "queued"], reply
        return reply["id"]

    def open_card(mid):
        page.goto(base + "/#work")
        page.reload()
        page.locator(".perch-stage:visible").first.click()
        card = page.locator(f'.msg.agent[data-message-id="{mid}"] .orbit-plan-card')
        expect(card).to_be_visible()
        return card

    def linked(title):
        current = api(f"state?schedule_date={tomorrow}")
        tasks = [t for t in current["tasks"] if t["title"]["zh"] == title]
        return tasks, [b for b in current["schedule"] if any(b.get("task_id") == t["id"] for t in tasks)]

    # Undo after another edit must preserve both rows, even after a refresh.
    title = "复核合同"
    mid = propose(title)
    url = base + f"/api/chat/messages/{mid}/action"
    card = open_card(mid)
    expect(card).to_have_attribute("data-state", "pending")
    card.locator(".orbit-plan-cta").click()
    expect(card).to_have_attribute("data-state", "applied")
    (task,), (block,) = linked(title)
    api(f"tasks/{task['id']}", "PATCH", {"status": "in_progress"})
    with page.expect_response(url) as undo:
        card.locator(".orbit-plan-undo").click()
    assert undo.value.status == 409, undo.value.status
    expect(card.locator(".orbit-plan-undo")).to_be_enabled()
    expect(card.get_by_role("alert")).to_contain_text("未撤销")
    expect(card.locator(".orbit-plan-status")).to_have_text("撤销未完成")
    expect(card.locator(".action-sweep")).to_have_count(0)
    assert card.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    capture("conflict")
    card.locator(".orbit-plan-locate").click()
    located = page.locator(f'.blk[data-block-id="{block["id"]}"]')
    expect(located).to_be_in_viewport()
    expect(located).to_contain_text(title)
    capture("located")
    card = open_card(mid)
    expect(card).to_have_attribute("data-state", "applied")
    (kept,), (slot,) = linked(title)
    assert kept["id"] == task["id"] and kept["status"] == "in_progress" and slot["id"] == block["id"]
    assert writes == ["approve", "dismiss"], writes

    # A dropped POST before commit must offer a read-only status check, never
    # automatically send the action again. Approval remains possible once checked.
    title = "整理审阅意见"
    mid = propose(title)
    card = open_card(mid)
    url = base + f"/api/chat/messages/{mid}"
    action = url + "/action"
    page.route(action, lambda route: route.abort("connectionfailed"), times=1)
    card.locator(".orbit-plan-cta").click()
    expect(card).to_have_attribute("data-state", "unverified")
    expect(card.locator(".orbit-plan-cta, .orbit-plan-undo, .orbit-plan-locate")).to_have_count(0)
    verify_result = card.get_by_role("button", name="核对结果")
    expect(verify_result).to_be_enabled()
    capture("uncertain")
    with page.expect_response(url) as check:
        verify_result.click()
    assert check.value.request.method == "GET" and check.value.ok
    expect(card).to_have_attribute("data-state", "pending")
    assert writes == ["approve", "dismiss", "approve"] and linked(title) == ([], [])

    # Now lose the response *after* the real server commits both task and slot.
    commits = []

    def lose_reply(route):
        response = route.fetch()
        commits.append(response.json()["action_state"])
        route.abort("connectionreset")

    page.route(action, lose_reply, times=1)
    with page.expect_response(url):
        card.locator(".orbit-plan-cta").click()
    expect(card).to_have_attribute("data-state", "applied")
    expect(card.locator(".orbit-plan-undo")).to_be_enabled()
    expect(card.get_by_role("alert")).to_have_count(0)
    assert commits == ["applied"]
    (task,), (block,) = linked(title)
    assert block["task_id"] == task["id"]
    card = open_card(mid)
    expect(card.locator(".orbit-plan-locate")).to_be_enabled()
    # Compact mode offers direct navigation; desktop also has a guided replay.
    card.locator(".orbit-receipt-replay" if width > 900 else ".orbit-plan-locate").click()
    expect(page.locator(f'.blk[data-block-id="{block["id"]}"]')).to_be_in_viewport(timeout=14000)
    assert commits == ["applied"] and writes == ["approve", "dismiss", "approve", "approve"]
    card = open_card(mid)
    page.route(action, lose_reply, times=1)
    with page.expect_response(url):
        card.locator(".orbit-plan-undo").click()
    expect(card).to_have_attribute("data-state", "undone")
    assert commits == ["applied", "undone"]
    capture("undone")
    card = open_card(mid)
    expect(card).to_have_attribute("data-state", "undone")
    expect(card.locator("button")).to_have_count(0)
    stored = api(f"chat/messages/{mid}")
    assert linked(title) == ([], []) and stored["action_state"] == "undone" and not stored["meta"].get("ui_intents")
    assert writes == ["approve", "dismiss", "approve", "approve", "dismiss"], writes

    # A fixed time that became occupied must not be reported as scheduled.
    title = "整理周报"
    mid = propose(title, fixed=True)
    card = open_card(mid)
    api("schedule/blocks", "POST", {"date": tomorrow, "start": "10:00", "end": "10:30", "title": "占用"})
    card.locator(".orbit-plan-cta").click()
    expect(card).to_have_attribute("data-state", "applied")
    expect(card).to_contain_text("已建任务")
    expect(card).to_contain_text(f"{tomorrow} 10:00")
    expect(card).to_contain_text("分钟待安排")
    expect(card.locator(".schedule-receipt-toggle")).to_be_enabled()
    expect(card).not_to_contain_text("已安排")
    expect(card.locator(".orbit-plan-row")).to_have_count(1)
    expect(card.locator(".orbit-plan-undo")).to_have_text("撤销")
    capture("partial")
    tasks, slots = linked(title)
    assert len(tasks) == 1 and not slots
    card.locator(".orbit-plan-undo").click()
    expect(card).to_have_attribute("data-state", "undone")
    assert linked(title) == ([], [])
    # A legacy approval that lost its original sharing context must guide
    # the user back to the project selector instead of offering a blind retry.
    title = "确认项目后再建"
    mid = propose(title)
    card = open_card(mid)
    page.route(base + f"/api/chat/messages/{mid}/action",
               lambda r: r.fulfill(status=409, json={"detail": "reselect-project"}), times=1)
    card.locator(".orbit-plan-cta").click()
    expect(card.get_by_role("alert")).to_contain_text("本次未写入")
    expect(card.locator(".orbit-plan-cta")).to_have_count(0)
    expect(card.get_by_role("button", name="去工作舱选择项目")).to_be_in_viewport(ratio=0.99)
    capture("reselect")
    card.get_by_role("button", name="去工作舱选择项目").click()
    expect(page.locator(".work-switcher")).to_be_visible()
    expect(card).to_be_hidden()
    assert linked(title) == ([], [])
    print(width, "legacy proposal offers project selection only", flush=True)
    assert not errors, errors
    print(width, "conflict protected, located, checked without replay, lost approval and undo recovered", flush=True)


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, proc, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for w, h in ((390, 844), (1440, 900)):
                with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500,
                                                 has_touch=w < 500, service_workers="block", locale="zh-CN")) as context:
                    context.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                    verify(context, origin, w)
    finally:
        _stop_ephemeral_orbit(proc, directory)
