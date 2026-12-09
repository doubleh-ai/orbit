import { useEffect, useRef, useState } from "react";
import { api } from "../api";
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

export function VoiceMicButton({
  locale,
  contextHint = "chat",
  compact = false,
  label,
  disabled = false,
  t,
  onTranscript,
  onError,
}: VoiceMicButtonProps) {
  const [phase, setPhase] = useState<"idle" | "recording" | "transcribing">("idle");
  const [elapsed, setElapsed] = useState(0);
  const recorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const cancelledRef = useRef(false);
  const timerRef = useRef<number | null>(null);

  const cleanupMedia = () => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((tr) => tr.stop());
      streamRef.current = null;
    }
    recorderRef.current = null;
  };

  useEffect(() => () => cleanupMedia(), []);

  const fallbackSpeechRecognition = (): boolean => {
    const w = window as unknown as {
      SpeechRecognition?: new () => {
        lang: string;
        interimResults: boolean;
        maxAlternatives: number;
        onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
        onerror: (() => void) | null;
        onend: (() => void) | null;
        start: () => void;
      };
      webkitSpeechRecognition?: new () => {
        lang: string;
        interimResults: boolean;
        maxAlternatives: number;
        onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
        onerror: (() => void) | null;
        onend: (() => void) | null;
        start: () => void;
      };
    };
    const SR = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!SR) return false;
    try {
      const rec = new SR();
      rec.lang = locale === "zh" ? "zh-CN" : "en-US";
      rec.interimResults = false;
      rec.maxAlternatives = 1;
      setPhase("recording");
      rec.onresult = (ev) => {
        const transcript = ev.results?.[0]?.[0]?.transcript?.trim() || "";
        if (transcript) onTranscript(transcript, "browser-speech");
      };
      rec.onerror = () => {
        onError?.(t("voiceFailed"));
      };
      rec.onend = () => {
        setPhase("idle");
      };
      rec.start();
      return true;
    } catch {
      return false;
    }
  };

  const startRecording = async () => {
    if (disabled || phase !== "idle") return;
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      if (!fallbackSpeechRecognition()) {
        onError?.(t("voiceUnsupported"));
      }
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      chunksRef.current = [];
      cancelledRef.current = false;
      const picked = pickAudioMime();
      const recorder = picked.mimeType
        ? new MediaRecorder(stream, { mimeType: picked.mimeType })
        : new MediaRecorder(stream);
      recorderRef.current = recorder;

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      recorder.onstop = async () => {
        const wasCancelled = cancelledRef.current;
        const mime = recorder.mimeType || picked.mimeType || "audio/webm";
        const ext = mime.includes("mp4") || mime.includes("m4a") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm";
        const blob = new Blob(chunksRef.current, { type: mime });
        chunksRef.current = [];
        cleanupMedia();
        if (wasCancelled || blob.size < 200) {
          setPhase("idle");
          setElapsed(0);
          return;
        }
        setPhase("transcribing");
        try {
          const b64 = await blobToBase64(blob);
          const res = await api<{ text: string; model: string }>("/api/audio/transcribe", "POST", {
            audio_base64: b64,
            mime_type: mime.split(";")[0],
            filename: `voice.${ext}`,
            locale,
            context_hint: contextHint,
          });
          if (res.text?.trim()) {
            onTranscript(res.text.trim(), res.model);
          } else {
            onError?.(t("voiceFailed"));
          }
        } catch {
          onError?.(t("voiceFailed"));
        } finally {
          setPhase("idle");
          setElapsed(0);
        }
      };

      recorder.start(250);
      setElapsed(0);
      setPhase("recording");
      timerRef.current = window.setInterval(() => {
        setElapsed((prev) => {
          if (prev >= 119) {
            recorderRef.current?.stop();
            return 120;
          }
          return prev + 1;
        });
      }, 1000);
    } catch {
      cleanupMedia();
      setPhase("idle");
      onError?.(t("voiceDenied"));
    }
  };

  const stopRecording = () => {
    cancelledRef.current = false;
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.stop();
    } else {
      cleanupMedia();
      setPhase("idle");
    }
  };

  const cancelRecording = () => {
    cancelledRef.current = true;
    if (recorderRef.current && recorderRef.current.state !== "inactive") {
      recorderRef.current.stop();
    } else {
      cleanupMedia();
      setPhase("idle");
      setElapsed(0);
    }
  };

  const fmtTime = (sec: number) => `${String(Math.floor(sec / 60)).padStart(2, "0")}:${String(sec % 60).padStart(2, "0")}`;

  if (phase === "recording") {
    return (
      <span className="voice-rec-bar" role="status" aria-live="polite">
        <span className="voice-rec-dot" aria-hidden="true" />
        <span className="voice-rec-timer mono">{fmtTime(elapsed)}</span>
        <button
          type="button"
          className="voice-rec-btn voice-rec-stop"
          onClick={stopRecording}
          title={t("voiceStop")}
          aria-label={t("voiceStop")}
        >
          {t("voiceStop")}
        </button>
        <button
          type="button"
          className="voice-rec-btn voice-rec-cancel"
          onClick={cancelRecording}
          title={t("voiceCancel")}
          aria-label={t("voiceCancel")}
        >
          {t("voiceCancel")}
        </button>
      </span>
    );
  }

  if (phase === "transcribing") {
    return (
      <span className="voice-rec-bar is-busy" role="status" aria-live="polite">
        <span className="voice-rec-spinner" aria-hidden="true" />
        <span className="voice-rec-label">{t("voiceTranscribing")}</span>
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
