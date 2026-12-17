import { useState } from "react";
import { Pencil } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { ChatActionResult, Message } from "../types";
import { CalendarCheck } from "./CalendarCheck";
import { useActionBus } from "./OrbitActionBus";
import "./ScheduleReceiptEditor.css";

type Slot = ChatActionResult & {
  task_focus: true; title: string; focus_date: string; start: string; end: string; schedule_version?: number; shift_until?: string;
};

export function scheduleSlot(message: Message): Slot | undefined {
  const results = message.action_results;
  const last = results?.[results.length - 1] as Partial<Slot> | undefined;
  if (last?.task_focus && (last.type === "create_block" || last.type === "move_block")
      && last.title && last.focus_date && last.start && last.end) return last as Slot;
}

export function scheduleDecision(message: Message) {
  const version = scheduleSlot(message)?.schedule_version;
  return version ? { schedule_version: version } : {};
}

function minutes(time: string) {
  const [hours, mins] = time.split(":").map(Number);
  return hours * 60 + mins;
}

interface Props {
  message: Message;
  disabled: boolean;
  onSaved: (updated: Message) => void;
}

export function ScheduleReceiptEditor({ message, disabled, onSaved }: Props) {
  const { t, reload, offline } = useApp();
  const { cancelScheduleFollow } = useActionBus();
  const [draft, setDraft] = useState<{ date: string; start: string; duration: string; version: number; applied: boolean }>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const slot = scheduleSlot(message);
  const single = message.meta?.single_agent;
  const applied = message.action_state === "applied";
  const retry = message.schedule_retry;
  if (!single || retry?.scheduled || message.action_state === "undone") return null;
  const original = retry ?? (slot && message.action &&
    message.action_results?.every(result => result.status === (applied ? "applied" : "queued"))
    ? { date: slot.focus_date, start: slot.start, duration: minutes(slot.end) - minutes(slot.start),
        version: slot.schedule_version ?? 0 } : undefined);
  if (!original) return null;
  const { version, duration: previous } = original;
  const label = t(retry ? "scheduleRetry" : "scheduleReceiptEdit");
  const locked = offline || disabled || saving;

  if (!draft) return (
    <button type="button" className="btn sm ghost schedule-receipt-toggle" disabled={locked}
      onClick={() => {
        if (applied && slot?.id != null) cancelScheduleFollow(slot.id);
        setError("");
        setDraft({ date: original.date, start: original.start, duration: String(previous), version, applied });
      }}>
      <Pencil size={13} aria-hidden="true" />{label}
    </button>
  );

  const duration = Number(draft.duration);
  const changed = !!retry || draft.start !== original.start || duration !== previous;
  const stale = draft.version !== version || draft.applied !== applied;
  const warning = stale ? "scheduleReceiptStale"
    : minutes(draft.start) + duration >= 1440 ? "scheduleReceiptMidnight" : error;
  const blocked = locked || !changed || !draft.date || !draft.start || stale || warning === "scheduleReceiptMidnight"
    || warning === "scheduleReceiptStale" || warning === "todaySlotReason_unchecked" || warning === "readOnly";
  const path = "/api/chat/messages/" + message.id;
  const save = async () => {
    if (blocked) return;
    setSaving(true);
    try {
      const time = { start: draft.start, duration, version: draft.version };
      const updated = retry
        ? await api<Message>(path + "/schedule/retry", "POST", { ...time, date: draft.date })
        : await api<Message>(path + "/schedule", "PATCH", { ...time, state: draft.applied ? "applied" : "pending" });
      onSaved(updated);
      setDraft(undefined);
      await reload();
    } catch (issue) {
      if (issue instanceof ApiError && issue.status === 409) {
        if (issue.message === "schedule unchecked") setError("todaySlotReason_unchecked");
        else if (issue.message === "schedule occupied") setError("scheduleReceiptOccupied");
        else if (issue.message === "schedule capacity") setError("scheduleReceiptCapacity");
        else if (issue.message === "schedule past") setError("scheduleReceiptPast");
        else {
          setError("scheduleReceiptStale");
          await reload();
          const latest = await api<Message>(path).catch(() => undefined);
          if (latest) onSaved(latest);
        }
      } else if (issue instanceof ApiError && [403, 404].includes(issue.status)) {
        setError("readOnly");
        await reload();
      } else if (retry) {
        // A response may have been lost after the server saved the block.
        const latest = await api<Message>(path).catch(() => undefined);
        if (latest?.schedule_retry && latest.schedule_retry.version !== draft.version) {
          onSaved(latest);
          setDraft(undefined);
          await reload();
        } else setError("scheduleRetryUnverified");
      } else setError("actionFailed");
    } finally {
      setSaving(false);
    }
  };
  return (
    <form className="schedule-receipt-editor" data-editing aria-label={label}
      onSubmit={event => { event.preventDefault(); void save(); }}
      onKeyDown={event => {
        if (event.key === "Escape" && !saving) {
          event.preventDefault();
          setDraft(undefined);
        }
      }}>
      {retry && <label className="schedule-retry-day">{t("scheduleRetryDay", { zone: retry.timezone })}
        <input type="date" value={draft.date} required disabled={locked || stale}
          onChange={e => { setDraft({ ...draft, date: e.target.value }); setError(""); }} />
      </label>}
      <label>{t("scheduleReceiptStart")}
        <input type="time" value={draft.start} required disabled={locked || stale}
          onChange={e => { setDraft({ ...draft, start: e.target.value }); setError(""); }} />
      </label>
      <label>{t("scheduleReceiptDuration")}
        <input type="number" inputMode="numeric" min={5} max={480} value={draft.duration} required disabled={locked || stale}
          onChange={e => { setDraft({ ...draft, duration: e.target.value }); setError(""); }} />
      </label>
      {warning === "todaySlotReason_unchecked"
        ? <CalendarCheck day={draft.date} zone={retry?.timezone} disabled={locked} onChecked={() => setError("")} />
        : warning && <span role="alert">{t(warning)}</span>}
      <div>
        <button className="btn sm ghost" type="button" disabled={saving} onClick={() => setDraft(undefined)}>{t("cancel")}</button>
        <button className="btn sm primary" type="submit" disabled={blocked}>
          {t(saving ? "workSaving" : retry ? "scheduleRetrySave" : applied ? "scheduleReceiptMove" : "scheduleReceiptUpdate")}
        </button>
      </div>
    </form>
  );
}
