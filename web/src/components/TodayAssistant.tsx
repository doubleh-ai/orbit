import { useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { Followup, TriageItem } from "../types";
import { writeUiCache } from "../uiCache";
import { Modal } from "../ui";
import { wallTimeField, wallTimeSeconds } from "../time";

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
        {task?.assignee && <p>{t("todayPeople")} · {task.assignee}</p>}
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

function FollowRow({ row }: { row: Followup }) {
  const { state, t, b, reload, toast, locale, offline, go, openDock } = useApp();
  const [options, setOptions] = useState(false);
  const [query, setQuery] = useState("");
  const [choice, setChoice] = useState("");
  const matches = row.choices.filter((option) => b(option.label).toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const [edit, setEdit] = useState(false);
  const [when, setWhen] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const tz = state.user.home_timezone;
  const active = row.status === "waiting" || row.status === "failed";
  const agent = state.agents.find((a) => a.slug === row.agent);
  const check = row.check_at && new Date(row.check_at * 1000).toLocaleString(locale === "zh" ? "zh-CN" : "en-US", {timeZone: tz, dateStyle:"short",timeStyle:"short"});
  async function action(choice: string) {
    if (busy || offline) return;
    const at = when ? wallTimeSeconds(when, tz) : null;
    if (choice === "edit" && when && (!at || at <= Date.now()/1000)) { toast(t("todayNextTime")); return; }
    setBusy(true);
    try {
      await api("/api/followups/" + row.id, "POST", {
        choice, version: row.version,
        ...(choice === "edit" ? {note: note.trim() || undefined, check_at: at ?? undefined} : {}),
      });
      setOptions(false);
      setEdit(false);
      await reload();
    } catch (err) {
      const conflict = err instanceof ApiError && err.status === 409;
      toast(t(conflict ? "followConflict" : "actionFailed"));
      if (conflict) await reload();
    } finally { setBusy(false); }
  }
  return <article className="today-follow card">
    <div className="today-decision-head"><span>{agent?.name ?? row.agent}</span><span className="badge">{t(`follow_${row.status}`)}</span></div>
    <strong>{b(row.title)}</strong>
    <p>{b(row.detail)}</p>
    {row.stale && <p className="today-missed">{t("todayStale")}</p>}
    {!!check && active && <small>{t("todayCheckAt")} · {check} · {tz}</small>}
    <div className="row-gap wrap">
      {row.kind === "plan" && row.message_id && <button className="btn sm" type="button"
        onClick={() => {
          if (row.cabin && row.cabin !== "triage") go(row.cabin);
          openDock(row.mode ?? "router", row.target || undefined, row.message_id);
        }}>{t("followReview")}</button>}
      {row.status === "done" && row.ledger_id && <button type="button" className="btn sm" onClick={() => {
        writeUiCache(state.user.id,"ledger.activeId",row.ledger_id);
        go("ledger");
      }}>{t("followBook")}</button>}
      {row.kind === "expense" && row.choices.length ? <button type="button" className="btn sm" disabled={offline || busy} onClick={() => setOptions(true)}>{t("followChoose")}</button>
        : row.choices.map((c) => <button key={c.value} className="btn sm" type="button" disabled={busy || offline} onClick={() => void action(c.value)}>{b(c.label)}</button>)}
      {active && row.kind !== "plan" && <>
        <button type="button" className="btn sm ghost" aria-expanded={edit} disabled={busy} onClick={() => setEdit(!edit)}>{t("todayAdjust")}</button>
        <button type="button" className="btn sm ghost" disabled={busy || offline} onClick={() => void action("cancel")}>{t("todayStopFollow")}</button>
      </>}
    </div>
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
    {active && edit && <form className="today-form stack" onSubmit={(e) => {e.preventDefault(); void action("edit");}}>
      <label className="field">{t("todayAdjust")}<input maxLength={240} value={note} onChange={(e) => setNote(e.target.value)} /></label>
      <label className="field">{t("todayCheckAt")} · {tz}<input type="datetime-local" value={when} onChange={(e) => setWhen(e.target.value)} /></label>
      <button type="submit" className="btn sm primary" disabled={offline || busy || (!note.trim() && !when)}>{t("save")}</button>
    </form>}
  </article>;
}

export function TodayFollowups() {
  const { state, t } = useApp();
  const [more, setMore] = useState(false);
  const rows = state.followups ?? [];
  const pending = rows.filter((r) => r.status === "waiting" || r.status === "failed");
  const preview = (pending.length ? pending : rows).slice(0, 2);
  if (!rows.length) return null;
  return <section className="today-section">
    <div className="today-section-heading"><h3>{t("todayMonitor")}</h3>
      {rows.length > preview.length && <button type="button" className="today-text-link" aria-expanded={more} onClick={() => setMore(!more)}>{t(more ? "todayFewer" : "todayReviewMore")}</button>}
    </div>
    <div className="today-decisions">{(more ? rows : preview).map((r) => <FollowRow key={r.id + "-" + r.version} row={r} />)}</div>
  </section>;
}
