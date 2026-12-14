import { useCallback, useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AudioLines, Mic, MicOff, Phone, PhoneOff, Square, Volume2, X } from "lucide-react";
import { useApp, useChatSelection } from "../ctx";
import { emptyDraft, reviseDraft, type CallDraft } from "../voice/draft";
import {
  endLease, getCallConfig, getLease, openBrowserSpeech, openRealtime, supportsBrowserSpeech, textConfig,
  type CallConfig, type CallTransport, type StopReason,
} from "../voice/transport";
import "./orbit-call.css";

type Provider = "realtime" | "browser";
type Phase = "idle" | "starting" | "live" | "ended" | "hidden" | "idleLimit" | StopReason;
type Caption = { id: string; speaker: "user" | "assistant"; text: string; final: boolean };
type Pending = { id: string; text?: string };
const INACTIVITY_MS = 90_000;
const MAX_DRAFT = 2000;
const icon = { size: 16, strokeWidth: 1.65, "aria-hidden": true } as const;
const phaseLabels: Record<Phase, string> = {
  idle: "voiceCallReady", starting: "voiceCallConnecting", live: "voiceCallListening", ended: "voiceCallEnded",
  hidden: "voiceCallHidden", idleLimit: "voiceCallIdleLimit", disconnected: "voiceCallDisconnected",
  permission: "voiceCallPermission", unavailable: "voiceCallUnavailable", limited: "voiceCallLimit", busy: "voiceCallBusy",
};

function clock(seconds: number) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

export function OrbitCall({ onText, disabled, priorLength = 0 }: { onText: (text: string) => void; disabled?: boolean; priorLength?: number }) {
  const { t, b, locale, state } = useApp();
  const selection = useChatSelection();
  const destination = state.ledgers?.find((ledger) => ledger.id === selection.ledger_id)?.name ??
    state.projects.find((project) => project.id === selection.project_id)?.name;
  const id = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const audio = useRef<HTMLAudioElement>(null);
  const transport = useRef<CallTransport>();
  const generation = useRef(0);
  const lease = useRef<string>();
  const started = useRef(false);
  const locked = useRef(false);
  const held = useRef(false);
  const awaitingManual = useRef(false);
  const pending = useRef<Pending[]>([]);
  const latest = useRef<CallDraft>(emptyDraft);
  const lastActivity = useRef(0);
  const deadline = useRef(0);
  const audioRead = useRef(0);

  const [config, setConfig] = useState<CallConfig>(textConfig);
  const [checkingConfig, setCheckingConfig] = useState(false);
  const [provider, setProvider] = useState<Provider>();
  const [phase, setPhase] = useState<Phase>("idle");
  const [draft, setDraft] = useState(emptyDraft);
  const [correction, setCorrection] = useState("");
  const [captions, setCaptions] = useState<Caption[]>([]);
  const [muted, setMuted] = useState(false);
  const [push, setPush] = useState(false);
  const [holding, setHolding] = useState(false);
  const [checkingSpeech, setCheckingSpeech] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const [audioBlocked, setAudioBlocked] = useState(false);
  const [timeLeft, setTimeLeft] = useState(textConfig.seconds);
  const [idleWarning, setIdleWarning] = useState(false);
  const [turns, setTurns] = useState(0);
  const live = phase === "live";

  const updateDraft = useCallback((next: CallDraft) => {
    latest.current = next;
    setDraft(next);
  }, []);

  const interruptRead = useCallback(() => {
    if (audioRead.current) {
      audioRead.current++;
      window.speechSynthesis?.cancel();
      audioRead.current = 0;
    }
    setSpeaking(false);
  }, []);

  const clearPending = useCallback((retainReview: boolean) => {
    if (retainReview && (pending.current.length || awaitingManual.current) && latest.current.text) {
      updateDraft({ ...latest.current, revision: latest.current.revision + 1, needsReview: true });
    }
    pending.current = [];
    awaitingManual.current = false;
    setCheckingSpeech(false);
    setCaptions((current) => current.filter((entry) => entry.final || entry.speaker === "assistant"));
  }, [updateDraft]);

  const stop = useCallback((reason: Phase) => {
    generation.current++;
    started.current = false;
    held.current = false;
    transport.current?.close();
    transport.current = undefined;
    interruptRead();
    clearPending(true);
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
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", onHidden);
    return () => {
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

  useEffect(() => {
    if (disabled && started.current) stop("ended");
  }, [disabled, stop]);

  useEffect(() => {
    if (phase !== "starting") return;
    const timeout = window.setTimeout(() => stop("disconnected"), 25_000);
    return () => window.clearTimeout(timeout);
  }, [phase, stop]);

  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => {
      const now = Date.now();
      const remaining = Math.max(0, Math.ceil((deadline.current - now) / 1000));
      setTimeLeft(remaining);
      if (!remaining) stop("limited");
      else {
        const inactive = now - lastActivity.current;
        if (inactive >= INACTIVITY_MS) stop("idleLimit");
        else setIdleWarning(inactive >= INACTIVITY_MS - 15_000);
      }
    }, 500);
    return () => window.clearInterval(timer);
  }, [live, stop]);

  function show() {
    if (!dialog.current || dialog.current.open || disabled) return;
    locked.current = false;
    setCorrection("");
    updateDraft(emptyDraft);
    setCaptions([]);
    setProvider(undefined);
    setConfig(textConfig);
    setPhase("idle");
    setTimeLeft(textConfig.seconds);
    setCheckingConfig(true);
    dialog.current.showModal();
    const request = ++generation.current;
    void getCallConfig().then(
      (value) => {
        if (generation.current !== request) return;
        setConfig(value);
        setTimeLeft(value.seconds);
      },
      () => undefined, // Browser speech and the text editor work without this route.
    ).finally(() => {
      if (generation.current === request) setCheckingConfig(false);
    });
  }

  function close() {
    stop("ended");
    setCorrection("");
    dialog.current?.close();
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
    if (disabled || started.current || document.hidden) return;
    const openAudio = audio.current;
    if (nextProvider === "realtime" && (!openAudio || !navigator.mediaDevices?.getUserMedia || !window.RTCPeerConnection)) {
      setPhase("unavailable");
      return;
    }
    interruptRead();
    const request = ++generation.current;
    started.current = true;
    setCheckingConfig(false);
    setPhase("starting");
    setProvider(nextProvider);
    setMuted(false);
    setPush(false);
    setTimeLeft(config.seconds);
    setTurns(config.turns);
    const current = () => generation.current === request && started.current && !document.hidden;
    const activity = () => { lastActivity.current = Date.now(); };
    const namespace = (turnId: string) => `${request}:${turnId}`;
    const speech = (turnId: string) => {
      const turn = namespace(turnId);
      if (!current() || pending.current.some((entry) => entry.id === turn)) return;
      interruptRead();
      setCaptions((all) => all.map((entry) => entry.speaker === "assistant" && !entry.final
        ? { ...entry, final: true } : entry));
      activity();
      pending.current.push({ id: turn });
      setCheckingSpeech(true);
    };
    const handlers = {
      ready(limit = config.seconds) {
        if (!current()) return;
        activity();
        deadline.current = Date.now() + Math.min(config.seconds, limit) * 1000;
        setTimeLeft(Math.min(config.seconds, limit));
        setPhase("live");
      },
      stop(reason: StopReason) { if (current()) stop(reason); },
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
          if (first.text?.trim()) updateDraft(reviseDraft(latest.current, first.text));
          else if (latest.current.text) updateDraft({ ...latest.current, needsReview: true });
        }
        awaitingManual.current = false;
        setCheckingSpeech(Boolean(pending.current.length));
        activity();
      },
      drop() { if (current()) clearPending(true); },
      caption(turnId: string, text: string, final: boolean) {
        if (current()) amendCaption({ id: namespace(turnId), speaker: "assistant", text, final }, !final);
      },
      playing(on: boolean) { if (current()) setSpeaking(on); },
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
        const next = crypto.randomUUID();
        lease.current = next;
        transport.current = openRealtime(next, locale, config.turns, openAudio!, handlers);
      } catch {
        if (current()) stop("disconnected");
      }
    })();
  }

  function setMute() {
    const next = !muted;
    transport.current?.mute(next);
    if (next) {
      held.current = false;
      setHolding(false);
      clearPending(true);
    }
    setMuted(next);
  }

  function setPushMode() {
    const next = !push;
    held.current = false;
    setHolding(false);
    clearPending(true);
    transport.current?.pushMode(next);
    setPush(next);
  }

  function press() {
    if (held.current || awaitingManual.current || !transport.current?.press()) return;
    interruptRead();
    held.current = true;
    awaitingManual.current = true;
    lastActivity.current = Date.now();
    setHolding(true);
    setCheckingSpeech(true);
  }

  function release(cancel = false) {
    if (!held.current) return;
    held.current = false;
    setHolding(false);
    transport.current?.release(cancel);
  }

  function stopSpeaking() {
    transport.current?.interrupt();
    interruptRead();
    setCaptions((all) => all.map((entry) => entry.speaker === "assistant" && !entry.final ? { ...entry, final: true } : entry));
  }

  function readDraft() {
    if (document.hidden || !window.speechSynthesis || !latest.current.text.trim()) return;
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

  function handOff(revision: number) {
    const selected = latest.current;
    const value = selected.text.trim();
    if (disabled || locked.current || held.current || awaitingManual.current || pending.current.length ||
        selected.revision !== revision || selected.needsReview || !value || correction.trim() || value.length + priorLength > MAX_DRAFT) return;
    locked.current = true;
    close();
    onText(value);
  }

  const browserAvailable = typeof window !== "undefined" && supportsBrowserSpeech();
  const listening = live && !muted && (!push || holding) && (provider !== "realtime" || turns > 0);
  const time = phase === "idle" || phase === "starting" ? config.seconds : timeLeft;
  const canHandOff = Boolean(draft.text.trim() && draft.text.trim().length + priorLength <= MAX_DRAFT && !correction.trim() &&
    !draft.needsReview && !checkingSpeech && !holding && !disabled);
  const status = speaking ? "voiceCallSpeaking" : live && muted ? "voiceCallMuted"
    : live && checkingSpeech && !holding ? "voiceCallTranscribing" : live && push && !holding ? "voiceCallPushReady"
      : phaseLabels[phase];
  return <>
    <button type="button" className="orbit-call-launch" onClick={show} disabled={disabled}
      aria-haspopup="dialog" aria-label={t("voiceCallTitle")} title={t("voiceCallTitle")}>
      <Phone {...icon} />
    </button>
    {typeof document !== "undefined" && createPortal(
      <dialog ref={dialog} className="orbit-call" aria-labelledby={id + "-title"}
        onCancel={(event) => { event.preventDefault(); close(); }}>
        <div className="orbit-call-inner">
          <header className="orbit-call-top">
            <div>
              <h2 id={id + "-title"}>{t("voiceCallTitle")}</h2>
              <p>{destination ? t("voiceCallDestination", { name: b(destination) }) : t("voiceCallCurrentChat")}</p>
            </div>
            <button type="button" className="orbit-call-icon" onClick={close} aria-label={t("voiceCallClose")}>
              <X {...icon} />
            </button>
          </header>

          <div className="orbit-call-status" data-listening={listening || undefined}>
            <div role="status"><AudioLines {...icon} /> {t(status)}</div>
            <div>{t("voiceCallTime", { time: clock(time) })}</div>
            {config.realtime && <div>{t("voiceCallBudget", { turns: provider === "realtime" ? turns : config.turns,
              tokens: config.output_tokens_per_reply })}</div>}
          </div>
          {idleWarning && <p role="status" className="orbit-call-note">{t("voiceCallIdleWarning")}</p>}

          {!live && phase !== "starting" && <section className="orbit-call-privacy" aria-label={t("voiceCallPrivacyTitle")}>
            {config.realtime && <p>{t("voiceCallRealtimePrivacy")}</p>}
            {browserAvailable && <p>{t("voiceCallBrowserPrivacy")}</p>}
            <p>{t("voiceCallStoragePrivacy")}</p>
            <div className="orbit-call-actions">
              {config.realtime && <button type="button" className="orbit-call-button primary" onClick={() => start("realtime")} disabled={disabled}>
                <Phone {...icon} />{t(phase === "idle" ? "voiceCallStart" : "voiceCallReconnect")}
              </button>}
              {browserAvailable && <button type="button" className="orbit-call-button" onClick={() => start("browser")} disabled={disabled}>
                <Mic {...icon} />{t("voiceCallBrowserStart")}
              </button>}
              {!config.realtime && !browserAvailable && !checkingConfig && <p>{t("voiceCallTextFallback")}</p>}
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
                    if (event.button !== 0) return;
                    event.currentTarget.setPointerCapture(event.pointerId);
                    press();
                  }}
                  onPointerUp={() => release()} onPointerCancel={() => release(true)} onLostPointerCapture={() => release(true)}
                  onKeyDown={(event) => {
                    if ((event.key === " " || event.key === "Enter") && !event.repeat) { event.preventDefault(); press(); }
                  }}
                  onKeyUp={(event) => {
                    if (event.key === " " || event.key === "Enter") { event.preventDefault(); release(); }
                  }}
                  onClick={(event) => {
                    // Some assistive controls dispatch only a click.
                    if (event.detail === 0 && !held.current && !awaitingManual.current) press();
                    else if (event.detail === 0 && held.current) release();
                  }}
                  onBlur={() => release(true)}
                  >{t(holding ? "voiceCallRelease" : "voiceCallHold")}</button>}
              </>}
              <button type="button" className="orbit-call-button" onClick={() => stop("ended")}>
                <PhoneOff {...icon} />{t("voiceCallEnd")}
              </button>
            </div>
          </div>}

          <section className="orbit-call-transcript" aria-label={t("voiceCallTranscript")}>
            <div className="orbit-call-transcript-head">
              <h3>{t("voiceCallTranscript")}</h3>
              {speaking && <button type="button" className="orbit-call-button" onClick={stopSpeaking}>
                <Square {...icon} />{t("voiceCallInterrupt")}
              </button>}
              {audioBlocked && <button type="button" className="orbit-call-button" onClick={() => transport.current?.enableAudio?.()}>
                <Volume2 {...icon} />{t("voiceCallEnableAudio")}
              </button>}
            </div>
            <div className="orbit-call-captions" tabIndex={0} aria-label={t("voiceCallTranscript")}>
              {captions.length === 0 && <p>{t("voiceCallEmptyTranscript")}</p>}
              {captions.filter((entry) => entry.text).map((entry) => <div key={entry.speaker + entry.id} className="orbit-call-caption">
                <span>{t(entry.speaker === "user" ? "voiceCallYou" : "voiceCallCopilot")}
                  {entry.final ? "" : " · " + t("voiceCallInterim")}</span>
                <p>{entry.text}</p>
              </div>)}
            </div>
          </section>

          <section className="orbit-call-editor">
            <label htmlFor={id + "-draft"}>{t("voiceCallDraft")}</label>
            {draft.amount && <p className="orbit-call-note" role="status">{t("voiceCallCorrected", {
              before: new Intl.NumberFormat(locale).format(draft.amount.before),
              after: new Intl.NumberFormat(locale).format(draft.amount.after),
            })}</p>}
            {draft.cancelledMessage && <p className="orbit-call-note" role="status">{t("voiceCallMessageCancelled")}</p>}
            {(draft.needsReview || draft.text.length + priorLength > MAX_DRAFT) && <p role="status">{t("voiceCallNeedsReview")}</p>}
            <textarea id={id + "-draft"} value={draft.text} rows={3} placeholder={t("voiceCallPlaceholder")}
              aria-describedby={id + "-handoff"} onChange={(event) => updateDraft({
                ...latest.current, text: event.target.value, revision: latest.current.revision + 1,
                needsReview: false, amount: undefined,
              })} />
            {!live && phase !== "starting" && (draft.text.trim() || correction) && <div className="orbit-call-actions">
              <input aria-label={t("voiceCallRevise")} className="input" value={correction} maxLength={400}
                placeholder={t("voiceCallReviseHint")} onChange={event=>setCorrection(event.target.value)}/>
              <button type="button" className="orbit-call-button" disabled={!correction.trim() || !draft.text.trim()}
                onClick={() => {
                  interruptRead();
                  updateDraft(reviseDraft(latest.current, correction));
                  setCorrection("");
                }}>{t("voiceCallRevise")}</button>
            </div>}
            <p id={id + "-handoff"} className="orbit-call-note">{t(priorLength ? "voiceCallAppend" : "voiceCallHandoffHint")}</p>
            <div className="orbit-call-actions">
              {(!live || muted || push) && provider !== "realtime" && typeof window !== "undefined" &&
                "speechSynthesis" in window && draft.text.trim() && !speaking && !checkingSpeech &&
                <button type="button" className="orbit-call-button" onClick={readDraft}><Volume2 {...icon} />{t("voiceCallReadDraft")}</button>}
              <button type="button" className="orbit-call-button primary" disabled={!canHandOff} onClick={() => handOff(draft.revision)}>
                {t("voiceCallHandoff")}
              </button>
            </div>
          </section>
          <audio ref={audio} autoPlay hidden />
        </div>
      </dialog>, document.body,
    )}
  </>;
}
