"""Exercise the assistant composer and native tool pickers in disposable Orbit sessions."""

import base64
import re
import secrets

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit

SIZES = ((1440, 900), (1120, 860), (430, 860), (390, 844))
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def open_tools(scope):
    more = scope.locator(".dock-more-btn")
    panel = scope.locator(".dock-tools-panel")
    if more.get_attribute("aria-expanded") != "true":
        more.click()
    expect(more).to_have_attribute("aria-expanded", "true")
    expect(panel).to_be_visible()
    return panel


def close_tools(scope):
    more = scope.locator(".dock-more-btn")
    if more.get_attribute("aria-expanded") == "true":
        more.click()
    expect(more).to_have_attribute("aria-expanded", "false")
    expect(scope.locator(".dock-tools-panel")).to_be_hidden()


def disable_web_search(page):
    web = open_tools(page).locator(".dock-web-btn")
    if web.get_attribute("aria-pressed") == "true":
        web.click()
    expect(web).to_have_attribute("aria-pressed", "false")
    close_tools(page)


def choose_files(page, files, *, camera=False):
    panel = open_tools(page)
    selector = ".dock-camera-btn" if camera else ".dock-attach-btn:not(.dock-camera-btn)"
    target = panel.locator(selector + " input.dock-file-overlay")
    expect(target).to_be_enabled()
    with page.expect_file_chooser() as picked:
        target.click()
    assert picked.value.is_multiple() == (not camera)
    picked.value.set_files(files)


def verify(context, origin, width, lang):
    auth = context.request.post(origin + "/api/auth/register", data={
        "username": f"tools{width}{lang}", "password": secrets.token_urlsafe(24), "locale": lang,
    })
    assert auth.ok, auth.status
    page = context.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin + "/#triage")
    box = page.locator(".dock-composer")
    editor = box.locator("textarea")
    more = box.locator(".dock-more-btn")
    panel = box.locator(".dock-tools-panel")
    web = panel.locator(".dock-web-btn")
    call = box.locator(".orbit-call-launch")
    send = box.locator(".dock-send-circle")
    mic = box.locator(".dock-mic-btn")
    stop = box.locator(".dock-stop-btn")
    review = panel.get_by_role("button", name="核对后收录" if lang == "zh" else "Review and file", exact=True)

    def collapsed():
        expect(more).to_have_attribute("aria-expanded", "false")
        expect(panel).to_have_js_property("hidden", True)
        expect(panel).to_be_hidden()
        expect(web).to_be_hidden()

    def blank():
        expect(editor).to_have_value("")
        expect(call).to_be_in_viewport(ratio=0.99)
        expect(send).to_be_hidden()
        expect(more).to_be_visible()
        expect(mic).to_be_visible()

    def open_dock():
        page.locator(".perch-stage:visible").first.click()
        expect(editor).to_be_editable()
        collapsed()
        blank()

    open_dock()
    expect(more).to_have_accessible_name("添加附件和工具" if lang == "zh" else "Attachments and tools")
    open_tools(box)
    expect(panel).to_be_in_viewport(ratio=0.99)
    expect(web).to_have_accessible_name("按需联网搜索" if lang == "zh" else "Web search")
    expect(web).to_have_attribute("aria-pressed", "true")
    attach = panel.locator(".dock-attach-btn:not(.dock-camera-btn) input.dock-file-overlay")
    camera = panel.locator(".dock-camera-btn input.dock-file-overlay")
    expect(attach).to_have_attribute("accept", re.compile(r"image/\*.*application/pdf"))
    expect(camera).to_have_attribute("capture", "environment")
    expect(camera).to_have_attribute("accept", "image/*")
    for item in (attach, camera, web):
        expect(item).to_be_in_viewport(ratio=0.99)
        expect(item).to_be_enabled()
    expect(camera).to_have_accessible_name("拍照" if lang == "zh" else "Camera")
    expect(attach).to_have_accessible_name("上传图片或 PDF 凭证" if lang == "zh" else "Attach images or PDF vouchers")
    expect(panel).to_contain_text("图片或 PDF" if lang == "zh" else "Photos or PDF")
    expect(review).to_be_hidden()

    # The first Escape belongs to the tools panel, not the whole conversation.
    web.focus()
    page.keyboard.press("Escape")
    collapsed()
    expect(more).to_be_focused()
    expect(editor).to_be_visible()
    open_tools(box)
    editor.click()
    collapsed()
    expect(editor).to_be_focused()
    disable_web_search(page)
    page.reload()
    open_dock()
    open_tools(box)
    expect(web).to_have_attribute("aria-pressed", "false")
    web.click()
    expect(web).to_have_attribute("aria-pressed", "true")
    collapsed()
    expect(more).to_be_focused()

    for use_camera in (False, True):
        name = "photo.png" if use_camera else "attachment.png"
        choose_files(page, {"name": name, "mimeType": "image/png", "buffer": PNG}, camera=use_camera)
        collapsed()
        expect(box.locator(".dock-attachments > li[data-state=done]")).to_have_count(1)
        expect(editor).to_have_value("")
        expect(call).to_be_hidden()
        expect(send).to_be_enabled()
        open_tools(box)
        expect(review).to_be_enabled()
        close_tools(box)
        box.locator(".dock-attachments > li[data-state=done] .chat-remove.upload-job-x").click()
        blank()

    line = "明天上午帮我核对行程和酒店入住时间。" if lang == "zh" else "Check the trip and hotel arrival times tomorrow morning."
    text = "\n".join([line] * 30)
    editor.fill(text)
    expect(editor).to_have_value(text)
    expect(call).to_be_hidden()
    expect(send).to_be_enabled()
    status = box.locator('.chat-destination [role="status"]')
    expect(status).to_have_text("已自动暂存到本机" if lang == "zh" else "Autosaved on device")
    expect(box.locator(".chat-destination")).to_have_attribute("data-quiet", "true")
    for control in (more, mic, send, editor):
        expect(control).to_be_in_viewport(ratio=0.99)
    assert box.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    assert editor.evaluate("el => el.scrollHeight > el.clientHeight")
    open_tools(box)
    expect(review).to_be_enabled()
    expect(panel.locator(".orbit-call-launch")).to_be_visible()
    expect(panel).to_be_in_viewport(ratio=0.99)
    bounds = panel.bounding_box()
    assert bounds["y"] + bounds["height"] <= editor.bounding_box()["y"]
    close_tools(box)
    expect(editor).to_have_value(text)

    # Hold only the synthetic request. No model calls or user data are needed.
    pending = []
    page.route("**/api/chat/stream", lambda route: pending.append(route))
    with page.expect_request("**/api/chat/stream") as outgoing:
        send.tap() if width < 500 else send.click()
    expect(stop).to_be_visible()
    expect(send).to_be_hidden()
    expect(call).to_be_hidden()
    payload = outgoing.value.post_data_json
    assert payload["message"] == text.strip() and payload["web_search"] is True
    assert len(pending) == 1
    pending[0].fulfill(status=422, json={"detail": "simulated rejection"})
    expect(stop).to_be_hidden()
    expect(send).to_be_enabled()
    expect(editor).to_have_value(text.strip())
    editor.fill("")
    blank()
    assert not errors, errors
    print(width, lang, "assistant tools, focus, attachments, web preference and send states OK", flush=True)


def main():
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        origin, proc, tmpdir = _start_ephemeral_orbit()
        try:
            for width, height in SIZES:
                for lang in ("zh", "en"):
                    context = browser.new_context(
                        viewport={"width": width, "height": height}, locale=lang, service_workers="block",
                        is_mobile=width < 500, has_touch=width < 500, reduced_motion="reduce",
                    )
                    try:
                        verify(context, origin, width, lang)
                    finally:
                        context.close()
        finally:
            _stop_ephemeral_orbit(proc, tmpdir)
            browser.close()


if __name__ == "__main__":
    main()
