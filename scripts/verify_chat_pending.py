"""Keep sent text out of the editor while waiting, without losing unsent edits."""

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(context, origin, mobile):
    assert context.request.post(origin + "/api/auth/demo").ok
    page = context.new_page()
    page.set_default_timeout(8000)
    page.goto(origin + "/#triage")
    page.locator(".perch-stage").first.click()
    welcome = page.locator(".chat-welcome")
    expect(welcome.locator('.mascot-host[data-shape="floating"]')).to_be_visible()
    expect(page.locator(".dock-hd .mascot-host, .copilot-shell .orbit-mark")).to_have_count(0)
    editor = page.locator(".dock-composer textarea")
    send = page.locator(".dock-send-circle")
    stop = page.locator(".dock-stop-btn")
    pending = []
    page.route("**/api/chat/stream", lambda route: pending.append(route))
    message = "帮我梳理一下今天的行程"

    def submit():
        editor.fill(message)
        if mobile:
            page.evaluate("""() => {
              Object.defineProperty(visualViewport, 'height', {configurable:true, value:457});
              visualViewport.dispatchEvent(new Event('resize'));
            }""")
        with page.expect_request("**/api/chat/stream"):
            send.tap() if mobile else send.click()
        expect(stop).to_be_visible()
        last = page.locator(".dock-body .msg.user").last
        expect(last).to_have_text(message)
        expect(editor).to_have_value("", timeout=1600)
        header = page.locator(".dock-hd").bounding_box()
        box = last.bounding_box()
        form = page.locator(".dock-composer").bounding_box()
        assert header["y"] + header["height"] <= box["y"] + 1
        assert box["y"] + box["height"] <= form["y"] + 1
        if mobile:
            assert form["y"] + form["height"] <= 458, form
        assert len(pending) == 1
        return pending.pop()

    cancelled = submit()
    expect(welcome).to_have_count(0)
    expect(page.locator(".dock-hd .mascot-host")).to_be_visible()
    stop.click()
    expect(editor).to_have_value(message)
    expect(send).to_be_enabled()
    expect(welcome).to_be_visible()
    cancelled.abort()
    first = submit()
    first.fulfill(status=422, json={"detail": "rejected"})
    expect(editor).to_have_value(message)
    expect(send).to_be_enabled()
    second = submit()
    editor.fill("下一条草稿")
    second.fulfill(status=422, json={"detail": "rejected"})
    expect(send).to_be_enabled()
    expect(editor).to_have_value("下一条草稿")
    third = submit()
    # Pasting identical text is a new edit, even when an old receipt arrives.
    editor.fill(message)
    third.continue_()
    expect(stop).to_be_hidden()
    expect(page.locator(".dock-body .msg.agent").last).to_be_visible()
    expect(editor).to_have_value(message)
    fourth = submit()
    fourth.continue_()
    expect(stop).to_be_hidden()
    expect(editor).to_have_value("")

    # Supplements replace only a cancelled request. A separate message may
    # follow a successful one, and withdrawing it must preserve the draft.
    original = submit()
    extra = "先看上午"
    editor.fill(extra)
    with page.expect_request("**/api/chat/stream"):
        page.locator(".chat-supplement").click()
    original.abort()
    expect(stop).to_be_visible()
    merged = pending.pop()
    assert merged.request.post_data_json["message"] == message + "\n" + extra
    merged.continue_()
    expect(stop).to_be_hidden()
    expect(editor).to_have_value("")

    queued = submit()
    editor.fill("再看明天")
    page.locator(".chat-separate").click()
    page.locator(".chat-steer button").click()
    queued.continue_()
    expect(stop).to_be_hidden()
    expect(editor).to_have_value("再看明天")
    assert not pending

    queued = submit()
    editor.fill("再看明天")
    page.locator(".chat-separate").click()
    with page.expect_request("**/api/chat/stream"):
        queued.continue_()
    expect(stop).to_be_visible()
    separate = pending.pop()
    assert separate.request.post_data_json["message"] == "再看明天"
    separate.continue_()
    expect(stop).to_be_hidden()
    expect(editor).to_have_value("")
    page.reload()
    page.locator(".perch-stage").first.click()
    expect(editor).to_have_value("")
    if mobile:
        dock = page.locator(".copilot-shell")
        editor.fill("返回后保留")
        page.evaluate("""() => {
          Object.defineProperty(visualViewport, 'height', {configurable:true, value:457});
          visualViewport.dispatchEvent(new Event('resize'));
        }""")
        expect(dock).to_have_attribute("data-kbd", "true")
        page.evaluate("""() => {
          window.dispatchEvent(new Event('pagehide'));
          document.activeElement.blur();
          window.dispatchEvent(new Event('pageshow'));
          visualViewport.dispatchEvent(new Event('scroll'));
        }""")
        page.wait_for_timeout(420)
        assert dock.bounding_box()["height"] >= 840
        assert dock.evaluate("el => !el.style.getPropertyValue('--vv-height')")
        expect(editor).to_have_value("返回后保留")
        editor.focus()
        expect(dock).to_have_attribute("data-kbd", "true")
        editor.blur()
        expect(dock).not_to_have_attribute("data-kbd", "true")
        assert dock.bounding_box()["height"] >= 840
    print(page.viewport_size, "pending, cancelled, rejected, identical next draft, supplement, unqueue, separate send and reload OK", flush=True)


def main():
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        for width, height in [(390, 844), (1440, 900)]:
            origin, proc, tmpdir = _start_ephemeral_orbit()
            try:
                ctx = browser.new_context(viewport={"width": width, "height": height},
                                          is_mobile=width < 500, has_touch=width < 500, service_workers="block")
                verify(ctx, origin, width < 500)
                ctx.close()
            finally:
                _stop_ephemeral_orbit(proc, tmpdir)
        browser.close()


if __name__ == "__main__":
    main()
