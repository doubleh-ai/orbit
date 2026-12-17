import { TodaySlotSheet, type SlotReceipt } from "./TodaySlotSheet";
import { TodayChatJobs } from "./ChatJobs";
import { assistantOf } from "../assistant";
import { useEffect, useRef, useState } from "react";
import { ArrowRight, Clock3, MoreHorizontal, Plus, Settings2 } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import { dateIn, formatIanaTz, longDate, zonedInstant } from "../time";
import { MeetingRequests, MeetingTimes } from "./MeetingStatus";
import type { TriageItem } from "../types";
import { chatDraftKey, seedChatInput } from "../chatDraft";
import { useUiState } from "../uiCache";
import { focusBlockMinutes, todayReadout, todaySuggestionIdentity, TODAY_REJECTION_LIMIT, type TodayRejections } from "../todayFocus";
import { CalendarCheck } from "./CalendarCheck";
import { FocusTimerModal, type FocusTarget } from "./FocusTimerModal";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import "../styles/today.css";
import { TodayFollowups, FollowActions, DecisionSheet, TodayPreferences, TodayShortReply } from "./TodayAssistant";

// Keep compact time + place labels together without changing the copied text.
function timedText(text: string) {
  return text.split(/(\d{4}-\d{2}-\d{2}|\d{1,2}:\d{2}(?:[ \t]*[–—-][ \t]*\d{1,2}:\d{2})?(?:[ \t]+[\p{L} .'-]{1,18}?(?:[ \t]*·|(?=[,，。()（）]|$)))?)/gu)
    .map((part, index) => index % 2 === 0 ? part : part[4] === "-"
      ? <time className="today-time-group" key={index} dateTime={part}>{part}</time>
      : <span className="today-time-group" key={index}>{part}</span>);
}

function canDefer(item: TriageItem) {
  return !item.stale || item.reschedulable;
}

export function TriageView() {
  const { state } = useApp();
  return <TodayPage key={state.user.id} />;
}

function TodayPage() {
  const { state, t, b, locale, skin, run, reload, openDock, openRitual, openQuickImport, toast, openScheduleDay, hideSamples, setHideSamples, offline } = useApp();
  const [focusTarget, setFocusTarget] = useState<FocusTarget | null>(null);
  const [leaving, setLeaving] = useState<Record<number, string>>({});
  const [all, setAll] = useState(false);
  const [privateActions, setPrivateActions] = useState<number>();
  const [preferences, setPreferences] = useState(false);
  const [reply, setReply] = useState<string>();
  const [slotId, setSlotId] = useState<number>();
  const [receipt, setReceipt] = useState<SlotReceipt & { zone: string }>();
  const receiptRef = useRef<HTMLButtonElement>(null);
  // A new slot can arrive before reload, or be outside the loaded calendar day.
  // Once observed in the schedule, follow edits and retire removed slots.
  const seenSlot = useRef<number>();
  const day = receipt?.date === state.today && state.today_schedule
    ? state.today_schedule : receipt?.date === state.schedule_date ? state.schedule : undefined;
  const liveSlot = receipt && day?.find(item => item.id === receipt.block_id && item.date === receipt.date
    && item.track === "human" && (item.kind === "meeting" || item.kind === "focus"));
  useEffect(() => {
    if (!receipt || offline) return;
    if (liveSlot) seenSlot.current = receipt.block_id;
    else if (seenSlot.current === receipt.block_id) setReceipt(undefined);
  }, [receipt, liveSlot, offline]);
  const savedSlot = !receipt || (liveSlot?.is_sample && hideSamples) ? undefined : (liveSlot
    ? { ...receipt, start: liveSlot.start, end: liveSlot.end, zone: state.user.home_timezone }
    : receipt);
  useEffect(() => {
    if (!receipt) return;
    const frame = requestAnimationFrame(() => {
      receiptRef.current?.focus({ preventScroll: true });
      receiptRef.current?.scrollIntoView({ block: "nearest" });
    });
    return () => cancelAnimationFrame(frame);
  }, [receipt]);
  const [sheet, setSheet] = useState<{ id: number; edit:boolean } | null>(null);
  const [budgetDefault, setBudgetDefault] = useUiState(state.user.id, "today.focusBudget", 0);
  const [budgetOverride, setBudgetOverride] = useUiState(state.user.id, "today.focusBudgetOverride", { day: "", value: 0 });
  const [rejected, setRejected] = useUiState<TodayRejections>(state.user.id, "today.rejectedSuggestions", { day: "", items: [], counts: {} });
  const budget = budgetOverride.day === state.today ? budgetOverride.value : budgetDefault;
  const visible = state.triage.filter((item) => !hideSamples || !item.is_sample);
  const actions = visible.filter((item) => item.tier === "action");
  const { suggestion, next, current, blocks, freeMinutes, scheduleReady } = todayReadout(state, actions, hideSamples, budget, rejected);
  const slotItem = actions.find((item) => item.id === slotId && item.reschedulable);
  useEffect(() => {
    if (slotId !== undefined && !slotItem) setSlotId(undefined);
  }, [slotId, slotItem]);
  const sheetItem = actions.find((item) => item.id === sheet?.id && (sheet.edit ? !item.stale && item.new_due : canDefer(item)));
  useEffect(() => {
    if (sheet && !sheetItem) setSheet(null);
  }, [sheet, sheetItem]);
  const score = (item: typeof actions[number]) => item.stale ? 9 : item.id === suggestion?.triage_id ? 0
    : item.missed ? 1 : item.kind === "personal_reminder" ? 2 : item.new_due ? 3 : 4;
  actions.sort((a, c) => score(a) - score(c));
  const briefs = visible.filter((item) => item.tier === "briefing");
  const pulses = visible.filter((item) => item.tier === "pulse");
  const snoozed = (state.snoozed ?? []).filter((item) => !hideSamples || !item.is_sample);
  const clock = state.timezones.home.local_time.slice(0, 5);
  const hasSamples = state.recommendation?.is_sample || state.snoozed?.some((item) => item.is_sample)
    || state.triage.some((item) => item.is_sample) || (state.today_schedule ?? []).some((block) => block.is_sample);
  const laterBlocks = blocks.filter(block => (suggestion || block !== next) && block.id !== savedSlot?.block_id);
  const ritual = Number(clock.slice(0, 2)) >= 16 ? "shutdown" : "kickoff";
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const openSchedule = () => openScheduleDay(state.today);
  const recommended = actions.find((item) => item.id === suggestion?.triage_id);
  // In the minimal layout the recommended decision itself is the lead card.
  // Keep the full action set for scoring, skip, counts and decision sheets.
  const minimal = skin === "minimal";
  const featured = minimal ? recommended : undefined;
  const remaining = featured ? actions.filter(item => item.id !== featured.id) : actions;
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const expanded = featured?.id === expandedId;
  const title = suggestion?.shortReply ? t("todayShortReplyTitle", { title: b(suggestion.title) })
    : suggestion ? b(suggestion.title) : next ? b(next.title)
    : t(scheduleReady ? "todayNoNext" : "todayScheduleUnavailable");
  const reason = suggestion?.shortReply ? t("todayShortReplyReason")
    : suggestion ? (suggestion.quickDecision ? t("todayQuickDecisionReason") : b(suggestion.reason))
    : next ? t(current ? "todayHappening" : "todayScheduled", {start:next.start, end:next.end})
    : t(scheduleReady ? "todayQuietReadout" : "todayScheduleNotLoaded");
  const nextAction = suggestion?.shortReply ? "todayOpenShortReply" : recommended?.conflict_block ? "todayOpenSchedule" : recommended ? recommended.new_due ? "todayCheck" : "todayExpandActions"
    : suggestion?.task_id || next?.kind === "focus" ? "startFocus" : next ? "todayOpenSchedule" : "todayBegin";
  const firstRequest = !state.messages.some((message) => message.sender === "user");
  const focusMinutes = state.focus_summary?.today_focus_min ?? 0;

  function toggleFeatured() {
    if (featured) setExpandedId(expanded ? null : featured.id);
  }

  function startNext() {
    if (suggestion?.shortReply) {
      setReply(b(suggestion.title));
    } else if (recommended) {
      if (recommended.conflict_block) openScheduleDay(recommended.conflict_block.date);
      else if (recommended.new_due) setSheet({ id:recommended.id, edit:true });
      else if (featured) toggleFeatured();
      else document.getElementById("today-item-" + recommended.id)?.focus();
    } else if (suggestion?.task_id) {
      setFocusTarget({ title:suggestion.title, taskId:suggestion.task_id, durationMin:suggestion.minutes });
    } else if (next?.kind === "focus") {
      setFocusTarget({ title:next.title, durationMin:focusBlockMinutes(next.start, next.end, clock), blockId:next.id, taskId:next.task_id });
    } else if (next) openScheduleDay(state.today, next.id);
    else openDock("router");
  }

  function rejectSuggestion() {
    if (!suggestion) return;
    const { key, kind } = todaySuggestionIdentity(suggestion, actions);
    const previous = rejected.day === state.today ? rejected : { day: state.today, items: [], counts: {} } satisfies TodayRejections;
    if (previous.items.includes(key)) return;
    const count = (previous.counts[kind] ?? 0) + 1;
    setExpandedId(null);
    setRejected({ day: state.today, items: [...previous.items, key], counts: { ...previous.counts, [kind]: count } });
    toast(t(count >= TODAY_REJECTION_LIMIT ? "todaySimilarHidden" : "todaySuggestionHidden"));
  }

  async function draftReminder() {
    await seedChatInput(chatDraftKey(state.user.id), t("todayFirstReminderPrompt"));
    openDock("router");
  }
  const decide = async (id: number, action: "approve" | "snooze" | "dismiss" | "wake", options?: { wake_at?: number; wake_on_focus?: boolean; new_due?: string; summary_only?: boolean; meeting_reply?: string; request_change?: boolean }) => {
    if (offline || leaving[id]) return false;
    setLeaving((prev) => ({ ...prev, [id]: action }));
    type Result = { status: string; trash_id?: number } & Partial<SlotReceipt>;
    const res = await run(async () => {
      const path = `/api/triage/${id}/`;
      const body = action === "wake" ? undefined : action === "snooze" && !options
        ? { action, snooze_minutes: 60 } : { action, ...options };
      try {
        return await api<Result>(path + (action === "wake" ? "wake" : "decide"), "POST", body);
      } catch (err) {
        if (!options?.meeting_reply) throw err;
        // The decision may have committed. Reconcile only the exact reply, never replay it.
        return api<Result>(path + "meeting-result", "POST", body).catch(() => { throw err; });
      }
    });
    if (!res && options?.meeting_reply) await reload();
    setLeaving((prev) => { const nextState = { ...prev }; delete nextState[id]; return nextState; });
    if (action === "dismiss" && res?.trash_id) toast(options?.request_change ? t("meetingChangeRequested") : options?.meeting_reply ? t("meetingDeclinedToast")
      : t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    if (res?.block_id && res.date && res.start && res.end) {
      setReceipt({ block_id: res.block_id, date: res.date, start: res.start, end: res.end, zone: state.user.home_timezone });
    }
    return !!res;
  };
  function wakeLabel(seconds: number) {
    const tz = state.user.home_timezone;
    const ms = seconds * 1000;
    const label = new Date(ms).toLocaleString(locale === "zh" ? "zh-CN" : "en-US", {
      year: dateIn(ms, tz).slice(0, 4) === state.today.slice(0, 4) ? undefined : "numeric",
      month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: tz,
    });
    return <small>
      <time className="today-time-group" dateTime={new Date(ms).toISOString()}>{label}</time>{" · "}
      <span className="today-time-group" title={tz}>{formatIanaTz(tz, locale, ms)}</span>{" · "}
      <span className="today-time-group">{t("todayOnlyHere")}</span>
    </small>;
  }
  function decisionDetails(i: typeof actions[number]) {
    const project = state.projects.find(p => p.id === i.project_id);
    const follow = i.kind === "followup" ? state.followups?.find(row => row.notice_id === i.id) : undefined;
    const compact = i.meeting_reply;
    const showPrivate = !compact || privateActions === i.id;
    const sameReview = featured?.id === i.id && nextAction === "todayCheck";
    const staleMeeting = i.stale && (i.kind === "meeting_proposal" || i.kind === "delegated_schedule");
    const reasonKey = i.slot_reason ? "todaySlotReason_" + i.slot_reason : i.kind === "milestone_approval" ? "todayStaleMilestone" : "todayStale";
    const linkedTask = i.task_id && state.tasks.find(task => task.id === i.task_id);
    const notes = i.bullets[locale].length ? <ul>{i.bullets[locale].map((line, index) => <li key={index}>{timedText(line)}</li>)}</ul> : null;
    return <>
        {i.kind === "duty_reminder" && !!i.task_id && <a className="today-task-source" href={`?task=${i.task_id}#work`}>
          {project && <span>{b(project.name)} · </span>}{t("stepKindTask")} #{i.task_id}
        </a>}
        {i.check_day ? <CalendarCheck day={i.check_day} /> : i.stale && <p className="today-missed">{t(reasonKey)}{staleMeeting && !compact && " " + t("todayStaleMeeting")}</p>}
        {i.missed && <p className="today-missed">{t("todayMissed")} · <span className="today-time-group">{formatIanaTz(state.user.home_timezone, locale)}</span></p>}
        {compact ? <MeetingTimes proposal={compact} /> : i.stale && notes ? <details className="today-old-plan">
          <summary>{t("todayOldPlan")}</summary>{notes}
        </details> : notes}
        {follow?.note && <p className="follow-note">{follow.note}</p>}
        {i.meeting_reply && <small className="muted meeting-reply-note">{t(i.stale ? "meetingChangeNote" : "meetingReplyNote", { name: i.meeting_reply.username })}</small>}
        <div className="today-decision-actions" data-meeting={!!compact || undefined}>
          {i.conflict_block ? <button type="button" className="btn sm today-review today-conflict"
            onClick={() => openScheduleDay(i.conflict_block!.date)}>{t("todayReviewConflict", i.conflict_block)}</button>
            : i.scheduled_block ? <button type="button" className="btn sm today-review"
            onClick={() => openScheduleDay(i.scheduled_block!.date, i.scheduled_block!.id)}>{t("todaySlotCheck")}</button>
            : i.stale && !i.reschedulable && !!linkedTask && project?.domain === "work" ?
            <a className="btn sm" href={`?task=${linkedTask.id}#work`}>{t("todaySlotTask")}</a>
            : sameReview || i.stale ? null :
          <button type="button" className="btn sm today-review" disabled={!!leaving[i.id] || offline} onClick={() => i.new_due ? setSheet({id:i.id, edit:true}) : void decide(i.id, "approve", { meeting_reply: i.meeting_reply?.ref })}>{i.meeting_reply ? t("meetingAccept") : i.new_due ? t("todayCheck") : i.kind === "personal_reminder" ? t("todayComplete") : i.kind === "followup" ? t("todayFollowComplete") : i.kind === "friend_request" ? t("connAcceptBtn") : ["schedule_proposal", "meeting_proposal", "delegated_schedule"].includes(i.kind) ? t("approveSlot") : t("approve")}</button>}
          {compact && i.stale && <button type="button" className="btn sm meeting-change today-review"
            disabled={!!leaving[i.id] || offline} onClick={() => void decide(i.id, "dismiss", {
              meeting_reply: compact.ref, request_change: true,
            })}>{t("meetingRequestChange")}</button>}
          {i.meeting_reply && <button type="button" className="btn sm meeting-decline" disabled={!!leaving[i.id] || offline}
            onClick={() => void decide(i.id, "dismiss", { meeting_reply: i.meeting_reply!.ref })}>{t("meetingDecline")}</button>}
          {i.reschedulable && <button type="button" className={"btn sm today-reschedule" + (i.stale ? " today-review" : "")}
            disabled={!!leaving[i.id] || offline} onClick={() => setSlotId(i.id)}>{t(i.stale ? "todaySlotAction" : "todaySlotChange")}</button>}
          {compact && <button className="btn sm ghost meeting-options" type="button"
            aria-label={t("meetingPrivate")} title={t("meetingPrivate")} aria-expanded={showPrivate}
            onClick={() => setPrivateActions(showPrivate ? undefined : i.id)}><MoreHorizontal size={18} /></button>}
          {showPrivate && canDefer(i) && <>
            <button type="button" className="btn sm" disabled={!!leaving[i.id] || offline} onClick={() => void decide(i.id, "snooze")}>{t("todaySnoozeHour")}</button>
            {(i.snooze_count ?? 0) >= 2 && <button type="button" className="btn sm" disabled={!!leaving[i.id] || offline}
              onClick={() => void decide(i.id, "snooze", {summary_only:true})}>{t("assistantFollowupInTodayOnly")}</button>}
            <button type="button" className="btn ghost sm" disabled={!!leaving[i.id] || offline} onClick={() => setSheet({id:i.id,edit:false})}>{t("todayMoreTime")}</button>
          </>}
          {follow && <FollowActions row={follow} key={follow.id + "-" + follow.version + state.user.home_timezone} editOnly />}
          {showPrivate && <button type="button" className="btn ghost sm" disabled={!!leaving[i.id] || offline} onClick={() => void decide(i.id, "dismiss")}>{t("dismiss")}</button>}</div>
    </>;
  }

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
    <TodayChatJobs />
    <section className="today-hero" data-featured={featured?.id} data-quiet={!suggestion && !next || undefined} aria-labelledby="today-now">
      <div className="today-hero-main">
        {(suggestion || next) && <div className="today-kicker">{t("todayNow")}
          {suggestion && <small><Clock3 size={13} strokeWidth={1.65} aria-hidden="true" />{t("focusMinutes", { n: suggestion.minutes })}</small>}
          {featured && <small className="today-feature-kind">{t(`kind_${featured.kind}`)}</small>}
        </div>}
        <h3 id="today-now">{timedText(title)}</h3>
        <p>{timedText(reason)}</p>
      </div>
      <div className="today-hero-actions">
        <button type="button" className="btn primary today-hero-action" onClick={startNext}
          aria-expanded={featured && nextAction === "todayExpandActions" ? expanded : undefined}
          aria-controls={featured && nextAction === "todayExpandActions" ? "today-feature-details" : undefined}>{t(nextAction === "startFocus" && state.focus_timer?.active ? "focusTimer" : nextAction)} <ArrowRight size={15} strokeWidth={1.65} /></button>
        {suggestion && <button type="button" className="today-text-link" onClick={rejectSuggestion}>{t("todaySkipSuggestion")}</button>}
        {suggestion && state.recommendation?.preference && !suggestion.quickDecision && <button type="button"
          className="today-text-link" onClick={async () => {
            await seedChatInput(chatDraftKey(state.user.id), budget ? t("assistantIgnorePreferenceWithBudget", {minutes:budget}) : t("assistantIgnorePreferenceOnce"));
            openDock("router");
          }}>{t("assistantIgnorePreferenceOnce")}</button>}
        {!suggestion && !next && firstRequest && <button type="button" className="today-text-link" onClick={() => void draftReminder()}>{t("todayFirstReminder")}</button>}
        {featured && nextAction !== "todayExpandActions" && <button type="button" className="icon-btn today-feature-toggle"
          aria-label={t("todayDecisionOptions")} title={t("todayDecisionOptions")} aria-expanded={expanded}
          aria-controls="today-feature-details" onClick={toggleFeatured}><MoreHorizontal size={18} strokeWidth={1.65} /></button>}
      </div>
      {featured && <div className="today-feature-details" id="today-feature-details" key={featured.id} hidden={!expanded}>
        {decisionDetails(featured)}
      </div>}
    </section>
    <div className="today-focus-readout">
      <span><Clock3 size={14} strokeWidth={1.65} aria-hidden="true" />{t("todayFocus")} · {t("focusMinutes", { n: focusMinutes })}</span>
      {budget > 0 && <small>{t("todayBudgetApplied", { n: budget })}</small>}
      {nextAction !== "startFocus" && <button type="button" className="today-text-link"
        onClick={() => setFocusTarget({ durationMin: Number.isFinite(freeMinutes) && freeMinutes > 0 ? Math.min(25, freeMinutes) : 25 })}>
        {t("focusTimer")}
      </button>}
    </div>
    {savedSlot && <button type="button" ref={receiptRef} className="today-slot-receipt"
      data-block-id={savedSlot.block_id} data-date={savedSlot.date}
      onClick={() => openScheduleDay(savedSlot.date, savedSlot.block_id)}>
      <span>
        <span className="today-slot-ready">{t("todaySlotReady")}</span>
        {liveSlot && <strong className="today-slot-title">{b(liveSlot.title)}</strong>}
        <span className="today-slot-when tnum">
          <span>{timedText(t("todaySlotAt", {date: longDate(savedSlot.date, locale), start: savedSlot.start, end: savedSlot.end}))}</span>
          <span className="today-slot-zone" data-zone={savedSlot.zone}>
            {formatIanaTz(savedSlot.zone, locale, zonedInstant(savedSlot.date, savedSlot.start, savedSlot.zone))}
          </span>
        </span>
      </span>
      <span>{t("todaySlotCheck")} <ArrowRight size={14} aria-hidden="true" /></span>
    </button>}
    <MeetingRequests />
    {!!remaining.length && <section className="today-section"><div className="today-section-heading">
      <h3>{t(featured ? "todayOtherDecisions" : "todayDecisions")}</h3>
      {minimal && <span className="today-count tnum">{remaining.length}</span>}
    </div>
      <div className="today-decisions">{(all ? remaining : remaining.slice(0,2)).map((i) => {
        const agent = assistantOf(state.agents);
        return <article key={i.id} id={"today-item-" + i.id} tabIndex={-1} className="today-decision card" data-leaving={leaving[i.id] || undefined}>
      <div className="today-decision-head">{agent ? <MascotAvatar url={agent.avatar_url} animal={agent.animal_id} name={agent.name} size={30} ring={false} /> : <Monogram name={i.agent} size={30} />}<span>{agent?.name ?? i.agent}</span><span className="badge">{t(`kind_${i.kind}`)}</span></div>
        <h4>{i.meeting_reply ? i.meeting_reply.title : timedText(b(i.title))}</h4>
        {decisionDetails(i)}
      </article>; })}</div>
      {remaining.length > 2 && <button type="button" className="today-text-link" aria-expanded={all} onClick={() => setAll(!all)}>{t(all ? "todayFewer" : "todayFurther", {n:remaining.length-2})}</button>}
    </section>}
    {slotItem && <TodaySlotSheet key={slotItem.id} item={slotItem} close={() => setSlotId(undefined)}
      saved={(block) => { setSlotId(undefined); setReceipt({ ...block, zone: state.user.home_timezone }); }} />}
    {sheet && sheetItem && <DecisionSheet key={sheet.id} item={sheetItem} edit={sheet.edit} close={() => setSheet(null)} decide={(data) => decide(sheet.id, sheet.edit ? "approve" : "snooze", data)} />}
    <TodayFollowups inbox={actions} />
    {!!laterBlocks.length && <section className="today-section"><div className="today-section-heading"><h3>{t("todayUpcoming")}</h3><button type="button" className="today-text-link" onClick={openSchedule}>{t("todayViewDay")} <ArrowRight size={14} strokeWidth={1.65} /></button></div>
      <div className="today-agenda">{laterBlocks.slice(0, 2).map((block) => <button type="button" key={block.id} className="today-agenda-row" onClick={() => openScheduleDay(state.today, block.id)}><time>{block.start}</time><span>{b(block.title)}</span><small>{block.end}</small><ArrowRight size={14} strokeWidth={1.65} /></button>)}</div>
    </section>}
    {snoozed.length > 0 && <details className="today-fold">
      <summary>{t("todaySnoozed")} <span>{snoozed.length}</span></summary>
      <div className="today-fold-content">{snoozed.map((item) => <div className="today-fold-row" key={item.id}>
        <span>{timedText(b(item.title))}
          {item.wake_on_focus ? <small>{t("todayAfterFocus")}</small> : item.wake_at != null
            ? wakeLabel(item.wake_at) : <small>{t("assistantFollowupInTodayOnly")}</small>}
        </span>
        <div className="today-fold-controls">
          <button className="btn sm" type="button" disabled={!!leaving[item.id] || offline} onClick={() => void decide(item.id, "wake")}>{t("todayWake")}</button>
          {item.kind === "personal_reminder" && <button className="btn ghost sm" type="button" disabled={!!leaving[item.id] || offline}
            onClick={() => void decide(item.id, "dismiss")}>{t("todayCancelReminder")}</button>}
        </div>
      </div>)}</div>
    </details>}
    {!!(briefs.length || state.focus_summary?.recent_sessions?.length) && <details className="today-fold">
      <summary>{t("todayActivity")}</summary>
      <div className="today-fold-content">{briefs.map((i) => <div className="today-fold-row" key={i.id}>
        <div>{timedText(b(i.title))}
          {i.kind === "notification_digest" && i.bullets[locale].map((line, index) =>
            <small key={index}>{timedText(line)}</small>)}
        </div>
        <button type="button" className="btn ghost sm" disabled={!!leaving[i.id] || offline} onClick={() => void decide(i.id, "dismiss")}>{t("archive")}</button>
      </div>)}
      {(state.focus_summary?.recent_sessions ?? []).map((session) => <div className="today-fold-row" key={session.id}>
        <span>{timedText(session.title)}</span><small>{session.actual_min} {t("todayMinutes")}</small>
      </div>)}</div>
    </details>}
    {focusTarget && <FocusTimerModal target={focusTarget} onClose={() => setFocusTarget(null)} />}
    {reply && <TodayShortReply title={reply} close={() => setReply(undefined)} />}
    {!!pulses.length && <details className="today-fold"><summary>{t("pulse")}</summary><div className="today-fold-content"><p className="muted small">{t("pulseHint")}</p>{pulses.map((item) => <div className="today-fold-row" key={item.id}><div><strong>{timedText(b(item.title))}</strong><ul>{item.bullets[locale].map((line) => <li key={line}>{timedText(line)}</li>)}</ul></div><span className="badge">×{item.repeat}</span></div>)}<div className="chips">{state.channels.map((c) => <span key={c.id} className="chip" data-on={c.enabled}>{c.label}</span>)}</div></div></details>}
    {preferences && <TodayPreferences close={() => setPreferences(false)} budget={budget} defaultBudget={budgetDefault}
      saveToday={(value) => setBudgetOverride({ day: state.today, value })}
      saveDefault={(value) => { setBudgetDefault(value); setBudgetOverride({ day: "", value: 0 }); }}
      resetSuggestions={rejected.day === state.today && rejected.items.length > 0 ? () => setRejected({ day: "", items: [], counts: {} }) : undefined}
      toggleSamples={hasSamples || hideSamples ? () => setHideSamples(!hideSamples) : undefined}
      ritual={ritual} openRitual={() => { setPreferences(false); openRitual(ritual); }} />}
  </div>;
}
