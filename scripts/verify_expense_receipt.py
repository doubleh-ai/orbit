"""Check the inline expense editor and the actual posted entry in a disposable, offline workspace."""

import os
import secrets
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit
from verify_assistant_tools import disable_web_search


def check_layout(page, card, phase):
    expect(card).to_have_count(1)
    assert card.evaluate("""element => {
        const box = element.getBoundingClientRect();
        return box.left >= -1 && box.right <= innerWidth + 1 && element.scrollWidth <= element.clientWidth + 1 &&
          [...element.querySelectorAll('button, input, label')].every(control => {
            const rect = control.getBoundingClientRect();
            return rect.width === 0 || (rect.left >= box.left - 1 && rect.right <= box.right + 1);
          });
    }"""), phase
    if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        path = Path(folder) / f"{page.viewport_size['width']}-expense-{phase}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(path), animations="disabled")


def verify(context, origin, width, locale):
    request = context.request
    username = f"receipt{width}"
    auth = request.post(origin + "/api/auth/register", data={
        "username": username, "password": secrets.token_urlsafe(24), "locale": locale, "timezone": "Asia/Shanghai",
    })
    assert auth.ok, auth.status

    def state():
        response = request.get(origin + "/api/state")
        assert response.ok, response.status
        return response.json()

    book = state()["ledgers"][0]["id"]
    added = request.post(f"{origin}/api/ledgers/{book}/participants",
                         headers={"X-Orbit-CSRF": auth.json()["csrf"]}, data={"display_name": "小周"})
    assert added.ok, added.status
    page = context.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(origin + "/#triage")
    page.locator(".perch-stage:visible").first.click()
    disable_web_search(page)
    composer = page.locator(".dock-composer textarea")
    card = page.locator(".expense-receipt")

    def send(text):
        composer.fill(text)
        page.locator(".dock-send-circle").click()
        expect(composer).to_have_value("")
        expect(page.locator(".dock-stop-btn")).to_be_hidden()

    def button(zh, en):
        return card.get_by_role("button", name=zh if locale == "zh" else en, exact=True)

    send("车费1500日元，两人分，先待记，明早8点提醒我联系酒店。")
    expect(card).to_contain_text("JPY 1500.00")
    expect(card).to_contain_text("08:00")
    initial, = state()["followups"]
    send("改成1300日元。")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("JPY 1300.00")
    check_layout(page, card, "draft")

    button("修改", "Edit").click()
    card.locator('input[inputmode="decimal"]').fill("76.50")
    card.locator(".select-btn").click()
    page.get_by_role("option", name="CNY", exact=True).click()
    count = card.locator('input[type="number"]')
    names = card.locator("input[list]")
    count.fill("3")
    names.fill("小陈")
    time = card.locator('input[type="datetime-local"]')
    target = time.input_value()[:11] + "09:30"
    time.fill(target)
    check_layout(page, card, "edit")
    button("保存修改", "Save changes").click()
    expect(card).to_contain_text("CNY 76.50")
    expect(card).to_contain_text("09:30")
    expect(card).to_contain_text("小陈")
    expect(button("核对入账", "Review")).to_have_count(0)
    mismatch, = state()["followups"]
    assert mismatch["expense"]["needs_members"] and not mismatch["choices"]
    assert mismatch["expense"]["reminder"]["at"] == target
    assert mismatch["id"] == initial["id"] and mismatch["version"] == initial["version"] + 2
    check_layout(page, card, "unmatched")

    button("修改", "Edit").click()
    count.fill("2")
    names.fill("小周")
    button("保存修改", "Save changes").click()
    expect(card).to_contain_text("小周")
    button("核对入账", "Review").click()
    confirm = button("确认记账", "Record expense")
    expect(confirm).to_be_disabled()
    card.get_by_role("radio").check()
    expect(confirm).to_be_enabled()
    before = state()
    assert not before["ledgers"][0]["entries"]
    check_layout(page, card, "confirm")
    with page.expect_response(f"{origin}/api/followups/{initial['id']}") as receipt:
        confirm.click()
    assert receipt.value.ok and receipt.value.json()["status"] == "done"
    expect(card.locator("button[type=submit]")).to_have_count(0)
    expect(card).to_contain_text("09:30")
    expect(card).to_contain_text("应用内提醒" if locale == "zh" else "In-app reminder")
    check_layout(page, card, "recorded")
    after = state()
    assert len(after["messages"]) == len(before["messages"])
    entry, = after["ledgers"][0]["entries"]
    assert (entry["currency"], entry["amount"], entry["payer_key"]) == ("CNY", 76.5, username)
    assert set(entry["beneficiaries"]) == {username, "小周"}
    assert not errors, errors
    print(width, locale, "one inline draft, amount, currency, reminder, member correction, confirmed split OK")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = _launch_browser(playwright)
        with patch.dict(os.environ, {key: "" for key in (
            "ORBIT_LLM_API_KEY", "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "GEMINI_API_KEY",
        )}):
            origin, proc, tmpdir = _start_ephemeral_orbit()
        try:
            for width, height, locale in ((1440, 900, "zh"), (390, 844, "en")):
                ctx = browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                                          has_touch=width < 500, locale="zh-CN" if locale == "zh" else "en-US",
                                          service_workers="block")
                try:
                    verify(ctx, origin, width, locale)
                finally:
                    ctx.close()
        finally:
            _stop_ephemeral_orbit(proc, tmpdir)
            browser.close()
