"""Exercise reviewed mail against late itinerary responses and same-device retry.

Use the isolated Orbit demo, local paste only. No provider, chat or Google writes.
Set ORBIT_ACCEPTANCE_DIST for a specific build and ORBIT_ACCEPTANCE_DIR for screenshots.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_mail_inbox import inbox
from verify_workspace_sync import ROOT, server


def exercise(ctx, origin, width, lang, theme, skin, results):
    zh, mobile = lang == "zh", width < 500
    api = register(ctx, origin, f"review{width}", lang)
    api("me/preferences", "PATCH", theme=theme, skin=skin)
    project = api("projects", "POST", name="January · Osaka", domain="trip", timezone="Asia/Tokyo",
                  destination="Osaka", start_date="2035-01-09", end_date="2035-01-13")["id"]
    people = [api(f"trips/{project}/companions", "POST", display_name="林晓",
                  handle=h)["companion"]["username"] for h in ("north", "south")]
    legs = [api(f"trips/{project}/items", "POST", title="PVG → KIX", badge="QA812", kind="transit",
                date=date, day_index=day, start_time="23:00", end_time="03:20", day_offset=1,
                origin_tz="Asia/Shanghai", dest_tz="Asia/Tokyo", travelers=people)["id"]
            for date, day in [("2035-01-09", 1), ("2035-01-12", 4)]]
    errors = []

    def local(route):
        req = route.request
        if not req.url.startswith(origin + "/") or (req.method != "GET" and
                req.url.removeprefix(origin).startswith(("/api/chat", "/api/trips", "/api/ledgers",
                                                        "/api/google", "/api/pwa/quick-ingest"))):
            errors.append("unexpected request")
            return route.abort()
        route.continue_()

    def press(btn):
        btn.tap() if mobile else btn.click()

    ctx.route("**/*", local)
    ctx.set_default_timeout(5500)
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.add_init_script("""sessionStorage.setItem("orbit.google.open","1");
        sessionStorage.setItem("orbit.google.kind","paste");sessionStorage.setItem("orbit.focus_agents_tab","time");""")
    page.goto(origin + "/#agents")
    review = page.locator(".og-pane .og-mail-review")
    panel = page.locator(".mail-inbox-review")
    body = panel.locator(".mail-inbox-text")
    edit = panel.locator(".og-mail-review textarea")
    linked = panel.locator(".mail-linked-flight")
    button = linked.locator(".mail-original-flight")
    text = "QA812 · 林晓 · 2035-01-12 · 23:00"

    def snap(name):
        if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            Path(out).mkdir(exist_ok=True, parents=True)
            page.screenshot(path=Path(out) / f"{width}-{name}.png", animations="disabled")

    def approve(target):
        press(target.locator(f'.og-mail-options input[value="{legs[1]}"]'))
        press(target.locator('.og-mail-travelers input[value="south"]'))
        expect(target.locator(".og-mail-action")).to_contain_text("@south")
        press(target.get_by_role("button", name="确认并暂存" if zh else "Confirm and save"))
        expect(target.locator("button[data-open-mail]")).to_be_enabled()

    def review_copy():
        press(panel.get_by_role("button", name="重新核对副本" if zh else "Review a copy"))
        expect(edit).to_have_value(text)

    review.locator("textarea").fill(text)
    approve(review)
    press(review.locator("button[data-open-mail]"))
    expect(body).to_have_text(text)
    expect(linked).to_contain_text("@south")
    expect(linked).not_to_contain_text("@north")
    expect(linked).to_contain_text("2035-01-13 03:20 · Asia/Tokyo")
    expect(linked).to_contain_text("2035-01-12 23:00 · Asia/Shanghai")
    records = inbox(page)
    assert len(records) == 1 and records[0]["mail"]["flight"]["itemId"] == legs[1]
    review_copy()
    approve(panel)
    expect(panel).to_contain_text("未重复保存" if zh else "No duplicate saved")
    press(panel.locator("button[data-open-mail]"))
    snap("same-id")
    results["same_id"] = body.is_visible()
    assert results["same_id"] and inbox(page) == records
    expect(panel).to_be_focused()
    expect(button).to_be_enabled()
    review_copy()
    revised = text + " · 04:30"
    edit.fill(revised)
    # One failed read after another window returns focus, followed by recovery.
    page.evaluate("""() => {
      const get = IDBObjectStore.prototype.get;
      IDBObjectStore.prototype.get = function(key) {
        if (String(key).includes(':draft:mail-')) {
          IDBObjectStore.prototype.get = get;
          throw new DOMException('temporary failure','UnknownError');
        }
        return get.apply(this, arguments);
      };
      window.dispatchEvent(new Event('focus'));
    }""")
    expect(panel.locator("[role=alert]").first).to_be_visible()
    expect(edit).to_be_hidden()
    snap("storage-failed")
    press(panel.locator(":scope > .btn").first)
    expect(edit).to_be_visible()
    expect(edit).to_be_editable()
    edit.evaluate("e => e.scrollIntoView({block:'center'})")
    results["preserved"] = edit.input_value() == revised
    assert results["preserved"]
    snap("storage-retried")
    choices = panel.locator(".og-mail-options > div > .og-mail-choice > span")
    expect(choices).to_have_count(2)
    for choice in choices.all():
        lines = choice.locator(":scope > *")
        expect(lines).to_have_count(5)
        bottom = None
        for line in lines.all():
            box = line.bounding_box()
            assert box and box["x"] >= -1 and box["x"] + box["width"] <= width + 1
            assert bottom is None or box["y"] >= bottom - 1, "Joined route, time or traveler"
            bottom = box["y"] + box["height"]
    results["separate_lines"] = True
    choices.last.evaluate("e => e.scrollIntoView({block:'center'})")
    snap("flight-details")
    press(panel.locator(".today-text-link"))
    expect(button).to_be_enabled()
    assert inbox(page) == records

    state_url = origin + "/api/state"
    page.route(state_url, lambda r: r.abort(), times=1)
    press(button)
    expect(linked.get_by_role("alert")).to_be_visible()
    expect(button).to_be_enabled()
    snap("offline")
    page.route(state_url, lambda r: r.fulfill(status=503, json={"detail": "do-not-display"}), times=1)
    press(button)
    expect(linked.get_by_role("alert")).to_be_visible()
    expect(linked).not_to_contain_text("do-not-display")
    expect(button).to_be_enabled()
    snap("unavailable")
    held = []
    page.route(state_url, lambda r: held.append(r), times=1)
    with page.expect_request(state_url):
        press(button)
    expect(button).to_be_disabled()
    assert len(held) == 1
    old = held[0].fetch()
    assert old.ok
    # Another device changes this exact leg while the old response is in transit.
    with page.expect_event("requestfailed", predicate=lambda req: req == held[0].request, timeout=12500):
        api(f"trips/items/{legs[1]}", "PATCH", end_time="04:30")
        expect(linked.locator(".mail-stale")).to_be_visible(timeout=12000)
    expect(button).to_have_count(0)
    snap("changed")
    held[0].fulfill(response=old)
    results["late_blocked"] = linked.locator(".mail-stale").is_visible() and page.url.endswith("#agents")
    snap("after-late")
    assert results["late_blocked"]
    assert inbox(page) == records
    # Reconfirm the same passenger and the later departure. Its new receipt
    # must point to this exact, revised flight and preserve the old copy.
    review_copy()
    expect(panel.locator(".og-mail-options input:checked")).to_have_count(0)
    approve(panel)
    press(panel.locator("button[data-open-mail]"))
    expect(linked).to_contain_text("2035-01-13 04:30 · Asia/Tokyo")
    expect(linked).to_contain_text("@south")
    after = inbox(page)
    assert len(after) == 2 and records[0] in after
    assert all(r["mail"]["flight"]["travelers"] == ["south"] for r in after)
    snap("reconfirmed")
    press(button)
    target = page.locator(f'[data-trip-item-id="{legs[1]}"]').first
    expect(target).to_be_focused()
    expect(target).to_be_in_viewport(ratio=.9)
    snap("arrived")
    results["exact_leg"] = True
    assert not errors, errors


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
        "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
    ])) as chrome:
        for width, height, lang, theme, skin in [
            (390, 844, "zh", "dark", "minimal"), (1440, 900, "en", "light", "companion"),
            (1120, 860, "zh", "dark", "companion"), (430, 860, "en", "light", "minimal"),
        ]:
            with tempfile.TemporaryDirectory() as temp, server(dist, Path(temp)) as base, closing(
                chrome.new_context(viewport={"width": width, "height": height}, has_touch=width < 500,
                                   is_mobile=width < 500, locale=lang, timezone_id="Asia/Shanghai",
                                   reduced_motion="reduce", service_workers="block")
            ) as context:
                results = {}
                exercise(context, base, width, lang, theme, skin, results)
                print(width, json.dumps(results), flush=True)
