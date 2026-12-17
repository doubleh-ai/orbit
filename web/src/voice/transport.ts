import { api, ApiError, SESSION_INVALIDATED } from "../api";
import { currentOfflineEpoch } from "../offlineVault";
import type { Locale } from "../types";

const path = "/api/orbit-call";

export type CallConfig = {
  realtime: boolean;
  seconds: number;
  turns: number;
  output_tokens_per_reply: number;
  starts_remaining?: number;
  retry_after_seconds?: number;
};
export const textConfig: CallConfig = {
  realtime: false, seconds: 600, turns: 0, output_tokens_per_reply: 0,
};
export type StopReason = "disconnected" | "permission" | "unavailable" | "limited" | "busy" | "interrupted" | "duration" | "hourly";
export type CallStatus = "active" | "starting" | "closing" | "ended" | "cancelled" | "failed" | "missing";
type Lease = { status: CallStatus; remaining_seconds?: number };
type OfferAnswer = { status: CallStatus | "unavailable" | "limited" | "busy"; sdp?: string; remaining_seconds?: number; retry_after_seconds?: number };

export function getCallConfig(signal: AbortSignal) { return api<CallConfig>(path + "/config", "GET", undefined, undefined, signal); }
function postEnd(id: string, signal?: AbortSignal) {
  return api<Lease>(`${path}/${id}/end`, "POST", undefined, undefined, signal);
}
const ending = new Map<string, () => Promise<Lease>>();
export function endLease(id: string) { return ending.get(id)?.() ?? postEnd(id); }
export function getLease(id: string) { return api<Lease>(`${path}/${id}`); }

// Keep only the original operation and account generation in this page. Neither
// the dialog nor the media objects are needed to compensate an offline hangup.
function releaseLease(id: string, owner: string, seconds: number) {
  if (owner !== currentOfflineEpoch() || ending.has(id)) return;
  const ttl = Math.min(seconds, textConfig.seconds) * 1000;
  const expires = Date.now() + ttl;
  let pending: Promise<Lease> | undefined;
  let controller: AbortController | undefined;
  let attempted = false;
  let restored = false;
  const expiry = window.setTimeout(dispose, ttl);

  function dispose() {
    if (ending.get(id) !== sendEnd) return;
    ending.delete(id);
    window.clearTimeout(expiry);
    window.removeEventListener("online", resume);
    window.removeEventListener("storage", current);
    window.removeEventListener("orbit:offline-vault-changed", current);
    window.removeEventListener(SESSION_INVALIDATED, dispose);
    window.removeEventListener("pagehide", dispose);
    controller?.abort();
  }

  function current() {
    if (owner !== currentOfflineEpoch() || Date.now() >= expires) dispose();
    return ending.get(id) === sendEnd;
  }

  function resume() {
    if (!current()) return;
    restored = true;
    if (!pending) void sendEnd().catch(() => undefined);
  }

  function sendEnd(): Promise<Lease> {
    if (!current()) return Promise.reject(new ApiError(409, "session changed"));
    if (pending) return pending;
    const retry = attempted;
    attempted = true;
    const request = new AbortController();
    controller = request;
    const timeout = window.setTimeout(() => request.abort(), 12_000);
    pending = postEnd(id, request.signal).then(receipt => {
      dispose();
      return receipt;
    }, error => {
      pending = undefined;
      if (retry || (error instanceof ApiError && error.status < 500) || !current()) dispose();
      else if (restored) resume(); // Online raced the first request's network error.
      throw error;
    }).finally(() => window.clearTimeout(timeout));
    return pending;
  }

  ending.set(id, sendEnd);
  window.addEventListener("online", resume);
  window.addEventListener("storage", current);
  window.addEventListener("orbit:offline-vault-changed", current);
  window.addEventListener(SESSION_INVALIDATED, dispose);
  window.addEventListener("pagehide", dispose);
  return sendEnd().catch(() => undefined);
}

type Handlers = {
  ready: (limit?: number) => void;
  stop: (reason: StopReason, retryAfter?: number) => void;
  endedBeforeReady?: () => void;
  speech: (id: string) => void;
  user: (id: string, text: string, final: boolean) => void;
  drop: (cancelled?: boolean) => void;
  caption: (id: string, text: string, final: boolean) => void;
  playing: (on: boolean) => void;
  budget: (turns: number) => void;
  blocked: (on: boolean) => void;
  inputReady: (ready: boolean) => void;
};

export interface CallTransport {
  close(): void;
  interrupt(): void;
  mute(on: boolean): void;
  pushMode(on: boolean): void;
  press(): boolean;
  release(cancel?: boolean): void;
  enableAudio?(): void;
}

type RealtimeEvent = {
  type: string;
  item_id?: string;
  response_id?: string;
  response?: { id: string; status?: string; output?: { content?: { type?: string }[] }[] };
  delta?: string;
  transcript?: string;
  error?: { code?: string };
};

const VAD = {
  type: "server_vad", threshold: 0.55, silence_duration_ms: 550,
  create_response: false, interrupt_response: true,
};

export function openRealtime(
  id: string, locale: Locale, turns: number, audio: HTMLAudioElement, handlers: Handlers,
): CallTransport {
  const peer = new RTCPeerConnection();
  const channel = peer.createDataChannel("oai-events");
  const pending = new Map<string, number | undefined>();
  const handled = new Set<string>();
  const responses = new Set<string>();
  let track: MediaStreamTrack | undefined;
  let closed = false;
  let muted = false;
  let manual = false;
  let pressing = false;
  let pressedAt: number | undefined;
  let modeUpdates = 0;
  let clears = 0;
  let ackTimer: number | undefined;
  let manualCommit: "waiting" | "discard" | undefined;
  let responseRequested = false;
  let responseAckTimer: number | undefined;
  let replyDue = false;
  let suppressRequestedReply = false;
  let reply: string | undefined;
  // Generation can finish before the audio stream starts or drains.
  let output: string | undefined;
  let playAttempt = 0;
  let remaining = turns;
  let ready = false;
  let providerDeadline: number | undefined;
  let releaseTimer: number | undefined;
  let offerSent = false;
  const owner = currentOfflineEpoch();
  // This can be the very event which causes the dialog to close.
  const invalidated = () => { offerSent = false; };
  window.addEventListener(SESSION_INVALIDATED, invalidated, true);

  function send(event: object) {
    if (closed) return;
    try {
      if (channel.readyState === "open") return channel.send(JSON.stringify(event));
    } catch { /* A closing connection can race with send. */ }
    fail("disconnected");
  }

  async function enableAudio() {
    if (!audio.srcObject || closed || document.hidden) return;
    const attempt = ++playAttempt;
    let blocked = false;
    try { await audio.play(); } catch { blocked = true; }
    if (!closed && attempt === playAttempt) handlers.blocked(blocked);
  }

  function updateTrack() {
    if (!track || closed) return;
    // Ordered data-channel acknowledgements must drain before the next capture.
    // A late acknowledgement from a cancelled press cannot open the next one.
    if (modeUpdates || clears || manualCommit) {
      ackTimer ??= window.setTimeout(() => fail("disconnected"), 10_000);
    } else {
      window.clearTimeout(ackTimer);
      ackTimer = undefined;
    }
    const prepared = ready && !muted && !document.hidden && !modeUpdates && !clears && !manualCommit && remaining > 0;
    track.enabled = prepared && (!manual || pressing);
    handlers.inputReady(prepared);
    if (track.enabled && pressing) pressedAt ??= performance.now();
  }

  function stopOutput() {
    playAttempt++;
    audio.muted = true;
    handlers.blocked(false);
    handlers.playing(false);
  }

  // Bound missing creation and cancellation receipts, not a long spoken reply.
  function awaitResponseAck() {
    responseAckTimer ??= window.setTimeout(() => fail("disconnected"), 15_000);
  }

  function receivedResponseAck() {
    window.clearTimeout(responseAckTimer);
    responseAckTimer = undefined;
  }

  function interrupt() {
    stopOutput();
    if (responseRequested) suppressRequestedReply = true;
    if (reply && reply === output) {
      awaitResponseAck();
      send({ type: "response.cancel", response_id: reply });
    }
    if (output || responseRequested) send({ type: "output_audio_buffer.clear" });
    output = undefined;
    if (!remaining && !reply && !responseRequested) fail("limited");
  }

  function maybeRespond() {
    if (!replyDue || pending.size || remaining <= 0 || responseRequested || reply || muted || modeUpdates || pressing) return;
    replyDue = false;
    responseRequested = true;
    suppressRequestedReply = false;
    awaitResponseAck();
    send({ type: "response.create" });
    handlers.budget(--remaining);
    if (remaining === 0) updateTrack();
  }

  function awaitTranscript(itemId: string) {
    if (!pending.has(itemId) || pending.get(itemId) !== undefined) return;
    pending.set(itemId, window.setTimeout(() => finishInput(itemId, ""), 15_000));
  }

  function speechStart(itemId: string) {
    if (muted || modeUpdates || clears || !remaining || handled.has(itemId) || pending.has(itemId)) return;
    // Bound a missing transcript once another turn starts, never while the user is still speaking.
    pending.forEach((_, key) => awaitTranscript(key));
    pending.set(itemId, undefined);
    replyDue = false;
    interrupt();
    handlers.speech(itemId);
  }

  function finishInput(itemId: string, transcript: string) {
    if (!pending.has(itemId) || handled.has(itemId)) return;
    window.clearTimeout(pending.get(itemId));
    pending.delete(itemId);
    handled.add(itemId);
    if (transcript.trim()) {
      handlers.user(itemId, transcript, true);
      replyDue = true;
    }
    else {
      handlers.user(itemId, "", true);
      if (!pending.size) handlers.drop();
    }
    maybeRespond();
  }

  function fail(reason: StopReason, retryAfter?: number) {
    if (!closed) handlers.stop(reason, retryAfter);
  }

  function becomeReady() {
    if (closed || document.hidden || ready || providerDeadline === undefined || channel.readyState !== "open") return;
    const seconds = (providerDeadline - performance.now()) / 1000;
    if (seconds <= 0) return fail("duration");
    ready = true;
    updateTrack();
    handlers.ready(seconds);
  }

  function close() {
    if (closed) return;
    closed = true;
    window.clearTimeout(releaseTimer);
    window.clearTimeout(ackTimer);
    receivedResponseAck();
    pending.forEach(timer => window.clearTimeout(timer));
    pending.clear();
    if (track) {
      track.onmute = track.onended = null;
      track.stop();
    }
    audio.muted = true;
    audio.pause();
    audio.srcObject = null;
    channel.close();
    peer.close();
    window.removeEventListener(SESSION_INVALIDATED, invalidated, true);
    if (offerSent) {
      const released = releaseLease(id, owner, providerDeadline === undefined ? textConfig.seconds
        : Math.max(1, Math.ceil((providerDeadline - performance.now()) / 1000)));
      // A cancelled handshake can still consume a start. Wait until the
      // server has resolved which request came first before checking.
      if (!ready) void released?.then(() => handlers.endedBeforeReady?.());
    }
  }

  function resetInput() {
    window.clearTimeout(releaseTimer);
    releaseTimer = undefined;
    pressing = false;
    // A commit already on the wire can still be acknowledged after clear.
    // Drain it before capturing again so it cannot claim the next turn.
    if (manualCommit) manualCommit = "discard";
    replyDue = false;
    pending.forEach((timer, item) => {
      window.clearTimeout(timer);
      handled.add(item);
    });
    pending.clear();
    clears++;
    updateTrack();
    send({ type: "input_audio_buffer.clear" });
  }

  channel.onopen = becomeReady;
  channel.onclose = () => fail("disconnected");
  channel.onerror = () => fail("disconnected");
  channel.onmessage = ({ data }) => {
    if (closed || document.hidden || typeof data !== "string" || !ready) return;
    let event: RealtimeEvent;
    try { event = JSON.parse(data); } catch { return; }
    if (!event || typeof event.type !== "string") return;
    const item = event.item_id;
    switch (event.type) {
      case "session.updated":
        if (modeUpdates) modeUpdates--;
        updateTrack();
        break;
      case "input_audio_buffer.speech_started":
        if (item && !manual) speechStart(item);
        break;
      case "input_audio_buffer.speech_stopped":
        if (item && !manual) awaitTranscript(item);
        break;
      case "input_audio_buffer.cleared":
        if (clears) clears--;
        updateTrack();
        break;
      case "input_audio_buffer.committed":
        if (!item || handled.has(item)) break;
        if (manualCommit === "discard") {
          manualCommit = undefined;
          handled.add(item);
          updateTrack();
          break;
        }
        if (modeUpdates || clears || muted) break;
        // Automatic turns are opened by speech_started. A late orphaned commit
        // after a mute or mode change must not create a fresh draft.
        if (manual && manualCommit) {
          manualCommit = undefined;
          updateTrack();
          speechStart(item);
        }
        awaitTranscript(item);
        break;
      case "conversation.item.input_audio_transcription.delta":
        if (item && pending.has(item) && event.delta) handlers.user(item, event.delta, false);
        break;
      case "conversation.item.input_audio_transcription.completed":
        if (item) finishInput(item, event.transcript || "");
        break;
      case "conversation.item.input_audio_transcription.failed":
        if (item) finishInput(item, "");
        break;
      case "response.created":
        if (!responseRequested || !event.response?.id || responses.has(event.response.id)) break;
        receivedResponseAck();
        reply = output = event.response.id;
        responses.add(reply);
        responseRequested = false;
        if (suppressRequestedReply || pending.size || muted || pressing) interrupt();
        break;
      case "response.output_audio_transcript.delta":
      case "response.output_audio_transcript.done":
        if (item && output && event.response_id === output && !pending.size && !pressing) {
          const final = event.type.endsWith(".done");
          handlers.caption(item, (final ? event.transcript : event.delta) || "", final);
        }
        break;
      case "output_audio_buffer.started":
        if (output && event.response_id === output && !pending.size && !pressing) {
          audio.muted = false;
          void enableAudio();
          handlers.playing(true);
        }
        break;
      case "output_audio_buffer.stopped":
      case "output_audio_buffer.cleared":
        if (!output || event.response_id !== output) break;
        if (reply) awaitResponseAck();
        output = undefined;
        stopOutput();
        if (remaining === 0 && !reply && !responseRequested) fail("limited");
        break;
      case "response.done":
        if (!reply || event.response?.id !== reply) break;
        receivedResponseAck();
        reply = undefined;
        if (event.response.status === "failed") return fail("disconnected");
        if (event.response.status === "cancelled" ||
            !event.response.output?.some((item) => item.content?.some((content) => content.type === "output_audio"))) {
          output = undefined;
          stopOutput();
        }
        if (remaining === 0 && !output) fail("limited");
        else maybeRespond();
        break;
      case "error":
        if (event.error?.code === "input_audio_buffer_commit_empty") {
          if (!manualCommit) break;
          if (manualCommit === "waiting") handlers.drop();
          manualCommit = undefined;
          updateTrack();
        } else if (event.error?.code !== "response_cancel_not_active") {
          fail("disconnected");
        }
        break;
    }
  };
  peer.onconnectionstatechange = () => {
    if (["failed", "disconnected", "closed"].includes(peer.connectionState)) fail("disconnected");
  };
  peer.ontrack = ({ streams, track: incoming }) => {
    if (closed || document.hidden) return;
    audio.srcObject = streams[0] ?? new MediaStream([incoming]);
    void enableAudio();
  };

  audio.muted = true;

  void (async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      if (closed || document.hidden) {
        stream.getTracks().forEach((mediaTrack) => mediaTrack.stop());
        return;
      }
      const [input] = stream.getAudioTracks();
      stream.getTracks().forEach(mediaTrack => { if (mediaTrack !== input) mediaTrack.stop(); });
      track = input;
      if (!track || track.readyState === "ended") return fail("permission");
      if (track.muted) return fail("interrupted");
      track.enabled = false;
      // A device interruption must not silently resume when its source returns.
      // User mute / push-to-talk toggles enabled and does not fire this event.
      track.onmute = track.onended = () => fail("interrupted");
      peer.addTrack(track, stream);
      const offer = await peer.createOffer();
      if (closed || document.hidden) return;
      await peer.setLocalDescription(offer);
      if (closed || document.hidden) return;
      offerSent = true;
      const answer = await api<OfferAnswer>(path, "POST", { operation_id: id, sdp: offer.sdp, locale });
      if (closed || document.hidden) return;
      if (answer.status === "active" && answer.remaining_seconds === 0) return fail("duration");
      if (answer.status !== "active" || !answer.sdp || !answer.remaining_seconds) {
        const reason = answer.status;
        // No lease exists for rejected offers. Avoid creating a cancellation receipt.
        if (reason === "limited" || reason === "busy" || reason === "unavailable") offerSent = false;
        if (reason === "limited") return fail("hourly", answer.retry_after_seconds);
        fail(reason === "busy" ? reason : "unavailable");
        return;
      }
      providerDeadline = performance.now() + answer.remaining_seconds * 1000;
      await peer.setRemoteDescription({ type: "answer", sdp: answer.sdp });
      becomeReady();
    } catch (error) {
      const denied = error instanceof DOMException &&
        ["NotAllowedError", "NotReadableError", "NotFoundError", "SecurityError"].includes(error.name);
      fail(denied ? "permission" : "disconnected");
    }
  })();

  return {
    close,
    interrupt,
    enableAudio,
    mute(on) {
      muted = on;
      updateTrack();
      if (on) resetInput();
    },
    pushMode(on) {
      manual = on;
      modeUpdates++;
      resetInput();
      send({ type: "session.update", session: { type: "realtime", audio: {
        input: { turn_detection: on ? null : VAD },
      } } });
    },
    press() {
      if (closed || document.hidden || !ready || !remaining || !manual || muted || pressing ||
          manualCommit === "waiting" || releaseTimer !== undefined || pending.size) return false;
      // Entering manual mode and cancelling already clear the buffer. A
      // successful commit consumes it. Waiting another round trip *here*
      // clipped short utterances even on a fully prepared input.
      pressing = true;
      pressedAt = undefined;
      updateTrack();
      interrupt();
      return !closed;
    },
    release(cancel = false) {
      if (!pressing) return;
      pressing = false;
      updateTrack();
      if (cancel || pressedAt === undefined || performance.now() - pressedAt < 150) {
        resetInput();
        handlers.drop(cancel);
        return;
      }
      // WebRTC media and SCTP events travel separately. Allow the final RTP frames to reach the buffer.
      releaseTimer = window.setTimeout(() => {
        releaseTimer = undefined;
        if (closed || document.hidden) return;
        manualCommit = "waiting";
        updateTrack();
        send({ type: "input_audio_buffer.commit" });
      }, 160);
    },
  };
}

type RecognitionResult = ArrayLike<{ transcript: string }> & { isFinal: boolean };
type Recognition = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onstart: (() => void) | null;
  onspeechstart: (() => void) | null;
  onresult: ((event: { resultIndex: number; results: ArrayLike<RecognitionResult> }) => void) | null;
  onnomatch: (() => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
};
const speechWindow = () => window as Window & {
  SpeechRecognition?: new () => Recognition;
  webkitSpeechRecognition?: new () => Recognition;
};
const browserRecognition = () => speechWindow().SpeechRecognition ?? speechWindow().webkitSpeechRecognition;
export function supportsBrowserSpeech() { return Boolean(browserRecognition()); }

export function openBrowserSpeech(
  locale: Locale, handlers: Handlers,
): CallTransport & { start: () => void } {
  const RecognitionConstructor = browserRecognition();
  let closed = false;
  let muted = false;
  let manual = false;
  let rec: Recognition | undefined;
  let sequence = 0;
  let announced = false;
  let restart: number | undefined;
  let releaseTimer: number | undefined;
  let held: { id: string; text: string }[] | undefined;
  let emptyRestarts = 0;

  function interrupt() {
    handlers.playing(false);
  }

  function abort() {
    window.clearTimeout(restart);
    window.clearTimeout(releaseTimer);
    held = undefined;
    const current = rec;
    rec = undefined;
    try { current?.abort(); } catch { /* Already ended. Its callbacks are detached by identity. */ }
  }

  function start() {
    if (closed || muted || rec || document.hidden || (manual && !held)) return;
    if (!RecognitionConstructor) return handlers.stop("unavailable");
    let current: Recognition;
    try { current = new RecognitionConstructor(); } catch { return handlers.stop("unavailable"); }
    rec = current;
    const run = ++sequence;
    const turn = (index: number) => `browser-${run}-${index}`;
    const transcripts = new Set<number>();
    let received = false;
    const currentRun = () => rec === current && !closed && !document.hidden;
    current.lang = locale === "zh" ? "zh-CN" : "en-US";
    current.continuous = !manual;
    current.interimResults = true;
    current.onstart = () => {
      if (currentRun() && !announced) {
        announced = true;
        handlers.ready();
      }
    };
    current.onspeechstart = () => {
      if (!currentRun()) return;
      interrupt();
      handlers.speech(turn(transcripts.size));
    };
    current.onresult = ({ resultIndex, results }) => {
      if (!currentRun()) return;
      for (let index = resultIndex; index < results.length; index++) {
        const result = results[index];
        if (transcripts.has(index)) continue;
        const id = turn(index);
        const text = result[0]?.transcript || "";
        if (result.isFinal) {
          if (text.trim()) received = true;
          transcripts.add(index);
          // Some engines finish before pointerup. Keep even final results
          // provisional until the user explicitly releases rather than cancels.
          held?.push({ id, text });
        }
        handlers.user(id, text, !held && result.isFinal);
      }
    };
    current.onnomatch = () => { if (currentRun() && !held) handlers.drop(); };
    current.onerror = ({ error }) => {
      if (!currentRun()) return;
      // A local abort detaches rec first. A current abort came from the browser.
      if (error === "aborted") return handlers.stop("interrupted");
      if (error === "no-speech") { if (!held) handlers.drop(); }
      else handlers.stop(["not-allowed", "service-not-allowed", "audio-capture"].includes(error) ? "permission" : "unavailable");
    };
    current.onend = () => {
      if (!currentRun()) return;
      window.clearTimeout(releaseTimer);
      rec = undefined;
      if (held) return;
      handlers.drop();
      if (manual || muted) return;
      emptyRestarts = received ? 0 : emptyRestarts + 1;
      if (emptyRestarts > 1) handlers.stop("unavailable");
      else restart = window.setTimeout(start, 300);
    };
    try { current.start(); } catch { handlers.stop("unavailable"); }
  }

  return {
    start,
    close() {
      closed = true;
      abort();
      interrupt();
    },
    interrupt,
    mute(on) {
      muted = on;
      if (on) abort();
      else if (!manual) start();
    },
    pushMode(on) {
      manual = on;
      abort();
      if (!on) start();
    },
    press() {
      if (closed || document.hidden || muted || rec || held || !manual) return false;
      held = [];
      start();
      return Boolean(held);
    },
    release(cancel = false) {
      if (!held) return;
      if (cancel || document.hidden) {
        abort();
        handlers.drop(true);
        return;
      }
      const committed = held;
      held = undefined;
      for (const { id, text } of committed) handlers.user(id, text, true);
      if (!rec) return handlers.drop();
      const finish = () => { abort(); handlers.drop(); };
      releaseTimer = window.setTimeout(finish, 10_000);
      try { rec.stop(); } catch { finish(); }
    },
  };
}
