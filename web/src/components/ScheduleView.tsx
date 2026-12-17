import { chatDraftKey, seedChatInput } from "../chatDraft";
import { CalendarCheck } from "./CalendarCheck";
import { useTimebox } from "../timebox";
import { TimeboxReview } from "./TimeboxReview";
import { assistantForSource } from "../assistant";
import { ScheduleDateControl } from "./ScheduleDateControl";
import { CabinSectionNav } from "./CabinSectionNav";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowUpRight, CalendarSync, Play, ShieldCheck, SlidersHorizontal, Timer, TrainFront, Trash2, Users } from "lucide-react";
import { api, ApiError } from "../api";
import { workspaceSnapshotTime } from "../offlineVault";
import { useAgentPage, useApp, type Ctx } from "../ctx";
import { clockIn, convert, dateIn, localizeTzHint, toMinutes, tzCity } from "../time";
import type { AppState, Bi, Block, Overlap, PeerScheduleTarget, ScheduleMonth, ScheduleWeek } from "../types";
import { Empty, Modal, Seg, Select, TzDot } from "../ui";
import { fmtTaskEstimate, useUiState } from "../uiCache";
import { DelegationAccessDrawer, PeerSchedulesDrawer } from "./DelegationDrawers";
import { FocusTimerModal, type FocusTarget } from "./FocusTimerModal";
import { MascotAvatar } from "./MascotAvatar";
import { ClockIcon, CopyIcon, ExternalIcon, GlobeIcon, PlusIcon, RefreshIcon, TripIcon } from "./Icons";
import "../styles/week-focus.css";
import "./CalendarControls.css";

type ReflowChange = { id: number; title: Bi; old_start: string; old_end: string; new_start: string; new_end: string };
type ReflowPlan = {
  date: string; timezone: string; version: string; changes: ReflowChange[];
  remaining: { id: number; title: Bi; start: string; end: string; suggestion?: TimeRange; reason: "unchecked" | "choose" | "no_slot" | "unavailable" | "worked" }[];
};
type ReflowReview = { date: string; plan?: ReflowPlan; updated?: boolean; failed?: boolean };
type TimeRange = { start: string; end: string };
type Move = TimeRange & { id: number; date: string; timezone: string };

// A relative gesture gets one absolute destination. Never repeat it against
// an updated block after losing the server's response.
async function saveMove(uid: number, move: Move, guard: { block: Block; historical: boolean } | { plan: ReflowPlan }) {
  const { id, date, timezone, start, end } = move;
  const block = "block" in guard ? guard.block : null;
  const query = block ? `?expected_version=${block.edit_version}` : "";
  const check = "plan" in guard ? { reflow_version: guard.plan.version }
    : !guard.historical && guard.block.kind === "focus"
      ? { previous_slot: { date, timezone, start: guard.block.start, end: guard.block.end } }
      : {};
  try {
    const saved = await api<TimeRange & { date: string }>(`/api/schedule/blocks/${id}${query}`, "PATCH",
      { date, start, end, ...check });
    if (saved.date === date && saved.start === start && saved.end === end) return;
  } catch (error) {
    if (error instanceof ApiError && error.status >= 400 && error.status < 500) throw error;
  }
  const latest = await api<AppState>(`/api/state?schedule_date=${date}`);
  if (workspaceSnapshotTime(latest) !== undefined || latest.user.id !== uid || latest.schedule_date !== date ||
      latest.timezones.home.tz !== timezone) throw new Error("Unable to verify calendar");
  if (!latest.schedule.some(b => b.id === id && b.start === start && b.end === end)) {
    throw new ApiError(409, "changed");
  }
}

const FIRST = 7;
const LAST = 23;
const HOUR_PX = 52;
const MIN_BLOCK_PX = 24;

type Translate = Ctx["t"];

function dayShift(delta: number, t: Translate): string {
  if (!delta) return "";
  if (Math.abs(delta) === 1) return t(delta > 0 ? "scheduleTomorrow" : "scheduleYesterday");
  return t("scheduleDayShift", { n: delta > 0 ? "+" + delta : delta });
}

function duration(minutes: number, t: Translate) {
  const h = Math.floor(minutes / 60), m = minutes % 60;
  return [h && t("scheduleHours", { n: h }), m && t("scheduleMinutes", { n: m })].filter(Boolean).join(" ");
}

// Preserve the city/airport names in Chinese. If space is limited in English,
// use the airport pair only when the booking itself supplies both codes.
function compactRoute(title: string) {
  const pair = title.match(/^([^→]+?)\s+([A-Z]{3})\s*→\s*([^→]+?)\s+([A-Z]{3})$/u);
  if (!pair) return title;
  const [, origin, from, destination, to] = pair;
  if (/[\u3400-\u9fff]/u.test(origin + destination)) return origin + " → " + destination;
  const prefix = origin.includes(" · ") ? origin.slice(0, origin.indexOf(" · ") + 3) : "";
  return prefix + from + " → " + to;
}

// A transit uses the two local clocks from the booking. The grid uses the calendar owner's zone.
function routeTimes(block: Block, t: Translate) {
  if (!block.transit) return null;
  const { departure, arrival } = block.transit;
  const day = block.date || departure.slice(0, 10);
  const clock = (iso: string) => {
    const date = iso.slice(0, 10);
    return (date === day ? "" : date.slice(5) + " ") + iso.slice(11, 16);
  };
  const from = clock(departure);
  const to = arrival ? clock(arrival) : t("schedulePending");
  const range = from + " → " + to;
  const notes = [];
  if (arrival) {
    const elapsed = (Date.parse(arrival) - Date.parse(departure)) / 60000;
    const wall = (iso: string) => Date.parse(iso.slice(0, 16) + "Z");
    const delta = (wall(arrival) - wall(departure)) / 60000 - elapsed;
    notes.push(duration(elapsed, t));
    if (delta) notes.push(t(delta > 0 ? "scheduleAhead" : "scheduleBehind", { delta: duration(Math.abs(delta), t) }));
  }
  return { from, to, range, note: notes.join(" · "), label: range + " · " + t("localTimes") };
}

function TripBlockIcon({ block, size }: { block: Block; size: number }) {
  return block.transport_mode === "rail" ? <TrainFront size={size} strokeWidth={1.65} /> : <TripIcon size={size} />;
}

function RouteClock({ times }: { times: NonNullable<ReturnType<typeof routeTimes>> }) {
  const { t } = useApp();
  return <span className="route-clock tnum">
    <span><b>{times.from}</b><span>{t("scheduleDepart")}</span></span>
    <span aria-hidden="true">→</span>
    <span><b>{times.to}</b><span>{t("scheduleArrive")}</span></span>
  </span>;
}

function RouteDetails({ block }: { block: Block }) {
  const { t, locale, state } = useApp();
  const times = routeTimes(block, t);
  const home = state.timezones.home;
  if (!times || !block.transit) return null;
  const { departure, arrival } = block.transit;
  const inCalendar = (iso: string) => {
    const ms = Date.parse(iso);
    return dateIn(ms, home.tz) + " " + clockIn(ms, home.tz);
  };
  return <div className="route-details">
    <RouteClock times={times} />
    {times.note && <strong>{times.note}</strong>}
    <div className="small muted tnum">{t("scheduleClock", { city: tzCity(home, locale) })}<br />
      {inCalendar(departure)}{arrival && " → " + inCalendar(arrival)}</div>
  </div>;
}

// Adjacent events can reuse a lane. All overlapping events in a group share its widest lane count.
function dayLanes(blocks: Block[]) {
  const ends: number[] = [];
  const layout: { block: Block; lane: number; lanes: number }[] = [];
  let groupStart = 0;
  for (const block of blocks.slice().sort((a, b) => a.start.localeCompare(b.start))) {
    const start = toMinutes(block.start);
    if (ends.every((end) => end <= start)) {
      ends.length = 0;
      groupStart = layout.length;
    }
    let lane = ends.findIndex((end) => end <= start);
    if (lane < 0) {
      lane = ends.length;
      for (let i = groupStart; i < layout.length; i++) layout[i].lanes = lane + 1;
    }
    ends[lane] = Math.max(toMinutes(block.end), start + MIN_BLOCK_PX * 60 / HOUR_PX);
    layout.push({ block, lane, lanes: ends.length });
  }
  return layout;
}
const fmtMin = (m: number) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;

function shiftDate(iso: string, delta: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
}

function mondayOf(iso: string): string {
  const weekday = new Date(`${iso}T00:00:00Z`).getUTCDay();
  return shiftDate(iso, -((weekday + 6) % 7));
}

function shiftMonth(ym: string, delta: number): string {
  const [y, m] = ym.split("-").map(Number);
  const d = new Date(Date.UTC(y, m - 1 + delta, 1));
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}`;
}

// A cache can outlive the process-local revision counter. A stale range cannot
// be safely redacted row by row: totals and banners also describe the old trip.
function matchesTripAccess(range: ScheduleWeek | ScheduleMonth, state: AppState) {
  const trips = new Set(state.projects.filter(p => p.domain === "trip").map(p => p.id));
  const items = new Map(state.trip_items.map(i => [i.id, i]));
  const username = state.user.username.toLowerCase();
  return range.days.every(day => (!day.trip || trips.has(day.trip.trip_id)) && day.blocks.every(block => {
    if (block.kind !== "trip") return true;
    const item = block.trip_item_id && items.get(block.trip_item_id);
    if (!item || !trips.has(item.project_id) || item.project_id !== block.trip_id) return false;
    if (item.travelers?.length && !item.travelers.some(name => name.trim().replace(/^@+/, "").toLowerCase() === username)) return false;
    if (!block.transit) return true;
    return item.kind === "transit" && item.transport_mode === block.transport_mode
      && item.badge.trim() === block.badge && block.transit.departure.startsWith(`${item.date}T${item.start}`)
      && (!block.transit.arrival || block.transit.arrival.startsWith(`${shiftDate(item.date, item.day_offset)}T${item.end}`));
  }));
}

// Range reads can lag behind a workspace update. Never keep interactive rows
// from a previous revision while reloading (e.g. after a trip access change).
function useCalendarRange<T extends ScheduleWeek | ScheduleMonth>(path: string, state: AppState) {
  const { revision } = state;
  const { reload } = useApp();
  const [result, setResult] = useState<{ path: string; revision: number; data: T & { revision: number } | null }>();
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const deadline = window.setTimeout(() => controller.abort(), 15_000);
    void api<T & { revision: number }>(path, "GET", undefined, undefined, controller.signal)
      .then((data) => {
        if (active) setResult({ path, revision, data: controller.signal.aborted ? null : data });
      })
      .catch(() => { if (active) setResult({ path, revision, data: null }); })
      .finally(() => window.clearTimeout(deadline));
    return () => {
      active = false;
      window.clearTimeout(deadline);
      controller.abort();
    };
  }, [path, revision, attempt]);
  const data = useMemo(() => {
    if (result?.path !== path || result.revision !== revision) return null;
    const range = result.data;
    if (!range || !Number.isFinite(range.revision) || range.revision !== revision || !matchesTripAccess(range, state)) {
      return { failed: true };
    }
    return range;
  }, [result, path, revision, state]);
  return {
    data,
    retry: async () => {
      setResult(undefined);
      if (result?.data && result.data.revision !== revision) await reload();
      setAttempt((n) => n + 1);
    },
  };
}

function MonthMatrix({ month, pickedDate, setPickedDate, showDuty, onDay, onBlock, onTrip }: {
  pickedDate: string;
  setPickedDate: (date: string) => void;
  showDuty: boolean;
  month: string;
  onDay: (date: string) => void;
  onBlock: (block: Block) => void;
  onTrip: (tripId?: number, itemId?: number) => void;
}) {
  const { state, locale, t, b } = useApp();
  const { today } = state;
  const { data, retry } = useCalendarRange<ScheduleMonth>(`/api/schedule/month?month=${encodeURIComponent(month)}`, state);
  const days = data && !("failed" in data) ? data.days.map((day) => showDuty ? day :
    { ...day, blocks: day.blocks.filter((block) => block.track === "human") }) : [];
  const selDay = days.find((d) => d.date === pickedDate) ?? days.find((d) => d.date === today)
    ?? days.find((d) => d.in_month) ?? days[0];
  if (!data) return <section className="card pad" role="status">{t("monthLoading")}</section>;
  if ("failed" in data) {
    return (
      <section className="card pad row-gap wrap" role="status">
        <span>{t("monthLoadFailed")}</span>
        <button type="button" className="btn sm" onClick={retry}>{t("weekRetry")}</button>
      </section>
    );
  }
  const weekdayShortFmt = new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" });
  const weekdayNarrowFmt = new Intl.DateTimeFormat(locale, { weekday: "narrow", timeZone: "UTC" });
  const weekdayHeaders = Array.from({ length: 7 }, (_, idx) => {
    const d = new Date(Date.UTC(2026, 0, 5 + idx)); // 2026-01-05 is Monday
    return { full: weekdayShortFmt.format(d), narrow: weekdayNarrowFmt.format(d) };
  });
  const fullDayFmt = new Intl.DateTimeFormat(locale, { month: "short", day: "numeric", weekday: "short", timeZone: "UTC" });

  function handleDaySelect(date: string) {
    if (window.innerWidth <= 560) {
      if (pickedDate === date) onDay(date);
      else setPickedDate(date);
    } else {
      onDay(date);
    }
  }

  return (
    <section className="month-wrap" aria-label={t("scheduleMonth")}>
      <div className="month-weekdays" aria-hidden="true">
        {weekdayHeaders.map((w, idx) => (
          <span key={idx}>
            <b className="mw-full">{w.full}</b>
            <b className="mw-short">{w.narrow}</b>
          </span>
        ))}
      </div>
      <div className="month-grid">
        {days.map((day) => {
          const dt = new Date(`${day.date}T00:00:00Z`);
          const dayNum = dt.getUTCDate();
          const dayLabel = dayNum === 1 ? `${dt.getUTCMonth() + 1}/${dayNum}` : String(dayNum);
          const visible = day.blocks.slice(0, 3);
          const extra = day.blocks.length - visible.length;
          const isPicked = selDay?.date === day.date;
          return (
            <article
              key={day.date}
              className="card month-cell"
              data-today={day.date === today}
              data-outside={!day.in_month}
              data-picked={isPicked || undefined}
              data-has-trip={Boolean(day.trip) || undefined}
              onClick={() => { if (window.innerWidth <= 560) handleDaySelect(day.date); }}
            >
              <header className="month-cell-head">
                <button
                  type="button"
                  className="month-day-num tnum"
                  onClick={(e) => {
                    e.stopPropagation();
                    handleDaySelect(day.date);
                  }}
                  title={day.date}
                >
                  {dayLabel}
                </button>
                {day.total_busy_min > 0 && <span className="month-busy-tag tnum">{day.total_busy_min}m</span>}
              </header>
              <span className="month-dots" aria-hidden="true">
                {day.trip && <i className="month-dot" data-kind="trip" />}
                {day.blocks.slice(0, day.trip ? 2 : 3).map((blk) => (
                  <i key={blk.id} className="month-dot" data-kind={blk.kind} />
                ))}
              </span>
              {day.trip && (
                <button
                  type="button"
                  className="month-trip-bar"
                  title={t("openInTrips")}
                  onClick={(e) => { e.stopPropagation(); onTrip(day.trip!.trip_id); }}
                >
                  <TripIcon size={10} />
                  <span>{b(day.trip.destination)}</span>
                  <em className="tnum">D{day.trip.day_index}</em>
                </button>
              )}
              {visible.length > 0 && (
                <ul className="month-pills">
                  {visible.map((blk) => {
                    const isTrip = blk.kind === "trip";
                    return (
                      <li key={blk.id}>
                        <button
                          type="button"
                          className="month-pill"
                          data-kind={blk.kind}
                          title={`${routeTimes(blk, t)?.label ?? blk.start + "–" + blk.end} ${b(blk.title)}`}
                          onClick={(e) => { e.stopPropagation(); (isTrip ? onTrip(blk.trip_id, blk.trip_item_id) : onBlock(blk)); }}
                        >
                          <span className="tnum">{blk.transit ? routeTimes(blk, t)?.from : blk.start}</span>
                          <strong>{b(blk.title)}</strong>
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
              {extra > 0 && (
                <button type="button" className="month-more" onClick={(e) => { e.stopPropagation(); onDay(day.date); }}>
                  {t("monthMoreN", { n: extra })}
                </button>
              )}
            </article>
          );
        })}
      </div>
      {selDay && (
        <section className="card pad month-mobile-agenda" aria-label={selDay.date}>
          <div className="row-gap wrap">
            <strong className="grow tnum">{fullDayFmt.format(new Date(`${selDay.date}T00:00:00Z`))}</strong>
            {selDay.total_busy_min > 0 && <span className="badge tnum">{t("weekBusy", { n: selDay.total_busy_min })}</span>}
            <button type="button" className="btn sm" onClick={() => onDay(selDay.date)}>
              {t("monthOpenDayView")} <ArrowUpRight size={13} strokeWidth={1.7} />
            </button>
          </div>
          {selDay.trip && (
            <button
              type="button"
              className="week-trip-banner"
              onClick={() => onTrip(selDay.trip!.trip_id)}
            >
              <TripIcon size={12} />
              <span className="week-trip-dest">{b(selDay.trip.destination)}</span>
              <em className="tnum">D{selDay.trip.day_index}</em>
            </button>
          )}
          {selDay.blocks.length > 0 ? (
            <ul className="week-blocks">
              {selDay.blocks.map((blk) => {
                const isTrip = blk.kind === "trip";
                return (
                  <li key={blk.id}>
                    <button
                      type="button"
                      className="week-block"
                      data-kind={blk.kind}
                      onClick={() => (isTrip ? onTrip(blk.trip_id, blk.trip_item_id) : onBlock(blk))}
                    >
                      <span className="week-block-time tnum">{routeTimes(blk, t)?.label ?? blk.start + "–" + blk.end}</span>
                      <strong>{b(blk.title)}</strong>
                    </button>
                  </li>
                );
              })}
            </ul>
          ) : (
            <button type="button" className="week-empty week-trip-empty muted small" onClick={() => onDay(selDay.date)}>
              {t("monthSelectedEmpty")}
            </button>
          )}
        </section>
      )}
    </section>
  );
}

function WeekMatrix({ start, showDuty, onDay, onBlock, onTrip }: {
  showDuty: boolean;
  start: string;
  onDay: (date: string) => void;
  onBlock: (block: Block) => void;
  onTrip: (tripId?: number, itemId?: number) => void;
}) {
  const { state, locale, t, b } = useApp();
  const { today } = state;
  const { data: week, retry } = useCalendarRange<ScheduleWeek>(`/api/schedule/week?start_date=${encodeURIComponent(start)}`, state);
  if (!week) return <section className="card pad" role="status">{t("weekLoading")}</section>;
  if ("failed" in week) {
    return (
      <section className="card pad row-gap wrap" role="status">
        <span>{t("weekLoadFailed")}</span>
        <button type="button" className="btn sm" onClick={retry}>{t("weekRetry")}</button>
      </section>
    );
  }
  const weekdayName = new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" });
  const dateLabel = new Intl.DateTimeFormat(locale, { month: "short", day: "numeric", timeZone: "UTC" });
  const fullLabel = new Intl.DateTimeFormat(locale, { weekday: "long", month: "long", day: "numeric", timeZone: "UTC" });

  return (
    <section className="week-matrix" aria-label={t("scheduleWeek")}>
      {week.days.map((raw) => {
        const day = showDuty ? raw : { ...raw, blocks: raw.blocks.filter((block) => block.track === "human") };
        const date = new Date(`${day.date}T00:00:00Z`);
        return (
          <article key={day.date} className="card week-day" data-today={day.date === today}>
            <header className="week-day-head">
              <button type="button" className="week-day-button" aria-label={fullLabel.format(date)} onClick={() => onDay(day.date)}>
                <strong>{weekdayName.format(date)}</strong>
                <time dateTime={day.date} className="tnum">{dateLabel.format(date)}</time>
              </button>
              <div className="week-minutes">
                <span className="badge tnum">{t("weekBusy", { n: day.total_busy_min })}</span>
                <span className="badge shield tnum">{t("weekFocus", { n: day.focus_min })}</span>
              </div>
              {day.trip && (
                <button
                  type="button"
                  className="week-trip-banner"
                  title={t("openInTrips")}
                  onClick={() => onTrip(day.trip!.trip_id)}
                >
                  <TripIcon size={11} />
                  <span className="week-trip-dest">{b(day.trip.destination)}</span>
                  <em className="tnum">D{day.trip.day_index}</em>
                </button>
              )}
            </header>
            {day.blocks.length > 0 ? (
              <ul className="week-blocks">
                {day.blocks.map((block) => {
                  const isTrip = block.kind === "trip";
                  return (
                    <li key={block.id}>
                      <button
                        type="button"
                        className="week-block"
                        data-block-id={block.id}
                        data-kind={block.kind}
                        title={isTrip ? t("openInTrips") : t(state.focus_timer?.active ? "focusTimer" : "startFocus")}
                        onClick={() => (isTrip ? onTrip(block.trip_id, block.trip_item_id) : onBlock(block))}
                      >
                        <span className="week-block-time tnum">
                          {isTrip && <TripBlockIcon block={block} size={10} />}
                          {routeTimes(block, t)?.label ?? block.start + "–" + block.end}
                        </span>
                        <strong>{b(block.title)}</strong>
                        {!block.transit && block.local_hint && <small className="week-block-tz tnum">{localizeTzHint(block.local_hint, locale)}</small>}
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : day.trip ? (
              <button type="button" className="week-empty week-trip-empty muted small" onClick={() => onTrip(day.trip!.trip_id)}>
                {t("weekTripOpenDay")}
              </button>
            ) : <div className="week-empty muted small">{t("weekNoBlocks")}</div>}
          </article>
        );
      })}
    </section>
  );
}

function Band({ w, kind, label, firstHour, lastHour }: { w: Overlap; kind: "team" | "second"; label: string; firstHour: number; lastHour: number }) {
  const pxAt = (minutes: number) => ((minutes - firstHour * 60) / 60) * HOUR_PX;
  const top = Math.max(pxAt(toMinutes(w.start)), 0);
  const bottom = Math.min(pxAt(toMinutes(w.end)), (lastHour - firstHour) * HOUR_PX);
  if (bottom <= top) return null;
  return (
    <div className="band" data-kind={kind} style={{ top, height: bottom - top }}>
      <span>{label}</span>
    </div>
  );
}

function PendingScheduleDay({ date }: { date: string }) {
  const { t, offline, reload } = useApp();
  const [retry, setRetry] = useState<"idle" | "pending" | "failed">("idle");
  const busy = retry === "pending";
  async function retryDay() {
    if (busy) return;
    setRetry("pending");
    // A successful reload replaces this placeholder with the selected day.
    await reload();
    setRetry("failed");
  }
  return (
    <section className="card pad stack schedule-day-missing" role="status" aria-busy={!offline || busy}>
      {!offline ? t("loading") : <>
        <strong>{t("scheduleDayMissing", { date })}</strong>
        <span className="muted small">{t(retry === "failed" ? "scheduleDayRetryFailed" : "scheduleDayReconnect")}</span>
        <div><button type="button" className="btn" aria-disabled={busy} onClick={retryDay}>
          {t(busy ? "loading" : "weekRetry")}
        </button></div>
      </>}
    </section>
  );
}

export type CalendarTool = "timezones" | "reflow" | { peer: PeerScheduleTarget } | { date: string; blockId?: number; meetingLinkId?: number };

export function ScheduleView({ tool, onToolOpened }: { tool: CalendarTool | null; onToolOpened: () => void }) {
  const { drafts, state, t, b, locale, run, go, openRecord, setSecondary, openDock, scheduleDate, setScheduleDate, openScheduleDay, toast, offline, reload } = useApp();
  const uid = state.user.id;
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const [view, setView] = useUiState<"day" | "week" | "month">(uid, "schedule.view", "day");
  const [weekStart, setWeekStart] = useUiState<string>(uid, "schedule.weekStart", "");
  const [monthCursor, setMonthCursor] = useUiState<string>(uid, "schedule.monthCursor", "");
  const [focusTarget, setFocusTarget] = useState<FocusTarget | null>(null);
  const [selected, setSelected] = useState<(Pick<Block, "id" | "kind" | "trip_id" | "trip_item_id"> & { day: string }) | null>(null);
  const [changingBlock, setChangingBlock] = useState(false);
  const [locate, setLocate] = useState<{ date: string; blockId?: number }>();
  const [showDuty, setShowDuty] = useUiState(uid, "schedule.duty", false);
  const [compareZones, setCompareZones] = useUiState(uid, "schedule.compareZones", false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [picked, setPicked] = useState<{ month: string; date: string } | null>(null);
  const [adding, setAdding] = useState(false);
  const [saving, setSaving] = useState(false);
  const [addStart, setAddStart] = useState("");
  const [addEnd, setAddEnd] = useState("");
  const [peerTarget, setPeerTarget] = useState<PeerScheduleTarget>();
  const peerDraft = useRef(false);
  const [drawer, setDrawer] = useState<"none" | "pool" | "scrubber" | "ics" | "access" | "peers">("none");
  const [scrubSlot, setScrubSlot] = useState(34); // 17:00
  const [icsUrl, setIcsUrl] = useState("");
  const [dragTaskId, setDragTaskId] = useState<number | null>(null);
  const [reflowPreview, setReflowPreview] = useState<ReflowReview | null>(null);
  const [reflowBusy, setReflowBusy] = useState(false);
  const plan = reflowPreview?.plan;
  const [blockDrag, setBlockDrag] = useState<{ id: number; block: Block; date: string; zone: string; mode: "move" | "resize"; startMin: number; endMin: number; origY: number; curStart: number; curEnd: number } | null>(null);
  const tz = state.timezones;
  // The requested day can differ from the last trustworthy snapshot while
  // switching dates, especially when a previous offline copy was invalidated.
  const loadedDay = state.schedule_date || state.today;
  const viewDate = scheduleDate || loadedDay;
  const timebox = useTimebox(`${viewDate}/${view}/${drawer}`);
  const [copyManually, setCopyManually] = useState("");
  const [creatingLink, setCreatingLink] = useState(false);
  const [locateLink, setLocateLink] = useState<number>();
  const linkSequence = useRef(0);
  useLayoutEffect(() => {
    setCopyManually("");
    setCreatingLink(false);
    return () => { linkSequence.current++; };
  }, [uid, view, drawer, viewDate, tz.secondary.tz]);
  useEffect(() => {
    if (!locateLink || drawer !== "scrubber") return;
    const link = state.booking_links.find(item => item.id === locateLink);
    if (link) setCopyManually(`${window.location.origin}/?meet=${link.token}`);
    setLocateLink(undefined);
  }, [drawer, locateLink, state.booking_links]);
  const awaitingDay = viewDate !== loadedDay;
  const activeWeek = weekStart || mondayOf(viewDate);
  const activeMonth = monthCursor || viewDate.slice(0, 7);
  const monthDate = picked?.month === activeMonth ? picked.date : state.today.startsWith(activeMonth) ? state.today : activeMonth + "-01";
  const weekDate = mondayOf(viewDate) === activeWeek ? viewDate : activeWeek;
  const eventDate = view === "month" ? monthDate : view === "week" ? weekDate : viewDate;
  const showZones = compareZones || drawer === "scrubber";
  const visibleBlocks = useMemo(() => awaitingDay ? [] : state.schedule.filter((block) => showDuty || block.track === "human"), [awaitingDay, state.schedule, showDuty]);
  // A block can be rebooked, removed or no longer shared while its dialog is open.
  const blockInfo = selected && view === "day" && selected.day === viewDate
    ? visibleBlocks.find(block => block.id === selected.id && block.kind === selected.kind
      && block.trip_id === selected.trip_id && block.trip_item_id === selected.trip_item_id)
    : undefined;
  const linkedTask = state.tasks.find((task) => task.id === blockInfo?.task_id);
  useEffect(() => {
    if (!selected || blockInfo || changingBlock) return;
    setSelected(null);
    if (view === "day" && selected.day === viewDate) toast(t("scheduleDetailGone"));
  }, [blockInfo, selected, changingBlock, view, viewDate, toast, t]);
  const humanLanes = useMemo(() => dayLanes(visibleBlocks.filter((s) => s.track === "human")), [visibleBlocks]);
  const dutyLanes = useMemo(() => dayLanes(visibleBlocks.filter((s) => s.track === "agent")), [visibleBlocks]);
  const shieldTrip = state.projects.find((project) => project.domain === "trip" && project.id === state.travel_shield?.project_id);
  const departure = shieldTrip && !["completed", "archived", "cancelled", "canceled"].includes(shieldTrip.status.toLowerCase())
    ? state.travel_shield : null;
  const departureVisible = departure && (view === "day" ? viewDate !== departure.start_date
    : view === "week" ? departure.start_date < activeWeek || departure.start_date > shiftDate(activeWeek, 6)
    : departure.start_date.slice(0, 7) !== activeMonth);
  useAgentPage({ tab: view, date: eventDate });
  const firstHour = useMemo(() => {
    let minH = FIRST;
    for (const s of visibleBlocks) {
      const h = Math.floor(toMinutes(s.start) / 60);
      if (h < minH) minH = Math.max(0, h);
    }
    return minH;
  }, [visibleBlocks]);
  const lastHour = useMemo(() => {
    let maxH = LAST;
    for (const s of visibleBlocks) {
      const h = Math.ceil(toMinutes(s.end) / 60);
      if (h > maxH) maxH = Math.min(24, h);
    }
    return maxH;
  }, [visibleBlocks]);
  const pxAt = (minutes: number) => ((minutes - firstHour * 60) / 60) * HOUR_PX;
  const hours = useMemo(() => Array.from({ length: lastHour - firstHour + 1 }, (_, i) => firstHour + i), [firstHour, lastHour]);
  const nowMin = toMinutes(tz.home.local_time);
  const showNow = viewDate === state.today && nowMin >= firstHour * 60 && nowMin <= lastHour * 60;
  const besideNow = (h: number) => showNow && Math.abs(pxAt(h * 60) - pxAt(nowMin)) < 17;
  const homeCity = tzCity(tz.home, locale);
  const conflicts = awaitingDay ? 0 : state.schedule.filter((s) => s.conflict).length;
  const scheduledTaskIds = new Set(state.schedule.map((s) => s.task_id).filter(Boolean));
  const poolTasks = state.tasks.filter((tk) => (tk.status === "backlog" || tk.status === "in_progress") && !scheduledTaskIds.has(tk.id));
  const sharedPeerCount = state.delegation?.shared_with_me.length ?? 0;
  const toggleDrawer = (next: "pool" | "scrubber" | "ics" | "access" | "peers") => {
    setPeerTarget(undefined);
    setDrawer(cur => cur === next ? "none" : next);
  };

  useEffect(() => {
    if (!tool) return;
    onToolOpened();
    if (typeof tool === "object" && "peer" in tool) {
      if (drawer === "peers" && peerDraft.current) {
        toast(t("peerKeepDraft"));
        return;
      }
      const { username, version } = tool.peer;
      if (offline || !state.delegation.shared_with_me.some(p => p.username === username &&
          p.allow_view_schedule && p.version === version && !!version)) {
        toast(t(offline ? "meetingOffline" : "delegationChanged"));
        return;
      }
      setPeerTarget(tool.peer);
      setToolsOpen(true);
      setDrawer("peers");
      return;
    }
    setDrawer("none");
    setToolsOpen(false);
    document.querySelector(".main-scroll")?.scrollTo({ top: 0 });
    if (typeof tool === "object") {
      setView("day");
      if (tool.meetingLinkId) {
        setDrawer("scrubber");
        setLocateLink(tool.meetingLinkId);
      } else setLocate(tool);
    }
    if (tool === "timezones") setCompareZones(true);
    if (tool === "reflow") {
      setView("day");
      void previewReflow();
    }
  }, [tool]);

  // Wait for the requested day and the day grid before positioning the block.
  // A previous visit may have left the calendar on the week or month view.
  useEffect(() => {
    if (!locate) return;
    if (view !== "day" || scheduleDate !== locate.date || !locate.blockId) {
      setLocate(undefined);
      return;
    }
    if (awaitingDay || viewDate !== locate.date) return;
    if (!showDuty && state.schedule.some(block => block.id === locate.blockId && block.track === "agent")) {
      setShowDuty(true);
      return;
    }
    const frame = requestAnimationFrame(() => {
      const block = document.querySelector<HTMLElement>(`.blk[data-block-id="${locate.blockId}"]`);
      if (block) {
        block.scrollIntoView({ block: "center", inline: "nearest" });
        block.querySelector<HTMLButtonElement>(".blk-title-button")?.focus({ preventScroll: true });
        block.classList.add("agent-focus-pulse");
        window.setTimeout(() => block.classList.remove("agent-focus-pulse"), 1450);
      } else toast(t("todaySlotMissing"));
      setLocate(undefined);
    });
    return () => cancelAnimationFrame(frame);
  }, [locate, view, scheduleDate, viewDate, awaitingDay, visibleBlocks, showDuty, setShowDuty, state.schedule, t, toast]);

  useEffect(() => {
    const onBack = (e: Event) => {
      if (adding) {
        e.preventDefault();
        if (!saving) setAdding(false);
      } else if (drawer !== "none") {
        e.preventDefault();
        setDrawer("none");
      } else if (toolsOpen) {
        e.preventDefault();
        setToolsOpen(false);
      } else if (view !== "day") {
        e.preventDefault();
        setView("day");
      }
    };
    window.addEventListener("orbit:navigate-back", onBack);
    return () => window.removeEventListener("orbit:navigate-back", onBack);
  }, [adding, drawer, view, toolsOpen, saving]);

  function switchView(next: typeof view) {
    if (next === view) return;
    setDrawer("none");
    setToolsOpen(false);
    if (next === "week") setWeekStart(mondayOf(eventDate));
    if (next === "month") {
      setMonthCursor(eventDate.slice(0, 7));
      setPicked({ month: eventDate.slice(0, 7), date: eventDate });
    }
    if (next === "day" && eventDate !== viewDate) setScheduleDate(eventDate);
    setView(next);
  }

  function showDay(date: string) {
    setDrawer("none");
    setToolsOpen(false);
    setScheduleDate(date);
    setView("day");
  }

  function openTrip(tripId?: number, itemId?: number) {
    if (tripId) openRecord({ cabin: "trips", id: tripId, itemId });
    else go("trips");
  }

  function focusBlock(block: Block) {
    setFocusTarget({
      title: block.title,
      durationMin: Math.max(1, toMinutes(block.end) - toMinutes(block.start)),
      blockId: block.id,
      taskId: block.task_id,
    });
  }

  async function removeBlock(block: Block) {
    if (changingBlock || offline) return;
    if (!block.edit_version) { toast(t("todaySlotChanged")); await reload(); return; }
    setChangingBlock(true);
    try {
      const res = await api<{ ok: boolean; trash_id?: number }>(
        `/api/schedule/blocks/${block.id}?expected_version=${block.edit_version}`, "DELETE");
      setSelected(null);
      await reload();
      toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    } catch (error) {
      if (error instanceof ApiError && [404, 409].includes(error.status)) {
        setSelected(null);
        await reload();
        toast(t("todaySlotChanged"));
      } else toast(t("actionFailed"));
    } finally { setChangingBlock(false); }
  }

  async function moveBlock(block: Block, drag?: NonNullable<typeof blockDrag>) {
    if (changingBlock || offline) return;
    if (!block.edit_version) { toast(t("todaySlotChanged")); await reload(); return; }
    const date = drag?.date ?? block.date ?? viewDate;
    const start = fmtMin(drag?.curStart ?? (toMinutes(block.start) + 30));
    const end = fmtMin(drag?.curEnd ?? (toMinutes(block.end) + 30));
    const historical = !!drag && (date < state.today || (date === state.today && drag.endMin <= nowMin));
    setChangingBlock(true);
    try {
      await saveMove(uid, { id: block.id, date, timezone: drag?.zone ?? tz.home.tz, start, end }, { block, historical });
      if (!drag) {
        setSelected(null);
        openScheduleDay(date, block.id);
      }
    } catch (error) {
      if (!drag) setSelected(null);
      if (error instanceof ApiError && [404, 409].includes(error.status)) {
        if (error.message === "unchecked") timebox.setCheckDay(date);
        else if (error.message === "occupied" && block.conflict) await previewReflow(date);
        else toast(t(error.message === "occupied" ? "scheduleMoveBusy"
          : error.message === "capacity" ? "todaySlotFull"
          : error.message === "past" ? "todayNextTime" : "todaySlotChanged"));
      } else toast(t("reflowCheckAgain"));
    } finally {
      await reload();
      setChangingBlock(false);
    }
  }

  useEffect(() => {
    if (!blockDrag) return;
    const onMove = (e: PointerEvent) => {
      const deltaMin = Math.round(((e.clientY - blockDrag.origY) / HOUR_PX) * 4) * 15;
      if (blockDrag.mode === "move") {
        const dur = blockDrag.endMin - blockDrag.startMin;
        const ns = Math.max(firstHour * 60, Math.min(1439 - dur, lastHour * 60 - dur, blockDrag.startMin + deltaMin));
        setBlockDrag((cur) => (cur ? { ...cur, curStart: ns, curEnd: ns + dur } : null));
      } else {
        const ne = Math.min(1439, Math.max(blockDrag.startMin + 15, Math.min(lastHour * 60, blockDrag.endMin + deltaMin)));
        setBlockDrag((cur) => (cur ? { ...cur, curEnd: ne } : null));
      }
    };
    const onUp = () => {
      const snap = blockDrag;
      setBlockDrag(null);
      if (snap.curStart !== snap.startMin || snap.curEnd !== snap.endMin) {
        void moveBlock(snap.block, snap);
      }
    };
    const cancelDrag = () => setBlockDrag(null);
    window.addEventListener("pointercancel", cancelDrag);
    window.addEventListener("blur", cancelDrag);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
    return () => {
      window.removeEventListener("pointercancel", cancelDrag);
      window.removeEventListener("blur", cancelDrag);
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, [blockDrag, firstHour, lastHour, reload, t, toast, offline, changingBlock, nowMin, state.today]);

  async function previewReflow(date = viewDate, updated = false) {
    setReflowBusy(true);
    try {
      const next = await api<ReflowPlan>(`/api/schedule/reflow?dry_run=true&date=${date}`, "POST");
      if (!next.version || next.date !== date || !next.remaining) throw new Error("Invalid preview");
      if (!next.changes.length && !next.remaining.length) {
        setReflowPreview(null);
        toast(t("reflowNone"));
        await reload();
      } else {
        setReflowPreview({ date, plan: next, updated });
      }
    } catch {
      setReflowPreview({ date, failed: true });
    } finally {
      setReflowBusy(false);
    }
  }

  async function moveChoice(review: ReflowPlan, id: number, slot: TimeRange) {
    if (reflowBusy || offline) return;
    setReflowBusy(true);
    try {
      await saveMove(uid, { id, date: review.date, timezone: review.timezone, ...slot }, { plan: review });
      setReflowPreview(null);
      openScheduleDay(review.date, id);
      toast(t("reflowMovedOne", { time: slot.start + "–" + slot.end }));
    } catch (error) {
      if (error instanceof ApiError && [404, 409].includes(error.status)) {
        await previewReflow(review.date, true);
      } else setReflowPreview({ date: review.date, failed: true });
    } finally {
      await reload();
      setReflowBusy(false);
    }
  }

  async function applyReflow(review: ReflowPlan) {
    if (reflowBusy || offline || !review.changes.length) return;
    setReflowBusy(true);
    try {
      const saved = await api<ReflowPlan>(
        `/api/schedule/reflow?date=${review.date}&expected_version=${review.version}`, "POST");
      if (saved.version !== review.version) throw new Error("Unexpected result");
      setReflowPreview(null);
      toast(t(saved.remaining.length ? "reflowPartial" : "reflowApplied", {
        moved: saved.changes.length, remaining: saved.remaining.length,
      }));
      await reload();
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && error.message === "reflow changed") {
        await previewReflow(review.date, true);
      } else {
        // Response lost: resynchronise via a read, never replay the write.
        setReflowPreview({ date: review.date, failed: true });
      }
      await reload();
    } finally {
      setReflowBusy(false);
    }
  }

  async function timeboxTask(taskId: number, start?: string, end?: string) {
    const result = await timebox.place(taskId, viewDate, start, end);
    if (result) openScheduleDay(result.date, result.id);
  }

  async function copyLink(href: string, created = false) {
    const seq = ++linkSequence.current;
    try {
      await navigator.clipboard.writeText(href);
      if (seq !== linkSequence.current) return;
      setCopyManually("");
      toast(t(created ? "meetLinkCreated" : "copied"));
    } catch {
      if (seq === linkSequence.current) setCopyManually(href);
    }
  }

  async function createMeetLink() {
    if (creatingLink || offline || awaitingDay) return;
    const seq = ++linkSequence.current;
    setCreatingLink(true);
    setCopyManually("");
    const res = await run(() => drafts.creations.submit("/api/schedule/booking-links", {
      peer_tz: tz.secondary.tz, target_date: viewDate, duration_min: 45,
    }));
    if (seq !== linkSequence.current) return;
    setCreatingLink(false);
    if (res) await copyLink(window.location.origin + res.path, true);
  }

  async function syncIcs(sample: boolean) {
    const ymd = viewDate.replace(/-/g, "");
    const sampleIcs = `BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nDTSTART;TZID=${tz.home.tz}:${ymd}T153000\nDTEND;TZID=${tz.home.tz}:${ymd}T161500\nSUMMARY:External Partner Sync (ICS)\nEND:VEVENT\nEND:VCALENDAR`;
    const body = sample ? { label: "External ICS Sample", raw_ics: sampleIcs } : { label: "External ICS", url: icsUrl.trim() };
    if (!sample && !icsUrl.trim()) return;
    const res = await run(() => api<{ imported: number }>("/api/schedule/ics-sync", "POST", body));
    if (res) {
      toast(t("icsSyncedN", { n: res.imported }));
      if (!sample) setIcsUrl("");
    }
  }

  const renderBlock = ({ block: s, lane, lanes }: ReturnType<typeof dayLanes>[number]) => {
    const dragging = blockDrag?.id === s.id ? blockDrag : null;
    const dispStart = dragging ? fmtMin(dragging.curStart) : s.start;
    const dispEnd = dragging ? fmtMin(dragging.curEnd) : s.end;
    const top = pxAt(toMinutes(dispStart));
    const height = Math.max(pxAt(toMinutes(dispEnd)) - top, MIN_BLOCK_PX);
    const position = lanes > 1 ? { left: `calc(${100 * lane / lanes}% + 3px)`, right: `calc(${100 * (lanes - lane - 1) / lanes}% + 3px)` } : {};
    const compact = height < 38;
    const isTrip = s.kind === "trip";
    const times = routeTimes(s, t);
    const ticket = times && height >= 84;
    const title = b(s.title);
    const shortTitle = times && s.transport_mode !== "rail" && compactRoute(title);
    const label = times?.label ?? dispStart + "–" + dispEnd;
    const canDrag = !offline && !changingBlock && !!s.edit_version && s.track === "human" && (s.kind === "focus" || s.kind === "meeting") && s.id > 0;
    const agent = isTrip ? undefined : assistantForSource(state.agents, s.agent);
    return (
      <div
        key={s.id}
        className="blk"
        data-block-id={s.id}
        data-kind={s.kind}
        data-conflict={s.conflict}
        data-compact={compact}
        data-dragging={Boolean(dragging) || undefined}
        title={`${b(s.title)} (${label})`}
        data-route={times ? (ticket ? "full" : "short") : undefined}
        style={{ top, height, ...position }}
        onPointerDown={(e) => {
          if (!canDrag || e.pointerType === "touch" || e.button !== 0 || (e.target as HTMLElement).closest("button,.blk-resize")) return;
          const sm = toMinutes(s.start);
          const em = toMinutes(s.end);
          setBlockDrag({ id: s.id, block: s, date: viewDate, zone: tz.home.tz, mode: "move", startMin: sm, endMin: em, origY: e.clientY, curStart: sm, curEnd: em });
        }}
      >
        {isTrip && !compact && <span className="blk-trip-ic" aria-hidden="true"><TripBlockIcon block={s} size={14} /></span>}
        {agent && !compact && <MascotAvatar url={agent.avatar_url} animal={agent.animal_id} name={agent.name} size={18} ring={false} />}
        <div className="blk-t">
          <button type="button" className="blk-title-button" aria-label={`${t("scheduleBlockDetails")} · ${b(s.title)} · ${label}`}
            onPointerDown={(event) => event.stopPropagation()} onClick={() => setSelected({
              day: viewDate, id: s.id, kind: s.kind, trip_id: s.trip_id, trip_item_id: s.trip_item_id,
            })}>
            <strong>{shortTitle && shortTitle !== title ? <>
              <span className="route-long-title">{title}</span><span className="route-brief-title">{shortTitle}</span>
            </> : title}</strong>
            {times && !compact && <>
              {ticket && <RouteClock times={times} />}
              <small className="route-short tnum">{times.label}</small>
              {ticket && times.note && <small className="route-note">{times.note}</small>}
            </>}
          </button>
          {!compact && !times && (
            <small className="tnum">
              {isTrip && s.local_hint ? localizeTzHint(s.local_hint, locale) : dispStart + "–" + dispEnd}
              {isTrip && !s.local_hint && ` · ${t("tripBlockTag")}`}
              {s.kind === "external_cal" && ` · ${t("external")}`}
              {s.kind === "meeting" && ` · ${t("meeting")}`}
              {s.conflict && ` · ${t("conflict")}`}
            </small>
          )}
        </div>
        {isTrip ? (
          <button
            type="button"
            className="blk-focus"
            aria-label={`${t("openInTrips")} · ${b(s.title)}`}
            title={t("openInTrips")}
            onClick={() => openTrip(s.trip_id, s.trip_item_id)}
          >
            <ArrowUpRight size={14} strokeWidth={1.7} />
          </button>
        ) : (
          <button
            type="button"
            className="blk-focus"
            aria-label={`${t(state.focus_timer?.active ? "focusTimer" : "startFocus")} · ${b(s.title)}`}
            title={t(state.focus_timer?.active ? "focusTimer" : "startFocus")}
            onClick={() => focusBlock(s)}
          >
            <Play size={13} strokeWidth={1.65} />
          </button>
        )}
        {canDrag && (
          <div
            className="blk-resize"
            title={t("resizeBlock")}
            onPointerDown={(e) => {
              e.stopPropagation();
              if (e.pointerType === "touch" || e.button !== 0) return;
              const sm = toMinutes(s.start);
              const em = toMinutes(s.end);
              setBlockDrag({ id: s.id, block: s, date: viewDate, zone: tz.home.tz, mode: "resize", startMin: sm, endMin: em, origY: e.clientY, curStart: sm, curEnd: em });
            }}
          />
        )}
      </div>
    );
  };

  function newEvent(hour?: number) {
    const minute = hour === undefined ? (eventDate === state.today ? Math.min(23 * 60, Math.ceil(nowMin / 30) * 30) : 9 * 60) : hour * 60;
    setAddStart(fmtMin(minute));
    setAddEnd(fmtMin(Math.min(1439, minute + 60)));
    setAdding(true);
  }

  async function submit(form: HTMLFormElement) {
    const data = new FormData(form);
    const title = String(data.get("title") ?? "").trim();
    const start = String(data.get("start") ?? "");
    const end = String(data.get("end") ?? "");
    const date = String(data.get("date") ?? "");
    if (!title || !start || !end || end <= start || !date || saving) return;
    setSaving(true);
    try {
      const added = await run(() => drafts.creations.submit("/api/schedule/blocks", { title, start, end, date }));
      if (added) {
        setAdding(false);
        if (date !== viewDate || view !== "day") showDay(date);
      }
    } finally {
      setSaving(false);
    }
  }

  const scrubHHMM = fmtMin(scrubSlot * 30);
  const scrubZones = [
    { label: tzCity(tz.home, locale), tz: tz.home.tz },
    { label: tzCity(tz.secondary, locale), tz: tz.secondary.tz },
    ...tz.team.filter((m) => m.timezone.tz !== tz.secondary.tz && m.timezone.tz !== tz.home.tz).map((m) => ({ label: `${m.display_name} · ${tzCity(m.timezone, locale)}`, tz: m.timezone.tz })),
  ];
  const monthLabel = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", {
    year: "numeric", month: "long", timeZone: "UTC",
  }).format(new Date(`${activeMonth}-01T00:00:00Z`));

  return (
    <div className="stack-lg personal-calendar">
      <section className="toolbar schedule-toolbar">
        <div className="schedule-navline">
          <div className="row-gap wrap schedule-navigation">
            <CabinSectionNav><div className="schedule-combined-nav"><Seg
              value={view}
              label={t("scheduleView")}
              onChange={switchView}
              options={[
                { id: "day", label: t("scheduleDay") },
                { id: "week", label: t("scheduleWeek") },
                { id: "month", label: t("scheduleMonth") },
              ]}
            />
            <div className="schedule-bottom-date"><div className="schedule-bottom-date-inner">
              <ScheduleDateControl
                label={view === "day" ? (viewDate === state.today ? `${t("todayLabel")} · ${viewDate.slice(5)}` : viewDate) : view === "week" ? `${activeWeek} – ${shiftDate(activeWeek, 6)}` : monthLabel}
                previousLabel={t(view === "day" ? "previousDay" : view === "week" ? "previousWeek" : "previousMonth")}
                nextLabel={t(view === "day" ? "nextDay" : view === "week" ? "nextWeek" : "nextMonth")}
                previewLabel={t("scheduleDragPreview")}
                displayDate={(offset) => view === "day" ? shiftDate(viewDate, offset)
                  : view === "week" ? `${shiftDate(activeWeek, offset * 7)} – ${shiftDate(activeWeek, offset * 7 + 6)}`
                  : shiftMonth(activeMonth, offset)}
                onMove={(offset) => {
                  if (view === "day") setScheduleDate(shiftDate(viewDate, offset));
                  else if (view === "week") setWeekStart(shiftDate(activeWeek, offset * 7));
                  else setMonthCursor(shiftMonth(activeMonth, offset));
                }}
                onToday={() => {
                  if (view === "day") setScheduleDate(state.today);
                  else if (view === "week") setWeekStart(mondayOf(state.today));
                  else { setMonthCursor(state.today.slice(0, 7)); setPicked(null); }
                }}
              />
            </div></div></div></CabinSectionNav>
          </div>
          <div className="calendar-actions">
            <button type="button" className="btn sm primary" onClick={() => newEvent()}>
              <PlusIcon size={15} /> {t("scheduleNew")}
            </button>
            <button type="button" className="btn sm" onClick={() => setFocusTarget({ durationMin: 25 })}>
              {state.focus_timer?.active ? <Timer size={14} strokeWidth={1.65} /> : <Play size={14} strokeWidth={1.65} />} {t(state.focus_timer?.active ? "focusTimer" : "startFocus")}
            </button>
            <button type="button" className="btn sm" aria-expanded={toolsOpen} aria-controls="calendar-tools"
              onClick={() => { setToolsOpen(!toolsOpen); setDrawer("none"); }}>
              <SlidersHorizontal size={14} strokeWidth={1.65} /> {t("scheduleTools")}
            </button>
          </div>
        </div>
        <div className="calendar-context small tnum">
          <span><Timer size={13} strokeWidth={1.65} />{t("todayFocus")} · {t("focusMinutes", { n: state.focus_summary?.today_focus_min ?? 0 })}</span>
          {view === "day" && !awaitingDay && (poolTasks.length > 0 || drawer === "pool") && (
            <button type="button" className="link" aria-expanded={drawer === "pool"} onClick={() => { setToolsOpen(false); toggleDrawer("pool"); }}>
              <ClockIcon size={13} />{t("taskPool")} · {poolTasks.length}
            </button>
          )}
        </div>
        <div className="calendar-tools" id="calendar-tools" hidden={!toolsOpen}>
          <div className="calendar-options">
            <button type="button" className="btn sm" aria-pressed={showDuty} onClick={() => setShowDuty(!showDuty)}>
              <Users size={14} strokeWidth={1.65} />{t("agentTrack")}
            </button>
            <button type="button" className="btn sm calendar-compare" aria-pressed={showZones}
              onClick={() => { setCompareZones(!showZones); if (drawer === "scrubber") setDrawer("none"); }}>
              <GlobeIcon size={14} />{t("scheduleCompareZones")}
            </button>
            <button type="button" className="btn sm" aria-expanded={drawer === "access"} onClick={() => toggleDrawer("access")}>
              <ShieldCheck size={14} strokeWidth={1.65} />{t("delegationAccessBtn")}
            </button>
            <button type="button" className="btn sm" aria-expanded={drawer === "peers"} onClick={() => toggleDrawer("peers")}>
              <Users size={14} strokeWidth={1.65} />{t("delegationPeersBtn")}{sharedPeerCount > 0 ? ` (${sharedPeerCount})` : ""}
            </button>
            {view === "day" && <>
              <button type="button" className="btn sm" aria-expanded={drawer === "scrubber"} onClick={() => toggleDrawer("scrubber")}><GlobeIcon size={14} />{t("worldScrubber")}</button>
              <button type="button" className="btn sm" aria-expanded={drawer === "ics"} onClick={() => toggleDrawer("ics")}><CalendarSync size={14} strokeWidth={1.65} />{t("icsImport")}</button>
            </>}
          </div>
          {departure && departure.start_date && departureVisible && (
            <button type="button" className="chip pick schedule-departure" title={`${t("jumpDeparture")} · ${b(departure.name)} · ${departure.start_date}`}
              onClick={() => { if (view === "day") setScheduleDate(departure.start_date);
                else if (view === "week") setWeekStart(mondayOf(departure.start_date));
                else setMonthCursor(departure.start_date.slice(0, 7)); }}>
              <TripIcon size={13} /><span>{t("jumpDeparture")}</span><span className="schedule-departure-name">{b(departure.name)}</span><span className="tnum">{departure.start_date}</span>
            </button>
          )}
        </div>
        {showZones && (
          <div className="tz-cards">
            <div className="tz-card" title={tz.home.tz}>
              <TzDot state={tz.home.state} />
              <span className="tz-card-label"><strong>{tzCity(tz.home, locale)}</strong> <small>{tz.home.offset}</small></span>
              <span className="tnum">{tz.home.local_time}</span>
            </div>
            <div className="tz-card tz-select" title={tz.secondary.tz}>
              <TzDot state={tz.secondary.state} />
              <Select
                variant="inline"
                ariaLabel={t("secondaryZone")}
                value={tz.secondary.tz}
                onChange={setSecondary}
                options={tz.catalog.filter((c) => c.tz !== tz.home.tz).map((c) => ({ value: c.tz, label: `${tzCity(c, locale)} · ${c.offset}` }))}
              />
              <span className="tnum">{tz.secondary.local_time}</span>
            </div>
          </div>
        )}
      </section>

      {drawer === "access" && <DelegationAccessDrawer />}
      {drawer === "peers" && <PeerSchedulesDrawer target={peerTarget} draft={peerDraft}
        targetWeek={peerTarget && mondayOf(peerTarget.day)} />}

      {view === "day" && conflicts > 0 && (
        <div className="notice warn calendar-conflict">
          <span>{t("scheduleConflicts", { n: conflicts })}</span>
          <button type="button" className="link" disabled={reflowBusy || offline} onClick={() => void previewReflow()}><RefreshIcon size={13} />{t("reflow")}</button>
          <button type="button" className="link" onClick={async () => {
            await seedChatInput(chatDraftKey(uid, "router", "", ".schedule"), t("askReflow", { date: viewDate }));
            openDock("router");
          }}>{t("askTempo")}</button>
        </div>
      )}

      {!awaitingDay && <TimeboxReview box={timebox} day={viewDate} onPlaced={openScheduleDay} />}
      {timebox.checkDay === viewDate && !awaitingDay &&
        <CalendarCheck day={viewDate} disabled={timebox.disabled} onChecked={() => timebox.setCheckDay("")} />}

      {view === "day" && !awaitingDay && drawer === "pool" && (
        <section className="card pad stack">
          <div className="row-gap wrap">
            <h3>{t("taskPool")}</h3>
            <span className="muted small">{t("slotFree")}</span>
          </div>
          <div className="pool-grid">
            {poolTasks.map((tk) => (
              <div
                key={tk.id}
                className="pool-item"
                draggable
                onDragStart={() => setDragTaskId(tk.id)}
                onDragEnd={() => setDragTaskId(null)}
              >
                <div className="grow">
                  <strong>{b(tk.title)}</strong>
                  <div className="small muted tnum">{tk.priority} · {t("appetite")} {fmtTaskEstimate(tk.estimate_min, tk.appetite_blocks)}</div>
                </div>
                <button type="button" className="btn sm" disabled={timebox.disabled || timebox.review?.taskId === tk.id} onClick={() => void timeboxTask(tk.id)}>{t("slotFree")}</button>
              </div>
            ))}
            {poolTasks.length === 0 && <div className="muted small">{t("inboxZero")}</div>}
          </div>
        </section>
      )}

      {view === "day" && drawer === "scrubber" && (
        <section className="card pad stack">
          <div className="row-gap wrap">
            <div className="grow">
              <h3>{t("worldScrubber")}</h3>
              <p className="muted small">{t("scrubberHint")}</p>
            </div>
            <button type="button" className="btn primary sm" disabled={creatingLink || offline || awaitingDay} onClick={() => void createMeetLink()}>{t("createMeetLink")}</button>
          </div>
          <div className="scrubber-bar">
            <input type="range" min={0} max={47} value={scrubSlot} onChange={(e) => setScrubSlot(Number(e.target.value))} aria-label={t("worldScrubber")} />
            <div className="scrubber-cities">
              {scrubZones.map((z) => {
                const c = convert(viewDate, scrubHHMM, tz.home.tz, z.tz);
                const m = toMinutes(c.time);
                const st = m >= 510 && m < 1170 ? "work" : (m >= 420 && m < 1380 ? "evening" : "quiet");
                return (
                  <div key={z.tz} className="wx-pill">
                    <small>{z.label}</small>
                    <strong className="tnum"><TzDot state={st} /> {c.time}{c.delta !== 0 ? ` ${c.delta > 0 ? "+" : ""}${c.delta}d` : ""}</strong>
                  </div>
                );
              })}
            </div>
          </div>
          {copyManually && state.booking_links.some(link => copyManually === window.location.origin + "/?meet=" + link.token) &&
            <label className="stack small">
              <span role="status">{t("meetingLinkManual")}</span>
              <input className="input" readOnly value={copyManually} onFocus={event => event.currentTarget.select()}
                onClick={event => event.currentTarget.select()} />
            </label>}
          {state.booking_links.length > 0 && (
            <div className="list">
              {state.booking_links.slice(0, 3).map((bl) => {
                const href = `${window.location.origin}/?meet=${bl.token}`;
                return (
                  <div key={bl.id} className="list-row">
                    <span className="grow small tnum">{bl.target_date} · {bl.duration_min}m · {bl.peer_tz}</span>
                    <button type="button" className="btn sm" disabled={creatingLink} onClick={() => void copyLink(href)}><CopyIcon size={13} /> {t("copy")}</button>
                    <a className="btn sm" href={`/?meet=${bl.token}`} target="_blank" rel="noopener noreferrer"><ExternalIcon size={13} /> {t("openPreview")}</a>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}

      {view === "day" && drawer === "ics" && (
        <section className="card pad stack">
          <div>
            <h3>{t("icsImport")}</h3>
            <p className="muted small">{t("icsSyncHint")}</p>
          </div>
          <form className="form-row" onSubmit={(e) => { e.preventDefault(); void syncIcs(false); }}>
            <input value={icsUrl} onChange={(e) => setIcsUrl(e.target.value)} placeholder={t("icsUrlPh")} aria-label={t("icsImport")} />
            <button className="btn primary sm" disabled={!icsUrl.trim()}>{t("icsSyncBtn")}</button>
            <button type="button" className="btn sm" onClick={() => void syncIcs(true)}>{t("icsSampleBtn")}</button>
          </form>
          {state.ics_subscriptions.length > 0 && (
            <div className="list">
              {state.ics_subscriptions.map((sub) => (
                <div key={sub.id} className="list-row">
                  <div className="grow">
                    <strong>{sub.label}</strong>
                    <small className="muted tnum"> · {sub.imported_count} {t("icsEventsLabel")}</small>
                  </div>
                  {sub.url && (
                    <button type="button" className="btn sm" onClick={() => void run(() => api(`/api/schedule/ics-subscriptions/${sub.id}/refresh`, "POST")).then((ok) => { if (ok) toast(t("icsRefreshed")); })}>
                      <RefreshIcon size={13} /> {t("icsRefreshBtn")}
                    </button>
                  )}
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={t("delete")}
                    title={t("delete")}
                    onClick={() => void run(() => api<{ ok: boolean; trash_id?: number }>(`/api/schedule/ics-subscriptions/${sub.id}`, "DELETE")).then((res) => {
                      if (res) toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
                    })}
                  >
                    <Trash2 size={14} strokeWidth={1.65} aria-hidden="true" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {adding && (
        <Modal title={t("scheduleNew")} closeLabel={t("close")} onClose={() => { if (!saving) setAdding(false); }}>
          <form className="stack calendar-new" aria-busy={saving} onSubmit={(e) => { e.preventDefault(); void submit(e.currentTarget); }}>
            <label className="field">{t("blockTitle")}<input name="title" readOnly={saving} placeholder={t("blockTitle")} required pattern={".*\\S.*"} maxLength={120} autoFocus /></label>
            <label className="field">{t("scheduleDateField")} · {tzCity(tz.home, locale)}<input name="date" type="date" readOnly={saving} defaultValue={eventDate} required /></label>
            <div className="calendar-hours">
              <label className="field">{t("start")}<input name="start" type="time" readOnly={saving} value={addStart} onChange={(e) => setAddStart(e.target.value)} required /></label>
              <label className="field">{t("end")}<input name="end" type="time" readOnly={saving} value={addEnd} onChange={(e) => setAddEnd(e.target.value)} required /></label>
            </div>
            {addStart && addEnd && addEnd <= addStart && <p role="alert" className="small">{t("scheduleInvalidTime")}</p>}
            <div className="row-gap end">
              <button type="button" className="btn" disabled={saving} onClick={() => setAdding(false)}>{t("cancel")}</button>
              <button className="btn primary" disabled={saving || addEnd <= addStart}>{t("addBlock")}</button>
            </div>
          </form>
        </Modal>
      )}

      {view === "week" ? (
        <WeekMatrix showDuty={showDuty} start={activeWeek} onDay={showDay} onBlock={focusBlock} onTrip={openTrip} />
      ) : view === "month" ? (
        <MonthMatrix showDuty={showDuty} month={activeMonth} pickedDate={monthDate}
          setPickedDate={(date) => setPicked({ month: activeMonth, date })} onDay={showDay} onBlock={focusBlock} onTrip={openTrip} />
      ) : awaitingDay ? (
        <PendingScheduleDay key={viewDate} date={viewDate} />
      ) : (
      <section className="card tl-wrap" data-compare={showZones} data-duty={showDuty}>
        {showZones && (tz.overlap_secondary.length > 0 || tz.overlap_team.length > 0) && <div className="tl-overlap-legend">
          {tz.overlap_secondary.length > 0 && <span><i data-kind="second" />{t("overlapWith", { city: tzCity(tz.secondary, locale) })}</span>}
          {tz.overlap_team.length > 0 && <span><i data-kind="team" />{t("goldenWindow")}</span>}
        </div>}
        <div className="tl-head">
          <span>{homeCity}</span>{showZones && <span>{tzCity(tz.secondary, locale)}</span>}
          <strong>{showDuty ? t("humanTrack") : t("scheduleAxis", { city: homeCity })}</strong>{showDuty && <strong>{t("agentTrack")}</strong>}
        </div>
        <div className="tl" style={{ height: (lastHour - firstHour) * HOUR_PX }}>
          <div className="tl-gutter">
            {hours.slice(0, -1).map((h) => (
              <button
                key={h}
                type="button"
                className="tnum tl-hour-btn"
                style={{ top: (h - firstHour) * HOUR_PX }}
                title={t("scheduleNew")}
                data-near-now={besideNow(h)}
                aria-label={`${t("scheduleNew")} · ${homeCity} ${h}:00`}
                onClick={() => newEvent(h)}
              >
                {String(h).padStart(2, "0")}:00
              </button>
            ))}
          </div>
          {showZones && <div className="tl-gutter sec">
            {hours.slice(0, -1).map((h) => {
              const c = convert(viewDate, `${String(h).padStart(2, "0")}:00`, tz.home.tz, tz.secondary.tz);
              return <span key={h} className="tnum" data-near-now={besideNow(h)} style={{ top: (h - firstHour) * HOUR_PX }}>{c.time}{c.delta !== 0 && <sup>{dayShift(c.delta, t)}</sup>}</span>;
            })}
          </div>}
          <div
            className="tl-tracks"
            onDragOver={(e) => { if (dragTaskId !== null) e.preventDefault(); }}
            onDrop={(e) => {
              if (dragTaskId === null) return;
              e.preventDefault();
              const rect = e.currentTarget.getBoundingClientRect();
              const offsetMin = Math.max(0, Math.round(((e.clientY - rect.top) / HOUR_PX) * 2) * 30);
              const startM = firstHour * 60 + offsetMin;
              const duration = poolTasks.find((task) => task.id === dragTaskId)?.estimate_min || 60;
              if (startM + duration >= 1440) toast(t("todaySlotOvernight"));
              else void timeboxTask(dragTaskId, fmtMin(startM), fmtMin(startM + duration));
              setDragTaskId(null);
            }}
          >
            {showZones && tz.overlap_secondary.map((w) => <Band key={`s${w.start}`} w={w} kind="second" label={t("overlapWith", { city: tzCity(tz.secondary, locale) })} firstHour={firstHour} lastHour={lastHour} />)}
            {showZones && tz.overlap_team.map((w) => <Band key={`t${w.start}`} w={w} kind="team" label={t("goldenWindow")} firstHour={firstHour} lastHour={lastHour} />)}
            {showNow && <div className="now" style={{ top: pxAt(nowMin) }}>
              <span className="tnum">{tz.home.local_time}</span>
              {showZones && <span className="tnum">{tz.secondary.local_time}
                {tz.secondary.date !== tz.home.date && <sup>{dayShift((Date.parse(tz.secondary.date) - Date.parse(tz.home.date)) / 86400000, t)}</sup>}
              </span>}
            </div>}
            <div className="track">{humanLanes.map(renderBlock)}</div>
            {showDuty && <div className="track">{dutyLanes.map(renderBlock)}</div>}
          </div>
        </div>
        {visibleBlocks.length === 0 && <Empty>{t("noBlocks")}</Empty>}
      </section>
      )}
      {reflowPreview && (
        <Modal title={t("reflowPreviewTitle")} closeLabel={t("close")} onClose={() => { if (!reflowBusy) setReflowPreview(null); }}>
          <div className="reflow-review" aria-busy={reflowBusy}>
            <div className="small muted" title={plan?.timezone}>{reflowPreview.date}
              {plan && " · " + (plan.timezone === tz.home.tz ? t("scheduleClock", { city: tz.home.city_name?.[locale] || homeCity }) : plan.timezone)}
            </div>
            {reflowPreview.updated && <p className="notice warn reflow-updated" role="status">{t("reflowUpdated")}</p>}
            {reflowPreview.failed && <p role="alert">{t("reflowCheckAgain")}</p>}
            {!!plan?.changes.length && <section>
              <h3>{t("reflowPreviewHint", { n: plan.changes.length })}</h3>
              {plan.changes.map(c => <div key={c.id} className="reflow-line">
                <strong>{b(c.title)}</strong>
                <div className="tnum reflow-times">
                  <span>{c.old_start}–{c.old_end}</span><span>→</span>
                  <strong>{c.new_start}–{c.new_end}</strong>
                </div>
              </div>)}
            </section>}
            {!!plan?.remaining.length && <section className="reflow-unresolved">
              <h3>{t(plan.remaining.some(r => r.suggestion) ? "reflowChoose" : "reflowKeep")}</h3>
              {plan.remaining.some(row => row.reason === "unchecked") &&
                <CalendarCheck day={plan.date} zone={plan.timezone} disabled={reflowBusy} onChecked={() => void previewReflow(plan.date)} />}
              {(["choose", "no_slot", "unchecked", "worked", "unavailable"] as const).map(reason => {
                const rows = plan.remaining.filter(c => c.reason === reason);
                return rows.length > 0 && <div key={reason}>
                  {(reason !== "choose" || !rows.some(c => c.suggestion)) &&
                    <p className="small muted">{t(reason === "choose" ? "reflowManual" : reason === "no_slot" ? "reflowFull" : `ritualReason_${reason}`)}</p>}
                  {rows.map(({ suggestion, ...c }) => suggestion ? (
                    <div key={c.id} className="reflow-line reflow-choice">
                      <button type="button" className="reflow-event" disabled={reflowBusy}
                        onClick={() => { setReflowPreview(null); openScheduleDay(plan.date, c.id); }}>
                        <strong>{b(c.title)}</strong>
                        <span className="tnum">{c.start}–{c.end}</span>
                      </button>
                      <button type="button" className="btn reflow-move tnum" disabled={reflowBusy || offline}
                        aria-label={t("reflowChooseOne", { title: b(c.title), time: suggestion.start + "–" + suggestion.end })}
                        onClick={() => void moveChoice(plan, c.id, suggestion)}>
                        {t("reflowMoveTo")} {suggestion.start}–{suggestion.end}
                      </button>
                    </div>
                  ) : <button key={c.id} className="reflow-line" type="button" disabled={reflowBusy}
                    onClick={() => { setReflowPreview(null); openScheduleDay(plan.date, c.id); }}>
                    <strong>{b(c.title)}</strong>
                    <span className="tnum">{c.start}–{c.end} <ArrowUpRight size={14} aria-hidden="true" /></span>
                  </button>)}
                </div>;
              })}
            </section>}
            <div className="row-gap end wrap">
              <button type="button" className="btn" disabled={reflowBusy}
                onClick={() => setReflowPreview(null)}>{t(plan?.changes.length ? "cancel" : "close")}</button>
              {reflowPreview.failed && <button type="button" className="btn primary" disabled={reflowBusy || offline}
                onClick={() => void previewReflow(reflowPreview.date)}>{t("viewRetry")}</button>}
              {!!plan?.changes.length && <button type="button" className="btn primary reflow-apply" disabled={reflowBusy || offline}
                onClick={() => void applyReflow(plan)}>{t("reflowApplyBtn")}</button>}
            </div>
          </div>
        </Modal>
      )}
      {blockInfo && <Modal title={t("scheduleBlockDetails")} closeLabel={t("close")} onClose={() => { if (!changingBlock) setSelected(null); }}>
        <div className="stack"><strong>{b(blockInfo.title)}</strong>
          {blockInfo.transit ? <RouteDetails block={blockInfo} /> : <>
            <p className="tnum">{t("scheduleClock", { city: homeCity })} · {blockInfo.start}–{blockInfo.end}</p>
            {blockInfo.local_hint && <p className="muted small">{localizeTzHint(blockInfo.local_hint, locale)}</p>}
          </>}
          <div className="row-gap wrap">
            {linkedTask && <button type="button" className="btn schedule-linked-task" disabled={changingBlock} onClick={() => {
              try { sessionStorage.setItem("orbit.focus_task_id", String(linkedTask.id)); }
              catch { window.location.assign(`?task=${linkedTask.id}#work`); return; }
              setSelected(null);
              go("work");
            }}>{t("todaySlotTask")}</button>}
            <button type="button" className="btn primary" disabled={changingBlock} onClick={() => { setSelected(null); blockInfo.kind === "trip" ? openTrip(blockInfo.trip_id, blockInfo.trip_item_id) : focusBlock(blockInfo); }}>
              {t(blockInfo.kind === "trip" ? "openInTrips" : state.focus_timer?.active ? "focusTimer" : "startFocus")}
            </button>
          </div>
          {blockInfo.track === "human" && blockInfo.kind === "focus" && blockInfo.id > 0 && (
            <div className="schedule-block-actions">
              {toMinutes(blockInfo.end) + 30 < 1440 && (viewDate > state.today
                || (viewDate === state.today && toMinutes(blockInfo.start) + 30 > nowMin)) && (
                <button type="button" className="btn schedule-block-later" disabled={offline || changingBlock}
                  onClick={() => void moveBlock(blockInfo)}>{t("moveBlockLater")}</button>
              )}
              <button type="button" className="btn ghost schedule-block-remove" disabled={offline || changingBlock}
                onClick={() => void removeBlock(blockInfo)}>
                <Trash2 size={15} aria-hidden="true" /> {t("removeScheduleBlock")}
              </button>
            </div>
          )}
        </div>
      </Modal>}
      {focusTarget && <FocusTimerModal target={focusTarget} onClose={() => setFocusTarget(null)} />}
    </div>
  );
}
