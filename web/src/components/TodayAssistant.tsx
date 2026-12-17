import { assistantOf } from "../assistant";
import { useState } from "react";
import { ArrowUpRight, Eye, EyeOff, RotateCcw } from "lucide-react";
import { api, ApiError } from "../api";
import { expectedSettings } from "../preferenceSync";
import { useApp } from "../ctx";
import type { Followup, TriageItem } from "../types";
import { ExpenseActions, ExpenseSummary } from "./ExpenseReceipt";
import { useChatDecision } from "./useChatDecision";
import { Modal, Select, Switch } from "../ui";
import { TODAY_BUDGETS } from "../todayFocus";
import { formatIanaTz, wallTimeField, wallTimeSeconds } from "../time";

export function DecisionSheet({ item, edit, close, decide }: {
  item: TriageItem;
  edit: boolean;
  close: () => void;
  decide: (options: {wake_at?: number; wake_on_focus?: boolean; new_due?: string}) => Promise<boolean>;
}) {
  const { state, b, t, offline } = useApp();
  const tz = state.user.home_timezone;
  const [due, setDue] = useState(item.new_due ?? "");
  const [time, setTime] = useState(() => wallTimeField(Date.now() / 1000 + 3600, tz));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const afterLunch = wallTimeSeconds(state.today + "T13:30", tz);
  const task = state.tasks.find((a) => a.id === item.task_id);
  const milestone = state.projects.find((p) => p.id === task?.project_id)?.milestones?.find((m) => m.id === task?.milestone_id);
  async function submit(data: Parameters<typeof decide>[0]) {
    if (busy || offline) return;
    if (data.wake_at !== undefined && data.wake_at <= Date.now() / 1000) { setError(t("todayNextTime")); return; }
    setBusy(true);
    if (await decide(data)) close();
    else setError(t("actionFailed"));
    setBusy(false);
  }
  return <Modal title={t(edit ? "todayCheck" : "todayMoreTime")} closeLabel={t("close")} onClose={close}>
    <form className="modal-bd stack today-form" onSubmit={(event) => {
      event.preventDefault();
      void submit(edit ? {new_due: due} : {wake_at: wallTimeSeconds(time, tz) ?? 0});
    }}>
      <strong>{b(item.title)}</strong>
      {edit ? <>
        <p>{t("todayImpact", { from: item.old_due || task?.due_date || "—", to: due || "—" })}</p>
        {task?.assignee && <p>{t("todayPeople")} · {task.assignee_kind === "agent" ? assistantOf(state.agents)?.name ?? task.assignee : task.assignee}</p>}
        {milestone && <p>{b(milestone.title)} · {milestone.target_date}</p>}
        <ul>{item.bullets[state.user.locale].map((x) => <li key={x}>{x}</li>)}</ul>
        <label className="field">{t("todayDue")}<input type="date" min={state.today} value={due} onChange={(e) => setDue(e.target.value)} required /></label>
      </> : <>
        <p className="muted small">{t("todayOnlyHere")} · {tz}</p>
        <div className="row-gap wrap">
          {afterLunch && afterLunch > Date.now() / 1000 && <button type="button" className="btn sm" disabled={busy || offline} onClick={() => void submit({wake_at:afterLunch})}>{t("todayAfterLunch")}</button>}
          <button type="button" className="btn sm" disabled={busy || offline} onClick={() => void submit({wake_on_focus:true})}>{t("todayAfterFocus")}</button>
        </div>
        <label className="field">{t("todayAt")}<input type="datetime-local" required value={time} onChange={(e) => setTime(e.target.value)} /></label>
      </>}
      {error && <p role="alert">{error}</p>}
      <button type="submit" className="btn primary" disabled={busy || offline}>{t(edit ? "approve" : "save")}</button>
    </form>
  </Modal>;
}

function PlanActions({ row, id }: { row: Followup; id: number }) {
  const { t, offline, go, openDock } = useApp();
  const { decide, deciding, discarding, checkFor } = useChatDecision();
  const check = checkFor(id);
  const notice = check?.notice;
  const uncertain = notice === "planCheckFailed";
  return <>
    <button className="btn sm" type="button" onClick={() => {
      if (row.cabin && row.cabin !== "triage") go(row.cabin);
      openDock(row.mode ?? "router", row.target || undefined, id);
    }}>{t("followReview")}</button>
    {uncertain ? <button type="button" className="btn sm" disabled={deciding !== null || offline}
      onClick={() => void decide(id)}>{t("planCheckAgain")}</button>
      : row.can_discard && !check?.latest?.action_state && notice !== "planUnavailable" &&
        <button type="button" className="btn sm ghost plan-discard" disabled={deciding !== null || offline}
          onClick={() => void decide(id, "discard")}>{t(discarding && deciding === id ? "planDiscarding" : "planDiscard")}</button>}
    {(uncertain || notice === "planDiscardFailed" || notice === "planUnavailable") &&
      <p role="alert" className="today-missed">{t(notice)}</p>}
  </>;
}

function FollowRow({ row }: { row: Followup }) {
  const { state, t, b, locale, openRecord } = useApp();
  const tz = state.user.home_timezone;
  const active = row.status === "waiting" || row.status === "failed";
  const agent = assistantOf(state.agents);
  const deferred = row.notice_id ? state.snoozed?.find(item => item.id === row.notice_id) : undefined;
  const stamp = row.check_at ?? deferred?.wake_at;
  const check = stamp && !deferred?.wake_on_focus ? new Date(stamp * 1000) : null;
  return <article className="today-follow card" data-plan-id={row.kind === "plan" ? row.message_id : undefined}>
    <div className="today-decision-head">
      <span>{agent?.name ?? row.agent}</span>
      {row.kind === "plan" && !!row.updated_at && <time dateTime={new Date(row.updated_at * 1000).toISOString()}>
        {new Date(row.updated_at * 1000).toLocaleString(locale === "zh" ? "zh-CN" : "en-US", {
          timeZone: tz, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
        })} · {tz}
      </time>}
      <span className="badge">{t(row.expense && row.status === "waiting" ? "expenseCardPending" : `follow_${row.status}`)}</span>
    </div>
    <h4>{row.expense ? <>{row.expense.label} · <span className="tnum">{row.expense.currency} {row.expense.amount.toFixed(2)}</span></> : b(row.title)}</h4>
    {row.expense && row.status === "waiting"
      ? <ExpenseSummary row={row} draft={row.expense} />
      : <p>{b(row.description ?? row.detail)}</p>}
    {row.note && <p className="follow-note">{row.note}</p>}
    {active && (row.summary_only || (deferred && !deferred.wake_at && !deferred.wake_on_focus))
      && <small>{t("assistantFollowupInTodayOnly")}</small>}
    {active && deferred?.wake_on_focus && <small>{t("todayAfterFocus")}</small>}
    {row.stale && <p className="today-missed">{t("todayStale")}</p>}
    {check && active && <small>{t(deferred ? "todaySnoozed" : "todayCheckAt")} · <time dateTime={check.toISOString()}>
      {check.toLocaleString(locale === "zh" ? "zh-CN" : "en-US", {timeZone: tz, dateStyle:"medium",timeStyle:"short"})}
    </time> · <span className="today-time-group" title={tz}>{formatIanaTz(tz, locale, check.getTime())}</span></small>}
    <div className="today-follow-actions">
      {row.kind === "plan" && !!row.message_id && <PlanActions row={row} id={row.message_id} />}
      {row.status === "done" && row.ledger_id && <button type="button" className="btn sm" onClick={() => {
        openRecord({ cabin: "ledger", id: row.ledger_id!, entryId: row.expense?.entry_id });
      }}>{t(row.expense?.entry_id ? "expenseOpenEntry" : "followBook")}</button>}
      {row.status === "waiting" && row.expense && <ExpenseActions item={row} />}
      <FollowActions row={row} />
    </div>
  </article>;
}

export function FollowActions({ row, editOnly = false }: { row: Followup; editOnly?: boolean }) {
  const { state, t, b, reload, toast, offline } = useApp();
  const [options, setOptions] = useState(false);
  const [query, setQuery] = useState("");
  const [choice, setChoice] = useState("");
  const matches = row.choices.filter((option) => b(option.label).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const [editor, setEditor] = useState<"edit" | "resume" | "stop" | null>(null);
  const [error, setError] = useState("");
  const [when, setWhen] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const tz = state.user.home_timezone;
  const active = row.status === "waiting" || row.status === "failed";
  const paused = row.status === "paused";
  const deferred = row.notice_id ? state.snoozed?.find(item => item.id === row.notice_id) : undefined;
  const stamp = row.check_at ?? (deferred?.wake_on_focus ? null : deferred?.wake_at);
  const originalTime = stamp ? wallTimeField(stamp, tz) : "";
  const changed = note.trim() !== (row.note ?? "") || when !== originalTime;
  function startEditing() {
    setNote(row.note ?? "");
    setWhen(originalTime);
    setError("");
    setEditor(paused ? "resume" : "edit");
  }
  function closeEditor() {
    if (busy) return;
    setError("");
    setEditor(editor === "stop" && !paused ? "edit" : null);
  }
  async function action(choice: string) {
    if (busy || offline) return;
    const editing = choice === "edit" || choice === "resume";
    const changeTime = editing && (when !== originalTime || choice === "resume");
    const at = changeTime ? wallTimeSeconds(when, tz) : null;
    if (changeTime && (!at || at <= Date.now()/1000 || at >= Date.now()/1000 + 366 * 86400)) {
      setError(t("todayFollowTime"));
      return;
    }
    setError("");
    setBusy(true);
    try {
      await api("/api/followups/" + row.id, "POST", {
        choice, version: row.version,
        ...(editing ? {note: note.trim(), check_at: at ?? undefined, timezone: tz} : {}),
      });
      setOptions(false);
      setEditor(null);
      await reload();
    } catch (err) {
      const conflict = err instanceof ApiError && err.status === 409;
      if (conflict) {
        setOptions(false);
        setEditor(null);
        toast(t("followConflict"));
        await reload();
      } else if (editor) setError(t("actionFailed"));
      else toast(t("actionFailed"));
    } finally { setBusy(false); }
  }
  return <>
      {!editOnly && !row.expense && (row.kind === "expense" && row.choices.length ? <button type="button" className="btn sm" disabled={offline || busy} onClick={() => setOptions(true)}>{t("followChoose")}</button>
        : row.choices.map((c) => <button key={c.value} className="btn sm" type="button" disabled={busy || offline} onClick={() => void action(c.value)}>{b(c.label)}</button>))}
      {(active || paused) && row.kind !== "plan" && <button type="button" className="btn sm ghost"
        aria-haspopup="dialog" disabled={busy} onClick={startEditing}>{t(row.expense ? "expenseDraftFollow" : paused ? "todayResumeFollow" : "todayEditFollow")}</button>}
      {paused && <button type="button" className="btn sm ghost" aria-haspopup="dialog" disabled={busy || offline}
        onClick={() => setEditor("stop")}>{t("todayStopFollow")}</button>}
    {options && <Modal title={t("followChoose")} closeLabel={t("close")} onClose={() => setOptions(false)}>
      <form className="modal-bd stack today-form" onSubmit={(event) => {event.preventDefault(); if (choice) void action(choice);}}>
        <strong>{b(row.title)}</strong>
        <p className="muted small">{t("followVisibility")}</p>
        {row.choices.length > 4 && <input type="search" aria-label={t("followSearch")} placeholder={t("followSearch")} value={query}
          onChange={(e) => { setQuery(e.target.value); setChoice(""); }} />}
        <div className="follow-options">
          {matches.map((option) => <label key={option.value}>
            <input name="expense" type="radio" required value={option.value} checked={choice === option.value} onChange={() => setChoice(option.value)} />
            <span>{b(option.label)}</span></label>)}
          {!matches.length && <p>{t("followNone")}</p>}
        </div>
        <button className="btn sm primary" type="submit" disabled={busy || offline || !choice}>{t("followRecord")}</button>
      </form>
    </Modal>}
    {editor && <Modal title={t(editor === "stop" ? "todayStopFollow" : row.expense ? "expenseDraftFollow" : paused ? "todayResumeFollow" : "todayEditFollow")}
      closeLabel={t("close")} onClose={closeEditor}>
      {editor === "stop" ? <div className="modal-bd stack today-form follow-editor">
        <strong>{b(row.title)}</strong>
        <p className="muted">{t(paused || row.kind !== "check" ? "todayEndHint" : "todayStopHint")}</p>
        {error && <p role="alert" className="today-missed">{error}</p>}
        <div className="follow-editor-actions">
          <button type="button" autoFocus className="btn" disabled={busy} onClick={closeEditor}>{t("cancel")}</button>
          <button type="button" className="btn danger" disabled={busy || offline} onClick={() => void action("cancel")}>{t("todayStopFollow")}</button>
        </div>
      </div> : <form className="modal-bd stack today-form follow-editor"
        onSubmit={(event) => { event.preventDefault(); void action(editor); }}>
        <strong>{b(row.title)}</strong>
        <label className="field">{t("todayCheckAt")} · {tz}
          <input type="datetime-local" value={when} required={paused || !!originalTime}
            onChange={(e) => {setWhen(e.target.value); setError("");}} />
        </label>
        <label className="field">{t("todayAdjust")}
          <input maxLength={240} value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        {error && <p role="alert" className="today-missed">{error}</p>}
        <div className="follow-editor-actions">
          <button type="button" className="btn ghost" disabled={busy} onClick={closeEditor}>{t("cancel")}</button>
          <button type="submit" className="btn primary" disabled={offline || busy || !changed || (paused && !when)}>
            {t(paused ? "todayResumeFollow" : "save")}
          </button>
        </div>
        {!paused && !row.expense && <div className="follow-editor-actions follow-manage">
          {row.kind === "check" && <button type="button" className="btn sm ghost" disabled={busy || offline}
            onClick={() => changed ? setError(t("todayFollowChanged")) : void action("pause")}>{t("todayPauseFollow")}</button>}
          <button type="button" className="btn sm ghost" disabled={busy || offline}
            onClick={() => { setError(""); setEditor("stop"); }}>{t("todayStopFollow")}</button>
        </div>}
      </form>}
    </Modal>}
  </>;
}

export function TodayFollowups({ inbox }: { inbox: TriageItem[] }) {
  const { state, t } = useApp();
  const [more, setMore] = useState(false);
  // A due check has its own controls on the inbox card. Never collapse by title.
  const shown = new Set(inbox.map(item => item.id));
  const rows = (state.followups ?? []).filter(row => !row.notice_id || !shown.has(row.notice_id));
  const pending = rows.filter((r) => r.status === "waiting" || r.status === "failed" || r.status === "paused");
  const preview = pending.slice(0, 2);
  if (!rows.length) return null;
  if (!pending.length) return <details className="today-fold">
    <summary>{t("todayFollowupHistory")}</summary>
    <div className="today-decisions">{rows.slice(0, more ? undefined : 2).map((row) => <FollowRow key={row.id + "-" + row.version + state.user.home_timezone} row={row} />)}</div>
    {rows.length > 2 && <button type="button" className="today-text-link" aria-expanded={more} onClick={() => setMore(!more)}>
      {t(more ? "todayFewer" : "todayReviewMore")}
    </button>}
  </details>;
  return <section className="today-section">
    <div className="today-section-heading"><h3>{t("todayMonitor")}</h3>
      {rows.length > preview.length && <button type="button" className="today-text-link" aria-expanded={more} onClick={() => setMore(!more)}>{t(more ? "todayFewer" : "todayReviewMore")}</button>}
    </div>
    <div className="today-decisions">{(more ? rows : preview).map((r) => <FollowRow key={r.id + "-" + r.version + state.user.home_timezone} row={r} />)}</div>
  </section>;
}

export function TodayShortReply({ title, close }: { title: string; close: () => void }) {
  const { t, toast } = useApp();
  const [draft, setDraft] = useState(() => t("todayShortReplyText"));
  async function copy() {
    try { await navigator.clipboard.writeText(draft); toast(t("todayShortReplyCopied")); }
    catch { toast(t("actionFailed")); }
  }
  return <Modal title={t("todayOpenShortReply")} closeLabel={t("close")} onClose={close}>
    <div className="stack">
      <p>{title}</p>
      <textarea className="area" rows={3} aria-label={t("todayOpenShortReply")} value={draft} onChange={(event) => setDraft(event.target.value)} />
      <button type="button" className="btn sm" disabled={!draft.trim()} onClick={() => void copy()}>{t("todayCopyShortReply")}</button>
    </div>
  </Modal>;
}

export function TodayPreferences({ close, budget, defaultBudget, saveToday, saveDefault, resetSuggestions, toggleSamples, ritual, openRitual }: {
  close: () => void;
  budget: number;
  defaultBudget: number;
  saveToday: (minutes: number) => void;
  saveDefault: (minutes: number) => void;
  resetSuggestions?: () => void;
  toggleSamples?: () => void;
  ritual: "kickoff" | "shutdown";
  openRitual: () => void;
}) {
  const { t, state, run, offline, hideSamples } = useApp();
  const [minutes, setMinutes] = useState(budget);
  const [saving, setSaving] = useState(false);
  const policy = state.notification_policy;
  async function changePolicy(patch: Partial<NonNullable<typeof policy>>) {
    if (!policy || saving || offline) return;
    setSaving(true);
    try { await run(() => api("/api/notifications/policy", "PATCH", patch, expectedSettings(policy, patch))); }
    finally { setSaving(false); }
  }
  return <Modal title={t("todayPreferences")} closeLabel={t("close")} onClose={close}>
    <div className="stack today-preferences">
      <div className="field">
        <span>{t("todayFocusBudget")}</span>
        <Select ariaLabel={t("todayFocusBudget")} value={String(minutes)} onChange={(value) => setMinutes(Number(value))}
          options={TODAY_BUDGETS.map((value) => ({ value: String(value), label: value ? t("focusMinutes", { n: value }) : t("todayBudgetAutomatic") }))} />
      </div>
      <div className="today-budget-actions">
        <button type="button" className="btn sm primary" onClick={() => { saveToday(minutes); close(); }}>{t("todayBudgetToday")}</button>
        <button type="button" className="btn sm ghost" disabled={minutes === defaultBudget && budget === defaultBudget}
          onClick={() => { saveDefault(minutes); close(); }}>{t(minutes ? "todayBudgetDefault" : "todayBudgetForget")}</button>
      </div>
      {policy && <details className="today-fold">
        <summary>{t("todayNotificationPreferences")}</summary>
        <div className="stack">
          <label className="switch">{t("careSummary")}
            <Switch label={t("careSummary")} checked={policy.summary_only} disabled={offline || saving}
              onChange={(summary_only) => void changePolicy({ summary_only })} />
          </label>
          <div className="field">
            <span>{t("careUrgent")}</span>
            <Select ariaLabel={t("careUrgent")} value={policy.urgent} disabled={offline || saving}
              options={[
                { value: "all", label: t("care_all") },
                { value: "travel", label: t("care_travel") },
                { value: "none", label: t("care_none") },
              ]}
              onChange={(value) => void changePolicy({ urgent: value as typeof policy.urgent })} />
          </div>
        </div>
      </details>}
      <div className="today-preference-tools">
        {resetSuggestions && <button type="button" className="btn sm ghost" onClick={() => { resetSuggestions(); close(); }}>
          <RotateCcw size={15} aria-hidden="true" />
          {t("todayRestoreSuggestions")}
        </button>}
        {toggleSamples && <button type="button" className="btn sm ghost" onClick={() => { toggleSamples(); close(); }}>
          {hideSamples ? <Eye size={15} aria-hidden="true" /> : <EyeOff size={15} aria-hidden="true" />}
          {t(hideSamples ? "todayShowDemo" : "todayHideDemo")}
        </button>}
        <button type="button" className="btn sm ghost" onClick={openRitual}>
          <ArrowUpRight size={15} aria-hidden="true" />{t(ritual === "kickoff" ? "morningKickoff" : "eveningShutdown")}
        </button>
      </div>
    </div>
  </Modal>;
}
