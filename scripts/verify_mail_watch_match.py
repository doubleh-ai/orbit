"""Check local mail → original leg / check connection against a newer unrelated watch.

Run from Orbit with PYTHONPATH=scripts:. and ORBIT_ACCEPTANCE_DIST set to a local build.
Use --entry original on builds without the direct shortcut. No real accounts or providers.
"""
import argparse
from contextlib import closing
from datetime import date, timedelta
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_mail_inbox import inbox
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, lang, theme, skin, entry, match, scenario, report, folder):
    api = register(ctx, origin, "flyer", lang)
    home, dest = "Asia/Shanghai", "Asia/Tokyo"
    api("me/preferences", "PATCH", theme=theme, skin=skin, home_timezone=home)
    today = date.fromisoformat(api("state")["today"])
    first, last = [(today + timedelta(days=i)).isoformat() for i in (2, 4)]
    pid = api("projects", "POST", domain="trip", name="Osaka", timezone=dest,
              start_date=first, end_date=last)["id"]
    trip = f"trips/{pid}"
    api(trip + "/companions", "POST", display_name="Other", handle="other")

    def leg(badge, title, day, start, end, zone):
        return api(trip + "/items", "POST", kind="transit", title=title, badge=badge,
                   date=day, start_time=start, end_time=end, origin_tz=zone, dest_tz=dest)["id"]

    flight = leg("QA812", "PVG → KIX", first, "09:00", "12:50", home)
    train = leg("Haruka", "JR train · KIX → Kyoto", first, "13:55", "15:00", dest)
    other = leg("ZX309", "CTS → HND", last, "08:15", "10:00", dest)
    watches = trip + "/watches"
    if match:
        api(watches, "POST", arrival_item_id=flight, connection_item_id=train, buffer_min=50)
    api(watches, "POST", arrival_item_id=other)
    before = api(watches)["watches"]
    assert [r["arrival_item_id"] for r in before] == ([other, flight] if match else [other])
    assert all(r["status"] == "active" for r in before)
    items = api("state")["trip_items"]
    errors, writes, reads = [], [], []
    state_overrides = []
    report.update(expected=flight, newest=other, match=match, errors=errors, writes=writes)

    def local(route):
        req = route.request
        path = urlsplit(req.url).path
        if not req.url.startswith(origin + "/"):
            errors.append("outbound")
            return route.abort()
        if req.method not in ("GET", "HEAD"):
            writes.append([req.method, path])
            return route.abort()
        if path == "/api/state" and state_overrides:
            return state_overrides.pop()(route)
        if path.endswith("/watches"):
            reads.append(path)
        if path.endswith("/radar"):
            return route.fulfill(json={"city": {"zh": "大阪", "en": "Osaka"}, "timezone": dest,
                                       "weather_source": "estimate", "weather": [], "alerts": []})
        route.continue_()

    def press(btn):
        btn.tap() if width < 500 else btn.click()

    ctx.route("**/*", local)
    page = ctx.new_page()
    page.set_default_timeout(6000)
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.add_init_script("""sessionStorage.setItem("orbit.google.open","1");
        sessionStorage.setItem("orbit.google.kind","paste");sessionStorage.setItem("orbit.focus_agents_tab","time");""")
    page.goto(origin + "/#agents")
    review = page.locator(".og-pane .og-mail-review")
    review.locator("textarea").fill("QA812 · PVG → KIX\n12:50 → 14:20 · Passenger: flyer")
    press(review.locator(f'.og-mail-options input[value="{flight}"]'))
    press(review.locator('.og-mail-travelers input[value="flyer"]'))
    initial = page.url
    changes = []
    def substitute(route):
        assert route.request.method == "GET"
        response = route.fetch()
        assert response.ok
        state = response.json()
        row, = [item for item in state["trip_items"] if item["id"] == train]
        assert row["version"] and row["start"] == "13:55"
        if scenario in ("version", "before-save"):
            row["version"] += "-new-revision"
        else:
            state["trip_items"].append(dict(row, id=90001, version="another", start="14:05", end="15:10"))
        changes.append(scenario)
        route.fulfill(response=response, json=state)

    if scenario == "before-save":
        expect(review.locator(".mail-connection")).to_contain_text("14:20")
        state_overrides.append(substitute)
    expect(review.locator(".og-mail-action")).to_contain_text("@flyer")
    press(review.get_by_role("button", name="确认并暂存" if lang == "zh" else "Confirm and save"))
    linked = review.locator(".mail-linked-flight")
    expect(linked).to_contain_text("@flyer")
    drafts = inbox(page)
    assert len(drafts) == 1 and drafts[0]["mail"]["flight"]["itemId"] == flight
    assert drafts[0]["mail"]["flight"]["travelers"] == ["flyer"]
    if entry == "inbox":
        press(review.locator("[data-open-mail]"))
        linked = page.locator(".mail-inbox-review .mail-linked-flight")
    if entry != "original" and scenario != "before-save":
        preview = linked.locator(".mail-connection")
        for value in ["Haruka", "13:55", "65", "当地时间" if lang == "zh" else "local time", "14:20", "25"]:
            expect(preview).to_contain_text(value)
        expect(preview.locator(".mail-conflict")).to_contain_text("25")
        expect(preview.locator("button,input,select,textarea")).to_have_count(0)
        report["preview"] = preview.inner_text()
    if scenario:
        if scenario != "before-save":
            state_overrides.append(substitute)
            press(linked.locator(".mail-check-connection"))
        alert = linked.get_by_role("alert")
        expect(alert).to_contain_text("接驳信息有变" if lang == "zh" else "The connection changed")
        expect(linked.locator(".mail-check-connection, .mail-connection")).to_have_count(0)
        assert changes == [scenario] and page.url == initial and not reads
        report["blocked"] = alert.inner_text()
        # The manual fallback must still lead to the correct original leg.
        entry = "original"
    watch = page.locator(".trip-watch")
    status = watch.locator(".trip-watch-status")
    choices = watch.locator(".trip-watch-form .select-btn[data-wrap-labels]")
    page.evaluate("""() => {
      window.seen = new Set();
      new MutationObserver(() => {
        const panel = document.querySelector(".trip-watch[open]");
        if (panel?.querySelector(".trip-watch-status")?.innerText.includes("CTS")) seen.add("unrelated");
        if (panel?.querySelector(".trip-watch-report")) seen.add("editor");
      }).observe(document.body, {subtree:true, childList:true, characterData:true});
    }""")
    with page.expect_response(origin + "/api/" + watches) as opened:
        if entry == "original":
            press(linked.locator(".mail-original-flight"))
            expect(page.locator(f'[data-trip-item-id="{flight}"]').first).to_be_focused()
            press(watch.locator("summary"))
        else:
            press(linked.locator(".mail-check-connection"))
    assert opened.value.ok
    expect(watch.locator(".trip-watch-status, .trip-watch-form").first).to_be_visible()
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(true))))")
    report.update(status=status.all_inner_texts(), fields=choices.all_inner_texts(),
                  transient=page.evaluate("Array.from(window.seen)"), editor=watch.locator(".trip-watch-report").count(),
                  sameWatches=before == api(watches)["watches"], sameItems=items == api("state")["trip_items"],
                  sameDrafts=drafts == inbox(page))
    if folder:
        watch.locator("summary").evaluate("el => el.scrollIntoView({block:'start',behavior:'instant'})")
        page.screenshot(path=folder / (report["case"] + ".png"), animations="disabled")
    assert not errors and not writes and report["sameWatches"] and report["sameItems"] and report["sameDrafts"], report
    assert not report["transient"] and not report["editor"], report
    if match:
        expect(status).to_contain_text("PVG → KIX")
        expect(watch.locator(".trip-watch-change")).to_contain_text("KIX → Kyoto")
        expect(watch.locator(".trip-watch-form")).to_have_count(0)
    else:
        expect(status).to_have_count(0)
        expect(choices).to_have_count(2)
        expect(choices.first).to_contain_text("QA812")
        expect(choices.first).to_contain_text(first)
        expect(choices.last).to_be_enabled()
        if entry != "original":
            expect(choices.last).to_contain_text("Haruka")
    assert not writes and not errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entry", choices=["original", "connection", "inbox", "all"], default="all")
    parser.add_argument("--width", type=int, choices=[390, 1440])
    args = parser.parse_args()
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    folder = Path(os.environ["ORBIT_ACCEPTANCE_DIR"]) if os.getenv("ORBIT_ACCEPTANCE_DIR") else None
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
    failed = 0
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
        "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
    ])) as chrome:
        for width, height, lang, theme, skin in [(390, 844, "zh", "light", "companion"),
                                                  (1440, 900, "en", "dark", "minimal")]:
            if args.width and args.width != width:
                continue
            for entry in (["original", "connection", "inbox"] if args.entry == "all" else [args.entry]):
                scenarios = [(False, ""), (True, "")]
                if entry != "original":
                    scenarios.extend([(False, "version"), (False, "ambiguous")])
                if entry == "connection":
                    scenarios.append((False, "before-save"))
                for match, scenario in scenarios:
                    case = f"{width}-{entry}-" + (scenario or ("match" if match else "unrelated"))
                    report = dict(case=case, chrome=chrome.version, passed=False)
                    with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as origin, closing(
                        chrome.new_context(viewport=dict(width=width, height=height), locale=lang, has_touch=width < 500,
                                           is_mobile=width < 500, timezone_id="Asia/Shanghai",
                                           reduced_motion="reduce", service_workers="block")
                    ) as ctx:
                        try:
                            exercise(ctx, origin, width, lang, theme, skin, entry, match, scenario, report, folder)
                            report["passed"] = True
                        except Exception as exc:
                            report["failure"] = f"{type(exc).__name__}: {str(exc)[:600]}"
                            failed += 1
                            if folder and ctx.pages:
                                ctx.pages[-1].screenshot(path=folder / (case + "-failed.png"), animations="disabled")
                    print(json.dumps(report, ensure_ascii=False), flush=True)
                    if folder:
                        (folder / (case + ".json")).write_text(json.dumps(report, indent=2, ensure_ascii=False))
    if failed:
        raise SystemExit(f"{failed} failed")


if __name__ == "__main__":
    main()
