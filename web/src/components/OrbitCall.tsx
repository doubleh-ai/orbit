import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AudioLines, Mic, MicOff, Phone, PhoneOff, Square, Volume2, X } from "lucide-react";
import { useApp, useChatSelection } from "../ctx";
import { SESSION_INVALIDATED } from "../api";
import { emptyDraft, reviseDraft, type CallDraft } from "../voice/draft";
import {
  endLease, getCallConfig, getLease, openBrowserSpeech, openRealtime, supportsBrowserSpeech, textConfig,
  type CallConfig, type CallTransport, type StopReason,
} from "../voice/transport";
import { cancelDictation } from "./VoiceMicButton";
import "./orbit-call.css";

type Provider = "realtime" | "browser";
type Phase = "idle" | "starting" | "live" | "ended" | "hidden" | "idleLimit" | StopReason;
type Caption = { id: string; speaker: "user" | "assistant"; text: string; final: boolean };
type Pending = { id: string; text?: string; edited?: boolean };
type Review = { reason: "gap" | "edited" | "unheard" } | { reason: "note"; text: string };
const INACTIVITY_MS = 90_000;
const MAX_DRAFT = 2000;
const icon = { size: 16, strokeWidth: 1.65, "aria-hidden": true } as const;
const phaseLabels: Record<Phase, string> = {
  idle: "voiceCallReady", starting: "voiceCallConnecting", live: "voiceCallListening", ended: "voiceCallEnded",
  hidden: "voiceCallHidden", idleLimit: "voiceCallIdleLimit", disconnected: "voiceCallDisconnected",
  permission: "voiceCallPermission", unavailable: "voiceCallUnavailable", limited: "voiceCallLimit", busy: "voiceCallBusy",
  duration: "voiceCallDuration", interrupted: "voiceCallInterrupted", hourly: "voiceCallHourly",
};

function clock(seconds: number) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

// This native dialog is portalled outside the chat dock. The keyboard can
// cover it even while the layout viewport and 100dvh remain unchanged.
function trackCallViewport(panel: HTMLDialogElement) {
  const view = window.visualViewport;
  let frame = 0, last = "";
  const revealEditor = () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      const active = document.activeElement;
      if (!panel.open || !active || !panel.contains(active) || !active.matches("textarea,input")) return;
      const box = panel.getBoundingClientRect();
      const editor = active.closest(".orbit-call-editor")?.getBoundingClientRect();
      // Keep the handoff action alongside the draft when both fit. In short
      // landscape windows protect the active field first.
      const field = editor && editor.height + 16 <= box.height ? editor : active.getBoundingClientRect();
      // Scroll only the dialog. Neither steal focus nor pan the page behind it.
      if (field.top < box.top + 8) panel.scrollTop += field.top - box.top - 8;
      else if (field.bottom > box.bottom - 8) panel.scrollTop += field.bottom - box.bottom + 8;
    });
  };
  const reset = () => {
    cancelAnimationFrame(frame);
    last = "";
    panel.style.removeProperty("--call-top");
    panel.style.removeProperty("--call-height");
  };
  const sync = () => {
    if (document.hidden || !panel.open || (view && Math.abs(view.scale - 1) > .02)) return reset();
    const height = Math.round(view?.height || window.innerHeight);
    const top = Math.max(0, Math.round(view?.offsetTop || 0));
    const bounds = [window.innerWidth, window.innerHeight, height, top].join("/");
    if (bounds === last) return; // scrolling back to read captions is intentional
    last = bounds;
    panel.style.setProperty("--call-top", top + "px");
    panel.style.setProperty("--call-height", height + "px");
    revealEditor();
  };
  sync();
  const listeners = new AbortController();
  const options = { signal: listeners.signal };
  panel.addEventListener("focusin", revealEditor, options);
  panel.addEventListener("input", revealEditor, options);
  view?.addEventListener("resize", sync, options);
  view?.addEventListener("scroll", sync, options);
  window.addEventListener("resize", sync, options);
  window.addEventListener("pagehide", reset, options);
  window.addEventListener("pageshow", sync, options);
  document.addEventListener("visibilitychange", sync, options);
  return () => {
    listeners.abort();
    reset();
  };
}

export function OrbitCall({ onText, onTalk, disabled, priorLength = 0, launchIn, onLaunch }: {
  onText: (text: string) => void;
  onTalk?: () => void;
  disabled?: boolean;
  priorLength?: number;
  launchIn?: HTMLElement | null;
  onLaunch?: () => void;
}) {
  const { t, b, locale, state, offline } = useApp();
  const selection = useChatSelection();
  const destination = state.ledgers?.find((ledger) => ledger.id === selection.ledger_id)?.name ??
    state.projects.find((project) => project.id === selection.project_id)?.name;
  const selectedTask = state.tasks?.find((task) => task.id === selection.task_id);
  const destinationName = [destination && b(destination), selectedTask && b(selectedTask.title)].filter(Boolean).join(" · ");
  const [target, setTarget] = useState<{ taskId?: number }>();
  const targetChanged = !!target && (target.taskId !== selection.task_id || (target.taskId !== undefined && !selectedTask));
  const [copyResult, setCopyResult] = useState<"copiedGeneric" | "entrySelectText">();
  const id = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const releaseViewport = useRef<() => void>();
  const audio = useRef<HTMLAudioElement>(null);
  const transport = useRef<CallTransport>();
  const generation = useRef(0);
  const configRequest = useRef<AbortController>();
  const captionBox = useRef<HTMLDivElement>(null);
  const followCaptions = useRef(true);
  const lease = useRef<string>();
  const started = useRef(false);
  const sendTranscript = useRef(onText);
  const locked = useRef(false);
  const held = useRef("");
  const awaitingManual = useRef(false);
  const editedWhileHeld = useRef(false);
  const pending = useRef<Pending[]>([]);
  const latest = useRef<CallDraft>(emptyDraft);
  const lastActivity = useRef(0);
  const deadline = useRef(0);
  const audioRead = useRef(0);

  const [choosing, setChoosing] = useState(false);
  const [config, setConfig] = useState<CallConfig>(textConfig);
  const [retryIn, setRetryIn] = useState(0);
  const hourlyLimit = config.realtime && config.starts_remaining === 0;
  const [checkingConfig, setCheckingConfig] = useState(false);
  const [provider, setProvider] = useState<Provider>();
  const [phase, setPhase] = useState<Phase>("idle");
  const [draft, setDraft] = useState(emptyDraft);
  const [correction, setCorrection] = useState("");
  const [correctionFor, setCorrectionFor] = useState(0);
  const staleCorrection = Boolean(correction.trim()) && correctionFor !== draft.revision;
  const [configFailed, setConfigFailed] = useState(false);
  const canOfferCall = config.realtime && !hourlyLimit && !configFailed;
  const [review, setReview] = useState<Review>();
  const [captions, setCaptions] = useState<Caption[]>([]);
  const [muted, setMuted] = useState(false);
  const [push, setPush] = useState(false);
  const [holding, setHolding] = useState(false);
  const [inputReady, setInputReady] = useState(false);
  const [checkingSpeech, setCheckingSpeech] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [audioBlocked, setAudioBlocked] = useState(false);
  const [timeLeft, setTimeLeft] = useState(textConfig.seconds);
  const [idleWarning, setIdleWarning] = useState(false);
  const [turns, setTurns] = useState(0);
  const live = phase === "live";

  useLayoutEffect(() => {
    const box = captionBox.current;
    if (box && followCaptions.current) box.scrollTop = box.scrollHeight;
  }, [captions]);

  const updateDraft = useCallback((next: CallDraft) => {
    latest.current = next;
    setDraft(next);
  }, []);

  const interruptRead = useCallback(() => {
    // Microphone and editor changes cancel local dictation playback only.
    // Realtime output stays interruptible until the transport stops it.
    if (!audioRead.current) return;
    audioRead.current = 0;
    window.speechSynthesis?.cancel();
    setSpeaking(false);
  }, []);

  const clearPending = useCallback((reason: "cancel" | "released" | "interrupted") => {
    const retainReview = reason !== "cancel";
    if (retainReview && (pending.current.length || awaitingManual.current)) {
      // A later utterance may have finished before an earlier one. Keep its
      // words for review, without applying corrections across a missing turn.
      const draft = latest.current;
      const confirmed = pending.current.map(item=>item.text?.trim()).filter(Boolean);
      const edited = editedWhileHeld.current || pending.current.some(item => item.edited);
      const text = draft.text || confirmed.join("\n");
      // A normal release can return no speech event at all. Only offer to
      // keep an unchanged, previously usable draft if nothing was transcribed.
      if (reason === "released" && awaitingManual.current && !pending.current.length && !edited && !draft.needsReview) {
        if (text.trim()) updateDraft({ ...draft, revision: draft.revision + 1, needsReview: true });
        setReview({ reason: "unheard" });
      } else if (text || pending.current.length) {
        updateDraft({ ...draft, text, revision: draft.revision + 1, needsReview: true });
        setReview({ reason: edited ? "edited" : "gap" });
      }
    }
    const interrupted = new Set(pending.current.map(item => item.id));
    pending.current = [];
    awaitingManual.current = false;
    editedWhileHeld.current = false;
    setCheckingSpeech(false);
    setCaptions(current => current.filter(entry => entry.final || entry.speaker === "assistant" ||
      !interrupted.has(entry.id) || (retainReview && entry.text.trim())));
  }, [updateDraft]);

  const stop = useCallback((reason: Phase) => {
    generation.current++;
    started.current = false;
    held.current = "";
    transport.current?.close();
    transport.current = undefined;
    interruptRead();
    setSpeaking(false);
    clearPending("interrupted");
    setHolding(false);
    setAudioBlocked(false);
    setIdleWarning(false);
    setPhase(reason);
  }, [clearPending, interruptRead]);

  useEffect(() => {
    function onHidden() {
      if (started.current) stop("hidden");
      else interruptRead();
    }
    function onVisibility() {
      if (document.hidden) onHidden();
    }
    function disconnect() {
      if (started.current) stop("disconnected");
      else interruptRead();
    }
    // Release capture synchronously, including a start still waiting for permission.
    window.addEventListener("offline", disconnect);
    window.addEventListener(SESSION_INVALIDATED, disconnect);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", onHidden);
    return () => {
      releaseViewport.current?.();
      configRequest.current?.abort();
      configRequest.current = undefined;
      window.removeEventListener("offline", disconnect);
      window.removeEventListener(SESSION_INVALIDATED, disconnect);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", onHidden);
      generation.current++;
      started.current = false;
      transport.current?.close();
      transport.current = undefined;
      if (audioRead.current) {
        audioRead.current = 0;
        window.speechSynthesis?.cancel();
      }
    };
  }, [interruptRead, stop]);

  // A project chat can survive removal of its selected task in another tab.
  // Keep the draft available in the dialog, never redirect it to the project.
  useLayoutEffect(() => {
    if (targetChanged) stop("ended");
  }, [targetChanged, stop]);

  useEffect(() => {
    if ((disabled || offline) && started.current) stop(offline ? "disconnected" : "ended");
  }, [disabled, offline, stop]);

  useEffect(() => {
    if (phase !== "starting") return;
    const timeout = window.setTimeout(() => stop("disconnected"), 25_000);
    return () => window.clearTimeout(timeout);
  }, [phase, stop]);

  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => {
      const now = performance.now();
      const remaining = Math.max(0, Math.ceil((deadline.current - now) / 1000));
      setTimeLeft(remaining);
      if (!remaining) stop("duration");
      else {
        const inactive = now - lastActivity.current;
        if (inactive >= INACTIVITY_MS) stop("idleLimit");
        else setIdleWarning(inactive >= INACTIVITY_MS - 15_000);
      }
    }, 500);
    return () => window.clearInterval(timer);
  }, [live, stop]);

  const checkConfig = useCallback(async () => {
    configRequest.current?.abort();
    const request = new AbortController();
    configRequest.current = request;
    setCheckingConfig(true);
    setConfigFailed(false);
    const timeout = window.setTimeout(() => request.abort(), 8000);
    try {
      const value = await getCallConfig(request.signal);
      if (configRequest.current !== request) return;
      setRetryIn(value.retry_after_seconds ?? 0);
      setConfig(value);
      if (!started.current) setTimeLeft(value.seconds);
      return value;
    } catch {
      if (configRequest.current === request) setConfigFailed(true);
    } finally {
      window.clearTimeout(timeout);
      if (configRequest.current === request) {
        configRequest.current = undefined;
        setCheckingConfig(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!target || !hourlyLimit || !config.retry_after_seconds) return;
    const until = Date.now() + config.retry_after_seconds * 1000;
    const timer = window.setInterval(() => {
      const remaining = Math.max(0, Math.ceil((until - Date.now()) / 1000));
      setRetryIn(remaining);
      if (!remaining && !document.hidden && navigator.onLine !== false) {
        window.clearInterval(timer);
        // Recheck availability only. Opening the mic always needs a new gesture.
        void checkConfig();
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [target, hourlyLimit, config, checkConfig]);

  function show() {
    if (!dialog.current || dialog.current.open || disabled) return;
    cancelDictation();
    setChoosing(Boolean(onTalk && !offline && supportsBrowserSpeech()));
    locked.current = false;
    // Bind the answer visible when the panel opened, including text-only
    // fallback. Later updates must not redirect "share the one above".
    setTarget({ taskId: selection.task_id });
    setCopyResult(undefined);
    sendTranscript.current = onText;
    followCaptions.current = true;
    setReview(undefined);
    setCorrection("");
    updateDraft(emptyDraft);
    setCaptions([]);
    setProvider(undefined);
    setConfig(textConfig);
    setPhase("idle");
    setTimeLeft(textConfig.seconds);
    dialog.current.showModal();
    releaseViewport.current = trackCallViewport(dialog.current);
    if (offline || navigator.onLine === false) {
      setCheckingConfig(false);
      setConfigFailed(true);
    } else checkConfig();
  }

  function close() {
    configRequest.current?.abort();
    configRequest.current = undefined;
    stop("ended");
    setReview(undefined);
    setCorrection("");
    releaseViewport.current?.();
    releaseViewport.current = undefined;
    dialog.current?.close();
    setTarget(undefined);
    updateDraft(emptyDraft);
    setCaptions([]);
    setCheckingConfig(false);
  }

  function amendCaption(entry: Caption, append = false) {
    setCaptions((all) => {
      const old = all.find((item) => item.id === entry.id && item.speaker === entry.speaker);
      if (!old) return [...all.slice(-59), entry];
      if (old.final) return all;
      return all.map((item) => item === old ? { ...entry, text: append ? item.text + entry.text : entry.text } : item);
    });
  }

  function start(nextProvider: Provider) {
    if (disabled || targetChanged || offline || navigator.onLine === false || started.current || document.hidden) return;
    if (nextProvider === "realtime" && (!canOfferCall || checkingConfig)) return;
    const openAudio = audio.current;
    if (nextProvider === "realtime" && (!openAudio || !navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection)) {
      setPhase("unavailable");
      return;
    }
    interruptRead();
    const request = ++generation.current;
    started.current = true;
    setPhase("starting");
    setInputReady(nextProvider === "browser");
    setProvider(nextProvider);
    setMuted(false);
    setPush(false);
    setTimeLeft(config.seconds);
    setTurns(config.turns);
    const current = () => generation.current === request && started.current && !document.hidden && navigator.onLine !== false;
    let settings = config;
    const activity = () => { lastActivity.current = performance.now(); };
    const namespace = (turnId: string) => `${request}:${turnId}`;
    const speech = (turnId: string) => {
      const turn = namespace(turnId);
      if (!current() || pending.current.some((entry) => entry.id === turn)) return;
      // A later utterance needs its own review if the previous one is unresolved.
      if (latest.current.needsReview) {
        setReview(previous => previous?.reason === "unheard" ? { reason: "gap" } : previous);
      }
      interruptRead();
      setCaptions((all) => all.map((entry) => entry.speaker === "assistant" && !entry.final
        ? { ...entry, final: true } : entry));
      activity();
      // Reserve the caption in speaking order, even if its final text is
      // delivered after a later correction.
      amendCaption({ id: turn, speaker: "user", text: "", final: false });
      pending.current.push({ id: turn, edited: editedWhileHeld.current });
      setCheckingSpeech(true);
    };
    const handlers = {
      ready(limit = settings.seconds) {
        if (!current()) return;
        activity();
        const seconds = Math.min(settings.seconds, limit);
        deadline.current = performance.now() + seconds * 1000;
        setTimeLeft(Math.ceil(seconds));
        setPhase("live");
        if (nextProvider === "realtime" && settings.starts_remaining === 1) void checkConfig();
      },
      stop(reason: StopReason, retryAfter?: number) {
        if (!current()) return;
        if (reason === "hourly" && retryAfter) {
          setRetryIn(retryAfter);
          setConfig({ ...settings, starts_remaining: 0, retry_after_seconds: retryAfter });
        }
        stop(reason);
      },
      endedBeforeReady() {
        if (settings.starts_remaining === 1 && generation.current === request + 1 &&
            dialog.current?.open && !document.hidden && navigator.onLine !== false) void checkConfig();
      },
      speech,
      user(turnId: string, text: string, final: boolean) {
        if (!current()) return;
        const turn = namespace(turnId);
        if (!pending.current.some((entry) => entry.id === turn)) speech(turnId);
        amendCaption({ id: turn, speaker: "user", text, final }, !final && nextProvider === "realtime");
        if (!final) return;
        const record = pending.current.find((entry) => entry.id === turn);
        if (record) record.text = text;
        while (pending.current[0]?.text !== undefined) {
          const first = pending.current.shift()!;
          const base = latest.current;
          // Never apply a late correction to a newer typed expense, or
          // across a missing turn. Its words remain in the transcript.
          if (first.edited || !first.text?.trim()) {
            if (first.edited || base.text || pending.current.length) {
              updateDraft({ ...base, revision: base.revision + 1, needsReview: true });
              setReview({ reason: first.edited ? "edited" : "gap" });
            }
          } else if (!base.needsReview) {
            const revised = reviseDraft(base, first.text);
            updateDraft(revised);
            if (revised.needsReview) setReview({ reason: "note", text: first.text });
          }
        }
        awaitingManual.current = false;
        editedWhileHeld.current = false;
        setCheckingSpeech(Boolean(pending.current.length));
        activity();
      },
      drop(cancelled = false) { if (current()) clearPending(cancelled ? "cancel" : "released"); },
      caption(turnId: string, text: string, final: boolean) {
        if (current()) amendCaption({ id: namespace(turnId), speaker: "assistant", text, final }, !final);
      },
      playing(on: boolean) { if (current()) setSpeaking(on); },
      inputReady(ready: boolean) { if (current()) setInputReady(ready); },
      budget(remaining: number) { if (current()) setTurns(remaining); },
      blocked(on: boolean) { if (current()) setAudioBlocked(on); },
    };

    if (nextProvider === "browser") {
      const recognition = openBrowserSpeech(locale, handlers);
      transport.current = recognition;
      recognition.start();
      return;
    }
    void (async () => {
      try {
        if (lease.current) {
          const previous = lease.current;
          let receipt = await getLease(previous);
          if (!current()) return;
          if (["active", "starting", "closing"].includes(receipt.status)) receipt = await endLease(previous);
          if (!current()) return;
          if (["active", "starting", "closing"].includes(receipt.status)) return stop("busy");
        }
        // Another tab may have used the last start while this panel was open.
        if (settings.starts_remaining !== undefined) {
          const fresh = await checkConfig();
          if (!current()) return;
          if (!fresh?.realtime) return stop("unavailable");
          if (fresh.starts_remaining === 0) return stop("hourly");
          settings = fresh;
          setTurns(settings.turns);
        }
        const next = crypto.randomUUID();
        lease.current = next;
        transport.current = openRealtime(next, locale, settings.turns, openAudio!, handlers);
      } catch {
        if (current()) stop("disconnected");
      }
    })();
  }

  function setMute() {
    const next = !muted;
    if (!next) interruptRead();
    transport.current?.mute(next);
    if (next) {
      held.current = "";
      setHolding(false);
      clearPending("interrupted");
    }
    setMuted(next);
  }

  function setPushMode() {
    const next = !push;
    if (!next) interruptRead();
    held.current = "";
    setHolding(false);
    clearPending("interrupted");
    transport.current?.pushMode(next);
    setPush(next);
  }

  function press(source: string) {
    if (muted || !live || document.hidden || held.current || awaitingManual.current) return;
    interruptRead();
    if (!transport.current?.press()) return;
    if (!latest.current.needsReview) setReview(undefined);
    held.current = source;
    awaitingManual.current = true;
    editedWhileHeld.current = false;
    lastActivity.current = performance.now();
    setHolding(true);
    setCheckingSpeech(true);
  }

  function release(source: string, cancel = false) {
    if (!held.current || held.current !== source) return;
    held.current = "";
    setHolding(false);
    transport.current?.release(cancel);
  }

  function stopSpeaking() {
    transport.current?.interrupt();
    interruptRead();
    setCaptions((all) => all.map((entry) => entry.speaker === "assistant" && !entry.final ? { ...entry, final: true } : entry));
  }

  function readDraft() {
    if (document.hidden || phase==="starting" || held.current || awaitingManual.current || !window.speechSynthesis || !latest.current.text.trim()) return;
    const utterance = new SpeechSynthesisUtterance(latest.current.text);
    utterance.lang = locale === "zh" ? "zh-CN" : "en-US";
    const local = window.speechSynthesis.getVoices().find((voice) => voice.localService && voice.lang.startsWith(locale));
    if (local) utterance.voice = local;
    interruptRead();
    const read = Date.now();
    audioRead.current = read;
    const done = () => { if (audioRead.current === read) interruptRead(); };
    utterance.onend = done;
    utterance.onerror = done;
    setSpeaking(true);
    window.speechSynthesis.speak(utterance);
  }

  async function copyDraft() {
    const current = generation.current;
    const unchanged = () => current === generation.current && latest.current.revision === draft.revision;
    try {
      await navigator.clipboard.writeText(draft.text);
      if (unchanged()) setCopyResult("copiedGeneric");
    } catch {
      if (!unchanged()) return;
      const field = dialog.current?.querySelector("textarea");
      field?.focus();
      field?.select();
      setCopyResult("entrySelectText");
    }
  }

  function handOff(revision: number) {
    const selected = latest.current;
    const value = selected.text.trim();
    if (disabled || targetChanged || locked.current || held.current || awaitingManual.current || pending.current.length ||
        selected.revision !== revision || selected.needsReview || !value || correction.trim() || value.length + priorLength > MAX_DRAFT) return;
    locked.current = true;
    close();
    sendTranscript.current(value);
  }

  const browserAvailable = typeof window !== "undefined" && supportsBrowserSpeech();
  const listening = live && inputReady && !muted && (!push || holding) && (provider !== "realtime" || turns > 0);
  const canHandOff = Boolean(!targetChanged && draft.text.trim() && draft.text.trim().length + priorLength <= MAX_DRAFT && !correction.trim() &&
    !draft.needsReview && !checkingSpeech && !holding && !disabled);
  const status = speaking ? "voiceCallSpeaking" : live && muted ? "voiceCallMuted"
    : live && checkingSpeech && !holding ? "voiceCallTranscribing"
      : live && !inputReady && turns > 0 ? "voiceCallPreparing"
      : live && push && !holding ? review?.reason === "unheard" ? "voiceCallGap" : "voiceCallPushReady"
      : phase === "hourly" && config.starts_remaining !== undefined ? "voiceCallReady" : phaseLabels[phase];
  const offerTalk = choosing && !!onTalk && !targetChanged && !offline;
  const launcher = <button type="button" className="orbit-call-launch" disabled={disabled}
    onClick={() => { if (launchIn) onLaunch?.(); show(); }}
    aria-haspopup="dialog" aria-label={t("voiceCallTitle")} title={t("voiceCallTitle")}>
    <AudioLines size={launchIn ? 18 : 20} strokeWidth={1.8} aria-hidden="true" />
    {launchIn && t("voiceCallTitle")}
  </button>;
  return <>
    {launchIn ? createPortal(launcher, launchIn) : launcher}
    {typeof document !== "undefined" && createPortal(
      <dialog ref={dialog} className="orbit-call" aria-labelledby={id + "-title"}
        onCancel={(event) => { event.preventDefault(); close(); }}>
        {offerTalk ? <div className="voice-intro">
          <button type="button" className="orbit-call-icon" onClick={close} aria-label={t("voiceCallClose")}><X {...icon} /></button>
          <span className="voice-emblem"><AudioLines size={32} strokeWidth={1.65} aria-hidden="true" /></span>
          <h2 id={id + "-title"}>{t("voiceCallTitle")}</h2>
          {destinationName && <strong>{destinationName}</strong>}
          <p>{t("talkIntro")}</p>
          <button type="button" className="orbit-call-button primary voice-begin" disabled={disabled}
            onClick={() => { close(); onTalk(); }}>
            <Mic {...icon} />{t("talkBegin")}
          </button>
          <button type="button" className="orbit-call-button voice-draft" onClick={() => setChoosing(false)}>
            {t(canOfferCall ? "talkOther" : "talkDraft")}
          </button>
          <small>{t("talkPrivacy")}</small>
        </div> : <div className="orbit-call-inner">
          <header className="orbit-call-top">
            <div>
              <h2 id={id + "-title"}>{t("voiceCallTitle")}</h2>
              {targetChanged ? <p role="alert">{t("voiceCallTargetChanged")}</p>
                : <p>{destinationName ? t("voiceCallDestination", { name: destinationName }) : t("voiceCallCurrentChat")}</p>}
            </div>
            <button type="button" className="orbit-call-icon" onClick={close} aria-label={t("voiceCallClose")}>
              <X {...icon} />
            </button>
          </header>

          {!targetChanged && <div className="orbit-call-status" data-listening={listening || undefined}>
            <div role="status"><AudioLines {...icon} /> {t(offline ? "voiceCallOffline" : status)}</div>
            {live && <div>{t("voiceCallTime", { time: clock(timeLeft) })}</div>}
            {!live && !offline && config.realtime && !checkingConfig && !configFailed && (hourlyLimit
              ? <div data-testid="call-cooldown">{t("voiceCallCooldown", { time: clock(retryIn) })}</div>
              : <div>{t("voiceCallMaxTime", { time: clock(config.seconds), turns: config.turns })}</div>)}
            {live && provider === "realtime" && <div>{t("voiceCallBudget", { turns })}</div>}
          </div>}
          {idleWarning && <p role="status" className="orbit-call-note">{t("voiceCallIdleWarning")}</p>}

          {!targetChanged && !live && phase !== "starting" && <section className="orbit-call-privacy" aria-label={t("voiceCallPrivacyTitle")}>
            {checkingConfig && <p role="status">{t("voiceCallChecking")}</p>}
            {configFailed && !offline && <div className="orbit-call-actions">
              <p role="alert">{t("voiceCallConfigError")}</p>
              <button type="button" className="orbit-call-button orbit-call-retry" onClick={checkConfig}>{t("voiceCallRetry")}</button>
            </div>}
            {canOfferCall && <p>{t("voiceCallRealtimePrivacy")}</p>}
            {browserAvailable && <p>{t("voiceCallBrowserPrivacy")}</p>}
            <p>{t("voiceCallStoragePrivacy")}</p>
            <div className="orbit-call-actions">
              {canOfferCall && <button type="button" className="orbit-call-button primary" onClick={() => start("realtime")} disabled={disabled || offline || checkingConfig}>
                <Phone {...icon} />{t(phase === "idle" ? "voiceCallStart" : "voiceCallReconnect")}
              </button>}
              {browserAvailable && <button type="button" className="orbit-call-button" onClick={() => start("browser")} disabled={disabled || offline}>
                <Mic {...icon} />{t("voiceCallBrowserStart")}
              </button>}
              {!canOfferCall && !browserAvailable && !checkingConfig && <p>{t("voiceCallTextFallback")}</p>}
            </div>
          </section>}

          {(live || phase === "starting") && <div className="orbit-call-controls">
            <p className="orbit-call-note">{t(provider === "realtime" ? "voiceCallRealtimeOn" : "voiceCallBrowserOn")}</p>
            <div className="orbit-call-actions">
              {live && <>
                <button type="button" className="orbit-call-button" aria-pressed={muted} onClick={setMute}>
                  {muted ? <MicOff {...icon} /> : <Mic {...icon} />}{t(muted ? "voiceCallUnmute" : "voiceCallMute")}
                </button>
                <button type="button" className="orbit-call-button" aria-pressed={push} onClick={setPushMode}>{t("voiceCallPush")}</button>
                {push && <button type="button" className="orbit-call-button" disabled={muted}
                  aria-pressed={holding}
                  onPointerDown={(event) => {
                    if (event.button !== 0 || held.current) return;
                    event.currentTarget.setPointerCapture(event.pointerId);
                    press("pointer:"+event.pointerId);
                  }}
                  onPointerUp={event => release("pointer:"+event.pointerId)}
                  onPointerCancel={event => release("pointer:"+event.pointerId,true)}
                  onLostPointerCapture={event => release("pointer:"+event.pointerId,true)}
                  onKeyDown={event => {
                    if (event.key !== " " && event.key !== "Enter") return;
                    event.preventDefault();
                    if (!event.repeat) press(event.key);
                  }}
                  onKeyUp={event => {
                    if (event.key !== " " && event.key !== "Enter") return;
                    event.preventDefault();
                    release(event.key);
                  }}
                  onClick={event => {
                    if (event.detail !== 0) return;
                    if (held.current) release("assistive");
                    else press("assistive");
                  }}
                  onBlur={() => release(held.current,true)}
                  >{t(holding ? "voiceCallRelease" : "voiceCallHold")}</button>}
              </>}
              <button type="button" className="orbit-call-button" onClick={() => stop("ended")}>
                <PhoneOff {...icon} />{t("voiceCallEnd")}
              </button>
            </div>
          </div>}

          {(!targetChanged || captions.length > 0) && <section className="orbit-call-transcript" aria-label={t("voiceCallTranscript")}>
            <div className="orbit-call-transcript-head">
              <h3>{t("voiceCallTranscript")}</h3>
              {speaking && <button type="button" className="orbit-call-button" onClick={stopSpeaking}>
                <Square {...icon} />{t("voiceCallInterrupt")}
              </button>}
              {audioBlocked && <button type="button" className="orbit-call-button" onClick={() => transport.current?.enableAudio?.()}>
                <Volume2 {...icon} />{t("voiceCallEnableAudio")}
              </button>}
            </div>
            <div className="orbit-call-captions" ref={captionBox} tabIndex={0} aria-label={t("voiceCallTranscript")}
              onScroll={({ currentTarget: box }) => {
                followCaptions.current = box.scrollHeight - box.clientHeight - box.scrollTop <= 12;
              }}>
              {captions.length === 0 && <p>{t("voiceCallEmptyTranscript")}</p>}
              {captions.map((entry) => <div key={entry.speaker + entry.id} className="orbit-call-caption">
                <span>{t(entry.speaker === "user" ? "voiceCallYou" : "voiceCallCopilot")}
                  {entry.final ? "" : " · " + t("voiceCallInterim")}</span>
                <p>{entry.text || t(entry.final ? "voiceCallGap" : "voiceCallTranscribing")}</p>
              </div>)}
            </div>
          </section>}

          <section className="orbit-call-editor">
            <label htmlFor={id + "-draft"}>{t("voiceCallDraft")}</label>
            {!draft.needsReview && draft.amount && <p className="orbit-call-note" role="status">{t("voiceCallCorrected", {
              currency: draft.amount.currency,
              before: new Intl.NumberFormat(locale).format(draft.amount.before),
              after: new Intl.NumberFormat(locale).format(draft.amount.after),
            })}</p>}
            {!draft.needsReview && draft.cancelledMessage && <p className="orbit-call-note" role="status">{t("voiceCallMessageCancelled")}</p>}
            {draft.needsReview && review && <div role="status" className="orbit-call-review">
              <p>{t(review.reason === "unheard" ? "voiceCallUnheard" : review.reason === "gap" ? "voiceCallGapReview"
                : review.reason === "edited" ? "voiceCallDraftChanged" : "voiceCallReviewText")}</p>
              {review.reason === "unheard" && !targetChanged && <button type="button" className="orbit-call-button"
                disabled={checkingSpeech || holding || !!correction.trim()}
                onClick={() => {
                  if (latest.current !== draft || pending.current.length || awaitingManual.current || held.current) return;
                  setReview(undefined);
                  updateDraft({ ...draft, revision: draft.revision + 1, needsReview: false });
                }}>{t("voiceCallKeepDraft")}</button>}
              {review.reason === "note" && <p>{review.text}</p>}
            </div>}
            {((draft.needsReview && !review) || draft.text.length + priorLength > MAX_DRAFT) && <p role="status">{t("voiceCallNeedsReview")}</p>}
            <textarea id={id + "-draft"} value={draft.text} rows={3} placeholder={t("voiceCallPlaceholder")}
              aria-describedby={id + "-handoff"} onChange={(event) => {
                setCopyResult(undefined);
                for (const item of pending.current) item.edited = true;
                if (awaitingManual.current) editedWhileHeld.current = true;
                setReview(undefined);
                updateDraft({
                  ...emptyDraft, text: event.target.value, revision: latest.current.revision + 1,
                });
              }} />
            {staleCorrection && <p id={id + "-stale"} className="orbit-call-note" role="status">{t("voiceCallStaleCorrection")}</p>}
            {(correction || (!targetChanged && !live && phase !== "starting" && draft.text.trim())) && <div className="orbit-call-actions">
              <input aria-label={t("voiceCallRevise")} className="input" value={correction} maxLength={400}
                aria-describedby={staleCorrection ? id + "-stale" : undefined}
                placeholder={t("voiceCallReviseHint")} onChange={event => {
                  setCorrection(event.target.value);
                  setCorrectionFor(draft.revision);
                }}/>
              <button type="button" className="orbit-call-button"
                disabled={staleCorrection || !correction.trim() || !draft.text.trim() || checkingSpeech || holding}
                onClick={() => {
                  if (correctionFor !== latest.current.revision || pending.current.length || awaitingManual.current) return;
                  interruptRead();
                  const next = reviseDraft(latest.current, correction);
                  if (next.needsReview) {
                    setReview({ reason: "note", text: correction.trim() });
                    updateDraft({ ...latest.current, revision: next.revision, needsReview: true });
                  } else updateDraft(next);
                  setCorrection("");
                }}>{t("voiceCallRevise")}</button>
              {correction && <button type="button" className="orbit-call-icon orbit-call-clear"
                aria-label={t("voiceCallClearCorrection")} title={t("voiceCallClearCorrection")}
                onClick={() => {
                  setCorrection("");
                  dialog.current?.querySelector("textarea")?.focus({ preventScroll: true });
                }}><X {...icon} /></button>}
            </div>}
            <p id={id + "-handoff"} className="orbit-call-note" role={targetChanged ? "status" : undefined}>
              {t(targetChanged ? copyResult ?? "voiceCallCopyHint" : priorLength ? "voiceCallAppend"
                : selection.ledger_id || draft.amount ? "voiceCallHandoffHint" : "voiceCallChatHint")}
            </p>
            <div className="orbit-call-actions">
              {targetChanged && <button type="button" className="orbit-call-button primary" disabled={!draft.text.trim()}
                onClick={copyDraft}>{t("workCopyPlain")}</button>}
              {!targetChanged && phase!=="starting" && (!live || muted || push) && provider !== "realtime" && typeof window !== "undefined" &&
                "speechSynthesis" in window && draft.text.trim() && !speaking && !checkingSpeech &&
                <button type="button" className="orbit-call-button" onClick={readDraft}><Volume2 {...icon} />{t("voiceCallReadDraft")}</button>}
              {!targetChanged && <button type="button" className="orbit-call-button primary" disabled={!canHandOff} onClick={() => handOff(draft.revision)}>
                {t("voiceCallHandoff")}
              </button>}
            </div>
          </section>
          <audio ref={audio} autoPlay hidden />
        </div>}
      </dialog>, document.body,
    )}
  </>;
}
