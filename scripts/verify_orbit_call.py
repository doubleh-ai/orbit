"""Verify only OrbitCall in Chromium. All media, signaling and chat are local fixtures."""

import argparse
import json
import mimetypes
import os
import re
import subprocess
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from ui_viewport_gate import _launch_browser

ROOT = Path(__file__).resolve().parents[1] / "web"
VIEWPORTS = ((1440, 900), (1120, 860), (430, 860), (390, 844))

ENTRY = r"""
import { createRoot } from "react-dom/client";
import { AppContext } from "/@fs@ROOT@/src/ctx.ts";
import { setCsrf } from "/@fs@ROOT@/src/api.ts";
import { OrbitCall } from "/@fs@ROOT@/src/components/OrbitCall.tsx";
import "/@fs@ROOT@/src/styles/prism-design.css";

setCsrf("isolated-call-session");
const keys = {
@STRINGS@
};
const locale = new URLSearchParams(location.search).get("locale");
window.interruptedLabel = keys.voiceCallInterrupted?.[locale];
const out = document.querySelector("#handoff");
const ctx = {
  locale, dockMode: "router", cabin: "trips",
  agentPage: { current: { userId: 1, cabin: "trips", selection: { project_id: 7 } } },
  state: { user: { id: 1 }, projects: [{
    id: 7, name: { en: "Airport and Kyoto travel", zh: "机场与京都行程" },
  }] },
  t: (key, values = {}) => (keys[key]?.[locale] ?? key).replace(/\{(\w+)\}/g, (_, id) => values[id]),
  b: value => value[locale],
};
createRoot(document.querySelector("#app")).render(
  <AppContext.Provider value={ctx}>
    <form onSubmit={event => { event.preventDefault(); window.submits++; }}>
      <OrbitCall onTalk={() => { throw new Error("Unexpected live voice chat"); }} onText={text => { window.handoffs.push(text); out.textContent = text; }} />
    </form>
  </AppContext.Provider>
);
"""

MOCKS = """
window.handoffs = [];
window.submits = 0;
const mocks = window.callMocks = {
  requests: [], tracks: [], peers: [], micRequests: 0, recognitionStarts: 0, recognitionAborts: 0,
  speakCount: 0, quiet: false, recognizer: null, hidden: false, rejectMic: false,
};
Object.defineProperty(document, "hidden", { configurable: true, get: () => mocks.hidden });
Object.defineProperty(navigator.mediaDevices, "getUserMedia", {
  value: async () => {
    mocks.micRequests++;
    if (mocks.rejectMic) throw new DOMException("fixture denied", "NotAllowedError");
    const track = {
      kind: "audio", enabled: true, muted: false, readyState: "live", stopped: false,
      stop() { this.readyState = "ended"; this.stopped = true; },
    };
    mocks.tracks.push(track);
    return { getTracks: () => [track], getAudioTracks: () => [track] };
  },
});
window.RTCPeerConnection = class {
  constructor() { mocks.peers.push(this); this.connectionState = "new"; this.sent = []; }
  createDataChannel() {
    const peer = this;
    this.channel = {
      readyState: "connecting",
      send(value) {
        const event = JSON.parse(value);
        peer.sent.push(event);
        if (event.type === "session.update") queueMicrotask(() => peer.emit({ type: "session.updated" }));
        if (event.type === "input_audio_buffer.clear") queueMicrotask(() => peer.emit({ type: "input_audio_buffer.cleared" }));
      },
      close() { this.readyState = "closed"; },
    };
    return this.channel;
  }
  addTrack() {}
  emit(value) { this.channel.onmessage({ data: JSON.stringify(value) }); }
  async createOffer() { return { type: "offer", sdp: "v=0\\r\\nm=audio 9 UDP/TLS/RTP/SAVPF 111\\r\\n" }; }
  async setLocalDescription() {}
  async setRemoteDescription() {
    this.connectionState = "connected";
    this.channel.readyState = "open";
    this.channel.onopen();
  }
  disconnect() { this.connectionState = "disconnected"; this.onconnectionstatechange(); }
  close() { this.connectionState = "closed"; this.closed = true; }
};
window.SpeechRecognition = class {
  constructor() { this.results = []; }
  start() {
    mocks.recognizer = this;
    mocks.recognitionStarts++;
    queueMicrotask(() => this.onerror && mocks.quiet
      ? this.onerror({ error: "not-allowed" }) : this.onstart?.());
  }
  speech() { this.onspeechstart(); }
  text(transcript, isFinal) {
    const index = this.results.findIndex(result => !result.isFinal);
    const changed = index >= 0 ? index : this.results.length;
    this.results[changed] = Object.assign([{ transcript }], { isFinal });
    this.onresult({ resultIndex: changed, results: this.results });
  }
  abort() { mocks.recognitionAborts++; this.onend?.(); }
  stop() { this.onend?.(); }
};
Object.defineProperty(window, "speechSynthesis", { value: {
  speak: () => { mocks.speakCount++; }, cancel: () => {},
  getVoices: () => [{ lang: "en-US", localService: false }].filter(() => false),
}});
"""

NODE = """
import { build } from "@ROOT@/node_modules/vite/dist/node/index.js";
await build({
  root: process.cwd(), configFile: false, cacheDir: ".vite-call-test",
  resolve: { dedupe: ["react", "react-dom"] }, esbuild: { jsx: "automatic" },
  build: { outDir: "build", minify: false, reportCompressedSize: false },
});
"""


def choose_call_draft(panel, press=None):
    """Enter dictation/Realtime, also supporting the direct fallback without browser speech."""
    expect(panel.locator(".voice-intro, .orbit-call-inner")).to_be_visible()
    draft = panel.locator(".voice-intro .voice-draft")
    if draft.is_visible():
        if press is None:
            draft.click()
        else:
            press(draft)
    expect(panel.locator(".orbit-call-editor")).to_be_visible()


def run_page(browser, origin, assets, width, height, locale, theme):
    context = browser.new_context(viewport={"width": width, "height": height}, service_workers="block",
                                  has_touch=width <= 430, is_mobile=width <= 430)
    context.add_init_script(MOCKS)
    page = context.new_page()
    errors = []
    provider_calls = []
    leases = {}
    interrupt_end = set()
    end_attempts = []
    settings = {"realtime": True, "seconds": 600, "turns": 3, "output_tokens_per_reply": 160,
                "starts_remaining": 3, "retry_after_seconds": 0}
    config_reads = 0
    offers = []
    limit_offer = False
    fail_last_offer = False
    delayed_offer = None
    delay_handshake = False
    page.on("pageerror", lambda error: errors.append(str(error)))

    def route_request(route):
        nonlocal config_reads, delayed_offer
        url = route.request.url
        if not url.startswith(origin + "/"):
            errors.append("unexpected outbound request: " + url)
            return route.abort()
        path = urlsplit(url).path
        if path == "/api/orbit-call/config":
            assert route.request.method == "GET"
            config_reads += 1
            return route.fulfill(json=settings)
        if path == "/api/orbit-call":
            assert route.request.method == "POST"
            operation = route.request.post_data_json["operation_id"]
            assert operation not in leases and operation not in offers
            offers.append(operation)
            if limit_offer:
                return route.fulfill(json={"status": "limited", "starts_remaining": 0, "retry_after_seconds": 60})
            if delay_handshake:
                settings.update(starts_remaining=0, retry_after_seconds=60)
                leases[operation] = "starting"
                delayed_offer = route
                return
            if fail_last_offer:
                settings.update(starts_remaining=0, retry_after_seconds=60)
                leases[operation] = "failed"
                return route.fulfill(json={"status": "failed"})
            leases[operation] = "active"
            provider_calls.append(operation)
            return route.fulfill(json={"status": "active", "sdp": "v=0", "remaining_seconds": 599})
        if path.startswith("/api/orbit-call/"):
            operation = path.split("/")[3]
            if path.endswith("/end"):
                end_attempts.append(operation)
                if operation in interrupt_end:
                    interrupt_end.remove(operation)
                    return route.abort("internetdisconnected")
                leases[operation] = "ended"
            return route.fulfill(json={"status": leases.get(operation, "missing")})
        if path.startswith("/api/"):
            errors.append("unexpected chat or workspace API request: " + url)
            return route.abort()
        if path in assets:
            file = assets[path]
            return route.fulfill(path=file, content_type=mimetypes.guess_type(file.name)[0] or "application/octet-stream")
        return route.fulfill(status=404)

    page.route("**/*", route_request)
    page.goto(f"{origin}/?locale={locale}")
    page.evaluate("(theme) => document.documentElement.classList.toggle('dark', theme === 'dark')", theme)
    panel = page.get_by_role("dialog")
    launch = page.locator(".orbit-call-launch")
    field = panel.locator("textarea")
    handoff = panel.locator(".orbit-call-editor .primary")
    start = panel.locator(".orbit-call-privacy .primary")

    def open_call():
        launch.click()
        choose_call_draft(panel)

    def button(en, zh):
        return panel.get_by_role("button", name=en if locale == "en" else zh, exact=True)

    def expect_within():
        box = panel.bounding_box()
        assert box and 0 <= box["x"] and box["x"] + box["width"] <= width + 1, box
        cards = panel.locator(".orbit-call-status, .orbit-call-transcript, .orbit-call-editor")
        for item in cards.all() + panel.get_by_role("button").all() + [field]:
            item_box = item.bounding_box()
            assert item_box, item
            assert box["x"] <= item_box["x"] <= item_box["x"] + item_box["width"] <= box["x"] + box["width"] + 1
        assert field.bounding_box()["width"] >= 140 and box["height"] <= height + 1

    def assert_capture(expected):
        if expected == "none":
            assert page.evaluate("callMocks.tracks.length === 0 && callMocks.recognitionStarts === 0")
        else:
            assert page.evaluate("(status) => callMocks.tracks.at(-1)[status]", expected)

    def emit(kind, **args):
        page.evaluate("(event) => callMocks.peers.at(-1).emit(event)", {"type": kind, **args})

    open_call()
    expect(start).to_be_enabled()
    expect_within()
    assert not provider_calls
    assert_capture("none")
    expect(handoff).to_be_disabled()
    expect(panel).to_contain_text("OpenAI")
    expect(panel.locator(".orbit-call-status")).to_contain_text(
        "每通最长 10:00 · 最多回复 3 次" if locale == "zh" else "Up to 10:00 and 3 replies per call")
    expect(panel).to_contain_text("Airport and Kyoto travel" if locale == "en" else "机场与京都行程")
    start.click()
    expect(button("Mute", "静音")).to_be_visible()
    expect(panel.locator(".orbit-call-status")).to_contain_text(
        "本次还可回复 3 次" if locale == "zh" else "Replies left this call · 3")
    assert_capture("enabled")
    expect_within()
    assert len(provider_calls) == 1

    sample = ("I arrived in Osaka. Log the airport bus fare at 1,500 JPY and tell my companions I arrived."
              if locale == "en" else "刚到大阪，帮我记一下机场大巴一千五百日元，顺便告诉同行我到了。")
    change = ("Wait, make that thirteen hundred, don't send the message."
              if locale == "en" else "等一下，是一千三，别发消息。")
    emit("input_audio_buffer.speech_started", item_id="first")
    emit("conversation.item.input_audio_transcription.delta", item_id="first", delta=sample[:24])
    expect(panel.locator(".orbit-call-captions")).to_contain_text(sample[:24])
    expect(handoff).to_be_disabled()
    emit("conversation.item.input_audio_transcription.completed", item_id="first", transcript=sample)
    expect(field).to_have_value(sample)
    assert page.evaluate("callMocks.peers[0].sent.filter(event => event.type === 'response.create').length") == 1

    emit("response.created", response={"id": "old", "status": "in_progress"})
    emit("output_audio_buffer.started", response_id="old")
    expect(button("Stop playback", "停止播放")).to_be_visible()
    # Microphone controls must not hide the interrupt button while the
    # speaker still plays a remote reply.
    for first, second in [
        (("Mute", "静音"), ("Unmute", "取消静音")),
        (("Push-to-talk mode", "按住说话模式"),) * 2,
    ]:
        button(*first).click()
        assert not page.evaluate("callMocks.tracks.at(-1).enabled")
        button(*second).click()
        assert_capture("enabled")
        assert not page.evaluate("document.querySelector('.orbit-call audio').muted")
        expect(button("Stop playback", "停止播放")).to_be_visible()
    emit("response.output_audio_transcript.delta", item_id="reply", response_id="old", delta="1500")
    emit("input_audio_buffer.speech_started", item_id="correction")
    expect(button("Stop playback", "停止播放")).to_be_hidden()
    assert page.evaluate("document.querySelector('.orbit-call audio').muted")
    assert page.evaluate("""callMocks.peers[0].sent.some(event => event.type === 'response.cancel' && event.response_id === 'old')
                         && callMocks.peers[0].sent.some(event => event.type === 'output_audio_buffer.clear')""")
    expect(handoff).to_be_disabled()
    emit("response.output_audio_transcript.done", item_id="reply", response_id="old", transcript="STALE RESPONSE")
    emit("conversation.item.input_audio_transcription.completed", item_id="correction", transcript=change)
    expect(panel).to_contain_text("1,500 → 1,300 JPY")
    expect(panel).to_contain_text("Removed the request to send a message from the draft" if locale == "en" else "已从草稿移除发消息的要求")
    expect(panel.locator(".orbit-call-captions")).not_to_contain_text("STALE RESPONSE")
    expect(field).to_have_value(re.compile("1300"))
    assert "companion" not in field.input_value() and "同行" not in field.input_value()
    emit("response.done", response={"id": "old", "status": "cancelled"})
    assert page.evaluate("callMocks.peers[0].sent.filter(event => event.type === 'response.create').length") == 2

    emit("response.created", response={"id": "second", "status": "in_progress"})
    emit("output_audio_buffer.started", response_id="second")
    button("Mute", "静音").click()
    button("Unmute", "取消静音").click()
    button("Stop playback", "停止播放").click()
    expect(button("Stop playback", "停止播放")).to_be_hidden()
    assert page.evaluate("document.querySelector('.orbit-call audio').muted")
    assert page.evaluate("""callMocks.peers[0].sent.filter(e => e.type === 'response.cancel' && e.response_id === 'second').length === 1
                         && callMocks.peers[0].sent.filter(e => e.type === 'output_audio_buffer.clear').length === 2""")

    page.evaluate("callMocks.peers[0].disconnect()")
    expect(start).to_be_visible()
    assert_capture("stopped")
    expect(field).to_have_value(re.compile("1300"))
    start.click()
    expect(button("Mute", "静音")).to_be_visible()
    assert len(provider_calls) == 2 and provider_calls[0] != provider_calls[1]
    assert leases[provider_calls[0]] == "ended"
    assert page.evaluate("callMocks.peers[1].sent.length") == 0
    button("Mute", "静音").click()
    assert not page.evaluate("callMocks.tracks.at(-1).enabled")
    button("Unmute", "取消静音").click()
    assert_capture("enabled")
    button("Push-to-talk mode", "按住说话模式").click()
    assert not page.evaluate("callMocks.tracks.at(-1).enabled")
    hold = button("Hold to speak", "按住说")
    hold.focus()
    page.keyboard.down("Space")
    page.wait_for_function("callMocks.tracks.at(-1).enabled")
    expect(handoff).to_be_disabled()
    page.wait_for_timeout(170)
    page.keyboard.up("Space")
    page.wait_for_function("callMocks.peers[1].sent.some(event => event.type === 'input_audio_buffer.commit')")
    emit("input_audio_buffer.committed", item_id="manual")
    manual = "I paid the fare." if locale == "en" else "车费是我付的。"
    emit("conversation.item.input_audio_transcription.completed", item_id="manual", transcript=manual)
    expect(field).to_have_value(re.compile(re.escape(manual)))
    assert not page.evaluate("callMocks.tracks.at(-1).enabled")
    emit("response.created", response={"id": "background", "status": "in_progress"})
    emit("output_audio_buffer.started", response_id="background")
    expect(button("Stop playback", "停止播放")).to_be_visible()
    page.evaluate("callMocks.hidden = true; document.dispatchEvent(new Event('visibilitychange'))")
    expect(button("Stop playback", "停止播放")).to_be_hidden()
    assert_capture("stopped")
    expect(start).to_be_visible()
    page.evaluate("callMocks.hidden = false; document.dispatchEvent(new Event('visibilitychange'))")
    assert len(provider_calls) == 2
    assert page.evaluate("handoffs.length === 0 && submits === 0")
    corrected = field.input_value()
    handoff.click()
    expect(panel).to_be_hidden()
    assert page.evaluate("handoffs") == [corrected]
    assert page.evaluate("submits") == 0
    assert not errors, errors

    settings["realtime"] = False
    open_call()
    browser_start = button("Start browser dictation", "开始浏览器听写")
    expect(browser_start).to_be_visible()
    expect(start).to_be_hidden()
    browser_start.click()
    button("Mute", "静音").wait_for()
    page.evaluate("callMocks.recognizer.speech()")
    page.evaluate("(input) => callMocks.recognizer.text(input, true)", sample)
    expect(field).to_have_value(sample)
    page.evaluate("callMocks.recognizer.speech()")
    expect(handoff).to_be_disabled()
    page.evaluate("(input) => callMocks.recognizer.text(input, true)", change)
    expect(field).to_have_value(re.compile("1300"))
    button("Mute", "静音").click()
    assert page.evaluate("callMocks.recognitionAborts") == 1
    button("Read draft with system speech", "用系统语音读草稿").click()
    assert page.evaluate("callMocks.speakCount") == 1
    button("Stop playback", "停止播放").click()
    button("End call", "结束通话").click()
    expect(field).to_have_value(re.compile("1300"))
    page.keyboard.press("Escape")
    expect(panel).to_be_hidden()

    # One final transcript can contain the original amount, correction and
    # cancellation. A second price on the original must require manual review.
    for extra in ("", "Taxi 700 JPY. " if locale == "en" else "另有出租车700日元，"):
        open_call()
        browser_start.click()
        button("Mute", "静音").wait_for()
        page.evaluate("callMocks.recognizer.speech()")
        transcript = extra + sample + " " + change
        page.evaluate("(input) => callMocks.recognizer.text(input, true)", transcript)
        button("End call", "结束通话").click()
        if extra:
            expect(field).to_have_value(transcript)
            expect(handoff).to_be_disabled()
        else:
            expect(field).to_have_value(re.compile("1300"))
            assert not re.search(r"companion|tell|1,?500|同行|一千五百", field.input_value(), re.I)
            expect(handoff).to_be_enabled()
        page.keyboard.press("Escape")
        expect(panel).to_be_hidden()

    if locale == "zh" and theme == "light" and width in (1440, 390):
        for initial, revision, expected in (
            ("车费80元，发给小王", "不用发了，改成75元", ["75元"]),
            ("车费80元，跟同行说我到了", "别发消息", ["80元"]),
            ("车费1500日元，告诉同行我到了，给妈妈发个微信", "改成1300日元，别发消息", None),
            ("Log the fare at 80 CNY, tell Alex I arrived, ping Dave on Slack", "Don't send the message", None),
            ("车费1500日元，告诉同行和酒店", "别发消息给酒店", None),
            ("车费80元", "改成七十八块五", ["78.5元"]),
            ("车费80元", "改成10公里", None),
            ("车费80元", "改成三百五十，提醒我买票", None),
            ("车费1500日元，明早8点提醒我联系酒店，先放待记。", "改成9点，别发消息给酒店。",
             ["1500日元", "明早9点提醒我联系酒店"]),
            ("车费1500日元，两人分，先待记，明早8点提醒我联系酒店。", "改成3个人分。",
             ["1500日元", "3个人分", "明早8点提醒我联系酒店"]),
            ("车费1500日元，明早8点提醒我联系酒店，先记在草稿。", "改成1300日元。",
             ["1300日元", "明早8点提醒我联系酒店"]),
            ("车费80元，发消息给同行，先放待记，明早7点提醒我联系酒店。", "实际是76元。别发消息，只保留自己的提醒。",
             ["76元", "明早7点提醒我联系酒店"]),
            ("车费760泰铢待记，明早8点提醒我联系酒店。", "改成九点半，车费两个人分。",
             ["760泰铢", "明早九点半提醒我联系酒店", "两个人分"]),
            ("车费1500日元，明早8点提醒我联系酒店。", "改成9。", None),
            ("车费1500日元，明早8点提醒我联系酒店。", "改成1300泰铢。", None),
        ):
            open_call()
            browser_start.click()
            button("Mute", "静音").wait_for()
            for transcript in (initial, revision):
                page.evaluate("callMocks.recognizer.speech()")
                page.evaluate("(input) => callMocks.recognizer.text(input, true)", transcript)
            button("End call", "结束通话").click()
            if expected:
                expect(handoff).to_be_enabled()
                value = field.input_value()
                assert all(fragment in value for fragment in expected) and "发消息" not in value, value
                assert "小王" not in value and "跟同行说" not in value, value
                if "76元" in expected:
                    expect(panel).to_contain_text("80 → 76 CNY")
            else:
                expect(handoff).to_be_disabled()
                expect(field).to_have_value(initial)
                expect(panel.locator(".orbit-call-review")).to_contain_text(revision)
            page.keyboard.press("Escape")
            expect(panel).to_be_hidden()

    open_call()
    page.evaluate("callMocks.quiet = true")
    browser_start.click()
    expect(panel).to_contain_text("Microphone unavailable" if locale == "en" else "麦克风不可用")
    fallback = "Text only" if locale == "en" else "只使用文字"
    field.fill(fallback)
    handoff.click()
    assert page.evaluate("handoffs") == [corrected, fallback]
    assert page.evaluate("submits") == 0 and len(provider_calls) == 2
    # A final browser result stays provisional until this particular input
    # is released. A different key and an unrelated touch must not release it.
    page.evaluate("callMocks.quiet=false")
    open_call()
    browser_start.click()
    button("Push-to-talk mode", "按住说话模式").click()
    hold.focus()
    page.keyboard.down("Space")
    page.keyboard.down("Space")
    page.evaluate("callMocks.recognizer.speech();callMocks.recognizer.text('DROPPED',true)")
    page.keyboard.press("Enter")
    panel.locator('[aria-pressed=true]').last.dispatch_event("pointercancel", {"pointerId": 89})
    expect(field).to_have_value("")
    panel.locator(".orbit-call-editor textarea").focus()
    page.keyboard.up("Space")
    expect(field).to_have_value("")
    expect(panel.locator(".orbit-call-captions")).not_to_contain_text("DROPPED")
    hold.focus()
    page.keyboard.down("Space")
    page.evaluate("callMocks.recognizer.speech();callMocks.recognizer.text('keep this',true)")
    page.keyboard.up("Space")
    expect(field).to_have_value("keep this")
    expect(handoff).to_be_enabled()
    button("Read draft with system speech", "用系统语音读草稿").click()
    expect(button("Stop playback", "停止播放")).to_be_visible()
    button("Push-to-talk mode", "按住说话模式").click()
    expect(button("Stop playback", "停止播放")).to_have_count(0)
    page.keyboard.press("Escape")
    # A normal release without a final transcript must not discard the
    # correction or enable an older draft. Intentional cancellation above does.
    open_call()
    browser_start.click()
    button("Push-to-talk mode", "按住说话模式").click()
    field.fill(sample)
    hold.focus()
    page.keyboard.down("Space")
    page.evaluate("callMocks.recognizer.speech()")
    page.evaluate("text => callMocks.recognizer.text(text,false)", change)
    page.keyboard.up("Space")
    expect(panel.locator(".orbit-call-captions")).to_contain_text(change)
    expect(panel.locator(".orbit-call-review")).to_be_visible()
    expect(field).to_have_value(sample)
    expect(handoff).to_be_disabled()
    field.fill("checked")
    expect(handoff).to_be_enabled()
    page.keyboard.press("Escape")
    # A normal hold can end with no speech_started or transcript at all.
    # In that case pending[] is empty, but the attempted correction still
    # needs attention. A deliberate cancellation must not lock the old draft.
    keep = button("Keep original draft", "保留原稿")
    for mode in ("cancel", "silent", "nomatch", "commit-empty", "short", "later", "empty"):
        settings["realtime"] = mode in ("commit-empty", "short")
        open_call()
        (start if settings["realtime"] else browser_start).click()
        button("Push-to-talk mode", "按住说话模式").click()
        if mode != "empty":
            field.fill(sample)
        hold.focus()
        page.keyboard.down("Space")
        expect(handoff).to_be_disabled()
        if mode == "empty":
            page.keyboard.up("Space")
            expect(panel.locator(".orbit-call-status")).to_contain_text(
                "Couldn’t transcribe this turn" if locale == "en" else "这句话没听清")
            expect(keep).to_have_count(0)
            page.keyboard.down("Space")
            page.evaluate("text => callMocks.recognizer.text(text,true)", sample)
        elif mode == "cancel":
            field.focus()  # Blur explicitly cancels this hold.
        elif mode == "nomatch":
            page.evaluate("callMocks.recognizer.onnomatch(); callMocks.recognizer.onend()")
        elif mode == "commit-empty":
            page.wait_for_function("callMocks.tracks.at(-1).enabled")
            page.wait_for_timeout(180)
        page.keyboard.up("Space")
        if mode == "commit-empty":
            page.wait_for_function("callMocks.peers.at(-1).sent.some(e => e.type === 'input_audio_buffer.commit')")
            emit("error", error={"code": "input_audio_buffer_commit_empty"})
            assert not page.evaluate("callMocks.peers.at(-1).sent.some(e => e.type === 'response.create')")
        expect(field).to_have_value(sample)
        if mode in ("cancel", "empty"):
            expect(panel.locator(".orbit-call-review")).to_have_count(0)
            expect(handoff).to_be_enabled()
        else:
            expect(panel.locator(".orbit-call-review")).to_be_visible()
            expect(handoff).to_be_disabled()
            expect(keep).to_be_enabled()
            expect_within()
            if mode == "silent" and (out := os.getenv("ORBIT_ACCEPTANCE_DIR")):
                page.screenshot(path=Path(out) / f"missing-{width}-{locale}-{theme}.png", animations="disabled")
            if mode == "short":
                assert not page.evaluate("callMocks.peers.at(-1).sent.some(e => e.type === 'input_audio_buffer.commit')")
            if mode in ("silent", "commit-empty"):
                keep.click()
                expect(field).to_have_value(sample)
            else:
                if mode == "later":
                    page.keyboard.down("Space")
                    page.evaluate("text => callMocks.recognizer.text(text,true)", change)
                    page.keyboard.up("Space")
                    expect(handoff).to_be_disabled()
                    expect(keep).to_have_count(0)
                    expect(panel.locator(".orbit-call-captions")).to_contain_text(change)
                field.fill("Fare 1300 JPY" if locale == "en" else "车费1300日元")
            expect(keep).to_have_count(0)
            expect(handoff).to_be_enabled()
        page.keyboard.press("Escape")
        expect(panel).to_be_hidden()
    assert page.evaluate("handoffs") == [corrected, fallback] and page.evaluate("submits") == 0
    # If the earlier turn stalls, do not drop the second confirmed utterance
    # on disconnect, or silently hand off the incomplete pair to the composer.
    settings["realtime"] = True
    open_call()
    start.click()
    button("Mute", "静音").wait_for()
    emit("input_audio_buffer.speech_started", item_id="gap")
    emit("input_audio_buffer.speech_started", item_id="second")
    emit("conversation.item.input_audio_transcription.completed", item_id="second", transcript="keep second")
    expect(handoff).to_be_disabled()
    page.evaluate("callMocks.peers.at(-1).disconnect()")
    expect(field).to_have_value("keep second")
    expect(handoff).to_be_disabled()
    field.fill("checked second")
    expect(handoff).to_be_enabled()
    page.keyboard.press("Escape")
    # Arrival order must not decide which expense a correction edits.
    def begin():
        open_call()
        start.click()
        button("Mute", "静音").wait_for()

    cost, correction = "车费1500日元", "改成1300日元"
    for fail in (True, False):
        begin()
        field.fill(cost)
        emit("input_audio_buffer.speech_started", item_id="first")
        emit("input_audio_buffer.speech_started", item_id="second")
        emit("conversation.item.input_audio_transcription.completed", item_id="second", transcript=correction)
        if fail:
            emit("conversation.item.input_audio_transcription.failed", item_id="first")
        else:
            emit("conversation.item.input_audio_transcription.completed", item_id="first", transcript="另记一笔晚餐")
        gap = "这句话没听清" if locale == "zh" else "Couldn’t transcribe this turn"
        expect(panel.locator(".orbit-call-caption p")).to_have_text([gap if fail else "另记一笔晚餐", correction])
        expect(field).to_have_value(cost if fail else cost + "\n另记一笔晚餐")
        expect(handoff).to_be_disabled()
        page.keyboard.press("Escape")

    begin()
    field.fill(cost)
    emit("input_audio_buffer.speech_started", item_id="late")
    field.fill("记一笔早餐700日元")
    emit("conversation.item.input_audio_transcription.completed", item_id="late", transcript=correction)
    expect(field).to_have_value("记一笔早餐700日元")
    expect(handoff).to_be_disabled()
    expect(panel.locator(".orbit-call-review")).to_be_visible()
    captions = panel.locator(".orbit-call-captions")
    for j in range(8):
        emit("input_audio_buffer.speech_started", item_id=str(j))
        emit("conversation.item.input_audio_transcription.completed", item_id=str(j), transcript=f"记录第 {j} 个旅行行程")
    expect(captions).to_contain_text("记录第 7 个旅行行程")
    assert captions.evaluate("el => el.scrollTop > 0 && el.scrollHeight - el.scrollTop - el.clientHeight <= 1")
    captions.evaluate("el => {el.scrollTop = 0; el.dispatchEvent(new Event('scroll'))}")
    emit("input_audio_buffer.speech_started", item_id="reading")
    emit("conversation.item.input_audio_transcription.completed", item_id="reading", transcript="继续")
    expect(captions).to_contain_text("继续")
    assert captions.evaluate("el => el.scrollTop") == 0
    button("End call", "结束通话").click()
    field.fill("午餐700日元，早餐300日元")
    panel.locator(".orbit-call-editor input").fill(correction)
    panel.locator(".orbit-call-editor input + button").click()
    expect(field).to_have_value("午餐700日元，早餐300日元")
    expect(panel.locator(".orbit-call-review")).to_contain_text(correction)
    expect(handoff).to_be_disabled()
    page.keyboard.press("Escape")
    # Closing the panel offline must not lose the original hangup. Network
    # restoration must neither capture again nor retry under a new identity.
    for expired in (False, True):
        begin()
        operation = provider_calls[-1]
        interrupt_end.add(operation)
        before = page.evaluate("[callMocks.tracks.length, callMocks.peers.length, callMocks.recognitionStarts]")
        with page.expect_event("requestfailed", predicate=lambda req: req.url.endswith(f"/{operation}/end")):
            page.evaluate("window.dispatchEvent(new Event('offline'))")
        assert_capture("stopped")
        expect(panel.locator(".orbit-call-status")).not_to_contain_text("剩余时间" if locale == "zh" else "Time left")
        assert page.evaluate("callMocks.peers.at(-1).closed")
        page.keyboard.press("Escape")
        expect(panel).to_be_hidden()
        assert end_attempts.count(operation) == 1 and leases[operation] == "active"
        if expired:
            page.evaluate("window.dispatchEvent(new CustomEvent('orbit:session-invalidated', {detail:{expired:true}}))")
        else:
            with page.expect_response(lambda resp: resp.url.endswith(f"/{operation}/end")):
                page.evaluate("for(let i=0;i<3;i++) window.dispatchEvent(new Event('online'))")
        page.evaluate("window.dispatchEvent(new Event('online'))")
        # Round-trip through the same intercepted origin to flush pending work.
        page.evaluate("fetch('/api/orbit-call/config').then(r=>r.json())")
        assert end_attempts.count(operation) == (1 if expired else 2)
        assert leases[operation] == ("active" if expired else "ended")
        assert provider_calls[-1] == operation
        assert page.evaluate("[callMocks.tracks.length, callMocks.peers.length, callMocks.recognitionStarts]") == before

    if width in (1440, 390):
        def capture_counts():
            return (*page.evaluate("[callMocks.micRequests, callMocks.recognitionStarts]"), len(offers), len(provider_calls))

        def screenshot(name):
            if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
                page.screenshot(path=Path(out) / f"call-{name}-{width}-{locale}-{theme}.png", animations="disabled")

        def dismiss():
            page.keyboard.press("Escape")
            expect(panel).to_be_hidden()

        draft = "明早提醒我买车票" if locale == "zh" else "Remind me to buy tickets tomorrow morning."
        interrupted = page.evaluate("window.interruptedLabel")
        assert interrupted, "missing voiceCallInterrupted translation"

        # The microphone can disappear while the page remains visible.
        begin()
        field.fill(draft)
        operation = provider_calls[-1]
        before = capture_counts()
        with page.expect_response(lambda resp: resp.url.endswith(f"/{operation}/end")):
            page.evaluate("""() => {
                const track = callMocks.tracks.at(-1);
                track.muted = true;
                track.onmute(new Event('mute'));
            }""")
        expect(panel.locator(".orbit-call-status")).to_contain_text(interrupted)
        assert_capture("stopped")
        assert page.evaluate("callMocks.peers.at(-1).closed")
        assert end_attempts.count(operation) == 1 and leases[operation] == "ended"
        expect(field).to_have_value(draft)
        expect(start).to_be_enabled()
        expect_within()
        screenshot("interrupted")
        page.wait_for_timeout(450)
        assert capture_counts() == before
        dismiss()

        # A system abort is followed by end. Neither the auto-restart timer
        # nor releasing a held key may reopen capture or commit a partial turn.
        settings["realtime"] = False
        for manual in (False, True):
            open_call()
            browser_start.click()
            button("Mute", "静音").wait_for()
            field.fill(draft)
            if manual:
                button("Push-to-talk mode", "按住说话模式").click()
                hold.focus()
                page.keyboard.down("Space")
                page.evaluate("callMocks.recognizer.speech(); callMocks.recognizer.text('UNRELEASED', true)")
            before = capture_counts()
            page.evaluate("""() => {
                const current = callMocks.recognizer;
                const end = current.onend;
                current.onerror({error:'aborted'});
                end.call(current);
            }""")
            if manual:
                page.keyboard.up("Space")
            page.wait_for_timeout(450)  # Longer than the 300 ms browser restart delay.
            assert capture_counts() == before
            expect(panel.locator(".orbit-call-status")).to_contain_text(interrupted)
            expect(field).to_have_value(draft)
            expect(browser_start).to_be_enabled()
            dismiss()

        # A fresh quota check may restore the button, but never start a call.
        cooldown = panel.get_by_test_id("call-cooldown")
        settings.update(realtime=True, starts_remaining=0, retry_after_seconds=3)
        before = capture_counts()
        reads = config_reads
        open_call()
        expect(cooldown).to_be_visible()
        expect(start).to_be_hidden()
        expect(panel).not_to_contain_text("OpenAI")
        expect(cooldown).to_contain_text("0:03")
        assert config_reads == reads + 1 and capture_counts() == before
        settings.update(starts_remaining=1, retry_after_seconds=0)
        expect(cooldown).to_contain_text(re.compile(r"0:0[12]"), timeout=2600)
        expect(start).to_be_hidden()
        assert config_reads == reads + 1 and capture_counts() == before
        expect(start).to_be_enabled(timeout=5000)
        expect(cooldown).to_be_hidden()
        assert config_reads == reads + 2 and capture_counts() == before

        # A different tab consumed the last slot between refresh and click.
        field.fill(draft)
        settings.update(starts_remaining=0, retry_after_seconds=60)
        start.click()
        expect(cooldown).to_contain_text(re.compile(r"1:00|0:59"))
        expect(start).to_be_hidden()
        expect(browser_start).to_be_enabled()
        expect(field).to_have_value(draft)
        assert config_reads == reads + 3 and capture_counts() == before
        expect_within()
        screenshot("cooldown")
        dismiss()

        # A race after the preflight GET can still reject the final offer.
        # This POST must drop the track and use the server's new cooldown.
        settings.update(starts_remaining=1, retry_after_seconds=0)
        open_call()
        expect(start).to_be_enabled()
        field.fill(draft)
        limit_offer = True
        reads = config_reads
        start.click()
        expect(cooldown).to_contain_text(re.compile(r"1:00|0:59"))
        expect(start).to_be_hidden()
        expect(field).to_have_value(draft)
        assert_capture("stopped")
        assert page.evaluate("callMocks.peers.at(-1).closed")
        mic, speech, posted, providers = before
        assert config_reads == reads + 1 and capture_counts() == (mic + 1, speech, posted + 1, providers)
        assert offers[-1] not in end_attempts
        dismiss()

        # A failed final attempt still counts. Refresh the window and leave
        # the editor intact without dialling again.
        limit_offer = False
        fail_last_offer = True
        open_call()
        expect(start).to_be_enabled()
        field.fill(draft)
        reads = config_reads
        start.click()
        expect(cooldown).to_contain_text(re.compile(r"1:00|0:59"))
        expect(start).to_be_hidden()
        expect(field).to_have_value(draft)
        assert_capture("stopped")
        assert config_reads == reads + 2 and capture_counts() == (mic + 2, speech, posted + 2, providers)
        dismiss()

        # Hanging up before the answer arrives can also spend the last start.
        settings.update(starts_remaining=1, retry_after_seconds=0)
        fail_last_offer = False
        delay_handshake = True
        open_call()
        expect(start).to_be_enabled()
        field.fill(draft)
        with page.expect_request(lambda r: r.url.endswith("/api/orbit-call")):
            start.click()
        button("End call", "结束通话").click()
        expect(cooldown).to_be_visible()
        assert delayed_offer and leases[offers[-1]] == "ended"
        delayed_offer.fulfill(json={"status": "failed"})
        expect(start).to_be_hidden()
        assert_capture("stopped")
        expect(field).to_have_value(draft)
        dismiss()

    assert page.evaluate("handoffs") == [corrected, fallback] and page.evaluate("submits") == 0
    assert not errors, errors
    context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keys", type=Path, help="Optional dictionary fragment for isolated UI work")
    parser.add_argument("--chromium", type=Path, help="Use an installed Chromium executable")
    options = parser.parse_args()
    if out := os.getenv("ORBIT_ACCEPTANCE_DIR"):
        Path(out).mkdir(parents=True, exist_ok=True)
    strings = options.keys.read_text() if options.keys else "\n".join(
        line for line in (ROOT / "src/i18n/dictionary.ts").read_text().splitlines()
        if line.strip().startswith(("voiceCall", "talk"))
    )
    with TemporaryDirectory(prefix="orbit-call-browser-") as temporary:
        folder = Path(temporary)
        (folder / "node_modules").symlink_to(ROOT / "node_modules", target_is_directory=True)
        (folder / "build.mjs").write_text(NODE.replace("@ROOT@", str(ROOT)))
        (folder / "entry.tsx").write_text(ENTRY.replace("/@fs@ROOT@", str(ROOT)).replace("@STRINGS@", strings))
        (folder / "index.html").write_text(
            '<!doctype html><html><head><meta charset="utf-8" />'
            '<meta name="viewport" content="width=device-width, initial-scale=1" /></head>'
            '<body><div id="app"></div><output id="handoff"></output>'
            '<script type="module" src="/entry.tsx"></script></body></html>'
        )
        subprocess.run(["node", "build.mjs"], cwd=folder, check=True)
        build = folder / "build"
        assets = {"/" + file.relative_to(build).as_posix(): file for file in build.rglob("*") if file.is_file()}
        assets["/"] = assets["/index.html"]
        with sync_playwright() as playwright:
            browser = (playwright.chromium.launch(executable_path=options.chromium) if options.chromium
                       else _launch_browser(playwright))
            for (width, height), locale, theme in product(VIEWPORTS, ("zh", "en"), ("light", "dark")):
                run_page(browser, "https://orbit-call.test", assets, width, height, locale, theme)
                print(f"PASS {width}x{height} {locale} {theme}", flush=True)
            browser.close()
        print(json.dumps({"ok": True, "cases": 16, "live_provider_requests": 0, "chat_sends": 0}))


if __name__ == "__main__":
    main()
