// Replay races against the real transports with synthetic media, signaling and clocks.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";

const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
const source = readFileSync(new URL("../web/src/voice/transport.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const tick = () => new Promise(resolve => setImmediate(resolve));
const timers = new Map();
let now = 0, timerId = 0, peer, recognizer, transport;
const advance = ms => {
  now += ms;
  for (const [key, timer] of timers) {
    if (timer.due <= now && timers.delete(key)) timer.run();
  }
};
const listeners = new Map();
const window = {
  addEventListener(type, handle) {
    if (!listeners.has(type)) listeners.set(type, new Set());
    listeners.get(type).add(handle);
  },
  removeEventListener(type, handle) { listeners.get(type)?.delete(handle); },
  emit(type) { for (const handle of [...(listeners.get(type) ?? [])]) handle(); },
  setTimeout(run, delay) { timers.set(++timerId, { run, due: now + delay }); return timerId; },
  clearTimeout(key) { timers.delete(key); },
  SpeechRecognition: class {
    start() { recognizer = this; this.onstart(); }
    stop() { this.onend(); }
    abort() { this.onend(); }
    results(final) {
      const results = ["first", "second"].map(transcript => Object.assign([{ transcript }], { isFinal: final }));
      this.onresult({ resultIndex: 0, results });
    }
  },
};
class Peer {
  constructor() { peer = this; }
  sent = [];
  createDataChannel() {
    this.channel = {
      readyState: "connecting", close() { this.readyState = "closed"; },
      send: value => this.sent.push(JSON.parse(value).type),
    };
    return this.channel;
  }
  emit(type, data) { this.channel.onmessage({ data: JSON.stringify({ type, ...data }) }); }
  speak(item_id) {
    this.emit("input_audio_buffer.speech_started", { item_id });
    this.final(item_id);
  }
  final(item_id) { this.emit("conversation.item.input_audio_transcription.completed", { item_id, transcript: item_id }); }
  createOffer() { return { sdp: "fixture" }; }
  setLocalDescription() {}
  setRemoteDescription() { this.channel.readyState = "open"; this.channel.onopen(); }
  addTrack(track) { this.track = track; }
  close() {}
}
let captures = 0, epoch = 1, end;
const SESSION_INVALIDATED = "session-invalidated";
class ApiError extends Error { constructor(status) { super(); this.status = status; } }
const media = () => {
  captures++;
  const track = { stop() { this.stopped = true; } };
  return { getAudioTracks: () => [track], getTracks: () => [track] };
};
const navigator = { mediaDevices: { getUserMedia: media } };
const voice = {}, document = { hidden: false }, requests = [];
runInNewContext(compiled.outputText, {
  exports: voice, window, navigator, document, performance: { now: () => now }, RTCPeerConnection: Peer, DOMException,
  AbortController, Date: { now: () => now },
  require: () => ({ SESSION_INVALIDATED, ApiError, currentOfflineEpoch: () => String(epoch), api(path) {
    requests.push(path);
    if (path.endsWith("/end") && end) return end();
    return Promise.resolve({ status: "active", sdp: "answer", remaining_seconds: 90 });
  } }),
});
const finals = [], captions = [], stops = [], blocked = [];
const audio = { pause() {}, play: () => Promise.resolve() };
const handlers = {
  ready() {}, speech() {}, playing() {}, budget() {}, drop() {},
  inputReady(on) { peer.prepared = on; },
  user(id, value, final) { if (final) finals.push([id, value]); },
  caption(id, text) { captions.push(text); },
  stop(reason) { stops.push(reason); transport.close(); },
  blocked(value) { blocked.push(value); },
};
const connect = async (turns = 5) => {
  transport?.close();
  await tick();
  assert.equal(timers.size, 0);
  finals.length = captions.length = stops.length = blocked.length = requests.length = 0;
  transport = voice.openRealtime("fixture", "zh", turns, audio, handlers);
  await tick();
};

// The response can be generated before playback finishes or even starts.
for (const started of [true, false]) {
  await connect(2);
  peer.speak("fare");
  peer.emit("response.created", { response: { id: "old" } });
  if (started) peer.emit("output_audio_buffer.started", { response_id: "old" });
  peer.emit("response.done", { response: { id: "old", output: [{ content: [{ type: "output_audio" }] }] } });
  if (started) transport.interrupt();
  peer.speak("correction");
  peer.emit("output_audio_buffer.started", { response_id: "old" });
  peer.emit("response.output_audio_transcript.done", { response_id: "old", item_id: "x", transcript: "stale" });
  assert.equal(audio.muted, true);
  assert.deepEqual(captions, []);
  peer.emit("response.created", { response: { id: "new" } });
  peer.emit("output_audio_buffer.started", { response_id: "new" });
  peer.emit("output_audio_buffer.cleared", { response_id: "old" });
  peer.emit("response.done", { response: { id: "old", status: "cancelled" } });
  assert.equal(audio.muted, false);
  assert.deepEqual(stops, []);
  peer.emit("output_audio_buffer.stopped", { response_id: "new" });
  peer.emit("response.done", { response: { id: "new" } });
  assert.deepEqual(stops, ["limited"]);
}

await connect();
let refuse;
audio.play = () => new Promise((_, reject) => { refuse = reject; });
peer.ontrack({ streams: [{}] });
audio.play = () => Promise.resolve();
peer.speak("voice");
peer.emit("response.created", { response: { id: "current" } });
peer.emit("output_audio_buffer.started", { response_id: "current" });
await tick();
refuse();
await tick();
assert(!blocked.includes(true));

await connect();
transport.mute(true);
transport.mute(false);
peer.emit("input_audio_buffer.cleared");
peer.emit("input_audio_buffer.committed", { item_id: "discarded" });
peer.final("discarded");
assert.deepEqual(finals, []);
transport.pushMode(true);
transport.pushMode(false);
for (let i = 0; i < 2; i++) peer.emit("input_audio_buffer.cleared");
peer.emit("session.updated");
assert.equal(peer.track.enabled, false);
peer.emit("session.updated");
assert.equal(peer.track.enabled, true);
transport.pushMode(true);
peer.emit("session.updated");
peer.emit("input_audio_buffer.cleared");
assert(peer.prepared && !peer.track.enabled);
const messagesBeforePress = peer.sent.length;
assert(transport.press());
assert(peer.track.enabled, "the first audio frame must not wait for a new round trip");
assert.equal(peer.sent.length, messagesBeforePress);
transport.release(true);
assert(!peer.track.enabled && !peer.prepared);
// If another hold starts before cancellation drains, never capture the
// old turn. A release while still waiting must not start the mic later.
assert(transport.press());
assert(!peer.track.enabled && !peer.prepared);
transport.release();
assert(transport.press());
for (let i = 0; i < 2; i++) {
  peer.emit("input_audio_buffer.cleared");
  assert.equal(peer.track.enabled, i === 1);
}
advance(200);
transport.release();
advance(160);
assert.equal(peer.sent.filter(type => type === "input_audio_buffer.commit").length, 1);
// Mute after sending commit, then start a new press before its receipt.
transport.mute(true);
transport.mute(false);
assert(transport.press());
peer.emit("input_audio_buffer.cleared");
assert.equal(peer.track.enabled, false);
peer.emit("input_audio_buffer.committed", { item_id: "retired" });
assert(peer.track.enabled);
advance(200);
transport.release();
advance(160);
peer.emit("input_audio_buffer.committed", { item_id: "retired" });
peer.final("retired");
peer.emit("input_audio_buffer.committed", { item_id: "chosen" });
peer.final("chosen");
assert.deepEqual(finals, [["chosen", "chosen"]]);

await connect();
transport.pushMode(true);
assert(transport.press());
advance(10_000);
peer.emit("session.updated");
peer.emit("input_audio_buffer.cleared");
assert.deepEqual(stops, ["disconnected"]);
assert(peer.track.stopped && !peer.track.enabled);

await connect();
peer.emit("input_audio_buffer.speech_started", { item_id: "missing" });
advance(30_000); // Never expire a long utterance still in progress.
assert.deepEqual(finals, []);
peer.speak("next");
advance(16_000);
peer.final("missing");
assert.deepEqual(finals, [["next", "next"], ["missing", ""]]);
assert.equal(peer.sent.filter(type => type === "response.create").length, 1);
peer.channel.send = () => { throw new Error("connection closed during send"); };
transport.mute(true);
assert.deepEqual(stops, ["disconnected"]);
assert(peer.track.stopped);

// The user finished speaking, but a missing commit must not keep review blocked.
await connect();
peer.emit("input_audio_buffer.speech_started", { item_id: "no-commit" });
peer.emit("input_audio_buffer.speech_stopped", { item_id: "no-commit" });
advance(15_000);
peer.final("no-commit");
assert.deepEqual(finals, [["no-commit", ""]]);
assert(!peer.sent.includes("response.create"));

// A missing response receipt must not block every later turn on a live mic.
await connect();
peer.speak("lost-create");
advance(15_000);
assert.deepEqual(stops, ["disconnected"]);
assert(peer.track.stopped);
peer.emit("response.created", { response: { id: "late" } });
peer.emit("output_audio_buffer.started", { response_id: "late" });
assert.equal(audio.muted, true);

// Cancellation awaits a terminal event too, even when the next turn is ready.
await connect();
peer.speak("one");
peer.emit("response.created", { response: { id: "cancelled" } });
advance(16_000); // Not a time limit on an answer being generated.
assert.deepEqual(stops, []);
peer.speak("two");
advance(15_000);
assert.deepEqual(stops, ["disconnected"]);
assert(peer.track.stopped);

await connect();
peer.speak("failed");
peer.emit("response.created", { response: { id: "failed" } });
peer.emit("response.done", { response: { id: "failed", status: "failed" } });
assert.deepEqual(stops, ["disconnected"]);
assert(peer.track.stopped);

// Offline hangup: no capture is resumed. Only the same lease can be ended once.
const ending = "/api/orbit-call/fixture/end";
const offline = () => Promise.reject(new TypeError("offline"));
const online = () => window.emit("online");
const clean = () => {
  assert.equal(timers.size, 0);
  assert([...listeners.values()].every(entries => !entries.size));
};
for (const restore of ["online", "before-error", "invalidate", "switch", "other-tab", "expire", "pagehide", "denied"]) {
  await connect();
  const opened = captures;
  let reject;
  end = () => new Promise((_, fail) => { reject = fail; });
  transport.close();
  transport.close();
  assert(peer.track.stopped);
  assert.deepEqual(requests, ["/api/orbit-call", ending]);
  if (restore === "before-error") online();
  end = () => Promise.resolve({ status: "ended" });
  reject(restore === "denied" ? new ApiError(403) : new TypeError("offline"));
  await tick();
  if (restore === "invalidate") window.emit(SESSION_INVALIDATED);
  if (restore === "switch" || restore === "other-tab") epoch++;
  if (restore === "other-tab") window.emit("storage");
  if (restore === "expire") advance(90_000);
  if (restore === "pagehide") window.emit("pagehide");
  if (["invalidate", "other-tab", "expire", "pagehide", "denied"].includes(restore)) clean();
  online();
  online();
  await tick();
  online();
  await tick();
  const retry = ["online", "before-error"].includes(restore);
  assert.deepEqual(requests, ["/api/orbit-call", ending, ...(retry ? [ending] : [])], restore);
  assert.equal(captures, opened);
  clean();
}

// Do not duplicate a concurrent explicit hangup or keep retrying a failed replay.
await connect();
end = offline;
transport.close();
await tick();
online();
await assert.rejects(voice.endLease("fixture"));
await tick();
online();
assert.deepEqual(requests, ["/api/orbit-call", ending, ending]);
clean();

await connect();
window.emit(SESSION_INVALIDATED);
transport.close();
online();
assert.deepEqual(requests, ["/api/orbit-call"]);
clean();

await connect();
const switched = peer.track;
epoch++;
transport.close();
assert(switched.stopped);
assert.deepEqual(requests, ["/api/orbit-call"]);
clean();

end = undefined;

// Device interruptions are different from a user toggling enabled. A late
// callback from the previous track cannot close the new call.
for (const event of ["onmute", "onended"]) {
  await connect();
  const track = peer.track;
  const interrupted = track[event];
  transport.mute(true);
  assert.deepEqual(stops, []);
  transport.mute(false);
  interrupted();
  assert.deepEqual(stops, ["interrupted"]);
  assert(track.stopped);
  assert.equal(track.onmute, null);
  assert.equal(track.onended, null);
  await connect();
  interrupted();
  assert.deepEqual(stops, []);
  assert(peer.track.enabled);
}

// Session time is already running while the data channel connects.
const openChannel = Peer.prototype.setRemoteDescription;
Peer.prototype.setRemoteDescription = () => {};
const limits = [];
handlers.ready = seconds => limits.push(seconds);
for (const delay of [10_000, 90_000]) {
  await connect();
  assert.equal(peer.track.enabled, false);
  advance(delay);
  openChannel.call(peer);
  assert.deepEqual(limits, [80]);
  if (delay === 90_000) {
    assert.deepEqual(stops, ["duration"]);
    assert.equal(peer.track.enabled, false);
    assert(peer.track.stopped);
  }
}
Peer.prototype.setRemoteDescription = openChannel;
handlers.ready = () => {};

const silent = media();
silent.getTracks()[0].muted = true;
navigator.mediaDevices.getUserMedia = () => silent;
await connect();
assert.deepEqual(stops, ["interrupted"]);
assert.deepEqual(requests, []);
assert(silent.getTracks()[0].stopped);

// The track may already have ended when the permission promise resolves.
const ended = media();
ended.getTracks()[0].readyState = "ended";
navigator.mediaDevices.getUserMedia = () => ended;
await connect();
assert.deepEqual(stops, ["permission"]);
assert.deepEqual(requests, []);
assert(ended.getTracks()[0].stopped);

let grant;
const late = media();
navigator.mediaDevices.getUserMedia = () => new Promise(resolve => { grant = () => resolve(late); });
await connect();
transport.close();
grant();
await tick();
assert(late.getTracks()[0].stopped);
assert.deepEqual(requests, []);

// Only the browser can abort an active recognizer. Never reopen it or commit
// held words on a late pointerup, even when onend follows the error.
for (const held of [false, true]) {
  transport = voice.openBrowserSpeech("zh", handlers);
  transport.start();
  const prior = recognizer;
  transport.mute(true);
  prior.onerror({ error: "aborted" });
  assert.deepEqual(stops, []);
  transport.mute(false);
  if (held) {
    transport.pushMode(true);
    assert(transport.press());
    recognizer.results(true);
  }
  const interrupted = recognizer;
  interrupted.onerror({ error: "aborted" });
  interrupted.onend();
  advance(301);
  transport.release();
  assert.deepEqual(stops, ["interrupted"]);
  assert.deepEqual(finals, []);
  assert.equal(recognizer, interrupted);
  assert.equal(timers.size, 0);
  stops.length = 0;
}

// Interim captions alone are not a successful recognition. Bound automatic retries.
transport = voice.openBrowserSpeech("zh", handlers);
transport.start();
for (let attempt = 0; attempt < 2; attempt++) {
  recognizer.results(false);
  recognizer.onend();
  advance(300);
}
assert.deepEqual(stops, ["unavailable"]);
assert.equal(timers.size, 0);

stops.length = 0;
transport = voice.openBrowserSpeech("zh", handlers);
transport.start();
const auto = recognizer;
auto.onend();
const queued = [...timers.values()][0];
transport.pushMode(true);
queued.run();
assert.equal(recognizer, auto);
assert(transport.press());
const held = recognizer;
held.results(true);
transport.mute(true);
held.results(true);
transport.mute(false);
transport.release();
assert.deepEqual(finals, []);
assert(transport.press());
assert.notEqual(recognizer, held);
transport.close();
recognizer.results(true);
assert.deepEqual(finals, []);
assert.equal(timers.size, 0);

transport = voice.openBrowserSpeech("zh", handlers);
transport.start();
transport.pushMode(true);
assert(transport.press());
const stalled = recognizer;
stalled.stop = () => {};
transport.release();
advance(10_000);
assert(transport.press());
stalled.results(true);
recognizer.results(true);
document.hidden = true;
transport.release();
document.hidden = false;
assert.deepEqual(finals, []);
for (const cancel of [true, false]) {
  assert(transport.press());
  recognizer.onspeechstart();
  recognizer.results(false);
  recognizer.results(true);
  recognizer.onend(); // Browser ended on silence before pointerup.
  assert.deepEqual(finals, []);
  transport.release(cancel);
  recognizer.results(true);
}
assert.deepEqual(finals.map(([, text]) => text), ["first", "second"]);
assert.notEqual(finals[0][0], finals[1][0]);
transport.close();
assert.equal(timers.size, 0);
console.log("PASS voice transport races: output, input acknowledgements, expiry, disconnect, late permission and cancellation");
