import type { OrbitState, TriageItem } from "./types";

const QUICK_DECISIONS = new Set(["milestone_approval", "delegation_proposal", "friend_request"]);
export const TODAY_BUDGETS = [0, 5, 8, 12, 15, 20, 25, 45, 60] as const;
export const TODAY_REJECTION_LIMIT = 2;

export type TodaySuggestion = NonNullable<OrbitState["recommendation"]> & { quickDecision?: boolean; shortReply?: boolean };
export type TodayRejections = { day: string; items: string[]; counts: Record<string, number> };

export function todaySuggestionIdentity(item: TodaySuggestion, actions: TriageItem[]) {
  const decision = actions.find((action) => action.id === item.triage_id);
  return {
    key: item.triage_id !== undefined ? "decision:" + item.triage_id
      : item.task_id !== undefined ? "task:" + item.task_id : "suggestion:" + item.title.en,
    kind: decision ? "decision:" + decision.kind : "task",
  };
}

function minute(clock: string) {
  const [hours, minutes] = clock.split(":").map(Number);
  return hours * 60 + minutes;
}

export function todayReadout(state: OrbitState, actions: TriageItem[], hideSamples: boolean, budget: number, rejected: TodayRejections) {
  const clock = state.timezones.home.local_time.slice(0, 5);
  const schedule = state.today_schedule ?? (state.schedule_date === state.today ? state.schedule : undefined);
  const blocks = (schedule ?? []).filter((block) => (!hideSamples || !block.is_sample) && block.track === "human" && block.end > clock)
    .sort((a, b) => a.start.localeCompare(b.start));
  const next = blocks[0];
  const current = !!next && next.start <= clock;
  const freeMinutes = Math.min(budget || Infinity, next ? Math.max(0, minute(next.start) - minute(clock)) : Infinity);
  function fits(candidate: TodaySuggestion) {
    const { key, kind } = todaySuggestionIdentity(candidate, actions);
    const hidden = rejected.day === state.today && (rejected.items.includes(key) || rejected.counts[kind] >= TODAY_REJECTION_LIMIT);
    return !hidden && candidate.minutes > 0 && candidate.minutes <= freeMinutes && !(hideSamples && candidate.is_sample);
  }

  const candidate: TodaySuggestion | null | undefined = state.recommendation;
  const valid = candidate && (!candidate.triage_id || actions.some((item) => item.id === candidate.triage_id && !item.stale));
  let suggestion: TodaySuggestion | undefined;
  if (!current && valid && candidate) {
    if (fits(candidate)) suggestion = candidate;
    else if (candidate.triage_id && candidate.minutes > freeMinutes) {
      const reply = { ...candidate, minutes: 2, shortReply: true };
      if (fits(reply)) suggestion = reply;
    }
    // A server suggestion confirms the account has a usable window. Fall back
    // to a visible decision so an unrelated task does not fill rejected time.
    if (!suggestion && freeMinutes >= 2) {
      for (const item of actions) {
        if (item.stale || !QUICK_DECISIONS.has(item.kind) || item.id === candidate.triage_id) continue;
        const fallback: TodaySuggestion = {
          triage_id: item.id, title: item.title, reason: { zh: "", en: "" }, minutes: 2, is_sample: item.is_sample, quickDecision: true,
        };
        if (fits(fallback)) { suggestion = fallback; break; }
      }
    }
  }
  return { blocks, next, current, freeMinutes, scheduleReady: !!schedule, suggestion };
}

export function focusBlockMinutes(start: string, end: string, clock: string) {
  return Math.max(1, minute(end) - Math.max(minute(clock), minute(start)));
}
