import { useEffect, useId, useRef, useState } from "react";
import { Check, Pause, Play, RotateCcw, X } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import type { Bi } from "../types";

const PRESETS = [15, 25, 45, 60];
const MINUTE_MS = 60_000;
const MAX_LOG_TITLE = 120;

export interface FocusTarget {
  title?: Bi;
  durationMin: number;
  blockId?: number;
  taskId?: number | null;
}

export function FocusTimerModal({ target, onClose }: { target: FocusTarget; onClose: () => void }) {
  const { t, b, run, toast } = useApp();
  const dialog = useRef<HTMLDialogElement>(null);
  const headingId = useId();
  const [plannedMin, setPlannedMin] = useState(target.durationMin);
  const [firstStart, setFirstStart] = useState<number | null>(null);
  const [resumedAt, setResumedAt] = useState<number | null>(null);
  const [bankedMs, setBankedMs] = useState(0);
  const [now, setNow] = useState(0);
  const [logging, setLogging] = useState(false);
  const [logFailed, setLogFailed] = useState(false);
  const title = (target.title && b(target.title).trim()) || t("focusUntitled");
  const plannedMs = plannedMin * MINUTE_MS;
  const elapsedAt = (at: number) => Math.min(plannedMs, bankedMs + (resumedAt === null ? 0 : Math.max(0, at - resumedAt)));
  const elapsedMs = elapsedAt(now);
  const ended = elapsedMs >= plannedMs;
  const running = resumedAt !== null && !ended;
  const secondsLeft = Math.ceil((plannedMs - elapsedMs) / 1000);
  const countdown = [Math.floor(secondsLeft / 60), secondsLeft % 60].map((n) => String(n).padStart(2, "0")).join(":");
  const presets = [...new Set([...PRESETS, target.durationMin])].sort((a, b) => a - b);

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  useEffect(() => {
    if (!running) return;
    const interval = window.setInterval(() => setNow(Date.now()), 200);
    return () => window.clearInterval(interval);
  }, [running]);

  function start() {
    const at = Date.now();
    setFirstStart((previous) => previous ?? at);
    setResumedAt(at);
    setNow(at);
  }

  function pause() {
    setBankedMs(elapsedAt(Date.now()));
    setResumedAt(null);
  }

  function reset() {
    setFirstStart(null);
    setResumedAt(null);
    setBankedMs(0);
    setLogFailed(false);
  }

  async function complete() {
    if (firstStart === null || logging) return;
    const at = Date.now();
    const elapsed = elapsedAt(at);
    const endedAt = resumedAt === null ? at : Math.min(at, resumedAt + plannedMs - bankedMs);
    setBankedMs(elapsed);
    setResumedAt(null);
    setLogFailed(false);
    setLogging(true);
    const saved = await run(() => api("/api/schedule/focus-sessions", "POST", {
      title: Array.from(title).slice(0, MAX_LOG_TITLE).join(""),
      planned_min: plannedMin,
      actual_min: Math.floor(elapsed / MINUTE_MS),
      status: "completed",
      block_id: target.blockId,
      task_id: target.taskId,
      started_at: new Date(firstStart).toISOString(),
      ended_at: new Date(endedAt).toISOString(),
    }));
    if (saved) {
      toast(t("focusLogged"));
      onClose();
    } else {
      setLogging(false);
      setLogFailed(true);
    }
  }

  return (
    <dialog
      ref={dialog}
      className="modal focus-hud"
      aria-labelledby={headingId}
      onCancel={(event) => {
        event.preventDefault();
        if (!logging) onClose();
      }}
    >
      <header className="modal-hd">
        <h2 id={headingId}>{t("focusTimer")}</h2>
        <button type="button" className="icon-btn" aria-label={t("close")} disabled={logging} onClick={onClose}>
          <X size={18} strokeWidth={1.65} />
        </button>
      </header>
      <p className="focus-target">{title}</p>
      <div className="chips focus-presets" role="group" aria-label={t("focusDuration")}>
        {presets.map((minutes) => (
          <button
            key={minutes}
            type="button"
            className="chip pick tnum"
            data-on={plannedMin === minutes}
            aria-pressed={plannedMin === minutes}
            disabled={firstStart !== null || logging}
            onClick={() => setPlannedMin(minutes)}
          >
            {t("focusMinutes", { n: minutes })}
          </button>
        ))}
      </div>
      <div className="focus-countdown tnum" role="timer">{countdown}</div>
      <progress className="focus-progress" aria-label={t("focusProgress")} value={elapsedMs} max={plannedMs} />
      <div className="row-gap wrap focus-actions">
        {running ? (
          <button type="button" className="btn primary" onClick={pause}>
            <Pause size={15} strokeWidth={1.65} /> {t("focusPause")}
          </button>
        ) : (
          <button type="button" className="btn primary" onClick={start} disabled={ended || logging}>
            <Play size={15} strokeWidth={1.65} /> {t("start")}
          </button>
        )}
        <button type="button" className="btn" onClick={() => void complete()} disabled={firstStart === null || logging} aria-busy={logging}>
          <Check size={15} strokeWidth={1.65} /> {t("focusComplete")}
        </button>
        <button type="button" className="btn ghost" onClick={reset} disabled={firstStart === null || logging}>
          <RotateCcw size={15} strokeWidth={1.65} /> {t("focusReset")}
        </button>
      </div>
      {logFailed && <p className="muted small" role="alert">{t("actionFailed")}</p>}
    </dialog>
  );
}
