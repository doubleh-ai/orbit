"""Exercise short dictation in the built Orbit UI with synthetic tracks, no devices or remote requests."""
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_workspace_sync import ROOT, server


MOCK = r"""
const mic = window.fixtureMic = {
  pending: [], tracks: [], starts: 0, requests: [], replies: [], hidden: false,
  grant(state) { this.pending.splice(0).forEach(fn => fn(state)); },
  interrupt(event) {
    const track = this.tracks.at(-1);
    if (event === "mute") track.muted = true;
    if (event === "ended") track.readyState = "ended";
    // Plain EventTarget does not call MediaStreamTrack's event-handler properties.
    track["on" + event](new Event(event));
  },
  rememberTrack() {
    const track = this.tracks.at(-1);
    const {onmute, onended} = track;
    // Model callbacks already queued before the old handlers were detached.
    this.replayTrack = () => {
      onmute.call(track, new Event("mute"));
      onended.call(track, new Event("ended"));
    };
  },
  reply() { this.replies.splice(0).forEach(fn => fn()); },
  offline() {
    Object.defineProperty(navigator, "onLine", {configurable:true, value:false});
    window.dispatchEvent(new Event("offline"));
  },
  hide(hidden) { this.hidden = hidden; document.dispatchEvent(new Event("visibilitychange")); },
  stats() { return {starts:this.starts, live:this.tracks.filter(t=>t.readyState==="live").length,
                     requests:this.requests, pending:this.pending.length}; }
};
Object.defineProperty(document, "hidden", {get:()=>mic.hidden});
Object.defineProperty(document, "visibilityState", {get:()=>mic.hidden?"hidden":"visible"});
const timer = window.setTimeout.bind(window);
window.setTimeout = (fn,ms,...args) => {
  const id = timer(fn,ms,...args);
  if(mic.watchGrant && ms === 45000) {
    mic.watchGrant = false;
    mic.expire = () => { clearTimeout(id); fn(...args); };
  }
  return id;
};
Object.defineProperty(navigator.mediaDevices, "getUserMedia", {value:()=>new Promise(resolve=>{
  mic.pending.push(state=>{
    const track = Object.assign(new EventTarget(),{
      readyState:state==="initial-ended"?"ended":"live", muted:state==="initial-muted",
      kind:"audio", stop(){this.readyState="ended";}
    });
    mic.tracks.push(track);
    const stream = {getTracks:()=>[track]};
    if (state !== "tracks-only") stream.getAudioTracks = stream.getTracks;
    resolve(stream);
  });
})});
window.SpeechRecognition = window.webkitSpeechRecognition = class {
  start(){ mic.fallback = this; mic.starts++; }
  abort(){ mic.aborted = true; this.onend?.(); }
  stop(){ this.onend?.(); }
};
window.MediaRecorder = class extends EventTarget {
  static isTypeSupported(){return true}
  constructor(stream){super();this.stream=stream;this.state="inactive";this.mimeType="audio/webm"}
  start(){mic.starts++;this.state="recording";}
  stop(){
    if(this.state!=="recording") throw Error("duplicate stop");
    this.state="inactive";
    setTimeout(()=>{
      const data = new Blob([new Uint8Array(1024)],{type:this.mimeType});
      const ev = Object.assign(new Event("dataavailable"),{data});
      this.ondataavailable?.(ev); this.dispatchEvent(ev);
      this.onstop?.();this.dispatchEvent(new Event("stop"));
    },0);
  }
};
const local = window.fetch.bind(window);
window.fetch=(url,opts)=>{
  if(!String(url).endsWith("/api/audio/transcribe")) return local(url,opts);
  mic.requests.push(JSON.parse(opts.body).context_hint);
  // Simulate a response already received in spite of a late client abort.
  return new Promise(resolve=>mic.replies.push(()=>resolve(Response.json({text:"QA812",model:"fixture"}))));
};
"""


def run(ctx, origin, width, failures):
    mobile = width == 390
    api = register(ctx, origin, f"dictation{width}", "zh" if mobile else "en")
    api("me/preferences", "PATCH", skin="companion", theme="light" if mobile else "dark")
    for name in ("First book", "Second book"):
        api("ledgers", "POST", name=name, kind="shared", base_currency="CNY")
    ctx.add_init_script(MOCK)
    ctx.set_default_timeout(4500)
    output = os.getenv("ORBIT_ACCEPTANCE_DIR")
    if output:
        Path(output).mkdir(parents=True, exist_ok=True)
    writes = []

    def guard(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            return route.abort()
        if req.method == "POST" and any(s in req.url for s in ("/api/audio", "/api/chat/", "/parse", "/entries")):
            writes.append(req.url)
            return route.abort()
        route.continue_()

    ctx.route("**/*", guard)

    def press(el):
        el.tap() if mobile else el.click()

    def scenario(kind, case):
        tag = f"{width}-{kind}-{case}"
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        ev = page.evaluate
        geometry = []

        def stats():
            return ev("fixtureMic.stats()")

        try:
            route = "work" if case == "task-switch" else "ledger" if kind == "ledger" else "triage"
            page.goto(origin + "/#" + route, wait_until="domcontentloaded")
            if kind == "chat":
                launcher = page.locator(".perch-stage:visible").first
                if case == "task-switch":
                    def ask(title):
                        press(page.locator(".work-task").filter(has_text=title))
                        press(page.locator(".work-task-drawer").get_by_role("button", name="Ask about this task"))
                        expect(page.locator(".chat-destination")).to_contain_text(title)

                    for title in ("Review order", "Check inventory"):
                        quick = page.locator(".proj-quick-add input")
                        quick.fill(title)
                        quick.press("Enter")
                        expect(page.locator(".work-task").filter(has_text=title)).to_be_visible()
                    ask("Review order")
                else:
                    press(launcher)
                area = page.locator(".dock-composer")
                close = page.locator(".dock-close-btn:visible").first
                mic = area.locator(".dock-mic-btn")
            elif kind == "ingest":
                launcher = page.locator(".today-heading-actions button").first
                press(launcher)
                area = page.locator(".input-capture")
                close = page.locator(".scrim .icon-btn").first
                mic = area.locator(".ledger-voice-btn")
            else:
                area = page.locator(".ledger-action-bar")
                mic = area.locator(".ledger-voice-btn")
            expect(mic).to_be_enabled(timeout=4500)
            field = area.locator("textarea").first
            if kind != "ledger":
                field.fill("typed")
            if case.startswith("fallback-"):
                ev("window.MediaRecorder = undefined")
            elif case == "timeout-retry":
                ev("fixtureMic.watchGrant = true")
            press(mic)
            if case.startswith("fallback-"):
                if case == "fallback-offline":
                    ev("fixtureMic.offline()")
                    assert ev("fixtureMic.aborted")
                elif case == "fallback-cancel":
                    press(area.locator(".voice-rec-cancel"))
                    assert ev("fixtureMic.aborted")
                else:
                    press(area.locator(".voice-rec-stop"))
                ev("fixtureMic.fallback.onresult?.({results:[[{transcript:'late'}]]})")
                assert stats()["starts"] == 1
                if case == "fallback-offline":
                    expect(mic).to_be_disabled()
                else:
                    expect(mic).to_be_enabled()
                expect(field).to_have_value("typed")
                assert not stats()["requests"] and not errors and not writes
                print("PASS", tag, stats(), flush=True)
                return
            assert stats()["pending"] == 1, stats()
            if case == "timeout-retry":
                ev("fixtureMic.expire()")
                expect(mic).to_be_enabled(timeout=1500)
                press(mic)
                assert stats()["pending"] == 2, stats()
                ev("fixtureMic.pending.pop()()")  # Second permission succeeds before the expired first one.
                expect(area.locator(".voice-rec-stop")).to_be_visible()
            if case == "double":
                mic.evaluate_all("nodes => nodes[0]?.click()")
                assert stats()["pending"] == 1, stats()
            if case == "leave":
                press(close)
                expect(area).to_be_hidden()
            if case == "background-grant":
                ev("fixtureMic.hide(true)")
            if case == "offline-grant":
                ev("fixtureMic.offline()")
            if case == "normal":  # The permission prompt can take focus without hiding the tab.
                ev("window.dispatchEvent(new Event('blur'))")
            if case == "cancel-grant":
                press(area.locator(".voice-rec-cancel"))
            state = "tracks-only" if case == "ended" else case if case.startswith("initial-") else None
            ev("state => fixtureMic.grant(state)", state)
            if case in ("background-grant", "cancel-grant", "offline-grant", "leave", "initial-muted", "initial-ended"):
                page.wait_for_timeout(100)
                assert stats() == {"starts": 0, "live": 0, "requests": [], "pending": 0}, stats()
                if case == "background-grant":
                    ev("fixtureMic.hide(false)")
                if case == "offline-grant":
                    expect(mic).to_be_disabled(timeout=1500)
                    if kind != "ledger":
                        expect(field).to_have_value("typed")
                elif case != "leave":
                    expect(mic).to_be_enabled(timeout=1500)
                    if kind != "ledger":
                        expect(field).to_have_value("typed")
            else:
                stop = area.locator(".voice-rec-stop")
                expect(stop).to_be_visible(timeout=2000)
                if kind == "chat":
                    expect(area.locator(".dock-send-circle:visible,.orbit-call-launch:visible")).to_have_count(0)
                    field.press("Enter")
                    expect(stop).to_be_visible()
                    expect(field).to_have_value("typed")
                assert stats()["live"] == stats()["starts"] == 1, stats()
                if case == "stale-track":
                    ev("fixtureMic.rememberTrack()")
                    ev("fixtureMic.interrupt('mute')")
                    expect(mic).to_be_enabled(timeout=1500)
                    assert stats() == {"starts": 1, "live": 0, "requests": [], "pending": 0}, stats()
                    expect(field).to_have_value("typed")
                    press(mic)
                    ev("fixtureMic.grant()")
                    expect(stop).to_be_visible()
                    ev("fixtureMic.replayTrack()")
                    expect(stop).to_be_visible()
                    assert stats() == {"starts": 2, "live": 1, "requests": [], "pending": 0}, stats()
                    expect(field).to_have_value("typed")
                    # Only this second, explicitly finished take may be transcribed.
                if case == "background":
                    geometry = area.locator(".voice-rec-bar button").evaluate_all("""buttons => buttons.map(btn => {
                      const rect = btn.getBoundingClientRect();
                      const range = document.createRange();
                      range.selectNodeContents(btn);
                      const lines = new Set([...range.getClientRects()].filter(r => r.width > 0)
                        .map(r => Math.round(r.top + r.height/2)));
                      return {label:btn.innerText,width:rect.width,height:rect.height,
                              fits:rect.left>=0 && rect.right<=innerWidth+1, lines:lines.size};
                    })""")
                    if output:
                        page.screenshot(path=Path(output) / f"{width}-{kind}-recording.png", animations="disabled")
                if case in ("cancel", "double", "timeout-retry"):
                    press(area.locator(".voice-rec-cancel"))
                elif case == "background":
                    ev("fixtureMic.hide(true)")
                elif case == "pagehide":
                    ev("window.dispatchEvent(new Event('pagehide'))")
                elif case == "offline":
                    ev("fixtureMic.offline()")
                elif case in ("mute", "ended"):
                    ev("event => fixtureMic.interrupt(event)", case)
                else:
                    press(stop)
                    for _ in range(80):
                        if stats()["requests"]:
                            break
                        page.wait_for_timeout(20)
                    assert stats()["live"] == 0 and stats()["requests"] == [kind], stats()
                    if case == "late":
                        if kind == "ledger":
                            book = page.locator(".ledger-book-toolbar .entity-pill:not([data-active=true])").first
                            name = book.locator(".entity-pill-name").inner_text()
                            press(book)
                            expect(page.locator(".ledger-book-toolbar .entity-pill[data-active=true] .entity-pill-name")).to_have_text(name)
                        else:
                            press(close)
                            expect(area).to_be_hidden()
                            press(launcher)
                            field.fill("another draft")
                    elif case == "task-switch":
                        ask("Check inventory")
                    elif case == "offline-reply":
                        ev("fixtureMic.offline()")
                    elif case == "cancel-reply":
                        press(area.locator(".voice-rec-cancel"))
                    else:
                        field.fill("typed while waiting")
                    ev("fixtureMic.reply()")
                page.wait_for_timeout(150)
                assert stats()["live"] == 0, stats()
                assert stats()["requests"] == ([kind] if case in ("late", "normal", "cancel-reply", "offline-reply", "task-switch", "stale-track") else []), stats()
                if case in ("mute", "ended", "stale-track"):
                    assert stats()["starts"] == (2 if case == "stale-track" else 1) and not stats()["pending"], stats()
                if case == "background":
                    ev("fixtureMic.hide(false)")
                    assert len(geometry) == 2 and all(b["fits"] and b["lines"] <= 1 for b in geometry), geometry
                    if mobile:
                        assert all(min(b["width"], b["height"]) >= 44 for b in geometry), geometry
                if kind != "ledger":
                    expected = {"late": "another draft", "stale-track": "typed while waiting QA812", "normal": "typed while waiting" +
                                (" " if kind == "chat" else "\n") + "QA812"}.get(case, "typed")
                    if case == "task-switch":
                        expect(field).to_have_value("")
                        ask("Review order")
                    expect(field).to_have_value(expected, timeout=1000)
                if case.startswith("offline"):
                    expect(mic).to_be_disabled(timeout=2000)
                else:
                    expect(mic).to_be_enabled(timeout=2000)
            assert not errors and not writes, (errors, writes)
            print("PASS", tag, stats(), flush=True)
        except Exception as exc:
            failures.append(tag)
            print("FAIL", tag, str(exc)[:380], errors, writes, flush=True)
        finally:
            if output:
                dest = Path(output)
                evidence = {**stats(), "buttons": geometry, "errors": errors, "writes": writes, "passed": tag not in failures}
                (dest / f"{tag}.json").write_text(json.dumps(evidence, ensure_ascii=False))
                if tag in failures or case == "normal":
                    page.screenshot(path=dest / f"{tag}.png", animations="disabled")
            writes.clear()
            page.close()

    for kind, cases in (("ingest", ["background-grant", "leave", "background", "cancel", "normal", "late", "cancel-grant", "timeout-retry"]),
                        ("chat", ["double", "leave", "background", "normal", "late", "cancel-reply", "fallback-cancel", "fallback-end", "fallback-offline", "stale-track"]),
                        ("ledger", ["background", "late"])):
        if kind == "chat" and not mobile:
            cases.append("task-switch")  # The dock can stay open alongside the task list.
        for case in [*cases, "offline-grant", "offline", "offline-reply", "pagehide",
                     "mute", "ended", "initial-muted", "initial-ended"]:
            scenario(kind, case)


if __name__ == "__main__":
    dist = Path(os.getenv("ORBIT_ACCEPTANCE_DIST", ROOT / "web/dist"))
    failures = []
    with tempfile.TemporaryDirectory() as tmp, server(dist, Path(tmp)) as origin, sync_playwright() as pw:
        with closing(pw.chromium.launch(channel="chrome", args=[
            "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
        ])) as browser:
            for width, height in [(1440, 900), (390, 844)]:
                with closing(browser.new_context(
                    viewport={"width": width, "height": height}, is_mobile=width < 500, has_touch=width < 500,
                    service_workers="block", reduced_motion="reduce", locale="zh-CN" if width < 500 else "en-US",
                )) as ctx:
                    run(ctx, origin, width, failures)
    assert not failures, failures
