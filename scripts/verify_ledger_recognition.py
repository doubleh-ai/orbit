"""Ledger dictation, image recognition and manual form integrity, with synthetic input only."""
import json
import os
import tempfile
from contextlib import closing
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from verify_dictation_lifecycle import MOCK
from verify_history_sync import register
from verify_workspace_sync import ROOT, server

NOTE = "Keep this exact note"
SPEECH = "单号 99872，2026-12-13 18:25 打车七百六十泰铢，2 人平摊"
RESULT = {"title": "Taxi receipt", "currency": "THB", "amount": 760,
          "category": "transit", "spent_date": "2026-12-13", "split_mode": "equal", "beneficiaries": []}


def verify(ctx, origin, width, out):
    mobile = width < 500
    call = register(ctx, origin, f"capture{width}", "zh" if mobile else "en")
    call("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    book = call("ledgers", "POST", name="City break", kind="shared", base_currency="CNY")["id"]
    call(f"ledgers/{book}/participants", "POST", display_name="B", role="viewer", require_new=True)
    ctx.add_init_script(MOCK.replace('"QA812"', json.dumps(SPEECH)))
    p = ctx.new_page()
    errors, writes, parses = [], [], []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.set_default_timeout(4500)

    def guard(route):
        req = route.request
        if not req.url.startswith(origin + "/") or req.url.endswith("/audio/transcribe"):
            errors.append("unexpected request")
            return route.abort()
        if req.method == "POST" and req.url.endswith("/entries"):
            writes.append(req.post_data_json)
        if req.url.endswith("/parse") and req.post_data_json.get("image_data_url"):
            return parses.append(route)
        route.continue_()

    ctx.route("**/*", guard)
    p.goto(origin + "/#ledger")
    form = p.locator("form.ledger-panel")
    title = form.locator("input[id$='-title']")
    amount = form.locator("input[id$='-amount']")
    note = form.locator("textarea")
    control = form.locator("button[type=submit]")
    card = p.locator(".ledger-draft-card")
    mic = p.locator(".ledger-voice-btn")
    file = p.locator(".ledger-cabin > input[type=file]").last
    action = p.locator(".ledger-action-bar")
    expect(mic).to_be_visible()
    image = p.evaluate("document.createElement('canvas').toDataURL().split(',')[1]")

    def press(item):
        item.tap() if mobile else item.click()

    def wait_for_mic(signal):
        for _ in range(100):
            if p.evaluate("key => fixtureMic[key].length", signal) == 1:
                return
            p.wait_for_timeout(15)
        raise AssertionError(signal)

    def matched_photo():
        for _ in range(100):
            if parses:
                return parses.pop()
            p.wait_for_timeout(15)
        raise AssertionError("Receipt was not sent for recognition")

    def photo():
        import base64
        with p.expect_request("**/api/ledgers/*/parse"):
            file.set_input_files({"name": "receipt.png", "mimeType": "image/png",
                                  "buffer": base64.b64decode(image)})
        expect(card).to_be_visible()
        return matched_photo()

    def shot(label):
        card.evaluate("el => el.scrollIntoView({block:'start',behavior:'instant'})")
        p.screenshot(path=out / f"{width}-{label}.png", animations="disabled")
        assert card.evaluate("""el => [el,...el.querySelectorAll('button, strong, summary')].every(c=>{
              const r=c.getBoundingClientRect(); return !r.width ||
                (r.left>=-1 && r.right<=innerWidth+1 && c.scrollWidth<=c.clientWidth+1);
            })""")

    title.fill("Manual fare")
    amount.fill("85.5")
    press(form.locator(".entry-note-toggle"))
    note.fill(NOTE)
    press(mic)
    wait_for_mic("pending")
    p.evaluate("fixtureMic.grant()")
    expect(action.locator(".voice-rec-stop")).to_be_visible()
    protected = control.is_disabled() and all(b.is_disabled() for b in action.locator("button.btn").all()[:2])
    assert protected
    amount.press("Enter")
    assert not writes
    press(action.locator(".voice-rec-cancel"))
    first = photo()
    first.fulfill(json={"draft": RESULT})
    expect(amount).to_be_enabled()
    expect(title).to_have_value("Manual fare")
    expect(amount).to_have_value("85.5")
    expect(note).to_have_value(NOTE)
    expect(control).to_be_disabled()
    shot("compare")
    press(card.locator(".receipt-keep"))
    expect(amount).to_have_value("85.5")
    expect(control).to_be_enabled()

    # A late response after explicit cancellation must not replace a newer result.
    old = photo()
    press(card.locator(".receipt-cancel"))
    expect(control).to_be_enabled()
    latest = photo()
    old.fulfill(json={"draft": {**RESULT, "amount": 999}})
    latest.fulfill(json={"draft": None})
    expect(card.locator(".receipt-retry")).to_be_visible()
    expect(amount).to_have_value("85.5")
    expect(note).to_have_value(NOTE)
    shot("manual")
    with p.expect_request("**/api/ledgers/*/parse"):
        press(card.locator(".receipt-retry"))
    retry = matched_photo()
    assert retry.request.post_data_json == latest.request.post_data_json
    retry.fulfill(json={"draft": RESULT})
    press(card.locator(".receipt-apply"))
    expect(title).to_have_value("Manual fare")
    expect(amount).to_have_value("760")
    expect(note).to_have_value(NOTE)
    amount.fill("73.50")
    assert not card.locator("button.primary").count()
    expect(form.locator(".ledger-save-amount")).to_contain_text("THB 73.50")
    shot("applied")
    control.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
    assert control.evaluate("""el => {
      const r=el.getBoundingClientRect();
      return r.left>=0 && r.right<=innerWidth && el.scrollWidth<=el.clientWidth+1 &&
        el.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }""")
    p.screenshot(path=out / f"{width}-amount.png", animations="disabled")
    press(control)
    expect(amount).to_have_value("")
    assert len(writes) == 1
    entries = next(b for b in call("state")["ledgers"] if b["id"] == book)["entries"]
    assert len(entries) == 1
    row = entries[0]
    assert (row["amount"], row["currency"], row["note"], row["title"]["en"]) == (73.5, "THB", NOTE, "Manual fare")

    # End-to-end from simulated speech through the real offline parser.
    press(mic)
    wait_for_mic("pending")
    p.evaluate("fixtureMic.grant()")
    press(action.locator(".voice-rec-stop"))
    wait_for_mic("replies")
    with p.expect_response("**/api/ledgers/*/parse") as res:
        p.evaluate("fixtureMic.reply()")
    assert res.value.ok
    expect(amount).to_have_value("760")
    expect(form.locator("input[type=date]")).to_have_value("2026-12-13")
    expect(form.locator(".ledger-save-amount")).to_contain_text("THB 760.00")
    assert len(writes) == 1 and not p.evaluate("fixtureMic.stats().live")
    expect(title).to_have_value("打车")
    shot("dictated")
    press(control)
    expect(amount).to_have_value("")
    entries = next(b for b in call("state")["ledgers"] if b["id"] == book)["entries"]
    assert len(entries) == len(writes) == 2 and writes[0]["request_id"] != writes[1]["request_id"]
    assert len(writes[1]["beneficiaries"]) == 2 and sorted(e["amount"] for e in entries) == [73.5, 760]
    assert next(e for e in entries if e["amount"] == 760)["title"]["zh"] == "打车"

    # Two recorded members cannot silently stand in for three.
    title.fill("打车 760 泰铢，3 人平摊")
    with p.expect_response("**/api/ledgers/*/parse"):
        press(form.locator("button").filter(has_text="识别" if mobile else "Parse").first)
    expect(form.locator(".workflow-hint button")).to_be_visible()
    expect(control).to_be_disabled()
    assert len(writes) == 2
    assert not errors and not parses, errors
    print(width, "PASS manual expense, canceled parse, retry, edited amount, speech, two persisted expenses", flush=True)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, sync_playwright() as pw:
        out = Path(os.getenv("ORBIT_ACCEPTANCE_DIR", temp))
        out.mkdir(exist_ok=True, parents=True)
        with closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width<500,
                        locale="zh-CN" if width < 500 else "en-US", has_touch=width<500, service_workers="block",
                        reduced_motion="reduce")) as ctx:
                    verify(ctx, origin, width, out)
