"""Measure UI-only demo entry through a reviewed flight and an unsent corrected draft.

Run .venv/bin/python scripts/verify_travel_entry_journey.py after building the web app.
ORBIT_ACCEPTANCE_DIST selects a build. ORBIT_ACCEPTANCE_DIR keeps screenshots and JSONL.
Browser and server are local. Gmail and microphone denial are simulated. Timing includes
assertions and screenshots and does not measure human reading, scrolling or typing time.
The separate refresh case changes a temporary account preference during train selection.
"""
from contextlib import closing
from itertools import product
import json
import os
from pathlib import Path
import re
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_mail_inbox import inbox
from verify_notice_devices import isolated
from verify_work_actions import capture
from verify_orbit_call import choose_call_draft
from verify_workspace_sync import ROOT


# Count real browser events separately from field fills and preference setup.
# Never record the content of an input, message token, or authorization.
INSTRUMENT = """
const journey = window.journey = {clicks:0, textInputs:0, choices:0, cabins:[], micDenied:0};
const cabin = () => {
  const name = location.hash.slice(1) || "triage";
  if (journey.cabins.at(-1) !== name) journey.cabins.push(name);
};
const activations = window.journeyActivations = [];
for (const type of ["pointerdown", "click"]) window.addEventListener(type, e => {
  if (!e.isTrusted) return;
  if (type === "pointerdown") {
    if (!e.isPrimary || e.button !== 0) return;
    journey.clicks++;
  }
  // Keep the raw click trace alongside taps without recording any input values.
  activations.push([journey.clicks, type, e.target.tagName, e.target.type || "", e.detail]);
}, true);
window.addEventListener("input", e => {
  if (!e.isTrusted) return;
  if (e.target.matches("input[type=radio], input[type=checkbox]")) journey.choices++;
  else journey.textInputs++;
}, true);
window.addEventListener("hashchange", cabin);
for (const method of ["pushState","replaceState"]) {
  const original = history[method];
  history[method] = function(...args) { original.apply(this, args); cabin(); };
}
window.SpeechRecognition = window.webkitSpeechRecognition = class {
  start() { setTimeout(() => { journey.micDenied++; this.onerror?.({error:"not-allowed"}); }, 40); }
  abort() {} stop() {}
};
"""


def case_name(entry, width, lang, theme, interrupted, traveler, refresh):
    case = f"{entry}-{width}-{lang}-{theme}" + ("-interrupted" if interrupted else "")
    if traveler != "avery":
        case += "-other-traveler"
    return case + ("-radar-refresh" if refresh else "")


def journey(ctx, base, width, lang, theme, entry, interrupted, traveler="avery", refresh=False):
    case = case_name(entry, width, lang, theme, interrupted, traveler, refresh)
    mobile, zh = width < 500, lang == "zh"
    steps, errors, mailbox, grants = [], [], [], []
    page = ctx.new_page()
    page.add_init_script(INSTRUMENT)
    page.set_default_timeout(8000)
    page.on("pageerror", lambda err: errors.append(type(err).__name__))

    def local(route):
        req = route.request
        path = urlsplit(req.url).path
        if not req.url.startswith(base + "/"):
            errors.append("outbound")
            return route.abort()
        if req.method not in ("GET", "HEAD"):
            if path == "/api/google/begin":
                data = req.post_data_json
                if data.get("kind") != "mail" or not data.get("demo") or data.get("lifetime") != "session":
                    errors.append("unexpected Google permission")
                    return route.abort()
                grants.append("demo-mail")
            elif path == "/api/google/mail":
                data = req.post_data_json
                action = "check" if data.get("check") else "open" if data.get("message") else "list"
                mailbox.append(action)
                if interrupted and action == "check" and mailbox.count("check") == 1:
                    # Interrupt the final authorization read, before any local write.
                    ctx.set_offline(True)
                    return route.abort("internetdisconnected")
            elif path not in ("/api/auth/demo", "/api/me/preferences"):
                errors.append(("unexpected write", req.method, path))
                return route.abort()
        route.continue_()

    def response(res):
        path = urlsplit(res.url).path
        if res.status >= 400 and not (path == "/api/me" and res.status == 401):
            errors.append((path, res.status))

    ctx.route("**/*", local)
    page.on("response", response)

    def press(name, control):
        control.tap() if mobile else control.click()
        steps.append(name)

    def snap(stage, target=None):
        if target is not None:
            target.evaluate("el => el.scrollIntoView({block:'center', behavior:'instant'})")
            box = target.bounding_box()
            assert box and box["x"] >= -1 and box["x"] + box["width"] <= width + 1, (case, stage, box)
            assert target.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), stage
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1"), stage
        capture(page, case, stage)

    def direct_hit(target):
        # Check before Playwright or the screenshot helper can scroll the button into view.
        return target.evaluate("""el => {
          const b=el.getBoundingClientRect(), x=b.left+b.width/2;
          const hits=[b.top+3,(b.top+b.bottom)/2,b.bottom-3].map(y=>el.contains(document.elementFromPoint(x,y)));
          return {top:b.top,bottom:b.bottom,viewport:innerHeight,hits,
                  clear:b.top>=0 && b.bottom<=innerHeight && b.left>=0 && b.right<=innerWidth && hits.every(Boolean)}
        }""")

    def menu(name, desktop):
        if mobile:
            press("more", page.locator(".topbar-more-btn"))
            press(name, page.locator(f'.topbar-more-menu [data-action="{name}"]'))
        else:
            press(name, page.locator(desktop))

    def online():
        with page.expect_response(lambda r: urlsplit(r.url).path == "/api/state" and r.ok):
            ctx.set_offline(False)
        assert page.evaluate("navigator.onLine")

    page.goto(base + "/", wait_until="domcontentloaded")
    demo = page.locator(".login-demo-btn")
    expect(demo).to_be_enabled()
    snap("login")
    started = monotonic()
    with page.expect_response(base + "/api/auth/demo") as login:
        press("demo", demo)
    assert login.value.ok
    expect(page.locator(".today-heading")).to_be_visible()
    page.evaluate("journey.cabins=['triage']")
    # These preferences belong to the demo account. Change them with visible controls
    # and count separately so the two navigation paths are comparable.
    if page.locator("html").get_attribute("lang").startswith("zh") != zh:
        menu("lang", ".topbar .lang")
    if page.evaluate("document.documentElement.classList.contains('dark')") != (theme == "dark"):
        if refresh:
            # Let setup revisions arrive before isolating a later change during the open menu.
            with page.expect_response(lambda r: urlsplit(r.url).path == "/api/state") as setup_state:
                menu("theme", ".topbar button:has(.theme-ic)")
            assert setup_state.value.json()["user"]["theme"] == theme
        else:
            menu("theme", ".topbar button:has(.theme-ic)")
    expect(page.locator("html")).to_have_attribute("lang", "zh-CN" if zh else "en")
    assert page.evaluate("document.documentElement.classList.contains('dark')") == (theme == "dark")
    setup = len(steps) - 1
    state = ctx.request.get(base + "/api/state").json()
    flight, = [i for i in state["trip_items"] if i["badge"] == "NH960"]
    assert flight["end"] == "12:50"
    train, = [i for i in state["trip_items"] if i["project_id"] == flight["project_id"] and
              i["kind"] == "transit" and i["badge"] == "Haruka"]
    assert train["start"] == "13:55"
    snap("today")
    if entry == "quick":
        press("quick-import", page.locator(".today-heading-actions .btn"))
        shortcut = page.locator(".input-capture [data-google-kind=mail]")
        expect(shortcut).to_be_visible()
        snap("quick-import", shortcut)
        press("gmail", shortcut)
    else:
        menu("agents", '.rail-btn[data-cabin="agents"]')
        press("time", page.locator(".agent-section-list .seg button").nth(1))
        press("google", page.locator(".og-summary"))
        press("gmail", page.locator(".og-nav [data-kind=mail]"))
    pane = page.locator(".og-pane")
    sample = pane.get_by_role("button", name="使用示例" if zh else "Try sample", exact=True)
    expect(sample).to_be_enabled()
    assert not grants and not mailbox
    snap("grant", pane)
    press("demo-grant", sample)
    find = pane.get_by_role("button", name="查找航班邮件" if zh else "Find flight messages", exact=True)
    expect(find).to_be_enabled()
    assert grants == ["demo-mail"] and not mailbox
    press("find", find)
    candidates = pane.locator(".og-mail")
    expect(candidates.first).to_contain_text("NH960")
    expect(candidates.filter(has_text="QA812")).to_have_count(1)
    assert mailbox == ["list"] and not pane.locator("textarea").count()
    snap("choice", pane.locator(".og-mail-picker"))
    press("open-one", candidates.filter(has_text="NH960"))
    to_mail = len(steps) - setup
    review = page.locator(".og-mail-review")
    expect(review.locator("textarea")).to_have_value(re.compile("NH960"))
    expect(review.locator(".og-banner")).to_contain_text("12:50 → 14:20")
    assert mailbox == ["list", "open"]
    leg = review.locator(f'.og-mail-options input[value="{flight["id"]}"]')
    expect(leg).not_to_be_checked()
    expect(review.locator(".og-mail-travelers input:checked")).to_have_count(0)
    save = review.locator(".og-mail-action button")
    expect(save).to_be_disabled()
    selected_traveler = review.locator(f'.og-mail-travelers input[value="{traveler}"]')
    press("choose-flight-traveler", selected_traveler)
    expect(leg).to_be_checked()
    expect(selected_traveler).to_be_checked()
    expect(save).to_have_accessible_name("确认并暂存" if zh else "Confirm and save")
    summary = review.locator(".og-mail-action strong")
    expect(summary).to_have_text(f"NH960 · {flight['date']} · @{traveler}")
    assert not inbox(page) and mailbox == ["list", "open"]
    expect(save).to_be_enabled()
    snap("review")
    press("confirm-save-local", save)
    retry_hit = None
    if interrupted:
        expect(page.locator(".topbar .badge.pin")).to_be_visible()
        assert not page.evaluate("navigator.onLine")
        panel = page.locator(".orbit-google")
        failure = panel.locator(':scope > [role="alert"]')
        expect(failure).to_contain_text("未保存" if zh else "Not saved")
        expect(failure).to_contain_text("重新联网" if zh else "Reconnect")

        def private():
            expect(panel.locator(".og-grid")).to_be_hidden()
            expect(review).to_be_hidden()
            expect(candidates.first).to_be_hidden()
            assert not re.search(r"NH960|QA812|12:50|14:20|@", panel.inner_text())
            assert not inbox(page) and mailbox == ["list", "open", "check"]

        private()
        expect(save).to_be_disabled()
        assert page.locator(".page-title h1").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        snap("save-interrupted")

        # Reconnecting alone must not reveal the cached results. Wait for the live grant check.
        checks = []
        page.route("**/api/google/status", lambda route: checks.append(route), times=1)
        with page.expect_request(base + "/api/google/status"):
            online()
        expect(failure).to_be_hidden()
        private()
        snap("rechecking")
        check, = checks
        check.continue_()
        expect(review).to_be_visible()
        expect(review.locator("textarea")).to_have_value(re.compile("NH960"))
        expect(leg).to_be_checked()
        expect(selected_traveler).to_be_checked()
        expect(summary).to_have_text(f"NH960 · {flight['date']} · @{traveler}")
        expect(save).to_have_accessible_name("重试暂存" if zh else "Retry save")
        expect(review.get_by_role("status")).to_contain_text("尚未保存" if zh else "still unsaved")
        expect(save).to_be_enabled()
        assert not inbox(page) and mailbox == ["list", "open", "check"]
        snap("restored")
        retry_hit = direct_hit(save)
        assert retry_hit["clear"], (case, retry_hit)
        press("retry-save", save)
    expect(review.locator(".og-banner").get_by_role("status")).to_be_visible()
    assert mailbox == ["list", "open"] + ["check"] * (2 if interrupted else 1)
    record, = inbox(page)
    local_flight = record["mail"]["flight"]
    assert record["mail"]["source"] == "gmail" and not record["mail"]["edited"]
    assert record["tripId"] == flight["project_id"] and local_flight["itemId"] == flight["id"]
    assert local_flight["travelers"] == [traveler]
    self_review = traveler == state["user"]["username"]
    shortcut = self_review and not refresh
    action = review.locator(".mail-check-connection")
    projection = review.locator(".mail-connection")
    if self_review:
        expect(action).to_be_visible()
        for value in ("Haruka", "13:55", "65", "14:20", "25"):
            expect(projection).to_contain_text(value)
        assert action.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
        if mobile:
            assert action.bounding_box()["height"] >= 44
    else:
        expect(action).to_have_count(0)
        expect(projection).to_have_count(0)
    snap("saved", review.locator(".og-banner"))
    if shortcut:
        press("check-connection", action)
        expect(page.locator(".trip-watch summary")).to_be_focused()
        expect(page.locator(".trip-watch summary")).to_be_in_viewport()
        to_flight = len(steps) - setup
    else:
        press("open-original", review.locator(".mail-original-flight"))
        original = page.locator(f'[data-trip-item-id="{flight["id"]}"]').first
        expect(original).to_be_focused()
        expect(original).to_be_in_viewport(ratio=.9)
        snap("flight")
        to_flight = len(steps) - setup
        press("watch", page.locator(".trip-watch summary"))
    watch = page.locator(".trip-watch-body")
    legs = watch.locator(".trip-watch-form .select-btn")
    start_watch = watch.locator("button[type=submit]")
    expect(legs.first).to_be_enabled()

    def whole_label(label, item, clock):
        for part in (item["badge"], item["date"], clock, "Asia/Tokyo", item["title"][lang]):
            expect(label).to_contain_text(part)
        assert label.evaluate("""(el, mobile) => {
            const r = el.getBoundingClientRect(), css = getComputedStyle(el);
            return el.scrollWidth <= el.clientWidth + 1 && el.scrollHeight <= el.clientHeight + 1 &&
              r.left >= -1 && r.right <= innerWidth + 1 &&
              (!mobile || (css.whiteSpace !== "nowrap" && r.height > parseFloat(css.lineHeight) * 1.5));
        }""", mobile), (case, item["badge"], "truncated label")

    if traveler != state["user"]["username"]:
        # Reviewing another passenger's mail cannot prefill the signed-in traveler's watch.
        expect(legs.first).not_to_contain_text("NH960")
        expect(legs.nth(1)).to_be_disabled()
        expect(start_watch).to_be_disabled()
        snap("other-traveler", watch)
        press("arrival-options", legs.first)
        incoming = page.get_by_role("option").filter(has_text="NH960")
        whole_label(incoming.locator("span").first, flight, flight["end"])
        press("arrival-choice", incoming)
    whole_label(legs.first.locator(".select-label"), flight, flight["end"])
    if not shortcut:
        expect(legs.nth(1)).not_to_contain_text("Haruka")
        press("connection-options", legs.nth(1))
        option = page.get_by_role("option").filter(has_text="Haruka")
        whole_label(option.locator("span").first, train, train["start"])
        snap("connection-choice")
        if refresh:
            # Change a preference via a second client to trigger a genuine SSE revision.
            # Hold the radar read for a few frames while the menu is open. Removing the
            # card above the form used to close it even with a subpixel anchor shift.
            radar = base + f'/api/trips/{flight["project_id"]}/radar'
            expect(page.locator(".radar-card")).to_be_visible()
            before = legs.nth(1).bounding_box()["y"]
            pending = []
            page.route(radar, lambda route: pending.append(route), times=1)
            dnd = state["user"]["focus_dnd"]
            with page.expect_request(radar), page.expect_response(lambda r: urlsplit(r.url).path == "/api/state") as synced:
                updated = ctx.request.patch(base + "/api/me/preferences", data={"focus_dnd": not dnd}, headers={
                    "X-Orbit-CSRF": login.value.json()["csrf"], "X-Orbit-Expected": json.dumps({"focus_dnd": dnd}),
                })
                assert updated.ok
            assert synced.value.json()["user"]["focus_dnd"] != dnd
            page.evaluate("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done())))")
            assert len(pending) == 1 and pending[0].request.method == "GET"
            snap("radar-pending")
            held = page.locator(".radar-card").is_visible() and option.is_visible()
            with page.expect_response(radar) as received:
                pending[0].continue_()
            assert received.value.ok and held, "Radar or menu disappeared during refresh"
            expect(option).to_be_visible()
            assert abs(legs.nth(1).bounding_box()["y"] - before) <= 1
        press("connection-choice", option)
    whole_label(legs.nth(1).locator(".select-label"), train, train["start"])
    expect(start_watch).to_be_enabled()
    if shortcut:
        # Check the actual landing position before snap() centers the form.
        expect(page.locator(".trip-watch summary")).to_be_in_viewport(ratio=.98)
        for control in (legs.first, legs.nth(1), start_watch):
            assert control.evaluate("""(el, mobile) => {
                const r = el.getBoundingClientRect();
                const hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
                return (!mobile || r.height >= 44) && el.contains(hit);
            }""", mobile), (case, "covered control", control.bounding_box())
    watch_clicks = len(steps) - setup - to_flight
    snap("watch", watch)
    press("navi", page.locator(".perch-stage:visible").first)
    press("call", page.locator(".orbit-call-launch:visible").first)
    dialog = page.locator(".orbit-call")
    choose_call_draft(dialog, lambda node: press("voice-draft", node))
    press("browser-speech", dialog.locator(".orbit-call-privacy .orbit-call-button:not(.primary)"))
    expect(dialog).to_contain_text("麦克风不可用" if zh else "Microphone unavailable")
    snap("denied")
    sample = ("我到大阪了，帮我记一下机场大巴一千五百日元，顺便告诉同行我到了" if zh else
              "I arrived in Osaka. Log the airport bus fare at 1,500 JPY and tell my companions I arrived.")
    correction = ("等一下，改成一千三，别发消息" if zh else "Wait, make that thirteen hundred, don't send the message.")
    dialog.locator("textarea").fill(sample)
    if interrupted:
        ctx.set_offline(True)
        expect(page.locator(".topbar .badge.pin")).to_be_visible()
        assert not page.evaluate("navigator.onLine")
    dialog.locator(".orbit-call-editor input").fill(correction)
    press("apply-correction", dialog.locator(".orbit-call-editor input + button"))
    expect(dialog).to_contain_text("1,500 → 1,300 JPY")
    expect(dialog).to_contain_text("已从草稿移除发消息的要求" if zh else "Removed the request to send a message from the draft")
    draft = ("我到大阪了\n帮我记一下机场大巴1300日元" if zh else
             "I arrived in Osaka. Log the airport bus fare at 1300 JPY")
    expect(dialog.locator("textarea")).to_have_value(draft)
    snap("corrected", dialog.locator(".orbit-call-editor"))
    press("return-draft", dialog.locator(".orbit-call-editor button.primary"))
    composer = page.locator(".dock-composer textarea:visible")
    expect(composer).to_have_value(draft)
    if interrupted:
        snap("offline-draft")
        online()
        expect(composer).to_have_value(draft)
    snap("unsent")
    end_state = ctx.request.get(base + "/api/state").json()
    assert end_state["trip_items"] == state["trip_items"] and len(inbox(page)) == 1
    assert not errors, errors
    events = page.evaluate("window.journey")
    assert events["micDenied"] == 1 and events["textInputs"] == 2
    activations = page.evaluate("window.journeyActivations")
    assert events["clicks"] == len(steps), (events, steps, activations)
    assert {i for i, kind, *_ in activations if kind == "click"} == set(range(1, len(steps) + 1)), activations
    events["clickEvents"] = sum(kind == "click" for _, kind, *_ in activations)
    assert events["clickEvents"] == len(steps), (events, steps, activations)
    assert events["cabins"] == ["triage", "agents", "trips"], events["cabins"]
    return {
        "case": case, "entry": entry, "width": width, "lang": lang, "theme": theme,
        "connectionShortcut": shortcut, "arrivalPrefilled": "arrival-choice" not in steps,
        "secondsWithChecks": round(monotonic() - started, 2), **events, "setupClicks": setup,
        "taskClicks": len(steps) - setup, "clicksToMail": to_mail, "clicksToFlight": to_flight,
        "watchPreviewClicks": watch_clicks, "cabinChanges": len(events["cabins"]) - 1, "steps": steps,
        "mailReads": mailbox.count("open"), "privateDrafts": 1, "failedSaves": int(interrupted),
        "mailOperations": mailbox, "demoMailGrants": len(grants), "retryHit": retry_hit,
        "retries": steps.count("retry-save"), "offlineRecoveries": 2 if interrupted else 0,
        "unconfirmedWrites": 0, "delivery": "unsent", "radarRefresh": refresh,
        "simulated": ["Gmail example", "mic permission denied"] + (["concurrent demo preference edit", "delayed radar"] if refresh else []),
        "notExercised": ["OAuth", "real mail", "audio recognition", "start tracking", "send chat", "expense posting"],
    }


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    output = os.getenv("ORBIT_ACCEPTANCE_DIR")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True, args=[
        "--disable-background-networking", "--disable-notifications",
        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
    ])) as browser:
        matrix = list(product((("zh", "light"), ("en", "dark"), ("zh", "dark"), ("en", "light")),
                              ((390, 844), (1440, 900)), ("quick", "settings"), ("avery",), (False,)))
        matrix += [(("zh", "light"), (390, 844), "quick", "lin", False),
                   (("en", "dark"), (1440, 900), "quick", "lin", False),
                   (("en", "dark"), (390, 844), "settings", "avery", True)]
        for (lang, theme), (width, height), entry, traveler, refresh in matrix:
            interrupted = (lang == "zh") == (theme == "dark")
            with isolated(dist) as (origin, _), closing(browser.new_context(
                viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                reduced_motion="reduce", service_workers="block", timezone_id="Asia/Shanghai",
                locale="zh-CN" if lang == "zh" else "en-US", color_scheme=theme,
            )) as context:
                try:
                    result = journey(context, origin, width, lang, theme, entry, interrupted, traveler, refresh)
                except Exception:
                    capture(context.pages[0], case_name(entry, width, lang, theme, interrupted, traveler, refresh), "failure")
                    raise
                line = json.dumps(result, ensure_ascii=False)
                print(line, flush=True)
                if output:
                    log = "radar-refresh.jsonl" if refresh else "results.jsonl" if traveler == "avery" else "other-traveler.jsonl"
                    with (Path(output) / log).open("a", encoding="utf8") as report:
                        report.write(line + "\n")
