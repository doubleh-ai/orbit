"""Verify entry worksheets with synthetic bookings and an ephemeral Orbit server."""

import argparse
from copy import deepcopy
from datetime import datetime
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser, _start_ephemeral_orbit, _stop_ephemeral_orbit


def booking_templates(state, trip):
    # The demo includes an airport train. Keep server flight eligibility intact
    # when constructing the synthetic arrivals, regardless of itinerary order.
    items = [item for item in state["trip_items"] if item["project_id"] == trip["id"]]
    flight = next(item for item in items if item["kind"] == "transit" and item.get("entry_flight_eligible") is True)
    stay = next(item for item in items if item["kind"] == "stay")
    return flight, stay


def verify(ctx, origin, failures):
    assert ctx.request.post(origin + "/api/auth/demo").ok
    demo = ctx.request.get(origin + "/api/state").json()
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(6000)
    page.add_init_script("""Object.defineProperty(navigator, "clipboard", {
        value: {writeText: async value => {
            if (window.blockClipboard) throw new DOMException("Blocked by fixture", "NotAllowedError");
            window.copiedText = value;
        }}
    });""")
    second_flight = second_hotel = False
    width = page.viewport_size["width"]

    def evidence(label):
        if output := os.environ.get("ORBIT_ACCEPTANCE_DIR"):
            directory = Path(output)
            directory.mkdir(parents=True, exist_ok=True)
            expect(page.locator(".toast")).to_be_hidden()
            page.screenshot(path=directory / f"{width}-{label}.png", animations="disabled")

    def itinerary(route):
        state = deepcopy(demo)
        state["travel_shield"] = None
        trip = next(p for p in state["projects"] if p["domain"] == "trip")
        me = state["user"]["username"]
        trip.update(start_date="2027-01-01", end_date="2027-01-05", timezone="Asia/Tokyo",
                    travelers=[{"username": me, "display_name": "Avery", "role": "self"},
                               {"username": "sample", "display_name": "同行测试", "role": "guest"}])
        flight, hotel = booking_templates(state, trip)
        rows = []
        for index, who in enumerate([me, "sample"]):
            key = 101 + index * 10
            rows.extend([
                dict(flight, id=key, day=1, date="2027-01-01", day_offset=1,
                     start="23:15", end="02:45", badge=["QA812", "QA931"][index],
                     origin_code="PVG", dest_code="KIX", origin_tz="Asia/Shanghai",
                     dest_tz="Asia/Tokyo", travelers=[who]),
                dict(hotel, id=key+1, day=2, date="2027-01-02", end_day=4+index,
                     title={"en": ["SAMPLE KYOTO HOTEL", "SECOND HOTEL"][index], "zh": ["京都示例旅馆", "第二家酒店"][index]},
                     address=["〒600-0000 京都府京都市下京区サンプル町 1-2-3", "大阪府大阪市サンプル町 9-8-7"][index],
                     travelers=[who]),
                dict(flight, id=key+2, day=4+index, date=f"2027-01-0{4+index}", day_offset=0,
                     start="12:00", end="14:00", badge=["QA813", "QA932"][index],
                     origin_code="KIX", dest_code="PVG", origin_tz="Asia/Tokyo",
                     dest_tz="Asia/Shanghai", travelers=[who]),
            ])
        if second_flight:
            rows[1].update(phone="075-000-1234")
            rows.append(dict(rows[0], id=401, badge="QA456", day=3, date="2027-01-03"))
        if second_hotel:
            rows.append(dict(rows[1], id=402, day=4, date="2027-01-04", end_day=5, badge="STAY402",
                             title={"zh": "抵达夜示例住宿", "en": "ARRIVAL NIGHT HOTEL"},
                             address="〒530-0000 大阪府大阪市サンプル町 4-5-6", phone="06-0000-4567"))
        state["trip_items"] = rows
        route.fulfill(json=state)

    page.route("**/api/state*", itinerary)
    page.clock.set_fixed_time(datetime.fromisoformat("2027-01-03T10:00:00+09:00"))
    box = page.locator(".entry-helper")

    def open_sheet():
        page.get_by_role("tab", name="备忘").filter(visible=True).first.click()
        box.get_by_role("button", name="准备资料").click()

    def row(key):
        return box.locator(f'[data-field="{key}"]')

    def value(key):
        return row(key).locator(".jp-entry-value span")

    def edit(key, text):
        value(key).click()
        row(key).locator("input").fill(text)
        row(key).get_by_role("button", name="完成填写").click()

    def choose(selector, name):
        # Scrolling the page dismisses the portal. Scroll into place before opening it.
        selector.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
        page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        selector.click()
        page.get_by_role("option", name=name).first.click()

    def tab(name):
        box.get_by_role("tab", name=name, exact=True).click()

    def copy_trip():
        page.evaluate("window.copiedText = null")
        box.get_by_role("button", name="复制行程资料").click()
        copied = page.evaluate("window.copiedText")
        assert copied, "No itinerary copied"
        return copied

    def blocked_copy(button, expected, label):
        # Denying access must expose exactly the formatted clipboard payload,
        # including the same exclusions as a successful itinerary copy.
        page.evaluate("() => {window.copiedText = null; window.blockClipboard = true}")
        try:
            button.tap() if width < 500 else button.click()
            fallback = page.get_by_role("dialog")
            text = fallback.locator("textarea")
            expect(text).to_have_js_property("readOnly", True)
            expect(text).to_have_value(expected)
            expect(text).to_be_focused()
            expect(text).to_have_js_property("selectionStart", 0)
            expect(text).to_have_js_property("selectionEnd", len(expected))
            assert page.evaluate("window.copiedText") is None
            check_geometry(page, fallback, "button, textarea")
            evidence(f"copy-{label}")
            page.keyboard.press("Escape")
            expect(fallback).to_have_count(0)
        finally:
            page.evaluate("window.blockClipboard = false")

    page.goto(origin + "/#trips")
    open_sheet()
    expect(box.get_by_role("link", name="打开 Visit Japan Web 官方入口")).to_have_attribute("href", "https://www.vjw.digital.go.jp/")
    expect(value("flight")).to_have_text("QA812")
    expect(value("duration")).to_have_text("3")
    expect(value("stay")).to_have_text("SAMPLE KYOTO HOTEL")
    expect(box.locator("[data-field]")).to_have_count(11)
    edit("family", "TESTFAMILY")
    edit("given", "TESTGIVEN")
    edit("birth", "1995-07-08")
    expect(value("birth")).to_have_text("08 / 07 / 1995")
    edit("country", "中国")
    edit("city", "上海")
    expect(value("city")).to_have_text("Shanghai")
    value("purpose").click()
    choose(row("purpose").locator(".select-btn"), "观光")
    expect(value("purpose")).to_have_text("Tourism")
    box.get_by_role("button", name="只看待补").click()
    expect(box.locator("[data-field]")).to_have_count(1)
    edit("phone", "00-0000-0000")
    expect(box.locator("[data-field]")).to_have_count(0)
    box.get_by_role("button", name="显示全部").click()
    tab("日本語")
    expect(value("purpose")).to_have_text("観光")
    expect(value("city")).to_have_text("上海")
    row("purpose").locator(".icon-btn").click()
    expect(page.locator(".toast")).to_have_text("已复制到剪贴板")
    expect(page.locator(".toast")).to_have_css("pointer-events", "none")
    assert page.evaluate("window.copiedText") == "観光"
    tab("核对资料")
    box.get_by_label("护照号码", exact=True).fill("TESTPASSPORT")
    tab("纸卡照抄")
    tab("English")
    copied = copy_trip()
    assert "QA812" in copied and "SAMPLE KYOTO HOTEL" in copied
    for text in ["TEST", "1995", "China", "Shanghai", "QA931", "SECOND HOTEL"]:
        assert text not in copied, copied
    blocked_copy(box.get_by_role("button", name="复制行程资料"), copied, "itinerary")
    assert "TEST" not in page.evaluate("JSON.stringify([localStorage,sessionStorage])")
    tab("网页录入")
    expect(value("postal")).to_have_text("6000000")
    expect(value("arrival")).to_have_text("2027-01-02")
    expect(value("origin")).to_have_text("PVG")
    expect(value("phone")).to_have_text("0000000000")
    phone_copy = row("phone").locator(".icon-btn")
    phone_copy.click()
    phone = page.evaluate("window.copiedText")
    assert phone == "0000000000"
    blocked_copy(phone_copy, phone, "phone")
    edit("stay", "Manual Hotel")
    expect(value("stay")).to_have_text("MANUAL HOTEL")
    expect(value("postal")).to_have_text("6000000")
    original_address = "〒600-0000 京都府京都市下京区サンプル町 1-2-3"
    expect(box.locator(".jp-entry-address")).to_contain_text(original_address)
    tab("纸卡照抄")
    expect(value("address")).to_have_text(original_address)
    tab("网页录入")
    edit("street", "测试街")
    expect(value("street")).to_have_text("点此填写")
    edit("street", "Sample-cho 1-2-3")
    expect(value("street")).to_have_text("SAMPLE-CHO 1-2-3")
    edit("postal", "6000")
    expect(value("postal")).to_have_text("点此填写")
    people = box.get_by_label("选择旅客", exact=True)
    choose(people, "同行测试")
    expect(value("family")).to_have_text("点此填写")
    expect(value("flight")).to_have_text("QA931")
    expect(value("stay")).to_have_text("SECOND HOTEL")
    expect(value("duration")).to_have_text("4")
    choose(people, "Avery")
    expect(value("family")).to_have_text("点此填写")
    expect(value("stay")).to_have_text("Manual Hotel")
    tab("核对资料")
    expect(box.get_by_label("护照号码", exact=True)).to_have_value("")
    box.get_by_role("button", name="恢复行程建议").click()
    tab("纸卡照抄")
    expect(value("stay")).to_have_text("SAMPLE KYOTO HOTEL")
    edit("given", "TESTGIVEN")
    box.get_by_role("button", name="收起", exact=True).click()
    box.get_by_role("button", name="准备资料").click()
    expect(value("given")).to_have_text("点此填写")
    # QA456 lands the morning of checkout. Even a unique reservation is
    # ineligible if it does not cover the night of arrival.
    second_flight = True
    page.reload()
    open_sheet()
    flight = box.get_by_label("选择入境航段")
    for key in ["flight", "stay", "address", "phone"]:
        expect(value(key)).to_have_text("点此填写")
    choose(flight, re.compile("QA812"))
    expect(value("stay")).to_have_text("SAMPLE KYOTO HOTEL")
    expect(value("address")).to_contain_text("600-0000")
    choose(flight, re.compile("QA456"))
    expect(value("flight")).to_have_text("QA456")
    hint = box.get_by_role("status").filter(has_text="不覆盖抵达当晚")
    expect(hint).to_be_visible()
    hint.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
    assert hint.evaluate("""el => {
        const r = el.getBoundingClientRect();
        return r.left >= 0 && r.right <= innerWidth + 1 && r.top >= 0 && r.bottom <= innerHeight
          && el.scrollHeight <= el.clientHeight + 1 && el.scrollWidth <= el.clientWidth + 1;
    }""")
    evidence("night-hint")

    def no_hotel(surface, fields):
        row("stay").evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
        check_geometry(page, box, ".jp-entry-value, .jp-entry-value button")
        values = {key: value(key).inner_text() for key in fields}
        address = box.locator(".jp-entry-address").all_inner_texts()
        evidence(f"checkout-{surface}")
        copied = copy_trip()
        assert "QA456" in copied and "QA812" not in copied
        blocked = ["SAMPLE KYOTO HOTEL", "京都示例旅馆", "6000000", "600-0000", "下京区", "1-2-3",
                   "075-000-1234", "0750001234", "SECOND HOTEL", "9-8-7"]
        observed = (width, surface, values, address, copied)
        print("Checkout", observed, flush=True)
        if any(text != "点此填写" for text in values.values()) or address or any(s in copied for s in blocked):
            failures.append(observed)

    no_hotel("paper", ["stay", "address", "phone"])
    tab("网页录入")
    expect(value("arrival")).to_have_text("2027-01-04")
    no_hotel("web", ["postal", "prefecture", "municipality", "street", "stay", "phone"])

    # Manual fields belong to the traveler and remain available when changing flights.
    tab("纸卡照抄")
    edit("stay", "Typed Inn")
    edit("address", "〒100-0000 Example Square 7")
    edit("phone", "03-0000-9999")
    choose(flight, re.compile("QA812"))
    expect(value("stay")).to_have_text("Typed Inn")
    expect(value("address")).to_have_text("〒100-0000 Example Square 7")
    expect(value("phone")).to_have_text("03-0000-9999")
    tab("网页录入")
    expect(value("postal")).to_have_text("1000000")
    expect(value("phone")).to_have_text("0300009999")
    manual = copy_trip()
    assert "TYPED INN" in manual and "1000000" in manual and "0300009999" in manual
    assert "SAMPLE KYOTO HOTEL" not in manual and "6000000" not in manual
    tab("核对资料")
    box.get_by_role("button", name="恢复行程建议").click()

    # When more than one booking exists the traveler still gets to choose.
    second_hotel = True
    page.reload()
    open_sheet()
    for key in ["flight", "duration", "stay", "address"]:
        expect(value(key)).to_have_text("点此填写")

    choose(box.get_by_label("选择入境航段"), re.compile("QA456"))
    expect(value("flight")).to_have_text("QA456")
    expect(row("flight").get_by_text(re.compile("所选订单.*QA456"))).to_be_visible()
    expect(value("stay")).to_have_text("点此填写")
    stay = box.get_by_label("选择首晚住宿")
    stay.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
    page.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
    stay.click()
    expect(page.get_by_role("option", name=re.compile("京都示例旅馆.*不覆盖抵达当晚"))).to_be_visible()
    page.get_by_role("option", name=re.compile("抵达夜示例住宿.*覆盖抵达当晚")).click()
    expect(value("stay")).to_have_text("ARRIVAL NIGHT HOTEL")
    expect(value("address")).to_contain_text("530-0000")
    expect(row("stay").get_by_text(re.compile("所选订单.*STAY402"))).to_be_visible()
    expect(value("duration")).to_have_text("1")
    tab("网页录入")
    expect(value("postal")).to_have_text("5300000")
    copied = copy_trip()
    assert "ARRIVAL NIGHT HOTEL" in copied and "5300000" in copied
    assert "SAMPLE KYOTO HOTEL" not in copied and "6000000" not in copied
    tab("纸卡照抄")

    # An explicit order can be remembered but must not be used on the wrong night.
    choose(flight, re.compile("QA812"))
    expect(value("flight")).to_have_text("QA812")
    for key in ["stay", "address", "phone"]:
        expect(value(key)).to_have_text("点此填写")
    copied = copy_trip()
    assert "QA812" in copied and "HOTEL" not in copied and "530-0000" not in copied and "600-0000" not in copied
    dialog = page.get_by_role("dialog", name="大字单页预览")
    box.get_by_role("button", name="大字单页预览").click()
    expect(dialog.locator('[data-portable-field="flight"] dd')).to_have_text("QA812")
    for key in ["stay", "address", "phone"]:
        expect(dialog.locator(f'[data-portable-field="{key}"] dd')).to_have_text("待核实")
    dialog.locator('[data-portable-field="address"]').scroll_into_view_if_needed()
    evidence("changed-flight")
    dialog.get_by_role("button", name="关闭预览").click()
    choose(flight, re.compile("QA456"))
    expect(value("stay")).to_have_text("ARRIVAL NIGHT HOTEL")
    expect(value("address")).to_contain_text("530-0000")
    expect(row("stay").get_by_text(re.compile("所选订单.*STAY402"))).to_be_visible()
    edit("family", "TESTFAMILY")
    edit("birth", "1995-07-08")
    box.get_by_role("button", name="大字单页预览").click()
    expect(dialog.locator('[data-portable-field="family"] dd')).to_have_text("已遮挡")
    expect(dialog.get_by_text("TESTFAMILY")).to_have_count(0)
    check_geometry(page, dialog, ".entry-portable-row, .entry-portable-controls button")
    dialog.get_by_role("button", name="显示个人资料").click()
    expect(dialog.get_by_text("TESTFAMILY")).to_be_visible()
    page.emulate_media(media="print")
    expect(dialog.get_by_text("TESTFAMILY")).to_be_hidden()
    expect(dialog.locator('[data-portable-field="family"] .entry-portable-masked')).to_be_visible()
    expect(page.locator("#root")).to_be_hidden()
    pdf = page.pdf(format="A4", margin={"top": "12mm", "bottom": "12mm", "left": "12mm", "right": "12mm"})
    assert len(re.findall(rb"/Type\s*/Page\b", pdf)) == 1, "Expected one printed A4 page"
    page.emulate_media(media="screen")
    dialog.get_by_role("button", name="在此设备保存 7 天").click()
    expect(dialog.get_by_text(re.compile("副本到期"))).to_be_visible()
    saved = page.evaluate("""Object.entries(localStorage)
        .filter(([key]) => key.startsWith("orbit.entry.offline.v1."))
        .map(([, data]) => JSON.parse(data))""")
    assert len(saved) == 1
    assert saved[0]["travel"] == {"flight": "QA456", "arrival": "2027-01-04", "origin": "PVG", "duration": "1"}
    assert saved[0]["expiresAt"] - page.evaluate("Date.now()") == 7 * 24 * 60 * 60 * 1000
    dialog.get_by_role("button", name="关闭预览").click()
    ctx.set_offline(True)
    box.get_by_role("button", name="收起", exact=True).click()
    box.get_by_role("button", name="准备资料").click()
    box.get_by_role("button", name="打开离线副本").click()
    offline = page.get_by_role("dialog", name="打开离线副本")
    expect(offline.get_by_text("QA456")).to_be_visible()
    expect(offline.get_by_text("TESTFAMILY")).to_have_count(0)
    offline.get_by_role("button", name="关闭预览").click()
    ctx.set_offline(False)
    page.evaluate("localStorage.setItem('orbit.device.no-cache', '1')")
    page.reload()
    open_sheet()
    expect(box.get_by_role("button", name="打开离线副本")).to_have_count(0)
    box.get_by_role("button", name="大字单页预览").click()
    expect(dialog.get_by_role("button", name="在此设备保存 7 天")).to_have_count(0)
    expect(dialog.get_by_text("临时设备无法保存或打开离线副本。")).to_be_visible()
    page.evaluate("localStorage.setItem('orbit.device.no-cache', '0')")
    page.clock.set_fixed_time(datetime.fromisoformat("2027-01-10T10:00:01+09:00"))
    page.reload()
    open_sheet()
    expect(box.get_by_role("button", name="打开离线副本")).to_have_count(0)
    assert not page.evaluate("Object.keys(localStorage).some(key => key.startsWith('orbit.entry.offline.v1.'))")
    assert not errors, errors


def check_geometry(page, container, selectors):
    box = container.bounding_box()
    assert box
    window_width = page.evaluate("window.innerWidth")
    for control in container.locator(selectors).all():
        bounds = control.bounding_box()
        if bounds:
            assert bounds["x"] >= max(0, box["x"]) - 1, bounds
            assert bounds["x"] + bounds["width"] <= min(window_width, box["x"] + box["width"]) + 1, bounds


def verify_destination(ctx, origin, destination, language, theme, split):
    assert ctx.request.post(origin + "/api/auth/demo").ok
    me = ctx.request.get(origin + "/api/me").json()
    me["user"].update(locale=language, theme=theme)
    state = ctx.request.get(origin + "/api/state").json()
    state["user"].update(locale=language, theme=theme)
    code, place, timezone = {
        "th": ("BKK", {"zh": "曼谷", "en": "Bangkok"}, "Asia/Bangkok"),
        "sg": ("SIN", {"zh": "新加坡", "en": "Singapore"}, "Asia/Singapore"),
    }[destination]
    trip = next(p for p in state["projects"] if p["domain"] == "trip")
    state["projects"] = [trip]
    state["travel_shield"] = None
    trip.update(start_date="2027-01-01", end_date="2027-01-06", timezone=timezone, destination=place)
    base, hotel = booking_templates(state, trip)
    state["trip_items"] = [dict(base, id=501, project_id=trip["id"], date="2027-01-02", day=2, day_offset=1,
                                start="23:55", end="03:45", badge="QA842", origin_code="PVG", dest_code=code,
                                origin_tz="Asia/Shanghai", dest_tz=timezone, travelers=[])]
    state["trip_items"].append(dict(state["trip_items"][0], id=502, badge="QA843",
                                    dest_code="PNH" if destination == "th" else "KUL"))
    state["trip_items"].append(dict(hotel, id=503, project_id=trip["id"], date="2027-01-03", day=3, end_day=4,
                                    travelers=[], badge="STAY503", address="12 Arrival Street",
                                    title={"zh": "首晚示例酒店", "en": "First Night Hotel"}))
    page = ctx.new_page()
    page.set_default_timeout(6000)
    errors = []
    outbound = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: outbound.append(request.url) if request.method == "POST" else None)
    page.route("**/api/me", lambda route: route.fulfill(json=me))
    page.route("**/api/state*", lambda route: route.fulfill(json=state))
    # At this instant it is January 1 in Bangkok and January 2 in Singapore.
    page.clock.set_fixed_time(datetime.fromisoformat("2027-01-01T16:10:00+00:00"))
    page.goto(origin + "/#trips")
    box = page.locator(".entry-helper")

    def open_sheet():
        expect(page.locator("html")).to_have_attribute("lang", "zh-CN" if language == "zh" else "en")
        if theme == "dark":
            expect(page.locator("html")).to_have_class(re.compile(r"\bdark\b"))
        page.get_by_role("tab", name=re.compile("备忘" if language == "zh" else "Memo")).filter(visible=True).first.click()
        box.get_by_role("button", name="准备资料" if language == "zh" else "Prepare", exact=True).click()

    open_sheet()
    if split:
        page.locator(".companion-perch .perch-stage").filter(visible=True).first.click()
        expect(page.locator(".app")).to_have_attribute("data-dock", "split")
    sheet = box.locator(f'[data-entry-destination="{destination}"]')
    expect(sheet).to_be_visible()
    expect(sheet.locator(".entry-template")).to_contain_text("2026-12-14")
    expect(sheet.locator(".entry-template")).to_contain_text("2027-03-14")
    expect(sheet.locator(".entry-links a").first).to_have_attribute("href", {
        "th": "https://tdac.immigration.go.th/arrival-card/#/home",
        "sg": "https://eservices.ica.gov.sg/sgarrivalcard/",
    }[destination])
    expected = ["entryTdacPassport", "entryTdacTrip", "entryTdacStay", "entryTdacHealth", "entryTdacReview"] if destination == "th" else [
        "entrySgacProfile", "entrySgacPersonal", "entrySgacTrip", "entrySgacHealth", "entrySgacReview",
    ]
    sections = sheet.locator("[data-entry-section]").evaluate_all("nodes => nodes.map(node => node.dataset.entrySection)")
    assert sections == expected
    expect(sheet.get_by_role("heading", level=3)).to_contain_text("TDAC" if destination == "th" else "SG Arrival Card" if language == "en" else "新加坡")
    date = sheet.get_by_label("预计入境日期" if language == "zh" else "Arrival date", exact=True)
    address = sheet.get_by_label("住宿地址" if language == "zh" else "Accommodation address", exact=True)
    copy_address = sheet.get_by_role("button", name="复制 住宿地址" if language == "zh" else "Copy Accommodation address", exact=True)
    stay = sheet.get_by_label("住宿名称" if language == "zh" else "Accommodation", exact=True)
    expect(date).to_have_value("2027-01-03")
    expect(address).to_have_value("12 Arrival Street")
    expect(copy_address).to_be_enabled()
    if destination == "sg":
        expect(stay).to_have_value("首晚示例酒店" if language == "zh" else "First Night Hotel")
    expect(sheet.locator(".entry-window")).to_contain_text("2027-01-01")
    date.fill("2027-01-04")
    expect(address).to_have_value("")
    expect(copy_address).to_be_disabled()
    if destination == "sg":
        expect(stay).to_have_value("")
    expect(sheet.locator(".entry-window")).to_contain_text("2027-01-02")
    expect(sheet.locator("[data-entry-window]")).to_have_attribute("data-entry-window", "early" if destination == "th" else "open")
    date.fill("2026-12-31")
    expect(address).to_have_value("")
    expect(sheet.locator("[data-entry-window]")).to_have_attribute("data-entry-window", "past")
    date.fill("")
    expect(address).to_have_value("")
    expect(copy_address).to_be_disabled()
    expect(sheet.locator("[data-entry-window]")).to_have_attribute("data-entry-window", "unknown")
    date.fill("2027-01-03")
    expect(address).to_have_value("12 Arrival Street")
    address.fill("75 Manual Avenue")
    date.fill("2027-01-04")
    expect(address).to_have_value("75 Manual Avenue")
    date.fill("")
    expect(address).to_have_value("75 Manual Avenue")
    expect(copy_address).to_be_enabled()
    name = sheet.get_by_label("护照姓名" if language == "zh" else "Name on passport", exact=True)
    name.fill("TEST IDENTITY")
    assert "TEST IDENTITY" not in page.evaluate("JSON.stringify([localStorage, sessionStorage])")
    assert not any(url.startswith(("https://tdac.immigration.go.th", "https://eservices.ica.gov.sg")) for url in outbound)
    check_geometry(page, sheet, "input, .entry-field-row button, .entry-links a")
    page.clock.set_fixed_time(datetime.fromisoformat("2027-03-14T00:05:00+08:00") if destination == "sg" else
                              datetime.fromisoformat("2027-03-14T00:05:00+07:00"))
    page.reload()
    open_sheet()
    expect(sheet.locator('[role="status"]')).to_be_visible()
    expect(date).to_have_value("")
    expect(address).to_have_value("")
    expect(name).to_have_value("")
    expect(sheet.locator("[data-entry-window]")).to_have_count(0)
    assert not errors, errors


def serve_isolated_frontend(ctx, origin, directory):
    def fulfill(route):
        path = urlsplit(route.request.url).path
        if path.startswith("/api/"):
            return route.fallback()
        source = directory / ("index.html" if path == "/" else path.lstrip("/"))
        if directory in source.resolve().parents and source.is_file():
            return route.fulfill(path=source)
        route.fallback()

    ctx.route(origin + "/**", fulfill)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, help="Use an isolated Vite output directory instead of the normal build")
    parser.add_argument("--matrix", action="store_true", help="Run Southeast Asia checks across all viewport, language and theme combinations")
    args = parser.parse_args()
    origin, process, directory = _start_ephemeral_orbit()
    try:
        with sync_playwright() as playwright:
            browser = _launch_browser(playwright)

            def new_context(width, height, language):
                context = browser.new_context(viewport={"width": width, "height": height},
                                              locale="zh-CN" if language == "zh" else "en-GB",
                                              is_mobile=width < 500, has_touch=width < 500, service_workers="block")
                if args.frontend:
                    serve_isolated_frontend(context, origin, args.frontend.resolve())
                return context

            sizes = [(1440, 900), (1120, 860), (430, 860), (390, 844)]
            failures = []
            for width, height in sizes:
                with new_context(width, height, "zh") as context:
                    before = len(failures)
                    verify(context, origin, failures)
                    print(f"{width}x{height} Japan worksheet", "OK" if len(failures) == before else "FAILED", flush=True)
            assert not failures, failures
            configurations = [(w, h, lang, theme) for w, h in sizes for lang in ("zh", "en") for theme in ("light", "dark")] if args.matrix else [
                (1440, 900, "zh", "light"), (390, 844, "en", "dark"),
            ]
            for width, height, language, theme in configurations:
                for destination in ("th", "sg"):
                    with new_context(width, height, language) as context:
                        verify_destination(context, origin, destination, language, theme, width == 1120)
                        print(f"{width}x{height} {language} {theme} {destination.upper()} worksheet OK", flush=True)
            browser.close()
    finally:
        _stop_ephemeral_orbit(process, directory)
