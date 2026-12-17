"""Check overnight leg labels and race another editor against both watch forms.

Run in installed Chrome with an existing build. ORBIT_ACCEPTANCE_DIST selects a
build, ORBIT_ACCEPTANCE_BUNDLE verifies its entry filename, ORBIT_ACCEPTANCE_DIR
keeps evidence. All accounts and writes are local to ephemeral Orbit servers.
"""

import argparse
from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_notice_devices import isolated
from verify_workspace_sync import ROOT


HOME, DEST = "Asia/Shanghai", "Asia/Tokyo"


def exercise(ctx, peer, base, db, width, lang, theme, folder, report):
    mobile, zh = width < 500, lang == "zh"
    owner = register(ctx, base, "passenger", lang)
    editor = register(peer, base, "travelmate", lang)
    owner("me/preferences", "PATCH", home_timezone=HOME, theme=theme)
    day = date.fromisoformat(owner("state")["today"])
    first, second, third = [(day + timedelta(days=n)).isoformat() for n in (3, 4, 5)]
    pid = owner("projects", "POST", name="Tokyo", domain="trip", timezone=DEST,
                start_date=first, end_date=third)["id"]
    with db:
        db.execute("INSERT INTO project_members VALUES(?,?,?,1)", (pid, editor("state")["user"]["id"], "editor"))
    trip = f"trips/{pid}"
    watches = trip + "/watches"
    path = "/api/" + watches
    flight = owner(trip + "/items", "POST", kind="transit", title="PVG → HND", badge="ZX101",
                   date=first, start_time="23:30", end_time="03:05", origin_tz=HOME, dest_tz=DEST, day_offset=1)["id"]
    # The dates must distinguish two otherwise identical onward services.
    shuttle = "机场接驳巴士" if zh else "Airport shuttle bus"
    bus, later = [owner(trip + "/items", "POST", kind="transit", title=shuttle, badge="BUS",
                        date=d, start_time="05:00", end_time="06:00", origin_tz=DEST, dest_tz=DEST)["id"]
                  for d in (second, third)]

    def items():
        return {r["id"]: r for r in owner("state")["trip_items"] if r["project_id"] == pid}

    def saved():
        return db.execute("SELECT * FROM trip_watches WHERE project_id=? ORDER BY id", (pid,)).fetchall()

    selected = items()
    assert selected[flight]["day_offset"] == 1 and selected[flight]["date"] == first
    requests, responses, errors, held, entries = [], [], [], [], []
    report.update(requests=requests, responses=responses, errors=errors, dates=[first, second, third],
                  labels=[], entries=entries, warnings=[], passed=False)
    page = ctx.new_page()
    page.set_default_timeout(9000)

    def local(route):
        req = route.request
        route_path = urlsplit(req.url).path
        if not req.url.startswith(base + "/"):
            errors.append("blocked outbound request")
            return route.abort()
        if route_path.endswith("/radar"):
            return route.fulfill(json={"weather": [], "alerts": [], "timezone": DEST,
                                       "city": {"zh": "东京", "en": "Tokyo"}, "weather_source": "estimate"})
        if req.method not in ("GET", "HEAD"):
            if not route_path.startswith(path) or req.method not in ("POST", "PATCH"):
                errors.append([req.method, route_path])
                return route.abort()
            requests.append(dict(method=req.method, path=route_path, body=req.post_data_json))
            if len(requests) in (1, 3):
                held.append(route)
                return
        route.continue_()

    def response(res):
        url = urlsplit(res.url).path
        method = res.request.method
        if url.startswith("/assets/index-") and url.endswith(".js"):
            entries.append(url.split("/")[-1])
        if url.startswith(path) or url == "/api/state":
            responses.append([method, url, res.status])
        if res.status >= 400 and not (url.startswith(path) and res.status == 409 and method in ("POST", "PATCH")):
            errors.append([method, url, res.status])

    def console(msg):
        if msg.type == "error" and not (urlsplit(msg.location.get("url", "")).path.startswith(path)
                                         and "409" in msg.text):
            errors.append(msg.text)

    ctx.route("**/*", local)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("response", response)
    page.on("console", console)
    panel = page.locator(".trip-watch")
    form = panel.locator(".trip-watch-form")
    choices = form.locator(".select-btn[data-wrap-labels]")
    submit = form.locator("button[type=submit]")
    warning = panel.get_by_role("alert")
    settings = panel.get_by_role("button", name="跟踪设置" if zh else "Watch settings", exact=True)

    def press(target):
        target.tap() if mobile else target.click()

    def capture(name, target):
        expect(target).to_be_visible()
        target.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        expect(target).to_be_in_viewport(ratio=.9)
        box = target.bounding_box()
        assert box and box["x"] >= -1 and box["x"] + box["width"] <= width + 1, (name, box)
        assert target.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), name
        if folder:
            page.screenshot(path=folder / (name + ".png"), animations="disabled")

    def full_label(node, expected):
        expect(node).to_have_text(expected)
        assert node.evaluate("""el => {
            const b = el.getBoundingClientRect();
            return el.scrollWidth <= el.clientWidth+1 && el.scrollHeight <= el.clientHeight+1 &&
              b.left >= -1 && b.right <= innerWidth+1;
        }"""), expected

    def pick(button, badge, date_label, clock, title, stage):
        expected = " · ".join([badge, date_label, clock, DEST, title])
        button.evaluate("el => el.scrollIntoView({block:'center',behavior:'instant'})")
        press(button)
        option = page.get_by_role("option").filter(has_text=expected)
        full_label(option.locator("span").first, expected)
        if badge == "BUS":
            candidates = page.get_by_role("option").filter(has_text=shuttle)
            expect(candidates).to_have_count(2)
            for day_label in (second, third):
                expect(candidates.filter(has_text=day_label)).to_have_count(1)
        capture(stage, option)
        report["labels"].append(option.inner_text())
        press(option)
        full_label(button.locator(".select-label"), expected)

    def new_watch(end, stage):
        expect(choices).to_have_count(2)
        expect(choices.first).to_contain_text("选择交通段" if zh else "Choose a leg")
        expect(choices.last).to_be_disabled()
        expect(submit).to_be_disabled()
        pick(choices.first, "ZX101", second, end, "PVG → HND", stage + "-arrival")
        pick(choices.last, "BUS", second, "05:00", shuttle, stage + "-connection")
        expect(submit).to_be_enabled()
        capture(stage + "-review", form)

    def change_connection(start, stage):
        press(settings)
        expect(choices).to_have_count(1)
        full_label(choices.first.locator(".select-label"), " · ".join(["BUS", second, "05:00", DEST, shuttle]))
        pick(choices.first, "BUS", third, start, shuttle, stage + "-connection")
        form.locator("input[name=buffer]").fill("65")
        capture(stage + "-review", form)

    def confirm(method, endpoint, target, *, peer_change=None):
        expected = items()
        count = len(requests)
        before = saved()
        url = base + endpoint
        with page.expect_request(lambda req: req.url == url and req.method == method):
            press(submit)
        if peer_change:
            expect(submit).to_be_disabled()
        else:
            expect(form).to_be_hidden()
        assert len(requests) == count + 1
        body = requests[-1]["body"]
        assert body["arrival_item_version"] == expected[flight]["version"]
        assert body["connection_item_id"] == target and body["connection_item_version"] == expected[target]["version"]
        if method == "POST":
            assert body["arrival_item_id"] == flight
        else:
            assert body["version"] == current["version"] and body["buffer_min"] == 65
        if not peer_change:
            expect(warning).to_have_count(0)
            expect(settings).to_be_enabled()
            return

        # The browser's original request is held, never mocked. The other member
        # commits to Orbit first. Only then forward the exact bytes to the server.
        edited, edit = peer_change
        assert len(held) == 1 and saved() == before
        changed = editor(f"trips/items/{edited}", "PATCH", base_version=expected[edited]["version"], **edit)
        assert changed["version"] != expected[edited]["version"]
        before_release = saved()
        assert before_release == before
        with page.expect_response(lambda res: res.url == url and res.request.method == method) as result:
            held.pop().continue_()
        assert result.value.status == 409 and result.value.json() == {"detail": "watch_stale"}
        expect(warning).to_contain_text("请核对最新内容" if zh else "Review the current details")
        if method == "POST":
            expect(choices.first).to_be_enabled()
            expect(submit).to_be_disabled()
        else:
            expect(form).to_have_count(0)
            expect(settings).to_be_enabled()
        visible = warning.evaluate("""el => {
            const b = el.getBoundingClientRect();
            return el.contains(document.elementFromPoint(b.x+b.width/2, b.y+b.height/2));
        }""")
        report["warnings"].append(dict(method=method, text=warning.inner_text(), visible_before_scroll=visible))
        if not visible and folder:
            page.screenshot(path=folder / (method + "-before-scroll.png"), animations="disabled")
        capture(method + "-stale", warning)
        assert saved() == before_release and len(requests) == count + 1
        selected[edited] = items()[edited]
        assert selected[edited]["version"] == changed["version"]

    try:
        page.goto(base + "/#trips")
        press(panel.locator("summary"))
        new_watch("03:05", "01-create")
        confirm("POST", path, bus, peer_change=(flight, dict(end_time="03:20")))
        assert not owner(watches)["watches"]
        new_watch("03:20", "02-reselect")
        confirm("POST", path, bus)
        current, = owner(watches)["watches"]
        assert current["arrival_item_id"] == flight and current["connection_item_id"] == bus
        assert current["connection_gap_min"] == 50 and current["version"] == 1
        expect(panel.locator("dl")).to_contain_text("03:20")
        capture("03-created", panel.locator(".trip-watch-status"))

        edit_path = path + "/" + str(current["id"])
        change_connection("05:00", "04-edit")
        confirm("PATCH", edit_path, later, peer_change=(later, dict(start_time="05:25")))
        assert owner(watches)["watches"] == [current]
        change_connection("05:25", "05-reselect")
        confirm("PATCH", edit_path, later)
        updated, = owner(watches)["watches"]
        assert updated["connection_item_id"] == later and updated["buffer_min"] == 65 and updated["version"] == 2
        assert updated["arrival"] == current["arrival"] and updated["baseline"] == current["baseline"]
        page.reload()
        press(panel.locator("summary"))
        expect(panel.locator(".trip-watch-change")).to_contain_text("05:25")
        press(settings)
        full_label(choices.first.locator(".select-label"), " · ".join(["BUS", third, "05:25", DEST, shuttle]))
        expect(form.locator("input[name=buffer]")).to_have_value("65")
        capture("06-reopened", form)
        assert not editor(watches)["watches"] and len(saved()) == 1
        assert {i: r["version"] for i, r in items().items()} == {i: r["version"] for i, r in selected.items()}
        assert not held and len(requests) == 4 and not errors, (requests, errors)
        assert [(m, status) for m, _, status in responses if m != "GET"] == [
            ("POST", 409), ("POST", 201), ("PATCH", 409), ("PATCH", 200)]
        for i, (_, _, status) in enumerate(responses):
            if status == 409:
                retry = next(j for j in range(i+1, len(responses)) if responses[j][0] != "GET")
                refreshed = responses[i+1:retry]
                assert ["GET", "/api/state", 200] in refreshed and ["GET", path, 200] in refreshed
        assert entries and (not os.getenv("ORBIT_ACCEPTANCE_BUNDLE")
                            or set(entries) == {os.environ["ORBIT_ACCEPTANCE_BUNDLE"]}), entries
        report.update(passed=True, watch_id=current["id"], connection_before=bus, connection_after=later,
                      owner_watch_count=1, peer_watch_count=0)
    finally:
        if folder:
            if not report["passed"]:
                page.screenshot(path=folder / "failed.png", animations="disabled")
            (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))


def main():
    cases = [((w, h), lang, theme) for w, h in ((1440, 900), (390, 844)) for lang in ("zh", "en")
             for theme in ("light", "dark")]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=[f"{w}-{lang}-{theme}" for (w, _), lang, theme in cases])
    args = parser.parse_args()
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    out = os.getenv("ORBIT_ACCEPTANCE_DIR")
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for (w, h), lang, theme in cases:
            label = f"{w}-{lang}-{theme}"
            if args.case and args.case != label:
                continue
            folder = Path(out) / label if out else None
            if folder:
                folder.mkdir(parents=True, exist_ok=True)
            with isolated(dist) as (base, db), closing(browser.new_context(
                viewport=dict(width=w, height=h), locale=lang, is_mobile=w < 500, has_touch=w < 500,
                service_workers="block", reduced_motion="reduce",
            )) as ctx, closing(browser.new_context(service_workers="block")) as peer:
                exercise(ctx, peer, base, db, w, lang, theme, folder, dict(case=label, chrome=browser.version))
            print(label, "POST 409 → 201, PATCH 409 → 200, reopened", flush=True)


if __name__ == "__main__":
    main()
