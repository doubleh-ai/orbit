"""Chrome acceptance covering a linked expense and the scoped guest report.

Only runs against an isolated demo store. Set ORBIT_ACCEPTANCE_DIR for optional
screenshots (no link URLs or user data are written by default).
"""
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def capture(page, name):
    folder = os.getenv("ORBIT_ACCEPTANCE_DIR")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(animations="disabled", path=str(Path(folder) / (name + ".png")))


def verify(browser, origin, width, height, mobile):
    opts = {**mobile, "locale": "zh-CN", "viewport": {"width": width, "height": height},
            "reduced_motion": "reduce", "device_scale_factor": 1}
    ctx = browser.new_context(**opts)
    auth = ctx.request.post(origin + "/api/auth/demo")
    assert auth.ok
    headers = {"X-Orbit-CSRF": auth.json()["csrf"]}
    state = ctx.request.get(origin + "/api/state").json()
    book = next(b for b in state["ledgers"] if b["project_id"] and b["is_owner"] and len(b["participants"]) > 1)
    payer, other = book["participants"][:2]
    pid = str(book["project_id"])
    title = "车站早餐"
    saved = title + " · 两人"
    created = ctx.request.post(origin + "/api/trips/" + pid + "/expenses", headers=headers, data={
        "payer": payer["member_key"], "amount": 80, "currency": "CNY", "title": title,
    })
    assert created.ok, created.status
    errors = []
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(7000)
    page.goto(origin + "/#trips")
    page.locator(".trips-stage").wait_for()
    sections = page.locator(".trip-phone-sections:visible,.trip-desktop-sections:visible,.trip-section-nav:visible").last
    tracks = page.locator(".trip-phone-tracks:visible,.trip-track-bar:visible").first
    tracks.wait_for()
    if width <= 430:
        sections = page.locator(".trip-phone-sections")
        row = page.locator(".day li:has(.when-range)").first
        if page.locator(".trip-history[aria-expanded=false]").count():
            page.locator(".trip-history[aria-expanded=false]").click()
        row.wait_for()
        assert row.locator(".day-row-main").bounding_box()["width"] >= row.bounding_box()["width"] - 2
    if width > 1080:
        action = tracks.locator(".trip-track-bar-main > button")
        parent = tracks.locator(".trip-track-bar-main").bounding_box()
        bounds = action.bounding_box()
        assert bounds["x"] + bounds["width"] <= parent["x"] + parent["width"] + 0.5
    y = sections.bounding_box()["y"]
    assert tracks.bounding_box()["y"] + tracks.bounding_box()["height"] <= y + 1
    tabs = sections.get_by_role("tab")
    for tab in [tabs.nth(1), tabs.nth(2), tabs.last]:
        tab.click()
        assert abs(sections.bounding_box()["y"] - y) < 1
    page.locator(".trip-expense-view").wait_for()
    assert abs(sections.bounding_box()["y"] - y) < 1
    expect(tracks).to_have_count(0)
    page.locator(".trip-expense-row .ledger-entry-link", has_text=title).click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("40.00")
    dialog.get_by_role("button", name="编辑账目").click()
    editor = dialog.locator(".entry-editor")
    editor.get_by_label("消费说明").fill(saved)
    editor.get_by_label("金额", exact=True).fill("96.01")
    editor.get_by_label("备注").fill("仅供自己核对的小票编号 127")
    editor.get_by_role("button", name="分摊方式").click()
    page.get_by_role("option", name="按金额").click()
    shares = editor.locator(".entry-line > input")
    shares.first.fill("36.01")
    expect(dialog.get_by_role("button", name="保存")).to_be_disabled()
    shares.nth(1).fill("60")
    with page.expect_response(lambda res: res.request.method == "PATCH" and "/entries/" in res.url) as response:
        dialog.get_by_role("button", name="保存").click()
    assert response.value.ok, response.value.status
    expect(dialog.locator(".entry-summary")).to_contain_text("96.01")
    expect(dialog).to_contain_text("36.01")
    expect(dialog.get_by_role("button", name="编辑账目")).to_be_enabled()
    expect(page.locator(".toast:visible")).to_have_count(0)
    capture(page, "entry" + str(width))
    dialog.locator(".modal-hd button").click()
    page.locator(".trip-expense-toolbar button[title]").last.click()
    page.locator(".ledger-entry-link", has_text=saved).click()
    expect(dialog).to_contain_text("60.00")
    dialog.locator(".modal-hd button").click()
    page.locator(".ledger-report-button").click()
    statement = dialog.locator(".statement")
    expect(statement).to_contain_text(saved)
    dialog.get_by_role("button", name="设置分享称呼").click()
    fields = dialog.locator(".report-controls form input")
    fields.first.fill("小雨")
    fields.nth(1).fill("阿宁")
    dialog.get_by_role("button", name="预览新称呼").click()
    expect(statement).to_contain_text("阿宁")
    expect(page.locator(".toast:visible")).to_have_count(0)
    expect(statement).not_to_contain_text("仅供自己核对的小票编号 127")
    capture(page, "summary" + str(width))
    dialog.get_by_role("button", name="报表范围").click()
    page.get_by_role("option").nth(2).click()
    expect(statement.locator("h2")).to_contain_text("个人报表")
    item = statement.locator(".statement-item", has_text=saved)
    expect(item).to_contain_text("60.00")
    expect(item).not_to_contain_text("96.01")
    expect(item).not_to_contain_text("36.01")
    assert other["member_key"] != payer["member_key"]
    dialog.get_by_role("button", name="生成只读链接").click()
    url = dialog.get_by_label("报表只读链接").input_value()
    assert url.startswith(origin + "/#ledger_report=")
    guest = browser.new_context(**opts)
    tab = guest.new_page()
    tab.on("pageerror", lambda e: errors.append(str(e)))
    requests = []
    tab.on("request", lambda req: requests.append(req.url.split("?")[0]) if "/api/" in req.url else None)
    tab.goto(url)
    public = tab.locator(".statement")
    expect(public.locator(".statement-item", has_text=saved)).to_contain_text("60.00")
    expect(public).to_contain_text("阿宁的个人报表")
    expect(public).not_to_contain_text("仅供自己核对的小票编号 127")
    assert set(requests) == {origin + "/api/public/ledger-report"}
    assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
    capture(tab, "person" + str(width))
    with tab.expect_download(timeout=10000) as download:
        tab.get_by_role("button", name="保存高清长图").click()
    with download.value.path().open("rb") as png:
        header = png.read(24)
        assert header.startswith(b"\x89PNG") and int.from_bytes(header[16:20], "big") > 600
    if os.getenv("ORBIT_ACCEPTANCE_DIR"):
        download.value.save_as(Path(os.environ["ORBIT_ACCEPTANCE_DIR"]) / f"shared-{width}.png")
    public.locator("footer").scroll_into_view_if_needed()
    expect(public.locator("footer")).to_be_in_viewport()
    dialog.get_by_role("button", name="撤销链接").click()
    expect(dialog.get_by_label("报表只读链接")).to_have_count(0)
    tab.reload()
    expect(tab.get_by_role("alert")).to_contain_text("已失效")
    expect(public).to_have_count(0)
    dialog.locator(".modal-hd button").click()
    page.get_by_role("button", name="我的报表", exact=True).click()
    expect(statement.locator("h2")).to_contain_text("个人报表")
    expect(statement).to_contain_text(saved)
    dialog.locator(".modal-hd button").click()
    # Two taps on the same proposal in a single event loop must only post once.
    entries = f"{origin}/api/ledgers/{book['id']}/entries"
    sent = []
    page.on("request", lambda req: sent.append(req.post_data_json) if req.url == entries and req.method == "POST" else None)
    settle = page.locator(".ledger-settle-card button").first
    with page.expect_response(lambda r: r.url == entries and r.request.method == "POST") as payment:
        settle.evaluate("button => { button.click(); button.click(); }")
    assert payment.value.status == 201, payment.value.status
    page.wait_for_timeout(200)
    assert len(sent) == 1 and sent[0]["settle_suggestion"] and sent[0]["request_id"]
    assert ctx.request.post(entries, headers=headers, data=sent[0]).json()["id"] == payment.value.json()["id"]
    stale = {**sent[0], "request_id": "different-device-different-id"}
    assert ctx.request.post(entries, headers=headers, data=stale).status == 409
    assert not errors, errors
    guest.close()
    ctx.close()
    print(f"{width}×{height} linked expense, exact split and scoped guest report OK", flush=True)


if __name__ == "__main__":
    with sync_playwright() as pw:
        chrome = _launch_browser(pw)
        try:
            for w, h in ((390, 844), (1440, 900)):
                base, process, directory = _start_ephemeral_orbit()
                try:
                    verify(chrome, base, w, h, pw.devices["iPhone 13"] if w == 390 else {})
                finally:
                    _stop_ephemeral_orbit(process, directory)
        finally:
            chrome.close()
