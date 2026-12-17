"""Real local Chrome WebRTC loopback with synthetic audio and delayed clear receipts.

Run from Orbit after building web/dist. No real microphone, speaker, provider,
external API or user account. Only input source, signaling and provider events
are synthetic. Browser peer connections, transports, media and stats are real.
"""
import json
import os
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from verify_history_sync import register
from verify_orbit_call import choose_call_draft
from verify_workspace_sync import ROOT, server


INIT = r"""
const p = window.probe = { opens: 0, clears: 0, receipts: 0, commits: 0,
  captions: 0, visibility: [], events: [] };
const mark = (name) => p.events.push([name, performance.now()]);
document.addEventListener("visibilitychange", () => p.visibility.push(document.visibilityState));
Object.defineProperty(navigator.mediaDevices, "getUserMedia", {value: async ({audio, video}) => {
  if (!audio || video || p.opens++) throw new Error("Unexpected capture");
  const ctx = p.ctx = new AudioContext();
  await ctx.resume();
  const dst = ctx.createMediaStreamDestination(), src = ctx.createOscillator();
  src.frequency.value = 440;
  src.connect(dst); src.start();
  p.max = analyser => {
    const arr = new Float32Array(analyser.fftSize);
    analyser.getFloatTimeDomainData(arr);
    return Math.max(...arr);
  };
  const mic = p.mic = dst.stream.getAudioTracks()[0];
  const enabled = Object.getOwnPropertyDescriptor(MediaStreamTrack.prototype, "enabled");
  Object.defineProperty(mic, "enabled", {
    get() { return enabled.get.call(this); },
    set(v) { enabled.set.call(this, v); mark(v ? "mic-on" : "mic-off"); }
  });
  return dst.stream;
}});
p.metrics = async () => {
  for (const s of (await p.peer.getStats()).values()) {
    if (s.type === "inbound-rtp" && s.kind === "audio") return {
      bytes: s.bytesReceived, packets: s.packetsReceived, samples: s.totalSamplesReceived
    };
  }
};
p.answer = async sdp => {
  const peer = p.peer = new RTCPeerConnection({iceServers: []});
  peer.ontrack = ({track}) => {
    const source = p.ctx.createMediaStreamSource(new MediaStream([track]));
    const mute = p.ctx.createGain();
    mute.gain.value = 0;
    p.meter = p.ctx.createAnalyser(); source.connect(p.meter).connect(mute).connect(p.ctx.destination);
  };
  peer.ondatachannel = ({channel}) => {
    p.channel = channel;
    const send = (type, data={}) => {
      if (channel.readyState === "open") channel.send(JSON.stringify({type,...data}));
    };
    channel.onmessage = ({data}) => {
      const e = JSON.parse(data);
      mark(e.type);
      if (e.type === "session.update") {
        p.manual = e.session.audio.input.turn_detection === null;
        send("session.updated");
      }
      if (e.type === "input_audio_buffer.clear") {
        p.clears++;
        setTimeout(() => { mark("cleared"); p.receipts++; send("input_audio_buffer.cleared"); }, 550);
      }
      if (e.type === "input_audio_buffer.commit") {
        const item_id = "local-" + (++p.commits);
        send("input_audio_buffer.committed", {item_id});
        send("conversation.item.input_audio_transcription.completed", {item_id, transcript: "test turn"});
      }
      if (e.type === "response.create") {
        p.captions++;
        send("response.created", {response: {id:"local-assistant"}});
        send("output_audio_buffer.started", {response_id:"local-assistant"});
      }
      if (e.type === "response.cancel") {
        send("response.done", {response:{id:"local-assistant",status:"cancelled"}});
      }
      if (e.type === "output_audio_buffer.clear") {
        send("output_audio_buffer.cleared", {response_id:"local-assistant"});
      }
    };
  };
  await peer.setRemoteDescription({type:"offer", sdp});
  const silence = p.ctx.createMediaStreamDestination();
  peer.addTrack(silence.stream.getAudioTracks()[0],silence.stream);
  await peer.setLocalDescription(await peer.createAnswer());
  if (peer.iceGatheringState !== "complete") await new Promise(resolve => {
    const done = () => { if (peer.iceGatheringState === "complete") resolve(); };
    peer.addEventListener("icegatheringstatechange", done);
    done();
  });
  return peer.localDescription.sdp;
};
for (const event of ["pointerdown","pointerup","pointercancel"]) {
  document.addEventListener(event, () => { if (p.measure) mark(event); }, true);
}
p.watch = () => {
  const node = document.querySelector(".orbit-call-status");
  const read = () => {
    if (node.hasAttribute("data-listening") && !p.shown) {
      p.shown = node.innerText.split("\n")[0];
      p.micAtListening = p.mic.enabled;
      mark("listening");
    }
  };
  new MutationObserver(read).observe(node,{attributes:true,attributeFilter:["data-listening"]});
  p.peak = 0;
  p.measure = true;
  p.monitor = setInterval(() => {
    if (!p.measure) return;
    const peak = p.max(p.meter);
    if (p.peak <= 0.1 && peak > 0.1) mark("inbound-audio");
    p.peak = Math.max(peak,p.peak);
  }, 15);
};
"""


def run(browser, origin, width):
    mobile = width == 390
    lang = "zh" if mobile else "en"
    with closing(browser.new_context(
        viewport={"width":width,"height":844 if mobile else 900},
        locale=lang, is_mobile=mobile, has_touch=mobile, service_workers="block",
        reduced_motion="reduce",
    )) as context:
        api = register(context, origin, f"voice{width}", lang)
        api("me/preferences", "PATCH", skin="minimal" if mobile else "companion",
            theme="dark" if mobile else "light")
        context.add_init_script("if (location.origin === " + json.dumps(origin) + ") {" + INIT + "}")
        page = context.new_page()
        page.set_default_timeout(7500)
        errors, starts, ends = [], [], []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def route_local(route):
            req = route.request
            path = urlsplit(req.url).path
            if not req.url.startswith(origin + "/") or (req.method != "GET" and path.startswith(("/api/audio/", "/api/chat/"))):
                errors.append("unexpected request " + path)
                return route.abort()
            if path == "/api/orbit-call/config":
                return route.fulfill(json=dict(realtime=True,seconds=240,turns=4,output_tokens_per_reply=128))
            if path == "/api/orbit-call":
                body = req.post_data_json
                starts.append(body["operation_id"])
                answer = page.evaluate("sdp => probe.answer(sdp)",body["sdp"])
                return route.fulfill(json=dict(status="active",remaining_seconds=230,sdp=answer))
            if path.startswith("/api/orbit-call/"):
                if path.endswith("/end"):
                    ends.append(path.split("/")[3])
                return route.fulfill(json={"status":"ended"})
            route.continue_()

        context.route("**/*", route_local)
        page.goto(origin+"/#triage", wait_until="domcontentloaded")
        panel = page.locator("dialog.orbit-call")
        def wait(predicate):
            for _ in range(120):
                if page.evaluate(predicate):
                    return
                page.wait_for_timeout(50)
            raise AssertionError((predicate,errors, page.evaluate("async () => [probe.events,probe.peer?.connectionState,probe.mic?.readyState,probe.visibility,probe.ctx.state,await probe.metrics()]"),
                                  panel.inner_text(timeout=500)))
        def press(button):
            button.tap() if mobile else button.click()
        def button(zh,en):
            return panel.get_by_role("button",name=zh if mobile else en, exact=True)
        press(page.locator(".perch-stage:visible").first)
        press(page.locator(".orbit-call-launch:visible").first)
        choose_call_draft(panel, press)
        press(button("开始实时通话","Start live call"))
        wait("probe.mic?.enabled && probe.channel?.readyState === 'open'")
        wait("probe.meter && probe.max(probe.meter) > 0.1")
        press(button("按住说话模式","Push-to-talk mode"))
        wait("probe.manual && probe.receipts && probe.receipts===probe.clears && !probe.mic.enabled")
        hold = button("按住说","Hold to speak")
        expect(hold).to_be_enabled()
        hold.scroll_into_view_if_needed()
        box = hold.bounding_box()
        x, y = box["x"]+box["width"]/2, box["y"]+box["height"]/2
        cdp = context.new_cdp_session(page)
        def touch(start):
            cdp.send("Input.dispatchTouchEvent", {"type":"touchStart" if start else "touchEnd",
                     "touchPoints":[dict(x=x,y=y)] if start else []})
        if not mobile:
            page.mouse.move(x,y)
        page.wait_for_timeout(180)
        quiet = page.evaluate("probe.metrics()")
        page.wait_for_timeout(180)
        before = page.evaluate("probe.metrics()")
        assert page.evaluate("probe.max(probe.meter)") < .01 and before["packets"] > quiet["packets"]
        page.evaluate("probe.watch()")
        touch(True) if mobile else page.mouse.down()
        page.wait_for_timeout(380)
        touch(False) if mobile else page.mouse.up()
        page.wait_for_timeout(790)
        after = page.evaluate("probe.metrics()")
        data = page.evaluate("""() => {probe.measure=false; clearInterval(probe.monitor); return {peak:probe.peak,
            events:probe.events, commits:probe.commits, feedback:probe.shown, micAtListening:probe.micAtListening,
            enabledAfterRelease:probe.mic.enabled, receipts:probe.receipts, clears:probe.clears,
            state:probe.peer.connectionState, captions:probe.captions
        }}""")
        stamps = data.pop("events")
        at = next(t for name,t in stamps if name=="pointerdown")
        elapsed = {}
        for name, t in stamps:
            if t >= at:
                elapsed.setdefault(name,round(t-at,1))
        diff = {k:round(after[k]-v,6) for k,v in before.items()}
        interrupted = False
        if data["captions"]:
            press(button("停止播放","Stop playback"))
            wait("['response.cancel','output_audio_buffer.clear'].every(n=>probe.events.some(e=>e[0]===n))")
            interrupted = page.evaluate("document.querySelector('dialog.orbit-call audio').muted")
        if mobile:
            # Deliberately hide while the user is holding. No late commit or reopen.
            expect(hold).to_be_enabled()
            hold.scroll_into_view_if_needed()
            box = hold.bounding_box()
            x, y = box["x"]+box["width"]/2, box["y"]+box["height"]/2
            touch(True)
            wait("probe.mic.enabled")
            # Headless tabs stay visible even when switched, inject the lifecycle signal only.
            page.evaluate("""() => {
              for (const hidden of [true,false]) {
                Object.defineProperty(document,'hidden',{value:hidden,configurable:true});
                Object.defineProperty(document,'visibilityState',{value:hidden?'hidden':'visible',configurable:true});
                document.dispatchEvent(new Event('visibilitychange'));
              }
            }""")
            touch(False)
        else:
            press(button("结束通话","End call"))
        wait("probe.mic.readyState==='ended'")
        page.wait_for_timeout(780)
        terminal = page.evaluate("""() => {
          probe.peer.close(); probe.ctx.close();
          return {simulatedVisibility:probe.visibility, terminal:probe.mic.readyState, opens:probe.opens,
                  totalCommits:probe.commits};
        }""")
        ok = (data["state"]=="connected" and data["micAtListening"] is True and 0<=elapsed.get("mic-on",9999)<100
              and 300 <= elapsed.get("pointerup",0) <= 525 and data["peak"] > .1 and diff["packets"]>0
              and data["commits"]==terminal["totalCommits"]==1 and interrupted and not data["enabledAfterRelease"]
              and (not mobile or "hidden" in terminal["simulatedVisibility"]) and len(starts)==1 and starts==ends
              and terminal["opens"]==1 and not errors)
        return dict(width=width,chrome=browser.version, ok=ok, clearAckMs=550, timesMs=elapsed,
                    inboundDelta=diff, interrupted=interrupted, starts=len(starts),ends=len(ends),errors=errors,
                    **data,**terminal)


def main():
    dist = Path(os.environ.get("ORBIT_ACCEPTANCE_DIST", ROOT/"web/dist"))
    with tempfile.TemporaryDirectory() as temp, server(dist,Path(temp)) as origin, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True,
                                    args=["--mute-audio","--use-fake-device-for-media-stream"])
        try:
            results = []
            for width in (1440,390):
                row = run(browser,origin,width)
                print(json.dumps(row, ensure_ascii=False),flush=True)
                results.append(row)
            assert all(row["ok"] for row in results), "A short hold lost audio or cleanup failed"
        finally:
            browser.close()


if __name__=="__main__":
    main()
