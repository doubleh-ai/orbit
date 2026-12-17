"""Verify opt-in sharing between two isolated users of a disposable Orbit server."""

import os
import secrets
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_assistant_tools import disable_web_search


def capture(page, name):
    folder = os.getenv("ORBIT_ACCEPTANCE_DIR")
    if folder:
        target = Path(folder) / f"{page.viewport_size['width']}-{name}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(target), animations="disabled")


def account(browser, origin, role, width, errors):
    phone = width == 390
    locale = "zh" if role == "author" else "en"
    context = browser.new_context(
        viewport={"width": width, "height": 844 if phone else 900},
        is_mobile=phone, has_touch=phone, locale=locale, service_workers="block",
        reduced_motion="reduce",
    )
    auth = context.request.post(origin + "/api/auth/register", data={
        "username": role + str(width), "password": secrets.token_urlsafe(20), "locale": locale,
    })
    assert auth.ok, auth.status
    if locale == "en":
        response = context.request.patch(
            origin + "/api/me/preferences", headers={"X-Orbit-CSRF": auth.json()["csrf"]},
            data={"theme": "dark"},
        )
        assert response.ok, response.status
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(origin + "/")
                  else route.abort())
    context.add_init_script("""Object.defineProperty(navigator, "clipboard", {
        value: {writeText: async text => {window.copiedReference = text}}
    })""")
    page = context.new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(origin + "/#triage")
    page.locator(".perch-stage:visible").first.click()
    entry = page.locator(".shared-skill-entry")
    expect(entry).to_be_visible()
    bounds = entry.bounding_box()
    assert bounds["x"] >= 0 and bounds["x"] + bounds["width"] <= width
    return page


def search(reader, query, *, visible):
    dialog = reader.locator(".shared-skill-dialog")
    dialog.get_by_role("searchbox").fill(query)
    with reader.expect_response("**/api/shared-skills?*") as response:
        dialog.get_by_role("button", name="Search", exact=True).click()
    assert response.value.ok
    results = response.value.json()["skills"]
    assert len(results) == int(visible), results
    expect(dialog.locator(".shared-skill-result")).to_have_count(int(visible))
    if not visible:
        expect(dialog).to_contain_text("No shared skills match.")


def verify_chat_draft(author, reader):
    dialog = author.locator(".shared-skill-dialog")
    command = "把上面这个加入到共享skill去，分享给大家"
    method = "机场换乘指南：先核对订单上的车站，再从西侧入口进入。示例邮箱 fixture@example.test。"

    def send(text):
        author.locator(".dock-composer textarea").fill(text)
        with author.expect_request("**/api/chat/stream") as request:
            author.locator(".dock-send-circle").click()
        data = request.value.post_data_json
        assert data["single_agent"] and data["mode"] == "router" and data["target"] == "navi"
        if text == command:
            assert data["reply_to_id"] > 0

    send("记住：" + method)
    expect(author.locator(".dock-body .msg.agent").last).to_contain_text("机场换乘指南")
    send(command)
    expect(dialog.get_by_label("标题")).to_have_value("机场换乘指南")
    body = dialog.get_by_role("textbox", name="方法或步骤")
    expect(body).to_have_value(method.replace("fixture@example.test", "[…]"))
    for control in [dialog.get_by_label("标题"), body, dialog.get_by_role("button", name="去敏并预览")]:
        box, bounds = control.bounding_box(), dialog.bounding_box()
        assert 0 <= bounds["x"] <= box["x"] and box["x"] + box["width"] <= bounds["x"] + bounds["width"] + 1
        assert bounds["x"] + bounds["width"] <= author.viewport_size["width"] + 1
    capture(author, "from-memory")
    body.fill("只公开这段描述。")
    dialog.get_by_role("button", name="去敏并预览").click()
    expect(dialog.locator(".shared-skill-content p")).to_have_text("只公开这段描述。")
    search(reader, "机场换乘指南", visible=False)
    author.keyboard.press("Escape")
    author.locator(".shared-skill-offer").get_by_role("button", name="不分享").click()
    # Repeating the request must not reach past the intervening turn.
    send(command)
    response = author.locator(".dock-body .msg.agent").last
    expect(response).to_contain_text("没有找到唯一可用的已保存内容")
    expect(response).to_contain_text("还没有发布")
    expect(dialog).to_have_count(0)
    expect(author.locator(".shared-skill-offer")).to_have_count(0)
    search(reader, "机场换乘指南", visible=False)


def verify(author, reader, origin):
    library = origin + "/api/shared-skills"
    reader.locator(".shared-skill-entry").click()
    expect(reader.locator(".shared-skill-dialog")).to_contain_text("No shared skills match.")
    disable_web_search(author)
    offer = author.locator(".shared-skill-offer")
    for decision, step in [("不分享", "记录差异"), ("编辑分享草稿", "核对差异")]:
        message = f"我有一套 Atlas 检查流程：先比对快照，再{step}。示例邮箱 fixture@example.test。"
        author.locator(".dock-composer textarea").fill(message)
        with author.expect_request("**/api/chat/stream") as request:
            author.locator(".dock-send-circle").click()
        assert request.value.post_data_json["web_search"] is False
        expect(offer).to_be_visible()
        expect(author.locator(".dock-body .msg.agent").last).to_contain_text("还没有发布")
        capture(author, "offer")
        offer.get_by_role("button", name=decision).click()
        if decision == "不分享":
            expect(offer).to_have_count(0)
            search(reader, "Atlas", visible=False)

    dialog = author.locator(".shared-skill-dialog")
    title = "Atlas 检查清单"
    dialog.get_by_label("标题").fill(title)
    editor = dialog.get_by_role("textbox", name="方法或步骤")
    expect(editor).to_have_value(message)
    dialog.get_by_role("button", name="去敏并预览").click()
    content = dialog.locator(".shared-skill-content p")
    expect(content).to_contain_text("[…]")
    expect(content).not_to_contain_text("example.test")
    dialog.get_by_role("button", name="继续编辑").click()
    editor.fill(editor.input_value() + " 最后复检。参考 https://fixture.example.test/demo")
    dialog.get_by_role("button", name="去敏并预览").click()
    expect(content).to_contain_text("最后复检")
    text = content.inner_text()
    assert text.count("[…]") == 2 and "example.test" not in text
    capture(author, "preview")
    search(reader, "Atlas", visible=False)
    with author.expect_response(lambda r: r.url == library and r.request.method == "POST") as published:
        dialog.get_by_role("button", name="确认发布").click()
    assert published.value.status == 201
    detail = library + "/" + published.value.json()["id"]
    expect(dialog).to_contain_text("已发布到共享技能库")

    search(reader, "atlas 复检", visible=True)
    reader.locator(".shared-skill-result").click()
    other = reader.locator(".shared-skill-dialog")
    expect(other.locator(".shared-skill-content p")).to_have_text(text)
    expect(other.get_by_role("button", name="Withdraw publication")).to_have_count(0)
    other.get_by_role("button", name="Copy reference").click()
    expect(other).to_contain_text("Reference copied.")
    assert reader.evaluate("window.copiedReference") == title + "\n\n" + text
    capture(reader, "reader")
    other.get_by_role("button", name="Back to skills").click()
    expect(other.locator(".shared-skill-result")).to_have_count(1)

    dialog.get_by_role("button", name="返回技能库").click()
    dialog.get_by_role("button", name="我的发布").click()
    dialog.locator(".shared-skill-result").click()
    dialog.get_by_role("button", name="撤销发布", exact=True).click()
    dialog.get_by_role("button", name="确认撤销发布").click()
    expect(dialog).to_contain_text("已撤销发布")
    search(reader, "Atlas", visible=False)
    assert reader.context.request.get(detail).status == 404
    capture(reader, "withdrawn")
    for page in (author, reader):
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.locator(".shared-skill-dialog").evaluate("el => el.scrollWidth <= el.clientWidth")
    author.keyboard.press("Escape")
    verify_chat_draft(author, reader)


def main():
    # Never inherit a personal database, model endpoint or credentials.
    local = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR", "PYTHONDONTWRITEBYTECODE")
             if k in os.environ}
    with patch.dict(os.environ, local, clear=True):
        origin, process, temp = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw:
            browser = _launch_browser(pw)
            try:
                for author_width, reader_width in [(390, 1440), (1440, 390)]:
                    errors = []
                    author = account(browser, origin, "author", author_width, errors)
                    reader = account(browser, origin, "reader", reader_width, errors)
                    try:
                        verify(author, reader, origin)
                        assert not errors, errors
                        print(f"Shared skills OK: author {author_width}, reader {reader_width}")
                    except Exception:
                        capture(author, "author-failure")
                        capture(reader, "reader-failure")
                        raise
                    finally:
                        author.context.close()
                        reader.context.close()
            finally:
                browser.close()
    finally:
        _stop_ephemeral_orbit(process, temp)


if __name__ == "__main__":
    main()
