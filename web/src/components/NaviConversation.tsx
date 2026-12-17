import { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowUpRight, Mic, MicOff, PhoneOff, Square } from "lucide-react";
import { api, apiStream, ApiError, newUploadId, SESSION_INVALIDATED } from "../api";
import { ASSISTANT_CHAT } from "../assistant";
import { useApp, useChatSelection } from "../ctx";
import { currentOfflineEpoch } from "../offlineVault";
import type { Cabin, ChatEngineMeta, ChatStreamDone, Message } from "../types";
import { openBrowserSpeech, type CallTransport } from "../voice/transport";
import { useActionBus } from "./OrbitActionBus";

type Phase = "starting" | "listening" | "thinking" | "speaking" | "muted";
const labels = {
  starting: "voiceCallPreparing", listening: "voiceCallListening", thinking: "talkThinking",
  speaking: "voiceCallSpeaking", muted: "voiceCallMuted",
};
type Props = {
  replyId?: number;
  onEnd: () => void;
  onResult: (rows: Message[], engine: ChatEngineMeta) => void;
};

// One live conversation owns one microphone. The ordinary composer (including
// its unsent files, text, and retry receipt) never participates in a turn.
export function NaviConversation({ replyId, onEnd, onResult }: Props) {
  const { state, cabin, agentPage, offline, locale, dockOpen, openDock, t, b, toast, reload } = useApp();
  const selection = useChatSelection();
  const { enqueue } = useActionBus();
  const [phase, setPhase] = useState<Phase>("starting");
  const [caption, setCaption] = useState("");
  const [silent, setSilent] = useState(false);
  const [paused, setPaused] = useState(false);
  const scope = JSON.stringify([state.user.id, locale, cabin, selection]);
  const latest = { scope, uid: state.user.id, locale, cabin, selection, replyId, dockOpen, offline, onEnd, onResult, toast, t, reload, enqueue };
  const context = useRef(latest);
  const controls = useRef<{ end: (notice?: string) => void; mute: () => void; interrupt: () => void }>();
  const navigation = useRef<{ cabin: Cabin; until: number }>();
  const floating = useRef(false);
  useLayoutEffect(() => {
    const previous = context.current;
    context.current = latest;
    // Only a navigation returned by the active voice turn can move an open
    // call to another page. Manual switches never carry a pending sentence.
    const move = navigation.current;
    const moving = move && previous.uid === state.user.id && previous.locale === locale &&
      move.cabin === cabin && performance.now() < move.until;
    if (moving && !dockOpen) floating.current = true;
    if (moving && (cabin === "triage" || (agentPage.current?.cabin === cabin &&
        JSON.stringify(agentPage.current.selection) === JSON.stringify(selection)))) navigation.current = undefined;
    if (dockOpen) floating.current = false;
    if (offline || (!dockOpen && !floating.current) || (previous.scope !== scope && !moving)) {
      controls.current?.end(offline ? "talkOffline" : previous.scope !== scope ? "talkChanged" : undefined);
    }
  });

  useLayoutEffect(() => {
    const epoch = currentOfflineEpoch();
    const uid = state.user.id;
    const began = performance.now();
    let activity = began;
    let stopped = false, muted = false;
    let recognition: CallTransport;
    let request: AbortController | undefined;
    let speech: SpeechSynthesisUtterance | undefined;
    let flush: number | undefined, speechTimer: number | undefined, ticker: number | undefined;
    let partial = "", words = "";
    // A concurrent chat refresh cannot redirect a spoken follow-up.
    let anchor: number | null | undefined;
    function anchorInput() {
      if (anchor === undefined) anchor = context.current.replyId ?? null;
    }
    const live = () => !stopped && epoch === currentOfflineEpoch() && !document.hidden &&
      !context.current.offline && navigator.onLine !== false;
    function discardInput() {
      window.clearTimeout(flush);
      partial = words = "";
      anchor = undefined;
    }
    function silence() {
      window.clearTimeout(speechTimer);
      if (!speech) return;
      speech = undefined;
      window.speechSynthesis?.cancel();
    }
    function cleanup() {
      if (stopped) return;
      stopped = true;
      window.clearInterval(ticker);
      discardInput();
      recognition?.close();
      silence();
      request?.abort();
    }
    function end(notice?: string) {
      if (stopped) return;
      cleanup();
      const current = context.current;
      current.onEnd();
      if (notice) current.toast(current.t(notice));
    }
    function resume() {
      if (!live() || request) return;
      silence();
      setPhase(muted ? "muted" : "listening");
      setCaption("");
      if (!muted) recognition.mute(false);
    }
    function read(text: string) {
      if (!live()) return;
      const synth = window.speechSynthesis;
      if (!synth || !window.SpeechSynthesisUtterance) {
        setSilent(true);
        return resume();
      }
      const plain = text.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/https?:\/\/\S+|[*_#\x60>]/g, "").trim();
      if (!plain) return resume();
      const value = new SpeechSynthesisUtterance(plain.length > 360 ? plain.slice(0, 340) + t("talkMore") : plain);
      value.lang = locale === "zh" ? "zh-CN" : "en-US";
      const local = synth.getVoices().find(v => v.localService && v.lang.startsWith(locale));
      if (local) value.voice = local;
      speech = value;
      setCaption(plain);
      setPhase("speaking");
      const finish = (failed: boolean) => {
        if (speech !== value || !live()) return;
        if (failed) setSilent(true);
        resume();
      };
      value.onend = () => finish(false);
      value.onerror = () => finish(true);
      speechTimer = window.setTimeout(() => finish(true), 65_000);
      try { synth.speak(value); } catch { finish(true); }
    }

    async function submit() {
      const text = words.trim();
      if (!text || partial || !live() || muted || request || speech) return;
      if (document.querySelector("dialog[open], [aria-modal=true]:not(.copilot-shell)")) return end("talkChanged");
      if (text.length > 2000) return end("talkTooLong");
      const source = context.current;
      const parentId = anchor;
      if (parentId !== (source.replyId ?? null)) return end("talkChanged");
      const page = agentPage.current;
      const selected = page?.userId === uid && page.cabin === source.cabin ? page.selection : {};
      if (JSON.stringify(selected) !== JSON.stringify(source.selection)) return end("talkChanged");
      navigation.current = undefined;
      discardInput();
      recognition.mute(true); // Never transcribe playback or issue overlapping turns.
      setCaption(text);
      setPhase("thinking");
      activity = performance.now();
      const id = newUploadId();
      const controller = new AbortController();
      request = controller;
      const payload = { ...ASSISTANT_CHAT, voice_turn: true, request_id: id, web_search: false,
        message: text, cabin: source.cabin, page_context: selected, project_id: selected.project_id,
        reply_to_id: parentId };
      let answer: ChatStreamDone;
      let recovered = false;
      try {
        answer = await apiStream("/api/chat/stream", payload, () => {}, controller.signal);
      } catch (error) {
        if (!live()) return;
        if (error instanceof ApiError && error.status < 500) {
          return end(error.status === 409 ? "talkChanged" : "talkFailed");
        }
        // Never re-post after a lost response. A recovered turn must not move the UI.
        const receipt = await api<ChatStreamDone & { status: string }>("/api/chat/requests/" + id,
          "GET", undefined, undefined, controller.signal).catch(() => null);
        if (!live()) return;
        if (receipt?.status !== "done") return end("talkUncertain");
        recovered = true;
        answer = receipt;
      }
      if (!live() || controller.signal.aborted || source.scope !== context.current.scope) return;
      request = undefined;
      activity = performance.now();
      const reply = answer.messages[answer.messages.length - 1];
      if (!reply || reply.sender !== "agent") return end("talkFailed");
      source.onResult(answer.messages, answer.engine);
      void source.reload().catch(() => undefined);
      const pending = reply.action && !reply.action_state;
      if (pending) {
        if (!context.current.dockOpen) openDock();
        return end("talkReview");
      }
      const nav = reply.meta?.ui_intents?.find(item => item.protocol === "orbit.ui_intent.v1" &&
        item.action_id === "cabin.navigate" && item.change_kind === "navigate" && item.target_kind === "cabin");
      if (nav && !recovered && !("replayed" in answer && answer.replayed)) {
        navigation.current = { cabin: nav.cabin, until: performance.now() + 2000 };
        source.enqueue([nav], { speaker: "Navi", force: true, mode: "fast" });
      }
      read(b(reply.content));
    }

    function schedule() {
      window.clearTimeout(flush);
      if (words && !partial) flush = window.setTimeout(() => void submit(), 550);
    }
    const stream = openBrowserSpeech(locale, {
      ready() { if (live()) setPhase("listening"); },
      stop(reason) {
        end(reason === "permission" ? "voiceCallPermission" : reason === "interrupted" ?
          "voiceCallInterrupted" : "voiceCallUnavailable");
      },
      speech() {
        if (!live() || request || speech || muted) return;
        anchorInput();
        activity = performance.now();
        window.clearTimeout(flush);
        // A speech-start without a transcript must not stall a prior final forever.
        if (words) flush = window.setTimeout(() => void submit(), 2000);
      },
      user(_id, text, final) {
        if (!live() || request || speech || muted) return;
        activity = performance.now();
        anchorInput();
        if (final) {
          words = (words + (locale === "en" && words ? " " : "") + text.trim()).trim();
          partial = "";
        } else partial = text;
        setCaption(words + partial);
        schedule();
      },
      drop() {
        if (!live() || request || speech || muted) return;
        partial = "";
        if (!words) anchor = undefined;
        setCaption(words);
        schedule();
      },
      playing() {}, budget() {}, blocked() {}, caption() {}, inputReady() {},
    });
    recognition = stream;
    controls.current = {
      end,
      mute() {
        if (!live()) return;
        muted = !muted;
        discardInput();
        setPaused(muted);
        if (muted) recognition.mute(true);
        if (!request && !speech) resume();
      },
      interrupt() { if (speech) resume(); },
    };
    const stopHidden = () => end("voiceCallHidden");
    const hidden = () => { if (document.hidden) stopHidden(); };
    const disconnect = () => end("talkOffline");
    const changed = () => end();
    const events = new AbortController();
    const options = { signal: events.signal };
    document.addEventListener("visibilitychange", hidden, options);
    window.addEventListener("pagehide", stopHidden, options);
    window.addEventListener("offline", disconnect, options);
    window.addEventListener(SESSION_INVALIDATED, changed, options);
    ticker = window.setInterval(() => {
      if (!live()) return end();
      const now = performance.now();
      if (now - began >= 600_000) end("voiceCallDuration");
      else if (now - activity >= 90_000 && !request && !speech) end("voiceCallIdleLimit");
      else if (document.querySelector("dialog[open], [aria-modal=true]:not(.copilot-shell)")) end("talkChanged");
    }, 500);
    // A development strict-mode remount must not open a second recorder.
    queueMicrotask(() => { if (live()) stream.start(); else if (!stopped) end(); });
    return () => { events.abort(); controls.current = undefined; cleanup(); };
  }, []);

  const speaking = phase === "speaking";
  const summary = caption || (silent ? t("talkSilent") : t("talkHint"));
  const bar = <div className="navi-talk" data-phase={phase} data-floating={!dockOpen || undefined}>
    <button type="button" className="talk-toggle" aria-pressed={speaking ? undefined : paused}
      aria-label={t(speaking ? "voiceCallInterrupt" : paused ? "voiceCallUnmute" : "voiceCallMute")}
      onClick={() => speaking ? controls.current?.interrupt() : controls.current?.mute()}>
      {speaking ? <Square size={16} fill="currentColor"/> : paused ? <MicOff size={20}/> : <Mic size={20}/>}
    </button>
    <div className="talk-detail">
      <strong role="status">{t(labels[phase])}<i aria-hidden="true"><b/><b/><b/><b/><b/></i></strong>
      <span>{summary}</span>
    </div>
    {!dockOpen && <button type="button" onClick={() => openDock()} aria-label={t("talkChat")}><ArrowUpRight size={18}/></button>}
    <button className="talk-end" type="button" aria-label={t("voiceCallEnd")} onClick={() => controls.current?.end()}><PhoneOff size={19}/></button>
  </div>;
  return dockOpen ? <footer className="dock-composer">{bar}</footer> : createPortal(bar, document.getElementById("navi-talk-slot") ?? document.body);
}
