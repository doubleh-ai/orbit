"""Exercise two isolated trip members in Chrome, including switches during delayed saves.

ORBIT_ACCEPTANCE_DIST selects the test bundle. ORBIT_ACCEPTANCE_DIR enables evidence.
ORBIT_OBSERVE_TRIP_ACCESS=1 records the baseline on bundles without write receipts.
"""

from base64 import b64decode
from contextlib import closing
from datetime import date, timedelta
import json
import os
import sqlite3
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aZXsAAAAASUVORK5CYII="


def check_map(stage, style, titles, check):
    expect(stage).to_have_attribute("data-style", style)
    expect(stage.locator(".map-pin")).to_have_count(len(titles))
    # Measure the transformed text in CSS pixels, not its nominal SVG font-size.
    metrics = stage.evaluate("""async stage => {
        await document.fonts.ready;
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        const frame = stage.getBoundingClientRect();
        const x = frame.left + stage.clientLeft, y = frame.top + stage.clientTop;
        const right = x + stage.clientWidth, bottom = y + stage.clientHeight;
        const edges = el => {
            const r = el.getBoundingClientRect();
            return [x-r.left, y-r.top, r.right-right, r.bottom-bottom];
        };
        const layers = [".map-layer-underlay", ".map-layer-overlay", ".map-ocean"];
        const fit = Math.max(...layers.flatMap(sel => edges(stage.querySelector(sel))).map(Math.abs));
        const pins = Array.from(stage.querySelectorAll(".map-pin"));
        const labels = pins.map(pin => pin.querySelector("text:last-of-type"));
        const minFont = Math.min(...labels.map(label => {
            const m = label.getScreenCTM();
            return parseFloat(getComputedStyle(label).fontSize) * Math.hypot(m.c, m.d);
        }));
        const overflow = Math.max(0, ...pins.flatMap(pin =>
            Array.from(pin.querySelectorAll("text"), edges).flat()));
        // Independently locate each point in its Web Mercator tile. The local
        // placeholder images keep the real tile coordinates and CSS layout.
        const tiles = Array.from(stage.querySelectorAll(".map-tile-img:not(.map-tile-ref)"));
        const offsets = tiles.length ? pins.map(pin => {
            const z = Number(tiles[0].src.split("/").at(-3));
            const lon = Number(pin.dataset.lon), rad = Number(pin.dataset.lat) * Math.PI / 180;
            const tx = (lon + 180) / 360 * 2**z;
            const ty = (1 - Math.asinh(Math.tan(rad)) / Math.PI) / 2 * 2**z;
            const tile = tiles.find(t => t.src.endsWith("/" + Math.floor(tx) + "/" + Math.floor(ty)));
            if (!tile) return null;
            const r = tile.getBoundingClientRect();
            const center = pin.querySelector("circle").getBoundingClientRect();
            return Math.hypot(r.left + r.width * (tx % 1) - center.left - center.width/2,
                              r.top + r.height * (ty % 1) - center.top - center.height/2);
        }) : [];
        return {fit, minFont, overflow, offsets, titles: labels.map(label => label.textContent)};
    }""")
    check(metrics["fit"] <= 1 and metrics["overflow"] <= 0.5 and metrics["minFont"] >= 10.99
          and metrics["titles"] == titles,
          f"{style} map fits, titles ≥11px, no clipping {metrics}")
    if style == "real":
        offsets = metrics["offsets"]
        check(len(offsets) == len(titles) and all(d is not None and d < 1.5 for d in offsets),
              f"real map markers match tile coordinates within 1.5px {offsets}")
    else:
        expect(stage.locator(".map-tile-layer")).to_have_count(0)


def exercise(reader, writer, origin, width, database):
    mobile = width < 500
    username = f"visitor{width}"
    lang = "zh" if mobile else "en"
    owner = register(writer, origin, f"host{width}", lang)
    client = register(reader, origin, username, lang)
    client("me/preferences", "PATCH", skin="minimal" if mobile else "companion", theme="light" if mobile else "dark")
    state = client("state")
    trip_day = date.fromisoformat(state["today"]) + timedelta(days=4)
    shared, personal = ("同行", "自游") if mobile else ("Shared", "Solo")
    old_title = "海岸预约" if mobile else "Coastal booking"
    owned_title = "浅草集合" if mobile else "Asakusa meet-up"
    last_title = "涩谷午餐" if mobile else "Shibuya lunch"
    fifth_title = "清水寺" if mobile else "Kiyomizu"

    def trip(api, name, title, last, days):
        end = trip_day + timedelta(days=days - 1)
        pid = api("projects", "POST", name=name, domain="trip", start_date=trip_day.isoformat(),
                  end_date=end.isoformat())["id"]
        path = f"trips/{pid}/items"
        return (pid, api(path, "POST", title=title, kind="activity", day_index=1)["id"],
                api(path, "POST", title=last, kind="activity", day_index=days)["id"])

    first, item, fifth = trip(owner, shared, old_title, fifth_title, 5)
    members = f"projects/{first}/members"
    owner(members, "POST", username=username, role="editor")
    owner(f"trips/{first}/memo", "PUT", body_md="West pier")
    second, day_one, day_two = trip(client, personal, owned_title, last_title, 2)

    # A real local file, referenced by a synthetic archived message. No model,
    # tile provider or external file service is needed for this journey.
    doc = client(f"trips/{first}/documents", "POST", filename="Pier.png", mime_type="image/png",
                 auto_parse=False, visibility="private", data_url="data:image/png;base64," + PNG)["document"]
    with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db, db:
        db.execute("""INSERT INTO agent_messages
            (user_id,project_id,mode,sender_kind,speaker_slug,content_zh,content_en,meta_json,created_at)
            VALUES(?,?,'router','agent','navi','票据已归档','Ticket archived',?,unixepoch())""",
                   (state["user"]["id"], first, json.dumps({"archived_trip_docs": [doc]})))

    page = reader.new_page()
    page.add_init_script("localStorage.setItem('orbit.map_style','vector')")
    page.set_default_timeout(5500)
    failures, errors, writes = [], [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda r: writes.append((r.method, urlsplit(r.url).path))
            if r.method != "GET" and "/api/trips/" in r.url and not r.url.endswith("/receipt") else None)
    page.goto(origin + "/#trips")
    heading = page.locator(".trip-journey-title h2")
    packing = page.locator(".trip-packing-add-row input[name=title]")
    activity = page.locator(".trips-stage form.form-row.compact input[name=title]").first
    time = page.locator(".trips-stage form.form-row.compact input[name=time]").first
    submit = page.locator(".trip-packing-add-row > button").last
    endpoint = origin + f"/api/trips/{first}/items"
    observe = bool(os.getenv("ORBIT_OBSERVE_TRIP_ACCESS"))

    def press(button):
        button.tap() if mobile else button.click()

    def switch(name, title=None):
        press(page.locator(f'.trip-toolbar .entity-pill[title="{name}"]'))
        expect(heading).to_have_text(name)
        if title:
            expect(page.locator(".day-row-main").filter(has_text=title)).to_be_visible()

    def capture(tag):
        if directory := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(directory).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(directory) / f"{width}-{tag}.png", animations="disabled")

    def check(passed, message):
        print(width, "PASS" if passed else "FAIL", message, flush=True)
        if not passed:
            failures.append(message)

    switch(shared, old_title)
    # A day that only exists in the first trip must not empty a shorter map.
    press(page.get_by_role("tab", name="动线地图" if mobile else "Route Map"))
    filters = page.locator(".map-filter-groups .chips").last
    all_days = filters.get_by_role("button", name="全部天数" if mobile else "All days")
    fifth_button = filters.get_by_role("button", name="第 5 天" if mobile else "Day 5")
    stops = page.locator("[data-route-item-id]")
    press(fifth_button)
    expect(fifth_button).to_have_attribute("data-on", "true")
    expect(stops).to_have_count(1)
    expect(stops).to_have_attribute("data-route-item-id", str(fifth))
    expect(stops).to_contain_text(fifth_title)
    switch(personal)
    expect(filters.locator("button")).to_have_count(3)
    expect(fifth_button).to_have_count(0)
    filters.scroll_into_view_if_needed()
    capture("short-map")
    check(all_days.get_attribute("data-on") == "true", "day 5 → two-day map resets to all days")
    check(stops.locator("strong").all_text_contents() == [owned_title, last_title]
          and stops.evaluate_all("rows=>rows.map(r=>Number(r.dataset.routeItemId))") == [day_one, day_two],
          "short map contains only its day 1 and day 2 stops")
    if not observe:
        for i in range(2):
            expect(stops.nth(i)).to_be_visible()
            expect(stops.nth(i)).to_have_attribute("data-located", "true")
        stops.last.scroll_into_view_if_needed()
        capture("short-stops")
        stage = page.locator(".route-canvas-stage")
        titles = [owned_title, last_title]
        check_map(stage, "vector", titles, check)
        page.route(origin + "/api/maps/tiles/**", lambda route: route.fulfill(
            status=200, content_type="image/png", body=b64decode(PNG)))
        press(page.get_by_role("button", name="实景地图" if mobile else "Live Map"))
        expect(stage.locator(".map-tile-img").first).to_be_visible()
        check_map(stage, "real", titles, check)
        stage.scroll_into_view_if_needed()
        capture("short-real")
        press(page.get_by_role("button", name="矢量简图" if mobile else "Schematic"))
        check_map(stage, "vector", titles, check)

    # Open the other trip's document vault from the actual Navi result pill.
    press(page.locator(".perch-stage:visible").first)
    press(page.locator(".chat-stub-pill").filter(has_text="Pier.png"))
    expect(heading).to_have_text(shared)
    expect(page.locator(".trips-stage")).to_have_attribute("data-subtab", "vault")
    card = page.locator(".trip-doc-card").filter(has_text="Pier")
    expect(card).to_be_visible()
    expect(card.locator("a[download]")).to_have_attribute("href", doc["file_url"] + "?download=1")
    card.scroll_into_view_if_needed()
    capture("other-vault")
    print(width, "PASS Navi archived file opens the other trip's correct vault", flush=True)
    close = page.locator(".dock-close-btn:visible")
    if close.count():
        press(close.first)
    press(page.get_by_role("tab", name="行程与雷达" if mobile else "Overview & Radar"))
    # Failed writes must preserve the typed contents. The real receipt
    # endpoint will not find anything because the write never reached Orbit.
    packing.fill("Umbrella")
    page.route(endpoint, lambda route: route.fulfill(status=503, json={}), times=1)
    with page.expect_response(endpoint if observe else endpoint + "/receipt"):
        press(submit)
    expect(submit).to_be_enabled()
    capture("failure")
    check(packing.input_value() == "Umbrella", "503 preserves unsaved packing item")

    packing.fill("Ferry passes")
    activity.fill("Evening ferry")
    time.fill("18:15")
    switch(personal, owned_title)
    packing.scroll_into_view_if_needed()
    capture("switch")
    check(not packing.input_value(), "packing draft isolated on manual switch")
    check(not activity.input_value() and not time.input_value(), "activity and time isolated on manual switch")
    if observe and packing.input_value() == "Ferry passes":
        with page.expect_response(origin + f"/api/trips/{second}/items") as response:
            press(submit)
        assert response.value.ok
        expect(packing).to_have_value("")
    check(not any(e["project_id"] == second and e["title"][lang] == "Ferry passes"
                  for e in client("state")["trip_items"]), "no old packing item saved to unrelated trip")

    # Deliver a successful write from A only after a fresh draft is being typed in B.
    switch(shared, old_title)
    check(packing.input_value() == "Ferry passes" and activity.input_value() == "Evening ferry"
          and time.input_value() == "18:15", "switching back restores the original draft and time")
    packing.fill("Shared tickets")
    held = []
    page.route(endpoint, lambda route: held.append(route), times=1)
    with page.expect_request(endpoint):
        press(submit)
    switch(personal, owned_title)
    packing.fill("North gate map")
    with page.expect_response(lambda res: urlsplit(res.url).path == "/api/state"), page.expect_response(endpoint):
        request = held.pop()
        reply = request.fetch()
        assert reply.ok
        request.fulfill(response=reply)
    page.wait_for_timeout(200)
    expect(heading).to_have_text(personal)
    capture("late-save")
    check(packing.input_value() == "North gate map", "late save from A leaves B draft untouched")
    saved = [e["project_id"] for e in client("state")["trip_items"] if e["title"][lang] == "Shared tickets"]
    check(saved == [first], "delayed write saved once and only to original trip")

    switch(shared, old_title)
    # Lose a committed response and let the read-only lookup recover it.
    def recover(path, button):
        committed = []

        def drop_saved(route):
            response = route.fetch()
            assert response.status == 201
            saved = response.json()
            committed.append(saved["todo"]["id"] if "todo" in saved else saved["id"])
            route.abort("connectionreset")

        page.route(path, drop_saved, times=1)
        start = len(writes)
        if observe:
            with page.expect_event("requestfailed", predicate=lambda r: r.url == path):
                press(button)
        else:
            with page.expect_response(path + "/receipt") as receipt:
                press(button)
            assert receipt.value.ok and receipt.value.json()["id"] == committed[0]
            assert writes[start:] == [("POST", urlsplit(path).path)]
            print(width, "PASS lost 201 recovered via receipt", path.rsplit("/", 1)[-1], flush=True)

    activity.fill("Lighthouse")
    time.fill("09:50")
    recover(endpoint, activity.locator("..").locator("button").last)
    expect(activity).to_have_value("")
    recorded = [e for e in client("state")["trip_items"] if e["title"][lang] == "Lighthouse"]
    check(len(recorded) == 1 and recorded[0]["project_id"] == first and recorded[0]["start"] == "09:50",
          "lost activity response saved to original trip exactly once")

    memo_tab = page.get_by_role("tab", name="待办与备忘" if mobile else "Todos & Memo")
    press(memo_tab)
    todo = page.locator(".trip-todo-form")
    todo_title = todo.locator("input").first
    todo_title.fill("Museum entry")
    todo.locator("input").last.fill("Alex")
    pad = page.locator(".trip-memo-pad")
    memo = page.locator(".trip-memo-area")
    expect(pad).to_contain_text("West pier")
    press(page.get_by_role("button", name="编辑备忘录" if mobile else "Edit memo"))
    memo.fill("Unsent local memo")
    switch(personal)
    expect(pad).to_be_visible()
    check(not todo_title.input_value() and not todo.locator("input").last.input_value(),
          "switching trips isolates to-do inputs")
    check(not memo.count() and "West pier" not in pad.inner_text(), "memo stays on the original trip")
    owner(f"trips/{first}/memo", "PUT", body_md="East pier")
    switch(shared)
    if observe:
        expect(pad).to_contain_text("East pier")
    else:
        expect(memo).to_have_value("Unsent local memo")
        expect(page.locator(".trip-todos-memo-grid [role=alert]").filter(has_text="East pier")).to_be_visible()
        expect(page.get_by_role("button", name="保存备忘录" if mobile else "Save memo")).to_be_disabled()
        memo.scroll_into_view_if_needed()
    capture("memo-conflict")
    check(bool(memo.count()) and memo.input_value() == "Unsent local memo",
          "switching back preserves unsaved memo against a remote change")
    check(todo_title.input_value() == "Museum entry" and todo.locator("input").last.input_value() == "Alex",
          "switching back restores to-do and assignee")
    todo_title.fill("Museum entry")
    todo.locator("input").last.fill("Alex")
    recover(origin + f"/api/trips/{first}/todos", todo.locator("button[type=submit]"))
    if not observe:
        expect(todo_title).to_have_value("")
        expect(page.locator(".trip-todo-title").filter(has_text="Museum entry")).to_have_count(1)
    check(sum(t["title"] == "Museum entry" for t in client(f"trips/{first}/hub")["todos"]) == 1,
          "lost to-do response did not duplicate the record")
    press(page.get_by_role("tab", name="行程与雷达" if mobile else "Overview & Radar"))
    # Revoke access while the editor has unsent contents.
    packing.fill("Shared draft")
    activity.fill("Daytrip draft")
    edit = page.locator(f'[data-trip-item-id="{item}"] .day-item-acts button:not(.trip-del-btn)')
    press(edit)
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    capture("open")
    count = len(writes)
    owner(f"{members}/{username}", "DELETE")
    expect(page.locator(f'.entity-pill[title="{shared}"]')).to_have_count(0, timeout=10000)
    gate = page.locator(".missing-scope [role=status]")
    check(gate.is_visible() and not page.locator(".trips-stage").count(), "requires explicit selection after revocation")
    capture("revoked")
    check(not dialog.count(), "revocation closes old editor")
    values = page.locator("input,textarea").evaluate_all("els=>els.map(el=>el.value)")
    check(old_title not in values and old_title not in page.locator("body").inner_text(), "revocation hides old booking")
    check(not {"Shared draft", "Daytrip draft", "Unsent local memo"}.intersection(values),
          "revocation clears former trip inputs")
    check(len(writes) == count, "revocation causes no implicit write")
    assert reader.request.get(origin + f"/api/trips/{first}/hub").status == 404
    if not observe:
        press(page.locator(f'.missing-scope .entity-pill[title="{personal}"]'))
        expect(heading).to_have_text(personal)
        expect(packing).to_have_value("North gate map")
        expect(activity).to_have_value("")
        capture("reselected")
        owner(members, "POST", username=username, role="editor")
        expect(page.locator(f'.trip-toolbar .entity-pill[title="{shared}"]')).to_be_visible(timeout=10000)
        switch(shared, old_title)
        expect(packing).to_have_value("")
        expect(activity).to_have_value("")
        press(memo_tab)
        expect(pad).to_contain_text("East pier")
        expect(memo).to_have_count(0)
        print(width, "PASS re-selected personal draft, no stale inputs after re-invite", flush=True)
    assert not errors, errors
    return failures


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw, closing(
            pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for width, height in ((1440, 900), (390, 844)):
            with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                         has_touch=width < 500, service_workers="block", reduced_motion="reduce")) as reader, closing(
                         browser.new_context()) as writer:
                reader.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/")
                             and "/api/maps/" not in r.request.url and not r.request.url.endswith("/radar") else r.abort())
                failures.extend(exercise(reader, writer, origin, width, Path(tmp) / "db/orbit.db"))
    if not os.getenv("ORBIT_OBSERVE_TRIP_ACCESS"):
        assert not failures, failures
