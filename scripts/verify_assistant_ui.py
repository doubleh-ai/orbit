"""Exercise the private assistant on an isolated demo server with desktop and phone Chrome."""

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(context, origin, width):
    login = context.request.post(origin + "/api/auth/demo")
    assert login.ok
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(6500)
    page.goto(origin + "/#triage")
    page.wait_for_selector(".today-hero")
    cards = page.locator(".today-decision")
    assert 0 < cards.count() <= 2
    cards.first.locator("button").nth(2).click()
    page.wait_for_selector(".today-form input[type=datetime-local]")
    page.locator(".today-form button[type=submit]").click()
    expect(page.locator(".today-form")).to_have_count(0)
    page.locator(".perch-stage").first.click()
    composer = page.locator(".dock-composer textarea")
    composer.fill("未发出的私人草稿")
    page.locator(".conversation-choice").click()
    page.locator("#conversation-picker button").first.click()
    expect(composer).to_have_value("")
    composer.fill("整理清单，示例文字A，示例文字B")
    page.locator(".dock-send-circle").click()
    expect(page.locator(".dock-body .msg.agent").last).to_contain_text("示例文字B")
    assert "示例文字B" not in page.evaluate("JSON.stringify(localStorage)")
    page.locator(".dock-composer .today-text-link").first.click()
    expect(composer).to_have_value("未发出的私人草稿")

    page.goto(origin + "/#ledger")
    page.reload()
    page.wait_for_selector(".ledger-cabin")
    page.locator(".perch-stage").first.click()
    expect(composer).to_have_value("")
    name = page.locator(".entity-pill[aria-pressed=true]").first.get_attribute("title")
    expect(page.locator(".chat-destination")).to_contain_text(name)
    composer.fill("这个账本还有谁没结清？")
    page.locator(".dock-back-btn:visible, .dock-close-btn:visible").first.click()
    page.locator(".entity-pill[aria-pressed=false]").first.click()
    page.locator(".perch-stage").first.click()
    expect(composer).to_have_value("")
    page.locator(".dock-back-btn:visible, .dock-close-btn:visible").first.click()
    page.locator(".entity-pill").filter(has_text=name).first.click()
    page.locator(".perch-stage").first.click()
    expect(composer).to_have_value("这个账本还有谁没结清？")

    # A completed request loses its stream. The browser must GET the original
    # receipt after reconnection, never POST another copy.
    submitted = []
    receipts = []

    def interrupt(route):
        submitted.append(route.request.post_data_json)
        assert route.fetch().ok
        page.evaluate("window.dispatchEvent(new Event('offline'))")
        route.abort("connectionreset")

    page.route("**/api/chat/stream", interrupt)
    page.on("request", lambda req: receipts.append(req.url) if "/api/chat/requests/" in req.url else None)
    page.locator(".dock-send-circle").click()
    page.wait_for_selector(".dock-composer .chat-error")
    assert not receipts
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(composer).to_have_value("")
    assert len(submitted) == 1 and submitted[0]["page_context"]["ledger_id"]
    assert receipts == [origin + "/api/chat/requests/" + submitted[0]["request_id"]]

    page.unroute("**/api/chat/stream")
    page.goto(origin + "/#trips")
    page.reload()
    page.wait_for_selector(".trips-stage")
    page.locator(".perch-stage").first.click()
    composer.fill("我到京都了，机场快线 1200 日元，提醒我一小时后联系 Lin，别发到群里。")
    # Composer state can clear before the request finishes on phones.
    with page.expect_response("**/api/chat/stream") as reply:
        page.locator(".dock-send-circle").click()
    assert reply.value.ok
    expect(page.locator(".dock-stop-btn")).to_be_hidden()
    expect(composer).to_have_value("")
    page.goto(origin + "/#triage")
    page.reload()
    follow = page.locator(".today-follow").filter(has_text="1200").first
    expect(follow).to_be_visible()
    assert "联系 Lin" in page.locator(".today-fold").first.text_content()
    follow.locator("button").first.click()
    expect(page.locator(".today-form button[type=submit]")).to_be_disabled()
    page.locator(".follow-options input").first.check()
    page.locator(".today-form button[type=submit]").click()
    expect(page.locator(".follow-options")).to_have_count(0)
    print(width, "compound travel report, expense choice and private reminder OK", flush=True)

    # Omit the normal chat window on mobile to cover fetching an older proposal by ID.
    created = context.request.post(origin + "/api/chat/send", headers={"X-Orbit-CSRF":login.json()["csrf"]},
                                   data={"message":"帮我拆解一下京都行前准备清单", "cabin":"work"})
    assert created.ok, created.status
    proposal = next(m for m in reversed(created.json()["messages"]) if m["action"])

    def omit_window(route):
        response = route.fetch()
        state = response.json()
        state["messages"] = []
        route.fulfill(response=response, json=state)

    if width < 500:
        page.route("**/api/state*", omit_window)
    page.reload()
    page.locator(f'.today-follow[data-plan-id="{proposal["id"]}"]').get_by_role("button", name="查看原请求").click()
    expect(page.locator(f'[data-message-id="{proposal["id"]}"] .orbit-plan-card[data-state=pending]')).to_be_visible()
    page.unroute("**/api/state*")
    print(width, "reopened original chat proposal OK", flush=True)

    page.evaluate("sessionStorage.setItem('orbit.focus_agents_tab','memory')")
    page.goto(origin + "/#agents")
    page.reload()
    page.wait_for_selector(".memory-duty")
    memory = f"审核测试 {width}"
    page.locator(".memory-duty input[type=text]").first.fill(memory)
    page.locator(".memory-add").click()
    expect(page.locator(".memory-entry").filter(has_text=memory)).to_have_count(1)

    # A receipt must open the exact row, even from another tab in Settings.
    page.locator(".agent-section-list .seg button").first.click()
    page.locator(".perch-stage").first.click()
    target = f"报价按人民币核算 {width}"
    composer.fill("记住：" + target)
    page.locator(".dock-send-circle").click()
    locate = page.locator(".msg.agent").filter(has_text=target).locator(".orbit-plan-locate, .orbit-receipt-locate")
    locate.click()
    row = page.locator(".memory-entry").filter(has_text=target)
    expect(row).to_be_in_viewport()
    assert row.get_attribute("data-memory-id")

    # A stale receipt cannot select an unrelated memory or close the phone drawer.
    row.locator(".memory-delete").click()
    expect(row).to_have_count(0)
    page.locator(".agent-section-list .seg button").first.click()
    if width < 500:
        page.locator(".perch-stage").first.click()
    locate.click()
    expect(page.locator(".toast")).to_contain_text("这条伙伴记忆已不可用")
    expect(locate).to_be_visible()
    expect(page.locator(".memory-duty")).to_have_count(0)
    assert not errors, errors
    print(width, "Today, snooze, private chat, ledger target, receipt, memory OK", flush=True)


def main():
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        for width, height in [(1440, 900), (390, 844)]:
            origin, proc, tmpdir = _start_ephemeral_orbit()
            try:
                ctx = browser.new_context(viewport={"width": width, "height": height},
                                          is_mobile=width < 500, has_touch=width < 500, service_workers="block")
                verify(ctx, origin, width)
                ctx.close()
            finally:
                _stop_ephemeral_orbit(proc, tmpdir)
        browser.close()


if __name__ == "__main__":
    main()
