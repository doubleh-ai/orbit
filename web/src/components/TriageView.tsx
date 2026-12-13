import { useState } from "react";
import { ArrowRight, Clock3, Plus } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import { longDate } from "../time";
import { FocusTimerModal, type FocusTarget } from "./FocusTimerModal";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import "../styles/today.css";
import { TodayFollowups, DecisionSheet } from "./TodayAssistant";

export function TriageView() {
  const { state, t, b, locale, run, go, openDock, openRitual, openQuickImport, toast, setScheduleDate, hideSamples, setHideSamples, offline } = useApp();
  const [focusTarget, setFocusTarget] = useState<FocusTarget | null>(null);
  const [leaving, setLeaving] = useState<Record<number, string>>({});
  const agents = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  const [all, setAll] = useState(false);
  const [sheet, setSheet] = useState<{ id: number; edit:boolean } | null>(null);
  const visible = state.triage.filter((i) => !hideSamples || !i.is_sample);
  const actions = visible.filter((i) => i.tier === "action");
  const sheetItem = actions.find((i) => i.id === sheet?.id);
  const score = (i: typeof actions[number]) => i.stale ? 9 : i.id === state.recommendation?.triage_id ? 0 : i.missed ? 1 : i.kind === "personal_reminder" ? 2 : i.new_due ? 3 : 4;
  actions.sort((a, c) => score(a) - score(c));
  const briefs = visible.filter((i) => i.tier === "briefing");
  const pulses = visible.filter((i) => i.tier === "pulse");
  const snoozed = (state.snoozed ?? []).filter((i) => !hideSamples || !i.is_sample);
  const localTime = state.timezones.home.local_time;
  const clock = localTime.slice(0, 5);
  const todaySchedule = state.today_schedule;
  const scheduleReady = !!todaySchedule || state.schedule_date === state.today;
  const todayBlocks = (todaySchedule ?? (state.schedule_date === state.today ? state.schedule : []))
    .filter((block) => (!hideSamples || !block.is_sample) && block.track === "human" && block.end > clock)
    .sort((a, c) => a.start.localeCompare(c.start));
  const next = todayBlocks[0];
  const current = next && next.start <= clock && next.end > clock;
  const candidate = state.recommendation;
  const recommendation = !current && candidate && !(hideSamples && candidate.is_sample)
    && (!candidate.triage_id || actions.some((a) => a.id === candidate.triage_id && !a.stale)) ? candidate : null;
  const hasSamples = candidate?.is_sample || state.snoozed?.some((i) => i.is_sample) || state.triage.some((i) => i.is_sample) || (todaySchedule ?? []).some((x) => x.is_sample);
  const laterBlocks = recommendation ? todayBlocks : todayBlocks.filter((block) => block !== next);
  const minutes = next ? (() => {
    const [startHour, startMinute] = next.start.split(":").map(Number);
    const [endHour, endMinute] = next.end.split(":").map(Number);
    const value = endHour * 60 + endMinute - startHour * 60 - startMinute;
    return Number.isFinite(value) && value > 0 ? value : null;
  })() : null;
  const hour = Number(clock.slice(0, 2));
  const ritual = hour >= 16 ? "shutdown" : "kickoff";
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const openSchedule = () => { setScheduleDate(state.today); go("schedule"); };
  const recommended = actions.find((i) => i.id === recommendation?.triage_id);
  const title = recommendation ? b(recommendation.title) : next ? b(next.title) : t(scheduleReady ? "todayNoNext" : "todayScheduleUnavailable");
  const reason = recommendation ? b(recommendation.reason) : next ? t(current ? "todayHappening" : "todayScheduled", {start:next.start, end:next.end}) : t(scheduleReady ? "todayNoNextHint" : "todayScheduleNotLoaded");
  const duration = recommendation ? recommendation.minutes : minutes;
  const nextAction = recommended ? recommended.new_due ? "todayCheck" : "todayExpandActions"
    : recommendation?.task_id || next?.kind === "focus" ? "startFocus" : next ? "todayOpenSchedule" : "todayBegin";
  function startNext() {
    if (recommended) {
      if (recommended.new_due) setSheet({ id:recommended.id, edit:true });
      else document.getElementById("today-item-" + recommended.id)?.focus();
    } else if (recommendation?.task_id) {
      setFocusTarget({title:recommendation.title, taskId:recommendation.task_id, durationMin:recommendation.minutes || 15});
    } else if (next?.kind === "focus") {
      setFocusTarget({title:next.title, durationMin:minutes ?? 25, blockId:next.id, taskId:next.task_id});
    } else if (next) openSchedule();
    else openDock("router");
  }
  const decide = async (id: number, action: "approve" | "snooze" | "dismiss", options?: { wake_at?: number; wake_on_focus?: boolean; new_due?: string }) => {
    if (offline || leaving[id]) return false;
    setLeaving((prev) => ({ ...prev, [id]: action }));
    const res = await run(() => api<{ status: string; trash_id?: number }>(`/api/triage/${id}/decide`, "POST", action === "snooze" && !options ? { action, snooze_minutes: 60 } : { action, ...options }));
    setLeaving((prev) => { const nextState = { ...prev }; delete nextState[id]; return nextState; });
    if (action === "dismiss" && res?.trash_id) toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    return !!res;
  };
  return <div className="today-page">
    <section className="today-heading">
      <div><p className="today-eyebrow">{longDate(state.today, locale)}</p><h2 className="greet">{t("greet", { name: state.user.display_name })}</h2></div>
      <div className="today-heading-actions"><button type="button" className="btn sm" onClick={openQuickImport}><Plus size={14} />{t("pwaQuickImportBtn")}</button><button type="button" className="btn sm" data-ritual={ritual} onClick={() => openRitual(ritual)}>{t(ritual === "kickoff" ? "morningKickoff" : "eveningShutdown")}</button></div>
    </section>
    <section className="today-hero" aria-labelledby="today-now">
      <div className="today-hero-main">
        <div className="today-kicker"><span />{t("todayNow")}
          {!!duration && <small><Clock3 size={13} aria-hidden="true" />{duration} {t("todayMinutes")}</small>}
        </div>
        <h3 id="today-now">{title}</h3>
        <p>{reason}</p>
      </div>
      <button type="button" className="btn primary today-hero-action" onClick={startNext}>{t(nextAction)} <ArrowRight size={15} /></button>
    </section>
    <section className="today-section"><div className="today-section-heading"><h3>{t("todayDecisions")}</h3><span className="today-count">{actions.length}</span></div>
      {actions.length === 0 ? <p className="today-empty">{t("todayNothingToDecide")}</p> : <div className="today-decisions">{(all ? actions : actions.slice(0,2)).map((i) => { const agent = agents[i.agent]; return <article key={i.id} id={"today-item-" + i.id} tabIndex={-1} className="today-decision card" data-leaving={leaving[i.id] || undefined}>
        <div className="today-decision-head">{agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={30} ring={false} /> : <Monogram name={i.agent} size={30} />}<span>{agent?.name ?? i.agent}</span><span className="badge">{t(`kind_${i.kind}`)}</span></div>
        <h4>{b(i.title)}</h4>
        {i.stale && <p className="today-missed">{t("todayStale")}</p>}
        {i.missed && <p className="today-missed">{t("todayMissed")} · {state.user.home_timezone}</p>}<ul>{i.bullets[locale].map((line) => <li key={line}>{line}</li>)}</ul>
        <div className="today-decision-actions">
          {i.stale ? <button type="button" className="btn sm" onClick={openSchedule}>{t("todayOpenSchedule")}</button> :
          <button type="button" className="btn sm today-review" disabled={!!leaving[i.id] || offline} onClick={() => i.new_due ? setSheet({id:i.id, edit:true}) : void decide(i.id, "approve")}>{i.new_due ? t("todayCheck") : i.kind === "personal_reminder" ? t("todayComplete") : i.kind === "friend_request" ? t("connAcceptBtn") : ["schedule_proposal", "meeting_proposal", "delegated_schedule"].includes(i.kind) ? t("approveSlot") : t("approve")}</button>}
          <button type="button" className="btn sm" disabled={!!leaving[i.id] || offline} onClick={() => void decide(i.id, "snooze")}>{t("todaySnoozeHour")}</button>
          <button type="button" className="btn ghost sm" disabled={!!leaving[i.id] || offline} onClick={() => setSheet({id:i.id,edit:false})}>{t("todayMoreTime")}</button>

          <button type="button" className="btn ghost sm" disabled={!!leaving[i.id] || offline} onClick={() => void decide(i.id, "dismiss")}>{t("dismiss")}</button></div>
      </article>; })}</div>}
      {actions.length > 2 && <button type="button" className="today-text-link" aria-expanded={all} onClick={() => setAll(!all)}>{t(all ? "todayFewer" : "todayFurther", {n:actions.length-2})}</button>}
    </section>
    {sheet && sheetItem && <DecisionSheet key={sheet.id} item={sheetItem} edit={sheet.edit} close={() => setSheet(null)} decide={(data) => decide(sheet.id, sheet.edit ? "approve" : "snooze", data)} />}
    <TodayFollowups />
    <section className="today-section"><div className="today-section-heading"><h3>{t("todayUpcoming")}</h3><button type="button" className="today-text-link" onClick={openSchedule}>{t("todayViewDay")} <ArrowRight size={14} /></button></div>
      {laterBlocks.length ? <div className="today-agenda">{laterBlocks.slice(0, 4).map((block) => <button type="button" key={block.id} className="today-agenda-row" onClick={openSchedule}><time>{block.start}</time><span>{b(block.title)}</span><small>{block.end}</small><ArrowRight size={14} /></button>)}</div> : <p className="today-empty">{scheduleReady ? t(next ? "todayNoLater" : "todayNoNextHint") : t("todayScheduleNotLoaded")}</p>}
    </section>
    {snoozed.length > 0 && <details className="today-fold"><summary>{t("todaySnoozed")} <span>{snoozed.length}</span></summary><div className="today-fold-content">{snoozed.map((item) => <div className="today-fold-row" key={item.id}><span>{b(item.title)} {item.wake_on_focus && <small>{t("todayAfterFocus")}</small>}
      {item.wake_at !== null && <small>{new Date(item.wake_at * 1000).toLocaleTimeString(locale === "zh" ? "zh-CN" : "en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: state.user.home_timezone })} · {state.user.home_timezone} · {t("todayOnlyHere")}</small>}</span><div className="row-gap wrap"><button className="btn sm" type="button" onClick={() => void run(() => api(`/api/triage/${item.id}/wake`, "POST"))}>{t("todayWake")}</button>{item.kind === "personal_reminder" && <button className="btn ghost sm" type="button" disabled={!!leaving[item.id]} onClick={() => void decide(item.id, "dismiss")}>{t("todayCancelReminder")}</button>}</div></div>)}</div></details>}
    <details className="today-fold"><summary>{t("todayActivity")} <span>{briefs.length + (state.focus_summary?.recent_sessions?.length ?? 0)}</span></summary><div className="today-fold-content">{briefs.map((i) => <div className="today-fold-row" key={i.id}><span>{b(i.title)}</span><button type="button" className="btn ghost sm" onClick={() => void decide(i.id, "dismiss")}>{t("archive")}</button></div>)}{(state.focus_summary?.recent_sessions ?? []).map((session) => <div className="today-fold-row" key={session.id}><span>{session.title}</span><small>{session.actual_min} {t("todayMinutes")}</small></div>)}{!briefs.length && !state.focus_summary?.recent_sessions?.length && <p className="today-empty">{t("nothingNew")}</p>}</div></details>
    {focusTarget && <FocusTimerModal target={focusTarget} onClose={() => setFocusTarget(null)} />}
    <details className="today-fold"><summary>{t("pulse")}</summary><div className="today-fold-content"><p className="muted small">{t("pulseHint")}</p>{pulses.map((item) => <div className="today-fold-row" key={item.id}><div><strong>{b(item.title)}</strong><ul>{item.bullets[locale].map((line) => <li key={line}>{line}</li>)}</ul></div><span className="badge">×{item.repeat}</span></div>)}<div className="chips">{state.channels.map((c) => <span key={c.id} className="chip" data-on={c.enabled}>{c.label}</span>)}</div></div></details>
    {(hasSamples || hideSamples) && <button type="button" className="today-text-link" onClick={() => setHideSamples(!hideSamples)}>{t(hideSamples ? "todayShowDemo" : "todayHideDemo")}</button>}
  </div>;
}
