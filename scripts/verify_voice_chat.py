"""Voice chat with synthetic speech, real HTTP, SQLite and Chrome. No provider calls."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import os

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server

AUDIO = """
window.calls = { starts: 0, stops: 0, spoken: [], cancelled: 0 };
window.SpeechRecognition = window.webkitSpeechRecognition = class {
  start() {
    calls.starts++;
    calls.rec = this;
    if (calls.deny) this.onerror({error: 'not-allowed'});
    else this.onstart();
  }
  abort() { calls.stops++; }
};
window.say = (words, final=true) => {
  const result = Object.assign([{transcript: words}], {isFinal: final});
  calls.rec.onresult({resultIndex: 0, results: [result]});
};
Object.defineProperty(window,'speechSynthesis',{value:{
  getVoices: () => [],
  speak: line => {calls.line = line; calls.spoken.push(line.text)},
  cancel: () => calls.cancelled++
}});
"""


def bounds(page, nodes):
    for node in nodes:
        rect = node.bounding_box()
        assert rect and rect["x"] >= 0 and rect["y"] >= 0, rect
        for top, length in (("x", "width"), ("y", "height")):
            assert rect[top] + rect[length] <= page.viewport_size[length] + 1, rect


def verify(ctx, origin, width, lang, theme):
    api = register(ctx, origin, f"talk{lang}{theme}{width}", lang)
    api("me/preferences", "PATCH", skin="minimal" if theme == "dark" else "companion", theme=theme)
    initial = api("state")
    ctx.add_init_script(AUDIO)
    writes, errors = [], []

    def intercept(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            errors.append("external connection")
            return route.abort()
        if req.url.endswith("/api/chat/stream"):
            writes.append(req.post_data_json)
        route.continue_()

    ctx.route("**/*", intercept)
    page = ctx.new_page()
    page.set_default_timeout(6500)
    page.on("pageerror", lambda error: errors.append(str(error)))
    if theme == "dark":
        page.goto(origin + "/#work")
        expect(page.locator(".work-projects")).to_be_visible()
        page.evaluate("location.hash = 'triage'")
    else:
        page.goto(origin + "/#triage")
    expect(page.locator(".today-page")).to_be_visible()
    page.locator(".perch-stage:visible").first.click()
    bar = page.locator(".navi-talk")
    intro = page.locator(".voice-intro")
    launch = page.locator(".orbit-call-launch:visible").first
    ev = page.evaluate

    def capture(label):
        if path := os.getenv("ORBIT_ACCEPTANCE_DIR"):
            file = Path(path) / f"voice-{width}-{lang}-{theme}-{label}.png"
            file.parent.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=file, animations="disabled")

    def begin():
        launch.click()
        expect(intro).to_be_visible()
        bounds(page, [intro, *intro.get_by_role("button").all()])
        if not writes:
            capture("intro")
            assert ev("calls.starts") == 0
        intro.locator(".voice-begin").click()
        expect(bar).to_have_attribute("data-phase", "listening")
        bounds(page, [bar, *bar.get_by_role("button").all()])

    begin()
    capture("talk")
    ev("say('帮我打开', false)")
    expect(bar).to_contain_text("帮我打开")
    page.wait_for_timeout(620)
    assert not writes
    # A single repeated browser final must produce one request, not two.
    ev("say('帮我打开工作舱'); say('帮我打开工作舱')")
    expect(page.locator(".work-projects")).to_be_visible()
    expect(bar).to_have_attribute("data-phase", "speaking")
    bounds(page, [bar, *bar.get_by_role("button").all()])
    assert len(writes) == 1 and writes[0]["voice_turn"] and not writes[0].get("attachment_ids")
    assert ev("calls.starts === 1 && calls.stops === 1 && calls.spoken.length === 1")
    if bar.get_attribute("data-floating"):
        assert bar.evaluate("""el => {
            const bottom = el.getBoundingClientRect().bottom;
            return [...document.querySelectorAll('.cabin-section-nav, .work-projects')]
              .every(item => !item.offsetWidth || item.getBoundingClientRect().top >= bottom);
        }""")
    capture("nav")
    bar.locator(".talk-toggle").click()
    expect(bar).to_have_attribute("data-phase", "listening")
    assert ev("calls.cancelled === 1 && calls.starts === 2")
    ev("calls.line.onend()")
    assert ev("calls.starts") == 2

    # Pause the microphone during the request. Stopping playback must not unmute it.
    def pause_in_flight(route):
        writes.append(route.request.post_data_json)
        bar.locator(".talk-toggle").click()
        route.continue_()
    page.route("**/api/chat/stream", pause_in_flight, times=1)
    ev("say('你好')")
    expect(bar).to_have_attribute("data-phase", "speaking")
    bar.locator(".talk-toggle").click()
    expect(bar).to_have_attribute("data-phase", "muted")
    assert ev("calls.starts") == 2
    assert writes[1]["cabin"] == "work" and writes[1]["reply_to_id"]
    bar.locator(".talk-toggle").click()
    expect(bar).to_have_attribute("data-phase", "listening")
    if bar.get_attribute("data-floating"):
        bar.locator("button:not(.talk-toggle,.talk-end)").click()
    ev("say('创建任务：复核样品')")
    expect(bar).to_have_count(0)
    expect(page.locator(".orbit-plan-card").last).to_contain_text("复核样品")
    assert len(writes) == 3 and len({m["request_id"] for m in writes}) == 3
    assert len(api("state")["tasks"]) == len(initial["tasks"])
    capture("proposal")
    begin()
    ev("say('不要发送'); window.dispatchEvent(new Event('pagehide'))")
    expect(bar).to_have_count(0)
    ev("say('迟到的结果')")
    page.wait_for_timeout(650)
    assert len(writes) == 3 and ev("calls.starts === calls.stops")
    if lang == "zh" and theme == "light":
        # A second device sends a new turn between speech onset and final.
        begin()
        ev("say('刚才那一条', false)")
        api("chat/send", "POST", mode="router", cabin="work", message="跨设备测试消息")
        ev("window.dispatchEvent(new Event('focus'))")
        expect(page.get_by_text("跨设备测试消息", exact=True).last).to_be_visible(timeout=12000)
        ev("say('刚才那一条呢')")
        expect(bar).to_have_count(0)
        assert len(writes) == 3
    ev("calls.deny = true")
    launch.click()
    intro.locator(".voice-begin").click()
    expect(page.locator(".dock-composer textarea")).to_be_editable()
    assert len(writes) == 3 and not errors, errors
    print(width, lang, theme, "navigation, interrupt, mute, follow-up, proposal, pagehide, permission OK", flush=True)


if __name__ == "__main__":
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    with sync_playwright() as pw, closing(pw.chromium.launch(channel="chrome", headless=True)) as browser:
        for lang, theme in (("zh", "light"), ("en", "dark"), ("zh", "dark"), ("en", "light")):
            # Isolate each group so the registration throttle cannot depend on machine speed.
            with TemporaryDirectory(prefix="orbit-talk-") as temp, server(dist, Path(temp)) as origin:
                for width, height in ((1440, 900), (390, 844), (1120, 860), (430, 860)):
                    with closing(browser.new_context(viewport={"width": width, "height": height}, is_mobile=width < 500,
                                 has_touch=width < 500, service_workers="block", reduced_motion="reduce", locale=lang)) as ctx:
                        verify(ctx, origin, width, lang, theme)
