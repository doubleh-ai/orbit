"""Check Today → Quick Import and Life → Vault against isolated local accounts.

Use .venv/bin/python scripts/verify_quick_vault.py with a local build.
Optional ORBIT_ACCEPTANCE_DIST and ORBIT_ACCEPTANCE_DIR select the build and screenshots.
"""
from contextlib import closing
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


def scenario(ctx, origin, width, lang):
    mobile = width < 500
    zh = lang == "zh"
    name = f"vault{lang}{width}"
    api = register(ctx, origin, name, lang)
    api("me/preferences", "PATCH", skin="companion" if mobile else "minimal",
        theme="light" if zh else "dark")
    # Multiple destinations must not force a private document into a trip.
    if mobile:
        for trip in ("Harbor", "Loch"):
            api("projects", "POST", name=trip, domain="trip")
    quick = origin + "/api/pwa/quick-ingest"
    entry = origin + "/api/life/vault"
    errors, saves, receipts = [], [], []

    def route_local(route):
        request = route.request
        if not request.url.startswith(origin + "/"):
            return route.abort()
        if request.method == "POST":
            if any(s in request.url for s in ("/api/notifications/test-", "/api/chat/", "/api/pwa/push/")):
                errors.append("unexpected external operation")
                return route.abort()
        return route.continue_()

    def request_seen(request):
        if request.method == "POST":
            if request.url == entry:
                saves.append(request.post_data_json)
            elif request.url == entry + "/receipt":
                receipts.append(request.post_data_json)

    ctx.route("**/*", route_local)
    ctx.on("request", request_seen)
    page = ctx.new_page()
    page.set_default_timeout(6500)
    page.on("pageerror", lambda err: errors.append(str(err)))
    panel = page.locator(".input-capture")
    source = panel.locator("textarea").first
    submit = panel.locator("button.primary").last
    route = panel.locator(".input-route .select-btn").first
    review = page.locator(".quick-vault-review")
    vault = page.locator(".life-vault")
    missing = "海港护照续期" if zh else "Harbor passport renewal"
    doc = ("海港护照 ZT7890\n签发日期 2023-08-12\n有效期至 2033-08-11" if zh else
           "Harbor passport ZT7890\nDate of issue 2023-08-12\nDate of expiry 2033-08-11")
    sub = ("海湾订阅\n开通日期 2026-01-05\n下次扣费日 2029-04-05\n每季度 USD 28.50" if zh else
           "Marina subscription\nStart date 2026-01-05\nNext billing date 2029-04-05\nQuarterly USD 28.50")

    def press(button):
        button.tap() if mobile else button.click()

    def snap(stage):
        assert page.evaluate("""() => [...document.querySelectorAll('html,.modal,.quick-vault-review')]
            .every(el => !el.clientWidth || el.scrollWidth <= el.clientWidth + 1)"""), stage
        if folder := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            if mobile:
                # Let the system tap highlight fade before taking a reference shot.
                page.wait_for_timeout(260)
            page.screenshot(path=Path(folder) / f"{width}-{lang}-{stage}.png", animations="disabled")

    def records():
        return {e["id"]: e for e in api("state")["life_vault"]}

    def open_import():
        page.goto(origin + "/#triage")
        press(page.locator(".today-heading-actions button").first)
        expect(source).to_be_enabled()

    def report(message):
        print(width, lang, message, flush=True)

    title = review.locator('input[type="text"]')
    expiry = review.locator('input[type="date"]')
    amount = review.locator('input[type="number"]')
    cycle = review.get_by_role("button", name="续费周期" if zh else "Billing cycle", exact=True)
    currency = review.get_by_role("button", name="币种" if zh else "Currency", exact=True)
    save = review.locator('button[type="submit"]')
    back = review.get_by_role("button", name="返回修改原文" if zh else "Back to original", exact=True)
    baseline = records()

    def check_preview(raw):
        expect(review).to_be_visible()
        expect(title).to_be_editable()
        if raw == doc:
            # A synthetic document number may stay in the private source,
            # never in the default reminder title or the stored vault record.
            label = title.input_value()
            assert "ZT7890" not in label and ("海港护照" if zh else "Harbor passport") in label
        else:
            expect(title).to_have_value(raw.splitlines()[0])
        details = review.locator("details").first
        press(details.locator("summary"))
        expect(details).to_have_js_property("open", True)
        expect(details).to_contain_text(raw)
        if raw == sub:
            snap("source")
        press(details.locator("summary"))
        assert records() == baseline

    def preview(raw, *, auto=True, replacing=None):
        count = len(saves)
        open_import()
        expect(source).to_have_value(replacing or "")
        source.fill(raw)
        if not route.is_visible():
            press(submit)
        expect(route).to_be_visible()
        if not auto:
            press(route)
            press(page.get_by_role("option", name="证照 / 订阅" if zh else "Vault", exact=True))
        with page.expect_response(quick) as response:
            press(submit)
        assert response.value.ok and response.value.json()["review_vault"] is True
        payload = response.value.request.post_data_json
        assert payload["target"] == ("auto" if auto else "vault") and payload["text"] == raw
        assert payload.get("trip_id") is None and payload.get("visibility") == "private"
        check_preview(raw)
        assert count == len(saves)

    def posted(expected_title, kind, due, price=0, unit=None, billing="once"):
        expect(review).to_have_count(0)
        expect(vault).to_be_visible()
        current = records()
        assert len(current) == len(baseline) + 1 and current.keys() >= baseline.keys()
        [new_id] = current.keys() - baseline.keys()
        saved = current[new_id]
        for actual in (saves[-1], saved):
            label = actual["title"] if isinstance(actual["title"], str) else actual["title"][lang]
            assert label == expected_title and actual["kind"] == kind, actual
            assert actual["expiry_date"] == due and actual.get("amount", 0) == price, actual
            assert actual["billing_cycle"] == billing and (unit is None or actual["currency"] == unit), actual
        assert saved["cadence_days"] == {"once": 0, "quarterly": 90, "yearly": 365}[billing]
        row = vault.locator(f'[data-vault-id="{new_id}"]')
        expect(row.locator("h3")).to_have_text(expected_title)
        expect(row.locator("time")).to_have_attribute("datetime", due)
        if unit:
            expect(row).to_contain_text(f"{unit} {price:g}")
        expect(row).to_be_focused()
        expect(row).to_be_in_viewport(ratio=0.9)
        assert row.evaluate("""el => {
            const r = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2));
        }"""), "new vault item is covered"
        baseline.update(current)
        return new_id

    def drop_reply(route):
        reply = route.fetch()
        assert reply.ok, reply.status
        route.abort("failed")

    preview(missing)
    expect(review.locator(".select-btn").first).to_have_text("证照证件" if zh else "Document")
    expect(expiry).to_have_value("")
    expect(save).to_be_disabled()
    snap("missing-date")
    press(back)
    expect(source).to_have_value(missing)
    assert records() == baseline and not saves
    page.reload()
    preview(doc, auto=False, replacing=missing)
    report("PASS missing date blocks saving and cancel retains source through reload")

    expect(expiry).to_have_value("2033-08-11")
    title.fill("")
    expect(save).to_be_disabled()
    edited = "海港旅行证" if zh else "Harbor travel document"
    title.fill(edited)
    expect(save).to_be_enabled()
    snap("document")
    page.route(entry, drop_reply, times=1)
    with page.expect_response(entry + "/receipt") as receipt:
        press(save)
    assert receipt.value.ok and len(receipts) == len(saves) == 1
    assert saves[0] == receipts[0] and saves[0]["request_id"]
    doc_id = posted(edited, "document", "2033-08-11")
    assert receipt.value.json()["id"] == doc_id
    assert "ZT7890" not in str(saves[0]) and "ZT7890" not in str(baseline[doc_id])
    snap("document-saved")
    report("PASS expiry wins over issue date, edited title and single lost response verified by receipt and state")

    preview(sub)
    expect(expiry).to_have_value("2029-04-05")
    assert float(amount.input_value()) == 28.5
    expect(currency).to_have_text("USD")
    expect(cycle).to_have_text("按季" if zh else "Quarterly")
    snap("quarterly")
    amount.fill("28.505")
    if save.is_enabled():
        press(save)
    expect(review).to_be_visible()
    assert len(saves) == 1 and records() == baseline
    amount.fill("26.25")
    page.route(entry, drop_reply, times=1)
    page.route(entry + "/receipt", lambda route: route.abort("failed"), times=1)
    press(save)
    expect(review.locator("[role=alert]").first).to_be_visible()
    expect(save).to_be_enabled()
    expect(amount).to_have_value("26.25")
    assert len(saves) == len(receipts) == 2 and saves[-1] == receipts[-1]
    assert len(records()) == len(baseline) + 1
    snap("retry")
    press(save)
    posted(sub.splitlines()[0], "subscription", "2029-04-05", 26.25, "USD", "quarterly")
    assert len(saves) == 3 and saves[-1] == saves[-2] and saves[-1]["request_id"] != saves[0]["request_id"]
    snap("subscription-saved")
    report("PASS next charge date, quarterly fee, cent validation and safe retry after two lost responses")

    # Life's own paste flow should use the same review and leave the independent
    # hand-entered record untouched, even if the user goes back and parses again.
    manual = vault.locator("form")
    manual_title = manual.locator("input").first
    manual_date = manual.locator('input[type="date"]')
    manual_title.fill("Separate draft")
    manual_date.fill("2032-02-29")
    press(vault.get_by_role("button", name="智能识别账单" if zh else "Smart Parse", exact=True))
    dialog = page.get_by_role("dialog")
    paste = dialog.locator("textarea").first
    bill = ("云端订阅\n下次扣费 2030-03-25\nUSD 12.50" if zh else
            "Cloud subscription\nNext billing date 2030-03-25\nUSD 12.50")
    paste.fill(bill)
    press(dialog.get_by_role("button", name="解析并核对" if zh else "Parse & review", exact=True))
    check_preview(bill)
    expect(expiry).to_have_value("2030-03-25")
    expect(save).to_be_disabled()
    expect(cycle).to_have_text("请选择周期" if zh else "Choose a cycle")
    expect(manual_title).to_have_value("Separate draft")
    expect(manual_date).to_have_value("2032-02-29")
    snap("missing-cycle")
    press(back)
    expect(paste).to_have_value(bill)
    press(dialog.get_by_role("button", name="解析并核对" if zh else "Parse & review", exact=True))
    expect(review).to_be_visible()
    press(cycle)
    press(page.get_by_role("option", name="按年" if zh else "Yearly", exact=True))
    expect(save).to_be_enabled()
    press(save)
    posted(bill.splitlines()[0], "subscription", "2030-03-25", 12.5, "USD", "yearly")
    assert len(saves) == 4
    expect(manual_title).to_have_value("Separate draft")
    expect(manual_date).to_have_value("2032-02-29")
    snap("pasted")
    report("PASS Life paste uses explicit billing cycle, preserves source and separate manual fields")
    promo = ("云图订阅\n下次扣费 2031-05-15\n每月首月优惠 USD 2.00，原价 USD 8.00" if zh else
             "Atlas subscription\nNext billing date 2031-05-15\nMonthly promo USD 2.00, list price USD 8.00")
    preview(promo)
    expect(amount).to_have_value("")
    expect(currency).to_have_text("请选择币种" if zh else "Choose currency")
    expect(review.locator(".vault-review-hint")).to_be_visible()
    expect(save).to_be_enabled()  # A price can be omitted.
    amount.fill("8")
    expect(save).to_be_disabled()  # An entered price needs an explicit currency.
    press(currency)
    press(page.get_by_role("option", name="USD", exact=True))
    expect(save).to_be_enabled()
    press(back)
    expect(source).to_have_value(promo)
    press(submit)
    expect(amount).to_have_value("8")
    expect(currency).to_have_text("USD")
    assert len(saves) == 4 and records() == baseline
    report("PASS promotional price stays blank, manual currency is required and retained on return")
    assert not errors, errors


def main():
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        ])) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                for lang in ("zh", "en"):
                    with closing(browser.new_context(
                        viewport={"width": width, "height": height}, locale="zh-CN" if lang == "zh" else "en-US",
                        has_touch=width < 500, is_mobile=width < 500, service_workers="block",
                        user_agent=pw.devices["iPhone 13"]["user_agent"] if width < 500 else None,
                        reduced_motion="reduce",
                    )) as ctx:
                        scenario(ctx, origin, width, lang)


if __name__ == "__main__":
    main()
