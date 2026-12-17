"""Test two-booking import in a disposable Orbit. Only recognition is stubbed."""

import os
import secrets
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def verify(ctx, origin, width):
    auth = ctx.request.post(origin + "/api/auth/register", data={
        "username": f"batch{width}", "password": secrets.token_urlsafe(24), "locale": "zh", "timezone": "Asia/Shanghai"})
    assert auth.ok, auth.status

    def state():
        return ctx.request.get(origin + "/api/state").json()

    today = date.fromisoformat(state()["today"])
    start, arrival = [(today + timedelta(days=i)).isoformat() for i in (1, 2)]
    trip = ctx.request.post(origin + "/api/projects", headers={"X-Orbit-CSRF": auth.json()["csrf"]}, data={
        "name": "QA batch", "domain": "trip", "timezone": "Asia/Tokyo", "start_date": start, "end_date": arrival})
    assert trip.ok, trip.status
    pid = trip.json()["id"]
    base = f"{origin}/api/trips/{pid}/ingest/"
    common = dict(kind="transit", date=start, day_index=1, day_offset=0, origin_tz="Asia/Tokyo", meta_zh="", meta_en="")
    drafts = [
        dict(common, badge="QA101", title_zh="CTS → NRT", title_en="CTS → NRT",
             start_time="10:00", end_time="11:30", dest_tz="Asia/Tokyo"),
        dict(common, badge="QA202", title_zh="NRT → PVG", title_en="NRT → PVG",
             start_time="23:35", end_time="01:10", dest_tz="Asia/Shanghai"),
    ]
    page = ctx.new_page()
    page.set_default_timeout(7000)
    writes, errors = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda req: writes.append((req.method, req.url))
            if req.url.startswith(origin + "/api/trips/") and req.method in ("POST", "PUT", "PATCH", "DELETE") else None)
    page.route(base + "parse", lambda route: route.fulfill(json={"draft": drafts[0], "drafts": drafts}))

    def bookings():
        return [i for i in state()["trip_items"] if i["project_id"] == pid and i["kind"] == "transit"]

    def capture(name):
        if folder := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            Path(folder).mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(Path(folder) / f"batch-{width}-{name}.png"), animations="disabled")

    page.goto(origin + "/#trips")
    source = "QA101 CTS → NRT 10:00–11:30\nQA202 NRT → PVG 23:35–01:10"
    opener = page.get_by_role("button", name="智能导入订单")
    expect(opener).to_be_visible()
    dialog = page.get_by_role("dialog")
    if width == 1440:
        # Pasting on the page used to silently discard all but the first flight.
        page.evaluate("""text => {
            const data = new DataTransfer();
            data.setData('text/plain', text);
            window.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data}));
        }""", source)
        expect(dialog.locator("textarea")).to_have_value(source)
    else:
        opener.click()
        dialog.locator("textarea").fill(source)
        dialog.get_by_role("button", name="智能解析预览").click()
    expect(dialog.locator(".trip-import-destination")).to_contain_text("QA batch")
    cards = dialog.locator(".draft-box")
    expect(cards).to_have_count(2)
    expect(cards.first.locator('.trip-transit-feedback[role="status"]')).to_be_visible()
    warning = cards.last.locator('.trip-transit-feedback[role="alert"]')
    expect(warning).to_be_visible()
    confirm = dialog.get_by_role("button", name="确认写入（2 项）")
    expect(confirm).to_be_disabled()
    shortcut = dialog.locator(".trip-draft-warning")
    expect(shortcut).to_contain_text("第 2 项")
    expect(shortcut).to_be_in_viewport(ratio=0.95)
    capture("warning")
    shortcut.click()
    expect(warning.locator(".trip-arrive-next")).to_be_focused()
    expect(warning).to_be_in_viewport(ratio=0.95)
    capture("arrival")
    warning.locator(".trip-arrive-next").click()
    expect(warning).to_be_hidden()
    expect(shortcut).to_have_count(0)
    expect(cards.last.locator('input[type="date"]').last).to_have_value(arrival)
    expect(confirm).to_be_enabled()
    capture("corrected")
    assert writes == [("POST", base + "parse")] and not bookings()
    # On mobile, lose the response only after the real transaction has committed.
    lost = []

    # Keep the recovery lookup offline for this manual retry scenario.
    page.route("**/api/creation-receipts/status", lambda route: route.abort("connectionreset"))

    def interrupt(route):
        response = route.fetch()
        assert response.ok
        lost.append((route.request.post_data_json, response.json()["ids"]))
        route.abort("connectionreset")

    if width == 390:
        page.route(base + "commit-batch", interrupt, times=1)
        confirm.click()
        expect(dialog.get_by_role("alert")).to_contain_text("直接重试不会重复添加")
        expect(page.get_by_text("操作没有成功", exact=False)).to_have_count(0)
        confirm = dialog.get_by_role("button", name="重试写入")
        expect(confirm).to_be_enabled()
        expect(confirm).to_be_in_viewport(ratio=0.99)
        assert len(bookings()) == 2
        capture("retry")
    with page.expect_response(base + "commit-batch") as pending:
        confirm.click()
    result = pending.value
    assert result.ok, (result.status, result.text())
    assert result.request.post_data_json["request_id"]
    sent = result.request.post_data_json["items"]
    assert [(i["badge"], i["day_offset"]) for i in sent] == [("QA101", 0), ("QA202", 1)]
    first, second = result.json()["ids"]
    assert first != second
    if width == 390:
        assert lost == [(result.request.post_data_json, [first, second])]
    expect(dialog).to_be_hidden()
    page.reload()
    tickets = page.locator("article.pass")
    expect(tickets).to_have_count(2)
    for key, code in [(first, "QA101"), (second, "QA202")]:
        expect(page.locator(f'article.pass[data-trip-item-id="{key}"]')).to_contain_text(code)
    expect(tickets.filter(has_text="QA202")).to_contain_text("+1d")
    tickets.last.evaluate('el => el.scrollIntoView({block:"center", behavior:"instant"})')
    capture("saved")
    assert sorted((i["badge"], i["id"], i["duration_min"]) for i in bookings()) == [
        ("QA101", first, 90), ("QA202", second, 155)]
    assert writes == [("POST", base + "parse")] + [("POST", base + "commit-batch")] * (1 + len(lost)), writes
    # Single bookings share the same retry protection, including activities without a flight number.
    activity = dict(kind="activity", date=start, day_index=1, title_zh="候机早餐", title_en="Breakfast",
                    start_time="08:00", end_time="08:30", badge="", meta_zh="", meta_en="")
    page.route(base + "parse", lambda route: route.fulfill(json={"draft": activity}), times=1)
    opener.click()
    dialog.locator("textarea").fill("候机早餐 08:00")
    dialog.get_by_role("button", name="智能解析预览").click()
    single = dialog.get_by_role("button", name="确认写入行程")
    expect(single).to_be_enabled()
    page.route(base + "commit-batch", interrupt, times=1)
    single.click()
    expect(dialog.get_by_role("alert")).to_contain_text("直接重试不会重复添加")
    # A rejected retry is not evidence the very first write failed.
    retry = dialog.get_by_role("button", name="重试写入")
    for status, message in [(429, "请求过于频繁"), (422, "仍无法确认上次的保存结果")]:
        page.route(base + "commit-batch", lambda route: route.fulfill(status=status, json={"detail": "QA"}), times=1)
        with page.expect_response(base + "commit-batch") as failed:
            retry.click()
        assert failed.value.request.post_data_json == lost[-1][0]
        expect(dialog.get_by_role("alert")).to_contain_text(message)
        expect(retry).to_be_enabled()
    with page.expect_response(base + "commit-batch") as pending:
        retry.click()
    response = pending.value
    assert response.ok and lost[-1] == (response.request.post_data_json, response.json()["ids"])
    expect(dialog).to_be_hidden()
    assert [i["id"] for i in state()["trip_items"] if i["project_id"] == pid and i["kind"] == "activity"] == lost[-1][1]
    # Auto recognition and an explicit booking from Today must not bypass the review.
    page.goto(origin + "/#triage")
    expect(page.locator(".today-page")).to_be_visible()
    pasted = "QA303 CTS → NRT 10:00–11:30"
    page.evaluate("""text => {
        const data = new DataTransfer();
        data.setData('text/plain', text);
        window.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data}));
    }""", pasted)
    capture_form = page.locator(".input-capture")
    for explicit in (False, True):
        if explicit:
            page.goto(origin + "/#triage")
            page.locator(".today-heading-actions").get_by_role("button", name="快捷导入").click()
        expect(capture_form.locator("textarea")).to_have_value(pasted)
        capture_form.get_by_role("button", name="核对收录位置").click()
        if explicit:
            capture_form.locator(".input-route").get_by_role("button", name="核对收录位置").click()
            page.get_by_role("option", name="机票 / 酒店").click()
        capture_form.get_by_role("button", name="关联行程").click()
        page.get_by_role("option", name="QA batch").click()
        page.route(base + "parse", lambda route: route.fulfill(json={"draft": dict(drafts[0], badge="QA303")}), times=1)
        capture_form.get_by_role("button", name="核对订单" if explicit else "智能识别并导入").click()
        expect(single).to_be_enabled()
        expect(dialog.locator("textarea")).to_have_value(pasted)
        assert len(bookings()) == 2
        if not explicit:
            dialog.locator(".modal-hd button").click()
            expect(dialog).to_be_hidden()
    single.click()
    expect(dialog).to_be_hidden()
    assert sorted(i["badge"] for i in bookings()) == ["QA101", "QA202", "QA303"]
    page.goto(origin + "/#triage")
    page.locator(".today-heading-actions").get_by_role("button", name="快捷导入").click()
    expect(capture_form.locator("textarea")).to_be_editable()
    expect(capture_form.locator("textarea")).to_have_value("")
    assert not errors, errors
    print(width, "PASS: overnight correction, retries, Today paste, cancel, restore, confirm once", len(lost))


if __name__ == "__main__":
    clean = {k: os.environ[k] for k in ("PATH", "LANG", "HOME", "TMPDIR") if k in os.environ}
    with patch.dict(os.environ, dict(clean, PYTHONDONTWRITEBYTECODE="1", ORBIT_HEARTBEAT_SEC="0"), clear=True):
        origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as pw, closing(_launch_browser(pw)) as browser:
            for width, height in [(390, 844), (1440, 900)]:
                with closing(browser.new_context(viewport={"width": width, "height": height}, has_touch=width == 390,
                             is_mobile=width == 390, service_workers="block", reduced_motion="reduce")) as ctx:
                    verify(ctx, origin, width)
    finally:
        _stop_ephemeral_orbit(process, directory)
