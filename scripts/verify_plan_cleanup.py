"""Verify proposal recovery with an isolated local server and Chrome. No model calls."""
from argparse import ArgumentParser
from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import ROOT
from verify_workspace_sync import server


def fixture(db, uid):
    """Recreate an older proposal for a project that has since become shared."""
    pid, = db.execute("SELECT id FROM projects WHERE domain='work' AND owner_id=?", (uid,)).fetchone()
    db.execute("UPDATE projects SET share_enabled=1 WHERE id=?", (pid,))

    def say(sender, zh, en, plan=None):
        return db.execute(
            "INSERT INTO agent_messages(user_id,project_id,mode,sender_kind,speaker_slug,speaker_zh,speaker_en,"
            "content_zh,content_en,action_json,created_at) VALUES(?,?,'router',?,?,'Navi','Navi',?,?,?,unixepoch())",
            (uid, pid, sender, "navi" if sender == "agent" else "", zh, en, json.dumps(plan) if plan else ""),
        ).lastrowid

    def proposal(title):
        origin = say("user", f"帮我新建任务 {title}", f"Create task {title}")
        action = {"type": "create_task", "title": title, "priority": "p2"}
        plan = {"kind": "structured_plan", "user_message_id": origin, "queued": [{"index": 0, "action": action}],
                "results": [{"type": "create_task", "title": title, "status": "pending"}]}
        return origin, say("agent", "请核对任务", "Review task", plan)

    old = proposal("hello")
    for i in range(31):  # Move both the proposal and its original request out of the live window.
        say("user", f"查询进度 {i + 1}", f"Progress check {i + 1}")
        say("agent", "项目进展正常。", "The project is on track.")
    return old, proposal("核对报价")


def bounds(container):
    box = container.bounding_box()
    assert box and box["x"] >= -1 and box["x"] + box["width"] <= container.page.viewport_size["width"] + 1, box
    for button in container.locator("button:visible").all():
        rect = button.bounding_box()
        assert rect and rect["x"] >= box["x"] - 1 and rect["x"] + rect["width"] <= box["x"] + box["width"] + 1, rect
        assert button.evaluate("el => el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1")


def verify(ctx, base, db, width, lang, theme):
    zh = lang == "zh"
    account = ctx.request.post(base + "/api/auth/register", data={
        "username": f"proposals{width}{lang}{theme}", "password": secrets.token_urlsafe(24),
        "display_name": "Avery", "locale": lang, "timezone": "Asia/Shanghai",
    })
    assert account.ok, account.status
    headers = {"X-Orbit-CSRF": account.json()["csrf"]}
    assert ctx.request.patch(base + "/api/me/preferences", headers=headers,
                             data={"theme": theme, "skin": "companion"}).ok
    with db:
        (request, old), (_, recent) = fixture(db, account.json()["user"]["id"])

    def get(path):
        result = ctx.request.get(base + "/api/" + path)
        assert result.ok, result.status
        return result.json()

    def row(mid):
        return page.locator(f'.today-follow[data-plan-id="{mid}"]')

    def card(mid):
        return page.locator(f'.msg.agent[data-message-id="{mid}"] .orbit-plan-card')

    def capture(label):
        if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            path = Path(folder) / f"proposal-{width}-{lang}-{theme}-{label}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(path), animations="disabled")

    before = get("state")
    assert not {request, old} & {m["id"] for m in before["messages"]}
    page = ctx.new_page()
    page.set_default_timeout(6500)
    errors, writes = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: writes.append(req.post_data_json["action"])
            if req.url.endswith("/action") and req.method == "POST" else None)
    page.goto(base + "/#triage")
    review = "查看原请求" if zh else "Open request"
    close = page.locator(".dock-hd .icon-btn:visible").last
    expect(row(recent).locator("h4")).to_contain_text("核对报价")
    expect(row(old).locator("h4")).to_contain_text("hello")
    for mid in (old, recent):
        bounds(row(mid))
        expect(row(mid).locator(".plan-discard")).to_be_enabled()
    row(old).evaluate('el => el.scrollIntoView({block:"center", behavior:"instant"})')
    capture("today")

    # Open a receipt outside the state window, with the correct user message.
    open_old = row(old).get_by_role("button", name=review)
    open_old.click()
    expect(card(old)).to_be_in_viewport()
    expect(page.locator(f'[data-request-id="{request}"]')).to_contain_text("hello")
    if width > 900:
        page.locator(".dock-body").evaluate("el => el.scrollTop=el.scrollHeight")
        expect(card(old)).not_to_be_in_viewport()
        open_old.click()
        expect(card(old)).to_be_in_viewport()
    card(old).locator(".orbit-plan-cta").click()
    expect(card(old)).to_have_attribute("data-notice", "planReselectProject")
    expect(card(old).locator(".orbit-plan-cta")).to_have_count(0)
    expect(card(old).get_by_role("alert")).to_contain_text("项目已共享" if zh else "project is shared")
    expect(card(old).locator(".plan-discard")).to_be_enabled()
    expect(card(old).locator(".plan-discard")).to_be_in_viewport()
    bounds(card(old))
    capture("conflict")
    card(old).locator(".plan-discard").click()
    expect(card(old)).to_have_count(0)
    expect(page.locator(f'.msg.agent[data-message-id="{old}"]')).to_contain_text("已放弃" if zh else "discarded")
    expect(row(old)).to_have_count(0)
    assert get(f"chat/messages/{old}")["action_state"] == "dismissed"
    close.click()

    # A lost request is unverified on BOTH surfaces. Rechecking is GET only.
    recent_url = base + f"/api/chat/messages/{recent}"
    page.route(recent_url + "/action", lambda route: route.abort("connectionfailed"), times=1)
    row(recent).locator(".plan-discard").click()
    expect(row(recent).locator(".plan-discard")).to_have_count(0)
    row(recent).get_by_role("button", name=review).click()
    expect(card(recent)).to_have_attribute("data-state", "unverified")
    expect(card(recent).locator(".orbit-plan-cta,.orbit-plan-undo,.plan-discard")).to_have_count(0)
    with page.expect_response(recent_url) as response:
        card(recent).get_by_role("button", name="核对结果" if zh else "Check result").click()
    assert response.value.ok and response.value.request.method == "GET"
    expect(card(recent)).to_have_attribute("data-state", "pending")
    assert writes == ["approve", "discard", "discard"], writes
    close.click()

    # Lose a response after actual commit; the verified discard must survive reload.
    def lose_reply(route):
        assert route.request.post_data_json == {"action": "discard"}
        assert route.fetch().json()["action_state"] == "dismissed"
        route.abort("connectionreset")
    page.route(recent_url + "/action", lose_reply, times=1)
    row(recent).locator(".plan-discard").click()
    expect(row(recent)).to_have_count(0)
    page.reload()
    expect(page.locator(".today-page")).to_be_visible()
    expect(page.locator(".today-follow[data-plan-id]")).to_have_count(0)
    after = get("state")
    assert not [row for row in after["followups"] if row["kind"] == "plan"]
    assert get(f"chat/messages/{recent}")["action_state"] == "dismissed"
    assert {t["id"] for t in before["tasks"]} == {t["id"] for t in after["tasks"]}
    assert writes == ["approve", "discard", "discard", "discard"], writes
    assert not errors, errors
    print(width, lang, theme, "exact request, conflict, discard, lost request/receipt, no undo or task changes", flush=True)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--dist", type=Path, default=ROOT / "web/dist")
    args = parser.parse_args()
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for lang, theme in (("zh", "light"), ("en", "dark"), ("zh", "dark"), ("en", "light")):
            with tempfile.TemporaryDirectory(prefix="orbit-proposals-") as tmp, server(args.dist, Path(tmp)) as origin, \
                    closing(sqlite3.connect(Path(tmp) / "db" / "orbit.db")) as database:
                for w, h in ((1440, 900), (390, 844), (430, 860), (1120, 860)):
                    with closing(browser.new_context(viewport={"width": w, "height": h}, is_mobile=w < 500,
                                 has_touch=w < 500, service_workers="block", reduced_motion="reduce", locale=lang)) as ctx:
                        ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                        verify(ctx, origin, database, w, lang, theme)
