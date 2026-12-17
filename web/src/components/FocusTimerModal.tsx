import { useEffect, useId, useRef, useState } from "react";
import { Check, Minus, Pause, Play, Timer, X } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { currentOfflineEpoch } from "../offlineVault";
import type { Bi, FocusClock, FocusSession } from "../types";

const PRESETS = [15, 25, 45, 60];
const MINUTE = 60_000;
const ENDPOINT = "/api/schedule/focus-timer";
type Action = "start" | "pause" | "resume" | "finish" | "discard";
type Receipt = { timer: FocusClock; session: FocusSession | null };

export interface FocusTarget {
  title?: Bi;
  durationMin: number;
  blockId?: number;
  taskId?: number | null;
}

// A slow /state or a lost write acknowledgement can arrive after a newer timer.
export function mergeClock(previous: FocusClock | undefined, next: FocusClock | undefined, received: number) {
  if (!next || (previous && (previous.revision > next.revision ||
    (previous.revision === next.revision && (previous.active?.as_of_ms ?? 0) >= (next.active?.as_of_ms ?? 0))))) return previous;
  const at = next.received_ms ?? received;
  if (previous?.revision === next.revision && previous.active?.running && next.active?.running &&
      (previous.received_ms ?? at) + previous.active.remaining_ms <= at + next.active.remaining_ms) return previous;
  return { ...next, received_ms: at };
}

function useRemaining(clock?: FocusClock) {
  const timer = clock?.active;
  const [now, setNow] = useState(Date.now);
  const left = timer ? Math.max(0, timer.remaining_ms - (timer.running
    ? Math.max(0, now - (clock?.received_ms ?? timer.as_of_ms)) : 0)) : 0;
  const running = !!timer?.running && left > 0;
  useEffect(() => {
    if (!running) return;
    const tick = () => setNow(Date.now());
    tick();
    const interval = window.setInterval(tick, 500);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [running]);
  return left;
}

function countdown(ms: number) {
  const seconds = Math.ceil(ms / 1000);
  return [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, "0")).join(":");
}

export function ActiveFocus() {
  const { state, t, reload, offline } = useApp();
  const [opened, setOpened] = useState<string>();
  const active = state.focus_timer?.active;
  const left = useRemaining(state.focus_timer);
  const due = !!active?.running && !left;
  useEffect(() => {
    if (due && !offline) void reload();
  }, [due, offline, reload]);
  if (!active) return null;
  const status = t(!left ? "focusDue" : active.running ? "focusOngoing" : "focusPaused");
  const Icon = !left ? Check : active.running ? Timer : Pause;
  return <>
    <button type="button" className="active-focus tnum" onClick={() => setOpened(active.id)}
      title={active.title} aria-label={t("focusTimer") + " · " + status + " · " + active.title} aria-haspopup="dialog">
      <Icon size={15} strokeWidth={1.65} aria-hidden="true" />
      {left > 0 ? countdown(left) : status}
    </button>
    {opened === active.id && <FocusTimerModal target={{ durationMin: active.planned_min }} onClose={() => setOpened(undefined)} />}
  </>;
}

export function FocusTimerModal({ target, onClose }: { target: FocusTarget; onClose: () => void }) {
  const { t, b, state, reload, acceptTimer, offline, toast } = useApp();
  const dialog = useRef<HTMLDialogElement>(null);
  const headingId = useId();
  const [selected, setSelected] = useState(Math.min(1440, Math.max(1, Math.round(target.durationMin))));
  const [busy, setBusy] = useState(false);
  const [discardRevision, setDiscardRevision] = useState<number>();
  const [message, setMessage] = useState("");
  const clock = state.focus_timer;
  const revision = clock?.revision ?? 0;
  const timer = clock?.active;
  const openedId = useRef(timer?.id);
  const confirming = !!timer && discardRevision === revision;
  const left = useRemaining(clock);
  const planned = timer?.planned_min ?? selected;
  const remaining = timer ? left : planned * MINUTE;
  const elapsed = planned * MINUTE - remaining;
  const minutes = Math.floor(elapsed / MINUTE);
  const ended = remaining === 0;
  const title = (target.title && b(target.title).trim()) || t("focusUntitled");
  const otherTarget = timer && ((target.blockId && target.blockId !== timer.block_id) || (target.taskId && target.taskId !== timer.task_id));
  const presets = [...new Set([...PRESETS, selected])].sort((a, b) => a - b);

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  // Don't silently point an open dialog at another session when a different tab finishes.
  useEffect(() => {
    if (busy) return;
    if (openedId.current && openedId.current !== timer?.id) {
      onClose();
      return;
    }
    openedId.current = timer?.id;
  }, [timer?.id, busy, onClose]);

  async function change(action: Action) {
    if (busy || offline) return;
    const epoch = currentOfflineEpoch();
    const id = timer?.id;
    setBusy(true);
    setMessage("");
    try {
      let result: Receipt;
      try {
        result = await api<Receipt>(ENDPOINT, "POST", action === "start"
          ? { action, revision, planned_min: selected, title: Array.from(title).slice(0, 120).join(""),
              block_id: target.blockId, task_id: target.taskId }
          : { action, revision, id });
      } catch (error) {
        if (epoch !== currentOfflineEpoch()) return;
        if (error instanceof ApiError && [404, 422].includes(error.status)) {
          setMessage(t("focusGone"));
          void reload();
          return;
        }
        // Read back the committed state. Never issue a second mutation on a timeout.
        result = await api<Receipt>(ENDPOINT + (action === "finish" && id ? "?receipt=" + id : ""));
        if (epoch !== currentOfflineEpoch()) return;
        if (!result.session) {
          acceptTimer(result.timer);
          if (result.timer.revision === revision) setMessage(t("focusRetry"));
          else if ((error instanceof ApiError && error.status === 409) || (result.timer.active?.id !== id && action !== "start" && action !== "discard")) {
            toast(t("focusChanged"));
          }
          if (result.timer.revision !== revision) void reload();
          return;
        }
      }
      if (epoch !== currentOfflineEpoch()) return;
      acceptTimer(result.timer);
      if (result.session) toast(t("focusLogged"));
      if (action === "finish" || action === "discard") onClose();
      void reload();
    } catch {
      if (epoch === currentOfflineEpoch()) setMessage(t("focusRetry"));
    } finally {
      setBusy(false);
    }
  }

  function dismiss() {
    if (confirming) setDiscardRevision(undefined);
    else onClose();
  }

  return (
    <dialog ref={dialog} className="modal focus-hud" aria-labelledby={headingId}
      onCancel={event => { event.preventDefault(); dismiss(); }}>
      <header className="modal-hd">
        <h2 id={headingId}>{t(!timer ? "focusTimer" : ended ? "focusDue" : timer.running ? "focusOngoing" : "focusPaused")}</h2>
        <button type="button" className="icon-btn" data-focus-action="minimize"
          aria-label={t(timer ? "focusMinimize" : "close")} onClick={onClose}>
          {timer ? <Minus size={18} strokeWidth={1.65} /> : <X size={18} strokeWidth={1.65} />}
        </button>
      </header>
      <p className="focus-target">{timer?.title ?? title}</p>
      {!timer && <div className="chips focus-presets" role="group" aria-label={t("focusDuration")}>
        {presets.map(n => (
          <button key={n} type="button" className="chip pick tnum" data-on={planned === n}
            aria-pressed={planned === n} disabled={busy} onClick={() => setSelected(n)}>
            {t("focusMinutes", { n })}
          </button>
        ))}
      </div>}
      <div className="focus-countdown tnum" role="timer">{countdown(remaining)}</div>
      <progress className="focus-progress" aria-label={t("focusProgress")} value={elapsed} max={planned * MINUTE} />
      {timer && <p className="focus-note muted small" role="status">
        {confirming ? t("focusDiscardNote") : otherTarget ? t("focusExisting") : ended ? t("focusEndNote") :
          timer.running ? t("focusKeep") : null}
        {!confirming && <span>{minutes > 0 ? t("focusSaveHint", { n: minutes }) : t("focusPartial")}</span>}
      </p>}
      {(offline || message) && <p className="focus-note small" role="alert">{offline ? t("focusOffline") : message}</p>}
      <div className="row-gap wrap focus-actions" aria-busy={busy}>
        {confirming ? <>
          <button type="button" className="btn" onClick={dismiss} disabled={busy}>{t("cancel")}</button>
          <button type="button" className="btn danger" data-focus-action="confirm-discard" disabled={busy || offline}
            onClick={() => void change("discard")}>{t("focusDiscardConfirm")}</button>
        </> : <>
          {!ended && <button type="button" className="btn primary" disabled={busy || offline}
            data-focus-action={!timer ? "start" : timer.running ? "pause" : "resume"}
            onClick={() => void change(!timer ? "start" : timer.running ? "pause" : "resume")}>
            {timer?.running ? <Pause size={15} strokeWidth={1.65} /> : <Play size={15} strokeWidth={1.65} />}
            {t(!timer ? "start" : timer.running ? "focusPause" : "focusResume")}
          </button>}
          {timer && <>
            <button type="button" className={ended ? "btn primary" : "btn"} data-focus-action="finish"
              disabled={busy || offline} onClick={() => void change("finish")}>
              <Check size={15} strokeWidth={1.65} /> {t("focusComplete")}
            </button>
            <button type="button" className="btn ghost" data-focus-action="discard"
              disabled={busy || offline} onClick={() => setDiscardRevision(revision)}>{t("focusDiscard")}</button>
          </>}
        </>}
      </div>
    </dialog>
  );
}
