import { useState } from "react";
import { ArrowRight, Clock3, Plus, Settings2 } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import { longDate } from "../time";
import { chatDraftKey, seedChatInput } from "../chatDraft";
import { useUiState } from "../uiCache";
import { focusBlockMinutes, todayReadout, todaySuggestionIdentity, TODAY_REJECTION_LIMIT, type TodayRejections } from "../todayFocus";
import { FocusTimerModal, type FocusTarget } from "./FocusTimerModal";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import "../styles/today.css";
import { TodayFollowups, DecisionSheet, TodayPreferences, TodayShortReply } from "./TodayAssistant";

export function TriageView() {
  const { state } = useApp();
  return <TodayPage key={state.user.id} />;
}

function TodayPage() {
  const { state, t, b, locale, run, go, openDock, openRitual, openQuickImport, toast, setScheduleDate, hideSamples, setHideSamples, offline } = useApp();
  const [focusTarget, setFocusTarget] = useState<FocusTarget | null>(null);
  const [leaving, setLeaving] = useState<Record<number, string>>({});
  const [all, setAll] = useState(false);
  const [preferences, setPreferences] = useState(false);
  const [reply, setReply] = useState<string>();
  const [sheet, setSheet] = useState<{ id: number; edit:boolean } | null>(null);
  const [budgetDefault, setBudgetDefault] = useUiState(state.user.id, "today.focusBudget", 0);
  const [budgetOverride, setBudgetOverride] = useUiState(state.user.id, "today.focusBudgetOverride", { day: "", value: 0 });
  const [rejected, setRejected] = useUiState<TodayRejections>(state.user.id, "today.rejectedSuggestions", { day: "", items: [], counts: {} });
  const budget = budgetOverride.day === state.today ? budgetOverride.value : budgetDefault;
  const agents = Object.fromEntries(state.agents.map((agent) => [agent.slug, agent]));
  const visible = state.triage.filter((item) => !hideSamples || !item.is_sample);
  const actions = visible.filter((item) => item.tier === "action");
  const { suggestion, next, current, blocks, freeMinutes, scheduleReady } = todayReadout(state, actions, hideSamples, budget, rejected);
  const sheetItem = actions.find((item) => item.id === sheet?.id);
  const score = (item: typeof actions[number]) => item.stale ? 9 : item.id === suggestion?.triage_id ? 0
    : item.missed ? 1 : item.kind === "personal_reminder" ? 2 : item.new_due ? 3 : 4;
  actions.sort((a, c) => score(a) - score(c));
  const briefs = visible.filter((item) => item.tier === "briefing");
  const pulses = visible.filter((item) => item.tier === "pulse");
  const snoozed = (state.snoozed ?? []).filter((item) => !hideSamples || !item.is_sample);
  const clock = state.timezones.home.local_time.slice(0, 5);
  const hasSamples = state.recommendation?.is_sample || state.snoozed?.some((item) => item.is_sample)
    || state.triage.some((item) => item.is_sample) || (state.today_schedule ?? []).some((block) => block.is_sample);
  const laterBlocks = suggestion ? blocks : blocks.filter((block) => block !== next);
  const ritual = Number(clock.slice(0, 2)) >= 16 ? "shutdown" : "kickoff";
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const openSchedule = () => { setScheduleDate(state.today); go("schedule"); };
  const recommended = actions.find((item) => item.id === suggestion?.triage_id);
  const title = suggestion?.shortReply ? t("todayShortReplyTitle", { title: b(suggestion.title) })
    : suggestion ? b(suggestion.title) : next ? b(next.title)
    : t(scheduleReady ? "todayNoNext" : "todayScheduleUnavailable");
  const reason = suggestion?.shortReply ? t("todayShortReplyReason")
    : suggestion ? (suggestion.quickDecision ? t("todayQuickDecisionReason") : b(suggestion.reason))
    : next ? t(current ? "todayHappening" : "todayScheduled", {start:next.start, end:next.end})
    : t(scheduleReady ? "todayQuietReadout" : "todayScheduleNotLoaded");
  const nextAction = suggestion?.shortReply ? "todayOpenShortReply" : recommended ? recommended.new_due ? "todayCheck" : "todayExpandActions"
    : suggestion?.task_id || next?.kind === "focus" ? "startFocus" : next ? "todayOpenSchedule" : "todayBegin";
  const firstRequest = !state.messages.some((message) => message.sender === "user");
  const focusMinutes = state.focus_summary?.today_focus_min ?? 0;

  function startNext() {
    if (suggestion?.shortReply) {
      setReply(b(suggestion.title));
    } else if (recommended) {
      if (recommended.new_due) setSheet({ id:recommended.id, edit:true });
      else document.getElementById("today-item-" + recommended.id)?.focus();
    } else if (suggestion?.task_id) {
      setFocusTarget({ title:suggestion.title, taskId:suggestion.task_id, durationMin:suggestion.minutes });
    } else if (next?.kind === "focus") {
      setFocusTarget({ title:next.title, durationMin:focusBlockMinutes(next.start, next.end, clock), blockId:next.id, taskId:next.task_id });
    } else if (next) openSchedule();
    else openDock("router");
  }

  function rejectSuggestion() {
    if (!suggestion) return;
    const { key, kind } = todaySuggestionIdentity(suggestion, actions);
    const previous = rejected.day === state.today ? rejected : { day: state.today, items: [], counts: {} } satisfies TodayRejections;
    if (previous.items.includes(key)) return;
    const count = (previous.counts[kind] ?? 0) + 1;
    setRejected({ day: state.today, items: [...previous.items, key], counts: { ...previous.counts, [kind]: count } });
    toast(t(count >= TODAY_REJECTION_LIMIT ? "todaySimilarHidden" : "todaySuggestionHidden"));
  }

  async function draftReminder() {
    await seedChatInput(chatDraftKey(state.user.id), t("todayFirstReminderPrompt"));
    openDock("router");
  }
  const decide = async (id: number, action: "approve" | "snooze" | "dismiss", options?: { wake_at?: number; wake_on_focus?: boolean; new_due?: string; summary_only?: boolean }) => {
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
      <div className="today-heading-actions">
        <button type="button" className="btn sm" onClick={openQuickImport}><Plus size={14} strokeWidth={1.65} />{t("pwaQuickImportBtn")}</button>
        <button type="button" className="icon-btn" onClick={() => setPreferences(true)} aria-label={t("todayPreferences")} title={t("todayPreferences")}>
          <Settings2 size={17} strokeWidth={1.65} />
        </button>
      </div>
    </section>
    <section className="today-hero" data-quiet={!suggestion && !next || undefined} aria-labelledby="today-now">
      <div className="today-hero-main">
        {(suggestion || next) && <div className="today-kicker">{t("todayNow")}
          {suggestion && <small><Clock3 size={13} strokeWidth={1.65} aria-hidden="true" />{t("focusMinutes", { n: suggestion.minutes })}</small>}
        </div>}
        <h3 id="today-now">{title}</h3>
        <p>{reason}</p>
      </div>
      <div className="today-hero-actions">
        <button type="button" className="btn primary today-hero-action" onClick={startNext}>{t(nextAction)} <ArrowRight size={15} strokeWidth={1.65} /></button>
        {suggestion && <button type="button" className="today-text-link" onClick={rejectSuggestion}>{t("todaySkipSuggestion")}</button>}
        {suggestion && state.recommendation?.preference && !suggestion.quickDecision && <button type="button"
          className="today-text-link" onClick={async () => {
            await seedChatInput(chatDraftKey(state.user.id), budget ? t("assistantIgnorePreferenceWithBudget", {minutes:budget}) : t("assistantIgnorePreferenceOnce"));
            openDock("router");
          }}>{t("assistantIgnorePreferenceOnce")}</button>}
        {!suggestion && !next && firstRequest && <button type="button" className="today-text-link" onClick={() => void draftReminder()}>{t("todayFirstReminder")}</button>}
      </div>
    </section>
    <div className="today-focus-readout">
      <span><Clock3 size={14} strokeWidth={1.65} aria-hidden="true" />{t("todayFocus")} · {t("focusMinutes", { n: focusMinutes })}</span>
      {budget > 0 && <small>{t("todayBudgetApplied", { n: budget })}</small>}
      {nextAction !== "startFocus" && <button type="button" className="today-text-link"
        onClick={() => setFocusTarget({ durationMin: Number.isFinite(freeMinutes) && freeMinutes > 0 ? Math.min(25, freeMinutes) : 25 })}>
        {t("focusTimer")}
      </button>}
    </div>
    {!!actions.length && <section className="today-section"><div className="today-section-heading"><h3>{t("todayDecisions")}</h3></div>
      <div className="today-decisions">{(all ? actions : actions.slice(0,2)).map((i) => {
        const agent = agents[i.agent];
        const project = i.project_id && state.projects.find(p => p.id === i.project_id);
        return <article key={i.id} id={"today-item-" + i.id} tabIndex={-1} className="today-decision card" data-leaving={leaving[i.id] || undefined}>
      <div className="today-decision-head">{agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={30} ring={false} /> : <Monogram name={i.agent} size={30} />}<span>{agent?.name ?? i.agent}</span><span className="badge">{t(`kind_${i.kind}`)}</span></div>
        <h4>{b(i.title)}</h4>
        {i.kind === "duty_reminder" && !!i.task_id && <a className="today-task-source" href={`?task=${i.task_id}#work`}>
          {project && <span>{b(project.name)} · </span>}{t("stepKindTask")} #{i.task_id}
        </a>}
        {i.stale && <p className="today-missed">{t("todayStale")}</p>}
        {i.missed && <p className="today-missed">{t("todayMissed")} · {state.user.home_timezone}</p>}<ul>{i.bullets[locale].map((line) => <li key={line}>{line}</li>)}</ul>
        <div className="today-decision-actions">
          {i.stale ? <button type="button" className="btn sm" onClick={openSchedule}>{t("todayOpenSchedule")}</button> :
          <button type="button" className="btn sm today-review" disabled={!!leaving[i.id] || offline} onClick={() => i.new_due ? setSheet({id:i.id, edit:true}) : void decide(i.id, "approve")}>{i.new_due ? t("todayCheck") : i.kind === "personal_reminder" ? t("todayComplete") : i.kind === "friend_request" ? t("connAcceptBtn") : ["schedule_proposal", "meeting_proposal", "delegated_schedule"].includes(i.kind) ? t("approveSlot") : t("approve")}</button>}
          <button type="button" className="btn sm" disabled={!!leaving[i.id] || offline} onClick={() => void decide(i.id, "snooze")}>{t("todaySnoozeHour")}</button>
          {(i.snooze_count ?? 0) >= 2 && <button type="button" className="btn sm" disabled={!!leaving[i.id] || offline}
            onClick={() => void decide(i.id, "snooze", {summary_only:true})}>{t("assistantFollowupInTodayOnly")}</button>}
          <button type="button" className="btn ghost sm" disabled={!!leaving[i.id] || offline} onClick={() => setSheet({id:i.id,edit:false})}>{t("todayMoreTime")}</button>

          <button type="button" className="btn ghost sm" disabled={!!leaving[i.id] || offline} onClick={() => void decide(i.id, "dismiss")}>{t("dismiss")}</button></div>
      </article>; })}</div>
      {actions.length > 2 && <button type="button" className="today-text-link" aria-expanded={all} onClick={() => setAll(!all)}>{t(all ? "todayFewer" : "todayFurther", {n:actions.length-2})}</button>}
    </section>}
    {sheet && sheetItem && <DecisionSheet key={sheet.id} item={sheetItem} edit={sheet.edit} close={() => setSheet(null)} decide={(data) => decide(sheet.id, sheet.edit ? "approve" : "snooze", data)} />}
    <TodayFollowups />
    {!!laterBlocks.length && <section className="today-section"><div className="today-section-heading"><h3>{t("todayUpcoming")}</h3><button type="button" className="today-text-link" onClick={openSchedule}>{t("todayViewDay")} <ArrowRight size={14} strokeWidth={1.65} /></button></div>
      <div className="today-agenda">{laterBlocks.slice(0, 2).map((block) => <button type="button" key={block.id} className="today-agenda-row" onClick={openSchedule}><time>{block.start}</time><span>{b(block.title)}</span><small>{block.end}</small><ArrowRight size={14} strokeWidth={1.65} /></button>)}</div>
    </section>}
    {snoozed.length > 0 && <details className="today-fold"><summary>{t("todaySnoozed")} <span>{snoozed.length}</span></summary><div className="today-fold-content">{snoozed.map((item) => <div className="today-fold-row" key={item.id}><span>{b(item.title)} {item.wake_on_focus && <small>{t("todayAfterFocus")}</small>}
      {!item.wake_on_focus && item.wake_at == null && <small>{t("assistantFollowupInTodayOnly")}</small>}
      {item.wake_at != null && <small>{new Date(item.wake_at * 1000).toLocaleTimeString(locale === "zh" ? "zh-CN" : "en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: state.user.home_timezone })} · {state.user.home_timezone} · {t("todayOnlyHere")}</small>}</span><div className="row-gap wrap"><button className="btn sm" type="button" onClick={() => void run(() => api(`/api/triage/${item.id}/wake`, "POST"))}>{t("todayWake")}</button>{item.kind === "personal_reminder" && <button className="btn ghost sm" type="button" disabled={!!leaving[item.id]} onClick={() => void decide(item.id, "dismiss")}>{t("todayCancelReminder")}</button>}</div></div>)}</div></details>}
    {!!(briefs.length || state.focus_summary?.recent_sessions?.length) && <details className="today-fold"><summary>{t("todayActivity")}</summary><div className="today-fold-content">{briefs.map((i) => <div className="today-fold-row" key={i.id}><span>{b(i.title)}</span><button type="button" className="btn ghost sm" onClick={() => void decide(i.id, "dismiss")}>{t("archive")}</button></div>)}{(state.focus_summary?.recent_sessions ?? []).map((session) => <div className="today-fold-row" key={session.id}><span>{session.title}</span><small>{session.actual_min} {t("todayMinutes")}</small></div>)}</div></details>}
    {focusTarget && <FocusTimerModal target={focusTarget} onClose={() => setFocusTarget(null)} />}
    {reply && <TodayShortReply title={reply} close={() => setReply(undefined)} />}
    {!!pulses.length && <details className="today-fold"><summary>{t("pulse")}</summary><div className="today-fold-content"><p className="muted small">{t("pulseHint")}</p>{pulses.map((item) => <div className="today-fold-row" key={item.id}><div><strong>{b(item.title)}</strong><ul>{item.bullets[locale].map((line) => <li key={line}>{line}</li>)}</ul></div><span className="badge">×{item.repeat}</span></div>)}<div className="chips">{state.channels.map((c) => <span key={c.id} className="chip" data-on={c.enabled}>{c.label}</span>)}</div></div></details>}
    {preferences && <TodayPreferences close={() => setPreferences(false)} budget={budget} defaultBudget={budgetDefault}
      saveToday={(value) => setBudgetOverride({ day: state.today, value })}
      saveDefault={(value) => { setBudgetDefault(value); setBudgetOverride({ day: "", value: 0 }); }}
      resetSuggestions={rejected.day === state.today && rejected.items.length > 0 ? () => setRejected({ day: "", items: [], counts: {} }) : undefined}
      toggleSamples={hasSamples || hideSamples ? () => setHideSamples(!hideSamples) : undefined}
      ritual={ritual} openRitual={() => { setPreferences(false); openRitual(ritual); }} />}
  </div>;
}
