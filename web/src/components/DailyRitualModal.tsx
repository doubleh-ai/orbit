import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { requestId } from "../ledgerFields";
import type { Bi } from "../types";
import { Modal, Seg } from "../ui";
import { CalendarCheck } from "./CalendarCheck";
import { LifeReview } from "./LifeReview";
import { CheckIcon } from "./Icons";
import "./DailyRitualModal.css";

type Mode = "kickoff" | "shutdown";
type Skipped = "unchecked" | "no_slot" | "capacity" | "unavailable";
type Plan = {
  date: string; target_date: string; timezone: string; version: string;
  check_today?: boolean; current_capacity?: number; focus_dnd?: boolean;
  items: {
    id: number; reason: "scheduled" | "already" | "manual" | "worked" | Skipped;
    title?: Bi; old_start?: string; old_end?: string; start?: string; end?: string; advance?: boolean;
  }[];
};
type Result = { slotted: number; already: number; skipped: { reason: Skipped }[] }
  | { rolled: number; remaining: number; focus_dnd: boolean };

function useRitualPlan(mode: Mode, options: string) {
  const [cycle, setCycle] = useState(0);
  const [review, setReview] = useState<{ key: string; plan?: Plan }>();
  const key = JSON.stringify([mode, options, cycle]);
  useEffect(() => {
    let current = true;
    const timer = window.setTimeout(() => {
      void api<Plan>(`/api/rituals/${mode}/preview`, "POST", JSON.parse(options)).then(
        plan => { if (current) setReview({ key, plan }); },
        () => { if (current) setReview({ key }); },
      );
    }, 100);
    return () => { current = false; window.clearTimeout(timer); };
  }, [mode, options, key]);
  // Disable confirmation immediately, including the frame before the new effect runs.
  const ready = review?.key === key;
  return { plan: ready ? review.plan : undefined, loading: !ready, refresh: () => setCycle(n => n + 1) };
}

function PlanRows({ plan, morning, disabled, refresh }: { plan: Plan; morning: boolean; disabled: boolean; refresh: () => void }) {
  const { b, t } = useApp();
  return <section className="ritual-plan" aria-live="polite">
    <div className="ritual-head">
      <strong>{t(morning ? "ritualToday" : "ritualTomorrow")}</strong>
      <span className="tnum">{plan.target_date} · {plan.timezone}</span>
    </div>
    {plan.items.map(item => <div className="ritual-item" key={item.id} data-reason={item.reason}>
      <div>
        <span>{item.title ? b(item.title) : t("ritualUnavailable")}</span>
        {item.old_start && <small className="tnum">{t("ritualOriginal", { time: `${item.old_start}–${item.old_end}` })}</small>}
        {item.advance && <small>{t("ritualAdvance")}</small>}
      </div>
      <div>
        {item.reason !== "scheduled" && <small>{t(`ritualReason_${item.reason}`)}</small>}
        {item.start && <span className="tnum">{item.start}–{item.end}</span>}
      </div>
    </div>)}
    {(plan.check_today || plan.items.some(item => item.reason === "unchecked")) &&
      <CalendarCheck day={plan.check_today ? plan.date : plan.target_date} zone={plan.timezone} disabled={disabled} onChecked={refresh} />}
    {!plan.items.length && !plan.check_today && <p className="muted small">{t(morning ? "ritualLimitOnly" : "ritualClear")}</p>}
  </section>;
}

export function DailyRitualModal({ initialMode, onClose }: { initialMode: Mode; onClose: () => void }) {
  const { state, t, b, run, toast } = useApp();
  const [mode, setMode] = useState<Mode>(initialMode);
  const morning = mode === "kickoff";
  const [cap, setCap] = useState<number>(state.capacity.limit || 5);
  const tasks = state.tasks.filter(x => x.status === "backlog" || x.status === "in_progress");
  const [selected, setSelected] = useState(() => tasks.slice(0, 2).map(x => x.id));
  const [expanded, setExpanded] = useState(false);
  const [roll, setRoll] = useState(true);
  const [dnd, setDnd] = useState<boolean | null>(null);
  const current = {
    date: state.today,
    entry: state.journal_entries?.find(entry => entry.entry_date === state.today && entry.source === "shutdown"),
  };
  const [original, setOriginal] = useState(current);
  const [note, setNote] = useState(original.entry?.body ?? "");
  const [conflict, setConflict] = useState(false);
  const [changed, setChanged] = useState<"ritualChanged" | "ritualNotFound">();
  const retry = useRef<{ key: string; id: string }>();
  const [saving, setSaving] = useState(false);
  const [pending, setPending] = useState<{ path: string; body: object }>();
  const submitting = useRef(false);
  const warning = useRef<HTMLParagraphElement>(null);
  const emptyEdit = Boolean(original.entry && !note.trim());
  const tired = (state.journal_entries ?? []).slice(0, 3).filter(j => j.mood === "tired" || j.mood === "stressed");
  const fatigueCue = tired.length >= 2 || (state.focus_summary?.week_focus_min ?? 0) >= 600;
  const options = JSON.stringify(morning ? { task_ids: selected, capacity_hours: cap } : { roll_unfinished: roll });
  const { plan, loading, refresh } = useRitualPlan(mode, options);
  const newDay = current.date !== original.date || (plan && plan.date !== original.date);
  const frozen = saving || Boolean(pending);
  const partial = plan?.check_today || plan?.items.some(item => item.reason === "unchecked");
  const scheduled = plan?.items.filter(item => item.reason === "scheduled").length ?? 0;
  const quiet = plan?.focus_dnd ?? state.user.focus_dnd;
  const capacities = Array.from(new Set([4, 5, 6, 7, cap, plan?.current_capacity ?? cap])).sort((a, b) => a - b);

  useEffect(() => {
    if (changed && plan) warning.current?.focus();
  }, [changed, plan]);

  async function submit() {
    if (submitting.current || !plan) return;
    submitting.current = true;
    setSaving(true);
    try {
      const payload = {
        ...JSON.parse(options), expected_date: original.date, expected_version: plan.version,
        ...(!morning && {
          expected_note_version: original.entry?.version ?? null,
          ...(dnd !== null && dnd !== quiet ? { enable_dnd: dnd } : {}),
          ...(note !== (original.entry?.body ?? "") ? { note } : {}),
        }),
      };
      // A read can beat a slow commit. Reuse the exact key on manual retry.
      const key = JSON.stringify([mode, payload]);
      if (retry.current?.key !== key) retry.current = { key, id: requestId() };
      const attempt = pending ?? {
        path: `/api/rituals/${mode}`, body: { ...payload, request_id: retry.current.id },
      };
      const ok = await run(async () => {
        if (!pending) {
          try {
            return await api<Result>(attempt.path, "POST", attempt.body);
          } catch (error) {
            if (error instanceof ApiError && error.status === 412) {
              if (error.message === "shutdown reflection changed") setConflict(true);
              else setChanged("ritualChanged");
              refresh();
              return null;
            }
            if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408)
              throw error;
          }
        }
        // A disconnected reply is ambiguous. Only read the receipt, never submit again automatically.
        try {
          const saved = await api<Result | null>(attempt.path + "/receipt", "POST", attempt.body);
          if (saved) return saved;
          setPending(undefined);
          setChanged("ritualNotFound");
          refresh();
        } catch {
          setPending(attempt);
        }
        return null;
      });
      if (!ok) return;
      if ("slotted" in ok) {
        const reasons = (["unchecked", "no_slot", "capacity", "unavailable"] as const)
          .map(reason => ({ reason, count: ok.skipped.filter(item => item.reason === reason).length }))
          .filter(entry => entry.count > 0)
          .map(entry => t(`todayKickoffSkip_${entry.reason}`, { n: entry.count }));
        if (ok.already) reasons.unshift(t("ritualExisting", { n: ok.already }));
        toast([t("todayKickoffResult", { n: ok.slotted }), ...reasons].join(" · "), { dismissOnAction: true });
      } else {
        toast(t("todayShutdownResult", { rolled: ok.rolled, remaining: ok.remaining }) + ` · ${t(ok.focus_dnd ? "todayQuietOn" : "todayQuietOff")}`, { dismissOnAction: true });
      }
      onClose();
    } finally {
      submitting.current = false;
      setSaving(false);
    }
  }

  const preview = <>
    {newDay ? <p role="alert" className="notice small">{t("ritualDayChanged")}</p>
      : loading ? <span role="status" className="muted small">{t("loading")}</span>
      : !plan ? <div className="row-gap wrap notice small" role="alert">
        {t("ritualOffline")} <button type="button" className="btn sm" onClick={refresh}>{t("ritualRetry")}</button>
      </div> : <>
        {changed && <p className="notice warn small ritual-changed" role="alert" ref={warning} tabIndex={-1}>
          {t(changed)}
        </p>}
        {morning && plan.current_capacity !== cap && <p className="muted small">
          {t("ritualCapacity", { old: plan.current_capacity!, next: cap })}
        </p>}
        {(morning || roll) && <PlanRows plan={plan} morning={morning} disabled={frozen} refresh={refresh} />}
      </>}
  </>;

  return (
    <Modal title={t(morning ? "morningKickoff" : "eveningShutdown")} closeLabel={t("close")}
      onClose={() => { if (!submitting.current) onClose(); }}>
      <Seg value={mode} label={t("morningKickoff")}
        onChange={next => { if (!frozen && next !== mode) { setMode(next); setChanged(undefined); } }}
        options={[
          { id: "kickoff", label: t("morningKickoff") },
          { id: "shutdown", label: t("eveningShutdown") },
        ]}
      />
      <div className="ritual-form stack">
        {morning ? <>
          {fatigueCue && <div className="notice small"><strong>{t("iggyFatigueTitle")}</strong> — {t("iggyFatigueBody")}</div>}
          <div className="field">
            <span>{t("capacityTarget")}</span>
            <div className="chips">
              {capacities.map(h => <button key={h} type="button" className="btn tnum" disabled={frozen}
                aria-pressed={cap === h} data-on={cap === h} onClick={() => setCap(h)}>{h}{t("hrs")}</button>)}
            </div>
          </div>
          <div className="field">
            <span>{t("pickTopTasks")} ({selected.length}/3)</span>
            {tasks.length > 0 ? <div className="card list">
              {tasks.filter((tk, i) => expanded || i < 4 || selected.includes(tk.id)).map(tk => {
                const on = selected.includes(tk.id);
                return <label key={tk.id} className="list-row check">
                  <input type="checkbox" checked={on} disabled={frozen || (!on && selected.length >= 3)}
                    onChange={() => setSelected(on ? selected.filter(id => id !== tk.id) : [...selected, tk.id])} />
                  <span className="box"><CheckIcon size={13} /></span>
                  <span className="grow">{b(tk.title)}</span>
                  <span className="badge tnum" data-prio={tk.priority}>{tk.priority}</span>
                </label>;
              })}
            </div> : <p className="muted small">{t("ritualNoTasks")}</p>}
            {tasks.length > 4 && <button type="button" className="btn ghost sm" aria-expanded={expanded}
              onClick={() => setExpanded(!expanded)}>{t(expanded ? "ritualLess" : "ritualAll", { n: tasks.length })}</button>}
            {selected.some(id => !tasks.some(tk => tk.id === id)) && <button type="button" disabled={frozen}
              className="btn sm" onClick={() => setSelected(selected.filter(id => tasks.some(tk => tk.id === id)))}>
              {t("ritualRemove")}
            </button>}
          </div>
          {preview}
        </> : <>
          <label className="list-row check">
            <input type="checkbox" disabled={frozen} checked={roll} onChange={e => setRoll(e.target.checked)} />
            <span className="box"><CheckIcon size={13} /></span>
            <span className="grow">{t("rollUnfinished")}</span>
          </label>
          {preview}
          <div className="ritual-mute">
            <label className="list-row check">
              <input type="checkbox" disabled={frozen} checked={dnd ?? quiet}
                onChange={e => setDnd(e.target.checked === quiet ? null : e.target.checked)} />
              <span className="box"><CheckIcon size={13} /></span>
              <span className="grow">{t("enableQuietDnd")}</span>
            </label>
            <p className="muted small">{t(dnd !== null && dnd !== quiet ? dnd ? "ritualMuteOn" : "ritualMuteOff" : "shutdownFocusHint")}</p>
          </div>
          {conflict && (current.date === original.date && original.entry?.version !== current.entry?.version
            ? current.entry ? <LifeReview text={current.entry.body} choose={keep => {
              if (!keep || note === original.entry?.body) setNote(current.entry?.body ?? "");
              setOriginal(current);
              setConflict(false);
            }} /> : <div role="alert" className="notice small">
              {t("lifeRecordGone")}
              <button type="button" className="btn sm" onClick={() => { setOriginal(current); setConflict(false); }}>
                {t("ritualKeepDraft")}
              </button>
            </div>
            : <p role="alert" className="notice small">{t("shutdownConflict")}</p>)}
          <label className="field">
            <span>{t(original.entry ? "shutdownNoteEdit" : "shutdownNoteNew")}</span>
            <textarea className="area" rows={3} maxLength={4000} disabled={frozen} value={note}
              onChange={e => setNote(e.target.value)} placeholder={t("shutdownNotePh")} />
          </label>
          {!conflict && emptyEdit && <p role="alert" className="notice small">{t("shutdownNoteEmpty")}</p>}
        </>}
        {pending && <p role="alert" className="notice small">{t("ritualUnknown")}</p>}
        <div className="row-gap end ritual-footer">
          <button type="button" className="btn" disabled={saving} onClick={onClose}>{t("cancel")}</button>
          <button type="button" className="btn primary" disabled={saving || !plan || (!pending && Boolean(newDay || (!morning && (conflict || emptyEdit))))}
            onClick={() => void submit()}>{t(pending ? "ritualCheck" : !partial ? (morning ? "startDay" : "finishDay")
              : scheduled ? "ritualPartial" : morning ? "ritualWithoutSlots" : "ritualWithoutMoves", { n: scheduled })}</button>
        </div>
      </div>
    </Modal>
  );
}
