import { api } from "../api";
import type { Locale } from "../types";

const path = "/api/orbit-call";

export type CallConfig = {
  realtime: boolean;
  seconds: number;
  turns: number;
  output_tokens_per_reply: number;
};
export const textConfig: CallConfig = {
  realtime: false, seconds: 600, turns: 0, output_tokens_per_reply: 0,
};
export type StopReason = "disconnected" | "permission" | "unavailable" | "limited" | "busy";
export type CallStatus = "active" | "starting" | "closing" | "ended" | "cancelled" | "failed" | "missing";
type Lease = { status: CallStatus; remaining_seconds?: number };
type OfferAnswer = { status: CallStatus | "unavailable" | "limited" | "busy"; sdp?: string; remaining_seconds?: number };

export function getCallConfig() { return api<CallConfig>(path + "/config"); }
export function endLease(id: string) { return api<Lease>(`${path}/${id}/end`, "POST"); }
export function getLease(id: string) { return api<Lease>(`${path}/${id}`); }

type Handlers = {
  ready: (limit?: number) => void;
  stop: (reason: StopReason) => void;
  speech: (id: string) => void;
  user: (id: string, text: string, final: boolean) => void;
  drop: () => void;
  caption: (id: string, text: string, final: boolean) => void;
  playing: (on: boolean) => void;
  budget: (turns: number) => void;
  blocked: (on: boolean) => void;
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
  const pending = new Set<string>();
  const handled = new Set<string>();
  const stoppedReplies = new Set<string>();
  let track: MediaStreamTrack | undefined;
  let closed = false;
  let muted = false;
  let manual = false;
  let pressing = false;
  let pressedAt = 0;
  let modeUpdating = false;
  let clearingInput = false;
  let manualCommit = false;
  let responseRequested = false;
  let replyDue = false;
  let suppressRequestedReply = false;
  let reply: string | undefined;
  let playing: string | undefined;
  let remaining = turns;
  let ready = false;
  let providerLimit: number | undefined;
  let releaseTimer: number | undefined;
  let offerSent = false;
  let drained = false;

  function send(event: object) {
    if (!closed && channel.readyState === "open") channel.send(JSON.stringify(event));
  }

  function enableAudio() {
    if (!audio.srcObject || closed) return;
    void audio.play().then(
      () => { if (!closed) handlers.blocked(false); },
      () => { if (!closed) handlers.blocked(true); },
    );
  }

  function updateTrack() {
    if (track) track.enabled = ready && !muted && !modeUpdating && remaining > 0 &&
      !clearingInput && (!manual || pressing);
  }

  function stopOutput() {
    audio.muted = true;
    handlers.playing(false);
  }

  function interrupt() {
    stopOutput();
    if (responseRequested) suppressRequestedReply = true;
    if (reply) {
      stoppedReplies.add(reply);
      send({ type: "response.cancel", response_id: reply });
    }
    if (reply || playing || responseRequested) send({ type: "output_audio_buffer.clear" });
    playing = undefined;
  }

  function maybeRespond() {
    if (!replyDue || pending.size || remaining <= 0 || responseRequested || reply || muted || modeUpdating || pressing) return;
    replyDue = false;
    responseRequested = true;
    suppressRequestedReply = false;
    drained = false;
    send({ type: "response.create" });
    handlers.budget(--remaining);
    if (remaining === 0) updateTrack();
  }

  function speechStart(itemId: string) {
    if (muted || handled.has(itemId) || pending.has(itemId)) return;
    pending.add(itemId);
    replyDue = false;
    interrupt();
    handlers.speech(itemId);
  }

  function finishInput(itemId: string, transcript: string) {
    if (!pending.has(itemId) || handled.has(itemId)) return;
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

  function fail(reason: StopReason) {
    if (!closed) handlers.stop(reason);
  }

  function becomeReady() {
    if (closed || ready || providerLimit === undefined || channel.readyState !== "open") return;
    ready = true;
    updateTrack();
    handlers.ready(providerLimit);
  }

  function close() {
    if (closed) return;
    closed = true;
    window.clearTimeout(releaseTimer);
    track?.stop();
    audio.pause();
    audio.srcObject = null;
    channel.close();
    peer.close();
    if (offerSent) void endLease(id).catch(() => undefined);
  }

  function resetInput() {
    window.clearTimeout(releaseTimer);
    pressing = false;
    manualCommit = false;
    replyDue = false;
    clearingInput = false;
    pending.forEach((item) => handled.add(item));
    pending.clear();
    send({ type: "input_audio_buffer.clear" });
  }

  channel.onopen = becomeReady;
  channel.onclose = () => fail("disconnected");
  channel.onerror = () => fail("disconnected");
  channel.onmessage = ({ data }) => {
    if (closed || typeof data !== "string" || !ready) return;
    let event: RealtimeEvent;
    try { event = JSON.parse(data); } catch { return; }
    if (!event || typeof event.type !== "string") return;
    const item = event.item_id;
    switch (event.type) {
      case "session.updated":
        modeUpdating = false;
        updateTrack();
        break;
      case "input_audio_buffer.speech_started":
        if (item && !manual && !modeUpdating) speechStart(item);
        break;
      case "input_audio_buffer.cleared":
        if (clearingInput) {
          clearingInput = false;
          if (pressing) pressedAt = performance.now();
          updateTrack();
        }
        break;
      case "input_audio_buffer.committed":
        if (item && !modeUpdating && (manualCommit || !manual)) {
          manualCommit = false;
          speechStart(item);
        }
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
        reply = event.response?.id;
        responseRequested = false;
        if (suppressRequestedReply || pending.size || muted || pressing) interrupt();
        break;
      case "response.output_audio_transcript.delta":
      case "response.output_audio_transcript.done":
        if (item && event.response_id && !stoppedReplies.has(event.response_id) && !pending.size && !pressing) {
          const final = event.type.endsWith(".done");
          handlers.caption(item, (final ? event.transcript : event.delta) || "", final);
        }
        break;
      case "output_audio_buffer.started":
        if (event.response_id && !stoppedReplies.has(event.response_id) && !pending.size && !pressing) {
          playing = event.response_id;
          audio.muted = false;
          enableAudio();
          handlers.playing(true);
        }
        break;
      case "output_audio_buffer.stopped":
      case "output_audio_buffer.cleared":
        if (event.response_id === playing) {
          playing = undefined;
          handlers.playing(false);
        }
        if (remaining === 0 && !reply && !responseRequested) fail("limited");
        else if (remaining === 0 && (event.response_id === reply || stoppedReplies.has(event.response_id || ""))) drained = true;
        break;
      case "response.done":
        responseRequested = false;
        if (event.response?.id === reply) reply = undefined;
        if (remaining === 0 && (drained || event.response?.status === "cancelled" ||
            !event.response?.output?.some((output) => output.content?.some((content) => content.type === "output_audio")))) {
          fail("limited");
        } else maybeRespond();
        break;
      case "error":
        if (event.error?.code === "input_audio_buffer_commit_empty") {
          manualCommit = false;
          handlers.drop();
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
    if (closed) return;
    audio.srcObject = streams[0] ?? new MediaStream([incoming]);
    enableAudio();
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
      if (!input) throw new Error("missing microphone track");
      track = input;
      track.enabled = false;
      track.onended = () => fail("permission");
      peer.addTrack(track, stream);
      const offer = await peer.createOffer();
      await peer.setLocalDescription(offer);
      if (closed || document.hidden) return;
      offerSent = true;
      const answer = await api<OfferAnswer>(path, "POST", { operation_id: id, sdp: offer.sdp, locale });
      if (closed) return;
      if (answer.status !== "active" || !answer.sdp || !answer.remaining_seconds) {
        const reason = answer.status;
        fail(reason === "busy" || reason === "limited" ? reason : "unavailable");
        return;
      }
      providerLimit = answer.remaining_seconds;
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
      modeUpdating = true;
      updateTrack();
      resetInput();
      send({ type: "session.update", session: { type: "realtime", audio: {
        input: { turn_detection: on ? null : VAD },
      } } });
    },
    press() {
      if (!ready || !manual || muted || modeUpdating || pressing || manualCommit || clearingInput || pending.size) return false;
      pressing = true;
      clearingInput = true;
      pressedAt = 0;
      interrupt();
      send({ type: "input_audio_buffer.clear" });
      return true;
    },
    release(cancel = false) {
      if (!pressing) return;
      pressing = false;
      updateTrack();
      if (cancel || !pressedAt || performance.now() - pressedAt < 150) {
        resetInput();
        handlers.drop();
        return;
      }
      manualCommit = true;
      // WebRTC media and SCTP events travel separately. Allow the final RTP frames to reach the buffer.
      releaseTimer = window.setTimeout(() => send({ type: "input_audio_buffer.commit" }), 160);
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
  let emptyRestarts = 0;

  function interrupt() {
    handlers.playing(false);
  }

  function abort() {
    window.clearTimeout(restart);
    const current = rec;
    rec = undefined;
    current?.abort();
  }

  function start() {
    if (closed || muted || rec || document.hidden) return;
    if (!RecognitionConstructor) return handlers.stop("unavailable");
    const current = new RecognitionConstructor();
    rec = current;
    const ids = new Map<number, string>();
    const transcripts = new Set<number>();
    let activeId: string | undefined;
    let received = false;
    const currentRun = () => rec === current && !closed;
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
      activeId ??= `browser-${++sequence}`;
      handlers.speech(activeId);
    };
    current.onresult = ({ resultIndex, results }) => {
      if (!currentRun()) return;
      for (let index = resultIndex; index < results.length; index++) {
        const result = results[index];
        if (transcripts.has(index)) continue;
        const id = ids.get(index) ?? activeId ?? `browser-${++sequence}`;
        ids.set(index, id);
        activeId = id;
        received = true;
        if (result.isFinal) {
          transcripts.add(index);
          activeId = undefined;
        }
        handlers.user(id, result[0]?.transcript || "", result.isFinal);
      }
    };
    current.onnomatch = () => { if (currentRun()) handlers.drop(); };
    current.onerror = ({ error }) => {
      if (!currentRun() || error === "aborted") return;
      if (error === "no-speech") handlers.drop();
      else handlers.stop(["not-allowed", "service-not-allowed", "audio-capture"].includes(error) ? "permission" : "unavailable");
    };
    current.onend = () => {
      if (!currentRun()) return;
      rec = undefined;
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
      if (closed || muted || rec || !manual) return false;
      start();
      return Boolean(rec);
    },
    release(cancel = false) {
      if (cancel) {
        abort();
        handlers.drop();
      } else rec?.stop();
    },
  };
}
