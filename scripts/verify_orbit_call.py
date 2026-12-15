"""Verify only OrbitCall in Chromium. All media, signaling and chat are local fixtures."""

import argparse
import json
import mimetypes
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
import { OrbitCall } from "/@fs@ROOT@/src/components/OrbitCall.tsx";
import "/@fs@ROOT@/src/styles/prism-design.css";

const keys = {
@STRINGS@
};
const locale = new URLSearchParams(location.search).get("locale");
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
      <OrbitCall onText={text => { window.handoffs.push(text); out.textContent = text; }} />
    </form>
  </AppContext.Provider>
);
"""

MOCKS = """
window.handoffs = [];
window.submits = 0;
const mocks = window.callMocks = {
  requests: [], tracks: [], peers: [], recognitionStarts: 0, recognitionAborts: 0,
  speakCount: 0, quiet: false, recognizer: null, hidden: false, rejectMic: false,
};
Object.defineProperty(document, "hidden", { configurable: true, get: () => mocks.hidden });
Object.defineProperty(navigator.mediaDevices, "getUserMedia", {
  value: async () => {
    if (mocks.rejectMic) throw new DOMException("fixture denied", "NotAllowedError");
    const track = { enabled: true, stopped: false, stop() { this.stopped = true; } };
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


def run_page(browser, origin, assets, width, height, locale, theme):
    context = browser.new_context(viewport={"width": width, "height": height}, service_workers="block",
                                  has_touch=width <= 430, is_mobile=width <= 430)
    context.add_init_script(MOCKS)
    page = context.new_page()
    errors = []
    provider_calls = []
    leases = {}
    settings = {"realtime": True, "seconds": 600, "turns": 3, "output_tokens_per_reply": 160}
    page.on("pageerror", lambda error: errors.append(str(error)))

    def route_request(route):
        url = route.request.url
        if not url.startswith(origin + "/"):
            errors.append("unexpected outbound request: " + url)
            return route.abort()
        path = urlsplit(url).path
        if path == "/api/orbit-call/config":
            return route.fulfill(json=settings)
        if path == "/api/orbit-call":
            operation = route.request.post_data_json["operation_id"]
            assert operation not in leases
            leases[operation] = "active"
            provider_calls.append(operation)
            return route.fulfill(json={"status": "active", "sdp": "v=0", "remaining_seconds": 599})
        if path.startswith("/api/orbit-call/"):
            operation = path.split("/")[3]
            if path.endswith("/end"):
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

    launch.click()
    expect(start).to_be_enabled()
    expect_within()
    assert not provider_calls
    assert_capture("none")
    expect(handoff).to_be_disabled()
    expect(panel).to_contain_text("OpenAI")
    expect(panel).to_contain_text("Airport and Kyoto travel" if locale == "en" else "机场与京都行程")
    start.click()
    expect(button("Mute", "静音")).to_be_visible()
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
    expect(panel).to_contain_text("Notification request cancelled" if locale == "en" else "消息发送请求已撤销")
    expect(panel.locator(".orbit-call-captions")).not_to_contain_text("STALE RESPONSE")
    expect(field).to_have_value(re.compile("1300"))
    assert "companion" not in field.input_value() and "同行" not in field.input_value()
    emit("response.done", response={"id": "old", "status": "cancelled"})
    assert page.evaluate("callMocks.peers[0].sent.filter(event => event.type === 'response.create').length") == 2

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
    page.evaluate("callMocks.hidden = true; document.dispatchEvent(new Event('visibilitychange'))")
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
    launch.click()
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
        launch.click()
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

    launch.click()
    page.evaluate("callMocks.quiet = true")
    browser_start.click()
    expect(panel).to_contain_text("Microphone unavailable" if locale == "en" else "麦克风不可用")
    fallback = "Text only" if locale == "en" else "只使用文字"
    field.fill(fallback)
    handoff.click()
    assert page.evaluate("handoffs") == [corrected, fallback]
    assert page.evaluate("submits") == 0 and len(provider_calls) == 2
    assert not errors, errors
    context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keys", type=Path, help="Optional dictionary fragment for isolated UI work")
    parser.add_argument("--chromium", type=Path, help="Use an installed Chromium executable")
    options = parser.parse_args()
    strings = options.keys.read_text() if options.keys else "\n".join(
        line for line in (ROOT / "src/i18n/dictionary.ts").read_text().splitlines()
        if line.strip().startswith("voiceCall")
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
