"""Exercise expense capture from a synthetic dictation result through the real local UI, API and ledger.

Run .venv/bin/python scripts/verify_spoken_expense.py against web/dist or ORBIT_ACCEPTANCE_DIST.
ORBIT_ACCEPTANCE_DIR keeps screenshots. No microphone, cloud model or external account is required.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_assistant_tools import SIZES, disable_web_search
from verify_dictation_lifecycle import MOCK
from verify_expense_receipt import check_layout
from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width):
    mobile = width < 500
    zh = width in (1440, 390)
    skin = "minimal" if width in (1440, 430) else "companion"
    theme = "dark" if width in (1120, 390) else "light"
    user = f"spoken{width}"
    api = register(ctx, origin, user, "zh" if zh else "en")
    api("me/preferences", "PATCH", skin=skin, theme=theme)
    lid = api("state")["ledgers"][0]["id"]
    api(f"ledgers/{lid}/participants", "POST", display_name="小周")
    errors, writes = [], []

    def guard(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if "/api/audio/" in req.url:
            errors.append("Unmocked transcription")
            return route.abort()
        route.continue_()

    def press(el):
        if mobile:
            assert el.evaluate("""node => {
                if (!node.matches('button') || !node.closest('.expense-receipt, .expense-open-list, .today-follow'))
                    return true;
                const box = node.getBoundingClientRect();
                return box.height >= 40 && box.width >= 40 && box.left >= -1 && box.right <= innerWidth + 1;
            }"""), el
            el.tap()
        else:
            el.click()

    def button(area, cn, en):
        return area.get_by_role("button", name=cn if zh else en, exact=True)

    def rows():
        all_rows = [r for r in api("state")["followups"] if r.get("expense")]
        indexed = {r["expense"]["label"]: r for r in all_rows}
        assert len(all_rows) == len(indexed), "Duplicated a draft"
        return indexed

    def entries():
        return api("state")["ledgers"][0]["entries"]

    ctx.route("**/*", guard)
    ctx.add_init_script(MOCK.replace('"QA812"', 'window.fixtureMic.words'))
    page = ctx.new_page()
    page.set_default_timeout(7000)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("request", lambda r: writes.append(r.url) if r.method == "POST" and "/api/followups/" in r.url else None)
    page.goto(origin + "/#triage")
    expect(page.locator("html")).to_have_attribute("data-skin", skin)
    assert page.locator("html").evaluate("el => el.classList.contains('dark')") == (theme == "dark")
    launcher = page.locator(".perch-stage:visible").first
    press(launcher)
    disable_web_search(page)
    area = page.locator(".dock-composer")
    composer = area.locator("textarea")
    cards = page.locator(".expense-receipt")
    modal = page.locator(".modal")
    today = page.locator(".today-follow")

    def speak(words, *, during_transcription=None, expected_draft=None):
        expect(composer).to_have_value("")
        before = len(api("state")["messages"])
        page.evaluate("words => {fixtureMic.words = words}", words)
        press(area.locator(".dock-mic-btn"))
        assert page.evaluate("fixtureMic.pending.length") == 1
        page.evaluate("fixtureMic.grant()")
        press(area.locator(".voice-rec-stop"))
        for _ in range(100):
            if page.evaluate("fixtureMic.replies.length"):
                break
            page.wait_for_timeout(20)
        assert page.evaluate("fixtureMic.replies.length") == 1
        if during_transcription:
            during_transcription()
        page.evaluate("fixtureMic.reply()")
        expect(composer).to_have_value(words)
        assert page.evaluate("fixtureMic.stats().live") == 0
        assert len(api("state")["messages"]) == before
        with page.expect_request(origin + "/api/chat/stream") as sent:
            press(area.locator(".dock-send-circle"))
        expect(composer).to_have_value("")
        expect(page.locator(".dock-stop-btn")).to_be_hidden()
        assert sent.value.post_data_json["message"] == words
        ref = sent.value.post_data_json.get("expense_ref")
        if expected_draft:
            assert ref == {"id": expected_draft["id"], "version": expected_draft["version"]}
        else:
            assert ref is None, (words, ref)

    # Dictation only fills the composer. Changing price and time must revise the same draft.
    speak("车费1,500.35日元，两人分，先待记，明早8点提醒我联系酒店。")
    expect(cards).to_contain_text("JPY 1500.35")
    initial = rows()["车费"]
    speak("改成1,040.56元。", expected_draft=initial)
    expect(cards).to_contain_text("CNY 1040.56")
    speak("改成76.51元。", expected_draft=rows()["车费"])
    expect(cards).to_contain_text("CNY 76.51")
    expect(cards).to_contain_text("38.26")
    expect(cards).to_contain_text("38.25")
    speak("改成九点半，车费两个人分。", expected_draft=rows()["车费"])
    expect(cards).to_contain_text("09:30")
    car = rows()["车费"]
    assert (car["id"], car["version"]) == (initial["id"], initial["version"] + 3)
    assert car["expense"]["reminder"]["at"].endswith("T09:30")
    check_layout(page, cards, "spoken-corrected")
    speak("再记一笔，午餐128.36美元，两人分，先待记。", expected_draft=car)
    expect(cards).to_have_count(2)
    lunch = cards.filter(has_text="午餐")
    expect(lunch).to_contain_text("USD 128.36")
    draft = rows()["午餐"]
    assert "reminder" not in draft["expense"]
    speak("改成75.65元。")
    assert {k: (r["id"], r["version"]) for k, r in rows().items()} == {
        "车费": (car["id"], car["version"]), "午餐": (draft["id"], draft["version"]),
    }
    assert not entries()
    check_layout(page, lunch, "spoken-multiple")

    # Open one card from the composer without altering the other draft or sending a chat message.
    review_drafts = page.locator(".expense-open-list")
    expect(review_drafts).to_contain_text("查看待记" if zh else "Review drafts")
    expect(review_drafts).to_contain_text("2")
    press(review_drafts)
    expect(modal.locator(".expense-receipt")).to_have_count(2)
    price = modal.locator('input[inputmode="decimal"]')
    pending = modal.locator(".expense-receipt").filter(has_text="午餐")
    press(button(pending, "修改", "Edit"))
    expect(price).to_have_value("128.36")
    price.fill("99.99")
    press(button(pending, "取消", "Cancel"))
    expect(pending).to_contain_text("USD 128.36")
    check_layout(page, pending, "spoken-picker")
    press(modal.locator(".modal-hd button"))
    expect(modal).to_have_count(0)
    assert not writes

    def choose(card):
        confirm = button(card, "确认记账", "Record expense")
        expect(confirm).to_be_disabled()
        press(card.get_by_role("radio"))
        expect(confirm).to_be_enabled()
        return confirm

    def review():
        press(button(lunch, "核对入账", "Review"))
        return choose(lunch)

    # A second client revises the price while the old client is confirming.
    path = f"followups/{draft['id']}"
    url = origin + "/api/" + path

    def race(route):
        api(path + "/expense", "POST", version=draft["version"], amount=128.39)
        route.continue_()

    confirm = review()
    page.route(url, race, times=1)
    with page.expect_response(url) as stale:
        press(confirm)
    assert stale.value.status == 409
    expect(lunch).to_contain_text("USD 128.39")
    changed = "事项已更新，请核对最新内容" if zh else "This item changed. Review the latest details."
    expect(page.get_by_text(changed, exact=True).first).to_be_visible()
    assert not entries()
    check_layout(page, lunch, "spoken-stale")

    # Block both the write and the read-back. Checking is the only safe next step.
    confirm = review()
    page.route(url, lambda r: r.abort(), times=1)
    state_glob = origin + "/api/state*"
    page.route(state_glob, lambda r: r.abort())
    press(confirm)
    recheck = button(lunch, "重新核对", "Check again")
    expect(recheck).to_be_visible()
    expect(confirm).to_have_count(0)
    assert not entries() and writes == [url, url]
    check_layout(page, lunch, "spoken-recheck")
    # A failed read-back must never unlock the write or recover the old selection.
    read_url = url + "/expense"
    page.route(read_url, lambda r: r.abort(), times=1)
    with page.expect_event("requestfailed", predicate=lambda r: r.url == read_url):
        press(recheck)
    expect(recheck).to_be_enabled()
    expect(confirm).to_have_count(0)
    assert writes == [url, url]
    page.unroute(state_glob)
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(recheck).to_be_enabled()
    with page.expect_response(read_url) as receipt:
        press(recheck)
    assert receipt.value.ok and receipt.value.json()["status"] == "waiting"
    expect(recheck).to_be_hidden()
    assert writes == [url, url]

    # This time the server saved it, but the response was lost. Reconcile, never replay.
    completed = []

    def lose_response(route):
        completed.append(route.fetch().status)
        route.abort()

    confirm = choose(lunch)
    page.route(url, lose_response, times=1)
    press(confirm)
    details = button(lunch, "查看明细", "View details")
    expect(details).to_be_visible()
    expect(confirm).to_have_count(0)
    assert completed == [200] and writes == [url, url, url]
    entry, = entries()
    assert (entry["currency"], entry["amount"], entry["payer_key"]) == ("USD", 128.39, user)
    assert sorted(entry["owed"].values()) == [64.19, 64.2]
    assert set(entry["beneficiaries"]) == {user, "小周"}
    assert rows()["午餐"]["status"] == "done"
    assert rows()["车费"]["version"] == car["version"]
    check_layout(page, lunch, "spoken-lost-response")

    # Never bind old audio to a different expense if another device cancels a
    # draft while the transcription is in flight.
    speak("再记一笔，晚餐88美元，两人分，先待记。", expected_draft=car)
    dinner = cards.filter(has_text="晚餐")
    expect(dinner).to_contain_text("USD 88.00")
    expect(review_drafts).to_be_visible()

    def cancel_elsewhere():
        other = rows()["晚餐"]
        api(f"followups/{other['id']}", "POST", version=other["version"], choice="cancel")
        page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(review_drafts).to_be_hidden(timeout=15000)
        expect(button(dinner, "核对入账", "Review")).to_have_count(0)

    speak("改成75.65元。", during_transcription=cancel_elsewhere)
    assert rows()["车费"]["version"] == car["version"]
    assert rows()["晚餐"]["status"] == "cancelled"
    assert len(entries()) == 1
    speak("早餐1，200元，两人分，先待记。", expected_draft=car)
    expect(cards.filter(has_text="早餐")).to_contain_text("CNY 1200.00")
    breakfast = rows()["早餐"]
    lunch.scroll_into_view_if_needed()
    check_layout(page, lunch, "spoken-late")
    press(details)
    detail = page.locator(".ledger-detail")
    expect(detail).to_contain_text("午餐")
    expect(detail).to_contain_text("128.39")
    check_layout(page, detail, "spoken-locate")

    # The same private draft remains editable in Today after reloading the workspace.
    page.goto(origin + "/#triage")
    page.reload()
    fare = today.filter(has_text="车费")
    expense = modal.locator(".expense-receipt")
    expect(fare).to_contain_text("CNY 76.51")
    press(button(fare, "修改待记", "Edit draft"))
    expect(price).to_have_value("76.51")
    check_layout(page, expense, "spoken-today-edit")
    price.fill("71.234")
    assert not price.evaluate("input => input.validity.valid")
    price.fill("87.63")
    press(expense.locator(".select-btn"))
    press(page.get_by_role("option", name="JPY", exact=True))
    edit_url = f"{origin}/api/followups/{car['id']}/expense"
    with page.expect_response(edit_url) as saved:
        press(button(expense, "保存修改", "Save changes"))
    assert saved.value.ok
    expect(modal).to_have_count(0)
    expect(fare).to_contain_text("JPY 87.63")
    updated = rows()["车费"]
    assert updated["expense"]["reminder"] == car["expense"]["reminder"]
    assert updated["version"] == car["version"] + 1

    press(button(fare, "核对入账", "Review"))
    choose(expense)
    check_layout(page, expense, "spoken-today-review")
    press(button(expense, "取消", "Cancel"))
    expect(modal).to_have_count(0)
    assert len(entries()) == 1
    press(button(fare, "取消待记", "Cancel draft"))
    press(button(expense, "保留待记", "Keep draft"))
    expect(modal).to_have_count(0)
    assert rows()["车费"]["status"] == "waiting"
    press(button(fare, "取消待记", "Cancel draft"))
    check_layout(page, expense, "spoken-today-cancel")
    press(button(expense, "取消待记", "Cancel draft"))
    expect(modal).to_have_count(0)
    assert rows()["车费"]["status"] == "cancelled"
    assert len(entries()) == 1
    # Confirm the remaining draft in Today and check the actual persisted amount.
    meal = today.filter(has_text="早餐")
    press(button(meal, "核对入账", "Review"))
    final = choose(expense)
    with page.expect_response(f"{origin}/api/followups/{breakfast['id']}") as paid:
        press(final)
    assert paid.value.ok and paid.value.json()["status"] == "done"
    expect(modal).to_have_count(0)
    page.reload()
    expect(launcher).to_be_visible()
    assert sorted((e["currency"], e["amount"]) for e in entries()) == [("CNY", 1200), ("USD", 128.39)]
    assert rows()["早餐"]["status"] == "done" and rows()["车费"]["status"] == "cancelled"
    assert len([i for i in api("state")["snoozed"] if i["kind"] == "personal_reminder"]) == 1
    assert not errors, errors
    print("PASS", width, skin, theme, "zh" if zh else "en", "dictate, correct, select, conflict, retry, locate, Today", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        ])) as browser:
            for width, height in SIZES:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", reduced_motion="reduce", locale="zh-CN" if width in (1440, 390) else "en-US",
                )) as ctx:
                    exercise(ctx, origin, width)
