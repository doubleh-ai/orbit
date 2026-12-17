import { useLayoutEffect, useRef, useState } from "react";
import { api, SESSION_INVALIDATED } from "../api";
import { ACCOUNT_EPOCH, currentOfflineEpoch } from "../offlineVault";
import type { Locale } from "../types";

interface VoiceMicButtonProps {
  locale: Locale;
  contextHint?: "chat" | "ledger" | "ingest";
  compact?: boolean;
  label?: string;
  disabled?: boolean;
  t: (k: string, v?: Record<string, string | number>) => string;
  onTranscript: (text: string, model?: string) => void;
  onError?: (msg: string) => void;
  onActivity?: (busy: boolean) => void;
}

function pickAudioMime(): { mimeType: string; ext: string } {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
    return { mimeType: "", ext: "webm" };
  }
  const candidates = [
    { mimeType: "audio/webm;codecs=opus", ext: "webm" },
    { mimeType: "audio/webm", ext: "webm" },
    { mimeType: "audio/mp4", ext: "m4a" },
    { mimeType: "audio/ogg;codecs=opus", ext: "ogg" },
  ];
  for (const c of candidates) {
    if (MediaRecorder.isTypeSupported(c.mimeType)) return c;
  }
  return { mimeType: "", ext: "webm" };
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const res = typeof reader.result === "string" ? reader.result : "";
      const idx = res.indexOf(",");
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    reader.onerror = () => reject(new Error("read failed"));
    reader.readAsDataURL(blob);
  });
}

type SpeechInput = {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: (event: {results: ArrayLike<ArrayLike<{transcript: string}>>}) => void;
  onerror: (event?: {error?: string}) => void;
  onend: () => void;
  start(): void;
  stop?(): void;
  abort?(): void;
};

type Take = {
  // A conversation target is fixed when speech starts, before async transcription.
  chatTranscript?: VoiceMicButtonProps["onTranscript"];
  epoch: string;
  controller: AbortController;
  stream?: MediaStream;
  recorder?: MediaRecorder;
  recognition?: SpeechInput;
  timer?: number;
  deadline?: number;
  finishing?: boolean;
};

export function cancelDictation() {
  window.dispatchEvent(new Event("orbit:cancel-dictation"));
}

function releaseAudio(take: Take) {
  clearInterval(take.timer);
  take.stream?.getTracks().forEach(track => {
    track.onmute = track.onended = null;
    track.stop();
  });
  take.stream = undefined;
}

export function VoiceMicButton({
  locale,
  contextHint = "chat",
  compact = false,
  label,
  disabled = false,
  t,
  onTranscript,
  onError,
  onActivity,
}: VoiceMicButtonProps) {
  const [phase, setPhase] = useState<"idle" | "requesting" | "recording" | "transcribing">("idle");
  const [elapsed, setElapsed] = useState(0);
  const active = useRef<Take>();
  const inProgress = phase !== "idle";
  useLayoutEffect(() => {
    if (!inProgress) return;
    onActivity?.(true);
    return () => onActivity?.(false);
  }, [inProgress,onActivity]);
  const callbacks = useRef({ onTranscript, onError, t });
  useLayoutEffect(() => { callbacks.current = { onTranscript, onError, t }; });

  function cancel(take = active.current, render = true) {
    if (!take || take !== active.current) return;
    // Revoke ownership first. stop() and abort() may synchronously run callbacks.
    active.current = undefined;
    take.controller.abort();
    clearTimeout(take.deadline);
    releaseAudio(take);
    try {
      if (take.recorder?.state === "recording") take.recorder.stop();
      if (take.recognition?.abort) take.recognition.abort();
      else take.recognition?.stop?.();
    } catch { /* Already closed by the browser. */ }
    if (render) { setPhase("idle"); setElapsed(0); }
  }

  useLayoutEffect(() => {
    const stop = () => cancel();
    const background = () => { if (document.hidden) stop(); };
    const switched = (e: StorageEvent) => { if (e.key === ACCOUNT_EPOCH || !e.key) stop(); };
    document.addEventListener("visibilitychange", background);
    window.addEventListener("storage", switched);
    const events = ["pagehide", "offline", SESSION_INVALIDATED, "orbit:cancel-dictation"];
    events.forEach(event => window.addEventListener(event, stop));
    return () => {
      cancel(active.current, false);
      document.removeEventListener("visibilitychange", background);
      window.removeEventListener("storage", switched);
      events.forEach(event => window.removeEventListener(event, stop));
    };
  }, []);
  useLayoutEffect(() => { if (disabled) cancel(); }, [disabled]);

  function current(take: Take) {
    if (take !== active.current) return false;
    if (document.hidden || navigator.onLine === false || currentOfflineEpoch() !== take.epoch) { cancel(take); return false; }
    return true;
  }
  function fail(take: Take, key = "voiceFailed") {
    if (!current(take)) return;
    cancel(take);
    callbacks.current.onError?.(callbacks.current.t(key));
  }
  function deliver(take: Take, text: string, model?: string) {
    if (!current(take)) return;
    if (!text.trim()) return fail(take);
    cancel(take);
    (take.chatTranscript ?? callbacks.current.onTranscript)(text.trim(), model);
  }
  function finish(take = active.current) {
    if (!take || !current(take) || take.finishing) return;
    take.finishing = true;
    setPhase("transcribing");
    take.deadline = window.setTimeout(() => fail(take), 45000);
    try {
      if (take.recorder?.state === "recording") take.recorder.stop();
      else if (take.recognition?.stop) take.recognition.stop();
      else fail(take);
    } catch { fail(take); }
    releaseAudio(take);
  }
  function recording(take: Take) {
    if (!current(take)) return;
    clearTimeout(take.deadline);
    setElapsed(0);
    setPhase("recording");
    const start = Date.now();
    take.timer = window.setInterval(() => {
      if (!current(take)) return;
      const seconds = Math.floor((Date.now()-start)/1000);
      if (seconds >= 120) finish(take);
      else setElapsed(seconds);
    }, 1000);
  }

  async function startRecording() {
    if (disabled || active.current || document.hidden || navigator.onLine === false) return;
    cancelDictation();
    const take: Take = {
      epoch: currentOfflineEpoch(), controller: new AbortController(),
      chatTranscript: contextHint === "chat" ? onTranscript : undefined,
    };
    active.current = take;
    setPhase("requesting");
    take.deadline = window.setTimeout(() => fail(take, "voiceTimeout"), 45000);
    try {
      if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
        const w = window as Window & {SpeechRecognition?: new()=>SpeechInput; webkitSpeechRecognition?: new()=>SpeechInput};
        const Recognition = w.SpeechRecognition || w.webkitSpeechRecognition;
        if (!Recognition) return fail(take, "voiceUnsupported");
        const rec = take.recognition = new Recognition();
        rec.lang = locale === "zh" ? "zh-CN" : "en-US";
        rec.interimResults = false;
        rec.maxAlternatives = 1;
        rec.onresult = e => deliver(take, e.results[0]?.[0]?.transcript || "");
        rec.onerror = e => fail(take, e?.error === "not-allowed" ? "voiceDenied"
          : e?.error === "aborted" ? "voiceInterrupted" : "voiceFailed");
        rec.onend = () => { if (current(take)) { take.recognition = undefined; fail(take); } };
        rec.start();
        recording(take);
        return;
      }

      const stream = await navigator.mediaDevices.getUserMedia({audio:true});
      if (!current(take)) { stream.getTracks().forEach(track=>track.stop()); return; }
      take.stream = stream;
      const [input] = stream.getTracks();
      if (!input || input.muted || input.readyState === "ended") return fail(take, "voiceInterrupted");
      input.onmute = input.onended = () => {
        if (!take.finishing && take.stream === stream) fail(take, "voiceInterrupted");
      };
      const picked = pickAudioMime();
      const recorder = take.recorder = picked.mimeType ? new MediaRecorder(stream, {mimeType:picked.mimeType}) : new MediaRecorder(stream);
      const chunks: Blob[] = [];
      recorder.ondataavailable = e => { if (current(take) && e.data?.size) chunks.push(e.data); };
      recorder.onerror = () => fail(take);
      recorder.onstop = async () => {
        if (!current(take)) return;
        releaseAudio(take);
        if (!take.finishing) return fail(take);
        const mime = recorder.mimeType || picked.mimeType || "audio/webm";
        const ext = mime.includes("mp4") || mime.includes("m4a") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
        const blob = new Blob(chunks, {type:mime});
        if (blob.size<200) return fail(take,"voiceTooShort");
        try {
          const audio = await blobToBase64(blob);
          if (!current(take)) return;
          const res = await api<{text:string;model:string}>("/api/audio/transcribe","POST",{
            audio_base64:audio, mime_type:mime.split(";")[0], filename:"voice."+ext,
            locale, context_hint:contextHint,
          },undefined,take.controller.signal);
          deliver(take,res.text || "",res.model);
        } catch { fail(take); }
      };
      recorder.start(250);
      recording(take);
    } catch (error) {
      const denied = error instanceof Error && ["NotAllowedError","SecurityError"].includes(error.name);
      fail(take,denied?"voiceDenied":"voiceUnavailable");
    }
  }

  const fmtTime = (sec: number) => `${String(Math.floor(sec / 60)).padStart(2, "0")}:${String(sec % 60).padStart(2, "0")}`;

  if (phase === "recording") {
    return (
      <span className="voice-rec-bar" role="status" aria-live="polite">
        <span className="voice-rec-dot" aria-hidden="true" />
        <span className="voice-rec-timer mono" aria-live="off">{fmtTime(elapsed)}</span>
        <button
          type="button"
          className="voice-rec-btn voice-rec-stop"
          onClick={() => finish()}
          title={t("voiceStop")}
          aria-label={t("voiceStop")}
        >
          {t("voiceStop")}
        </button>
        <button
          type="button"
          className="voice-rec-btn voice-rec-cancel"
          onClick={() => cancel()}
          title={t("voiceCancel")}
          aria-label={t("voiceCancel")}
        >
          {t("voiceCancel")}
        </button>
      </span>
    );
  }

  if (phase === "transcribing" || phase === "requesting") {
    return (
      <span className="voice-rec-bar is-busy" role="status" aria-live="polite">
        <span className="voice-rec-spinner" aria-hidden="true" />
        <span className="voice-rec-label">{t(phase==="requesting"?"voiceWaiting":"voiceTranscribing")}</span>
        <button className="voice-rec-btn voice-rec-cancel" type="button" onClick={()=>cancel()}>{t("voiceCancel")}</button>
      </span>
    );
  }

  return (
    <button
      type="button"
      className={compact ? "dock-mic-btn" : "btn ledger-voice-btn"}
      onClick={startRecording}
      disabled={disabled}
      title={label || t("voiceStart")}
      aria-label={label || t("voiceStart")}
    >
      <svg viewBox="0 0 24 24" width={compact ? 16 : 15} height={compact ? 16 : 15} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <rect x="9" y="3" width="6" height="11" rx="3" />
        <path d="M5 11a7 7 0 0014 0" />
        <path d="M12 18v3M9 21h6" />
      </svg>
      {!compact && <span>{label || t("voiceStart")}</span>}
    </button>
  );
}
