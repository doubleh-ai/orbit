import { ScheduleDateControl } from "./ScheduleDateControl";
import { CabinSectionNav } from "./CabinSectionNav";
import { useEffect, useMemo, useState } from "react";
import { ArrowUpRight, CalendarSync, Play, ShieldCheck, Timer, Trash2, Users } from "lucide-react";
import { api } from "../api";
import { useAgentPage, useApp } from "../ctx";
import { convert, localizeTzHint, toMinutes, tzCity } from "../time";
import type { Block, Overlap, ScheduleMonth, ScheduleWeek } from "../types";
import { Empty, Modal, Seg, Select, TzDot } from "../ui";
import { fmtTaskEstimate, useUiState } from "../uiCache";
import { DelegationAccessDrawer, PeerSchedulesDrawer } from "./DelegationDrawers";
import { FocusTimerModal, type FocusTarget } from "./FocusTimerModal";
import { MascotAvatar } from "./MascotAvatar";
import { ClockIcon, CloseIcon, CopyIcon, ExternalIcon, GlobeIcon, PlusIcon, RefreshIcon, TripIcon } from "./Icons";
import "../styles/week-focus.css";

const FIRST = 7;
const LAST = 23;
const HOUR_PX = 52;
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

function MonthMatrix({ month, onDay, onBlock, onTrip }: {
  month: string;
  onDay: (date: string) => void;
  onBlock: (block: Block) => void;
  onTrip: (tripId?: number) => void;
}) {
  const { state, locale, t, b } = useApp();
  const [result, setResult] = useState<ScheduleMonth | { month: string; failed: true } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const { revision, today } = state;
  const [pickedDate, setPickedDate] = useState<string>(() => (today.startsWith(month) ? today : `${month}-01`));

  useEffect(() => {
    setPickedDate((cur) => (cur.startsWith(month) ? cur : today.startsWith(month) ? today : `${month}-01`));
  }, [month, today]);

  useEffect(() => {
    let active = true;
    void api<ScheduleMonth>(`/api/schedule/month?month=${encodeURIComponent(month)}`)
      .then((res) => { if (active) setResult(res); })
      .catch(() => { if (active) setResult({ month, failed: true }); });
    return () => { active = false; };
  }, [month, revision, attempt]);

  const data = result?.month === month ? result : null;
  const selDay = data && !("failed" in data) ? (
    data.days.find((d) => d.date === pickedDate) ?? data.days.find((d) => d.date === today)
    ?? data.days.find((d) => d.in_month) ?? data.days[0]
  ) : undefined;
  useAgentPage({ tab: "month", date: selDay?.date });
  if (!data) return <section className="card pad" role="status">{t("monthLoading")}</section>;
  if ("failed" in data) {
    return (
      <section className="card pad row-gap wrap" role="status">
        <span>{t("monthLoadFailed")}</span>
        <button type="button" className="btn sm" onClick={() => { setResult(null); setAttempt((n) => n + 1); }}>{t("weekRetry")}</button>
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
        {data.days.map((day) => {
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
                          title={`${blk.start}–${blk.end} ${b(blk.title)}`}
                          onClick={(e) => { e.stopPropagation(); (isTrip ? onTrip(blk.trip_id) : onBlock(blk)); }}
                        >
                          <span className="tnum">{blk.start}</span>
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
                      onClick={() => (isTrip ? onTrip(blk.trip_id) : onBlock(blk))}
                    >
                      <span className="week-block-time tnum">{blk.start}–{blk.end}</span>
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

function WeekMatrix({ start, onDay, onBlock, onTrip }: {
  start: string;
  onDay: (date: string) => void;
  onBlock: (block: Block) => void;
  onTrip: (tripId?: number) => void;
}) {
  const { state, locale, t, b } = useApp();
  const [result, setResult] = useState<ScheduleWeek | { start_date: string; failed: true } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const { revision, today } = state;

  useEffect(() => {
    let active = true;
    void api<ScheduleWeek>(`/api/schedule/week?start_date=${encodeURIComponent(start)}`)
      .then((week) => { if (active) setResult(week); })
      .catch(() => { if (active) setResult({ start_date: start, failed: true }); });
    return () => { active = false; };
  }, [start, revision, attempt]);

  const week = result?.start_date === start ? result : null;
  if (!week) return <section className="card pad" role="status">{t("weekLoading")}</section>;
  if ("failed" in week) {
    return (
      <section className="card pad row-gap wrap" role="status">
        <span>{t("weekLoadFailed")}</span>
        <button type="button" className="btn sm" onClick={() => { setResult(null); setAttempt((n) => n + 1); }}>{t("weekRetry")}</button>
      </section>
    );
  }
  const weekdayName = new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" });
  const dateLabel = new Intl.DateTimeFormat(locale, { month: "short", day: "numeric", timeZone: "UTC" });
  const fullLabel = new Intl.DateTimeFormat(locale, { weekday: "long", month: "long", day: "numeric", timeZone: "UTC" });

  return (
    <section className="week-matrix" aria-label={t("scheduleWeek")}>
      {week.days.map((day) => {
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
                        title={isTrip ? t("openInTrips") : t("startFocus")}
                        onClick={() => (isTrip ? onTrip(block.trip_id) : onBlock(block))}
                      >
                        <span className="week-block-time tnum">
                          {isTrip && <TripIcon size={10} />}
                          {block.start}–{block.end}
                        </span>
                        <strong>{b(block.title)}</strong>
                        {block.local_hint && <small className="week-block-tz tnum">{localizeTzHint(block.local_hint, locale)}</small>}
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

export function ScheduleView() {
  const { state, t, b, locale, run, go, setSecondary, openDock, scheduleDate, setScheduleDate, toast } = useApp();
  const uid = state.user.id;
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const [view, setView] = useUiState<"day" | "week" | "month">(uid, "schedule.view", "day");
  const [weekStart, setWeekStart] = useUiState<string>(uid, "schedule.weekStart", "");
  const [monthCursor, setMonthCursor] = useUiState<string>(uid, "schedule.monthCursor", "");
  const [focusTarget, setFocusTarget] = useState<FocusTarget | null>(null);
  const [blockInfo, setBlockInfo] = useState<Block | null>(null);
  const [adding, setAdding] = useState(false);
  const [addStart, setAddStart] = useState("");
  const [addEnd, setAddEnd] = useState("");
  const [drawer, setDrawer] = useUiState<"none" | "pool" | "scrubber" | "ics" | "access" | "peers">(uid, "schedule.drawer", "none");
  const [scrubSlot, setScrubSlot] = useState(34); // 17:00
  const [icsUrl, setIcsUrl] = useState("");
  const [dragTaskId, setDragTaskId] = useState<number | null>(null);
  const [reflowPreview, setReflowPreview] = useState<{ changes: { id: number; title_zh: string; title_en: string; old_start: string; old_end: string; new_start: string; new_end: string }[] } | null>(null);
  const [blockDrag, setBlockDrag] = useState<{ id: number; mode: "move" | "resize"; startMin: number; endMin: number; origY: number; curStart: number; curEnd: number } | null>(null);
  const tz = state.timezones;
  const viewDate = state.schedule_date || scheduleDate || state.today;
  const activeWeek = weekStart || mondayOf(viewDate);
  const activeMonth = monthCursor || viewDate.slice(0, 7);
  const departure = state.travel_shield;
  const departureVisible = departure && (view === "day" ? viewDate !== departure.start_date
    : view === "week" ? departure.start_date < activeWeek || departure.start_date > shiftDate(activeWeek, 6)
    : departure.start_date.slice(0, 7) !== activeMonth);
  useAgentPage(view === "month" ? null : { tab: view, date: view === "week" ? activeWeek : viewDate });
  const firstHour = useMemo(() => {
    let minH = FIRST;
    for (const s of state.schedule) {
      const h = Math.floor(toMinutes(s.start) / 60);
      if (h < minH) minH = Math.max(0, h);
    }
    return minH;
  }, [state.schedule]);
  const lastHour = useMemo(() => {
    let maxH = LAST;
    for (const s of state.schedule) {
      const h = Math.ceil(toMinutes(s.end) / 60);
      if (h > maxH) maxH = Math.min(24, h);
    }
    return maxH;
  }, [state.schedule]);
  const pxAt = (minutes: number) => ((minutes - firstHour * 60) / 60) * HOUR_PX;
  const hours = useMemo(() => Array.from({ length: lastHour - firstHour + 1 }, (_, i) => firstHour + i), [firstHour, lastHour]);
  const nowMin = toMinutes(tz.home.local_time);
  const conflicts = state.schedule.filter((s) => s.conflict).length;
  const agentBy = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  const scheduledTaskIds = new Set(state.schedule.map((s) => s.task_id).filter(Boolean));
  const poolTasks = state.tasks.filter((tk) => (tk.status === "backlog" || tk.status === "in_progress") && !scheduledTaskIds.has(tk.id)).slice(0, 10);
  const sharedPeerCount = state.delegation?.shared_with_me.length ?? 0;
  const toggleDrawer = (next: "pool" | "scrubber" | "ics" | "access" | "peers") => setDrawer((cur) => (cur === next ? "none" : next));

  useEffect(() => {
    const onBack = (e: Event) => {
      if (adding) {
        e.preventDefault();
        setAdding(false);
      } else if (drawer !== "none") {
        e.preventDefault();
        setDrawer("none");
      } else if (view !== "day") {
        e.preventDefault();
        setView("day");
      }
    };
    window.addEventListener("orbit:navigate-back", onBack);
    return () => window.removeEventListener("orbit:navigate-back", onBack);
  }, [adding, drawer, view]);

  function switchView(next: typeof view) {
    if (next === "week" && view !== "week") setWeekStart(mondayOf(viewDate));
    if (next === "month" && view !== "month") setMonthCursor(viewDate.slice(0, 7));
    setView(next);
  }

  function showDay(date: string) {
    setScheduleDate(date);
    setView("day");
  }

  function openTrip(tripId?: number) {
    if (tripId) {
      try { sessionStorage.setItem("orbit.focus_trip_id", String(tripId)); } catch { /* ignore */ }
    }
    go("trips");
  }

  function focusBlock(block: Block) {
    setFocusTarget({
      title: block.title,
      durationMin: Math.max(1, toMinutes(block.end) - toMinutes(block.start)),
      blockId: block.id,
      taskId: block.task_id,
    });
  }

  async function nudgeBlock(s: Block, deltaMin: number) {
    const startM = Math.max(firstHour * 60, Math.min((lastHour - 1) * 60, toMinutes(s.start) + deltaMin));
    const dur = Math.max(30, toMinutes(s.end) - toMinutes(s.start));
    const endM = Math.min(lastHour * 60, startM + dur);
    await run(() => api(`/api/schedule/blocks/${s.id}`, "PATCH", { start: fmtMin(startM), end: fmtMin(endM) }));
  }

  useEffect(() => {
    if (!blockDrag) return;
    const onMove = (e: PointerEvent) => {
      const deltaMin = Math.round(((e.clientY - blockDrag.origY) / HOUR_PX) * 4) * 15;
      if (blockDrag.mode === "move") {
        const dur = blockDrag.endMin - blockDrag.startMin;
        const ns = Math.max(firstHour * 60, Math.min(lastHour * 60 - dur, blockDrag.startMin + deltaMin));
        setBlockDrag((cur) => (cur ? { ...cur, curStart: ns, curEnd: ns + dur } : null));
      } else {
        const ne = Math.max(blockDrag.startMin + 15, Math.min(lastHour * 60, blockDrag.endMin + deltaMin));
        setBlockDrag((cur) => (cur ? { ...cur, curEnd: ne } : null));
      }
    };
    const onUp = () => {
      const snap = blockDrag;
      setBlockDrag(null);
      if (snap.curStart !== snap.startMin || snap.curEnd !== snap.endMin) {
        void run(() => api(`/api/schedule/blocks/${snap.id}`, "PATCH", { start: fmtMin(snap.curStart), end: fmtMin(snap.curEnd) }));
      }
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, [blockDrag, firstHour, lastHour, run]);

  async function previewReflow() {
    try {
      const res = await api<{ moved: number; changes?: { id: number; title_zh: string; title_en: string; old_start: string; old_end: string; new_start: string; new_end: string }[] }>("/api/schedule/reflow?dry_run=true", "POST");
      const changes = res.changes ?? [];
      if (changes.length === 0) {
        toast(t("reflowNone"));
        return;
      }
      setReflowPreview({ changes });
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function timeboxTask(taskId: number, start?: string, end?: string) {
    const ok = await run(() => api("/api/schedule/timebox", "POST", { task_id: taskId, date: viewDate, start: start ?? "", end: end ?? "" }));
    if (ok) toast(t("slottedOk"));
  }

  async function createMeetLink() {
    const res = await run(() => api<{ token: string; path: string }>("/api/schedule/booking-links", "POST", {
      peer_tz: tz.secondary.tz, target_date: viewDate, duration_min: 45,
    }));
    if (res) {
      const full = `${window.location.origin}${res.path}`;
      navigator.clipboard?.writeText(full).catch(() => undefined);
      toast(t("meetLinkCreated"));
    }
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

  const renderBlock = (s: Block) => {
    const dragging = blockDrag?.id === s.id ? blockDrag : null;
    const dispStart = dragging ? fmtMin(dragging.curStart) : s.start;
    const dispEnd = dragging ? fmtMin(dragging.curEnd) : s.end;
    const top = pxAt(toMinutes(dispStart));
    const height = Math.max(pxAt(toMinutes(dispEnd)) - top, 24);
    const compact = height < 38;
    const isTrip = s.kind === "trip";
    const canDrag = s.track === "human" && (s.kind === "focus" || s.kind === "meeting") && s.id > 0;
    const agent = isTrip ? undefined : agentBy[s.agent];
    return (
      <div
        key={s.id}
        className="blk"
        data-block-id={s.id}
        data-kind={s.kind}
        data-conflict={s.conflict}
        data-compact={compact}
        data-dragging={Boolean(dragging) || undefined}
        title={`${b(s.title)} (${dispStart}–${dispEnd})`}
        style={{ top, height }}
        onPointerDown={(e) => {
          if (!canDrag || (e.target as HTMLElement).closest("button,.blk-resize")) return;
          const sm = toMinutes(s.start);
          const em = toMinutes(s.end);
          setBlockDrag({ id: s.id, mode: "move", startMin: sm, endMin: em, origY: e.clientY, curStart: sm, curEnd: em });
        }}
      >
        {isTrip && !compact && <span className="blk-trip-ic" aria-hidden="true"><TripIcon size={14} /></span>}
        {agent && !compact && <MascotAvatar url={agent.avatar_url} name={agent.name} size={18} ring={false} />}
        <div className="blk-t">
          <button type="button" className="blk-title-button" aria-label={`${t("scheduleBlockDetails")} · ${b(s.title)}`}
            onPointerDown={(event) => event.stopPropagation()} onClick={() => setBlockInfo(s)}><strong>{b(s.title)}</strong></button>
          {!compact && (
            <small className="tnum">
              {dispStart}–{dispEnd}
              {isTrip && s.local_hint && ` · ${localizeTzHint(s.local_hint, locale)}`}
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
            onClick={() => openTrip(s.trip_id)}
          >
            <ArrowUpRight size={14} strokeWidth={1.7} />
          </button>
        ) : (
          <button
            type="button"
            className="blk-focus"
            aria-label={`${t("startFocus")} · ${b(s.title)}`}
            title={t("startFocus")}
            onClick={() => focusBlock(s)}
          >
            <Play size={13} strokeWidth={1.65} />
          </button>
        )}
        {s.track === "human" && s.kind === "focus" && !compact && (
          <div className="blk-acts">
            <button type="button" className="blk-btn" aria-label={t("moveBlockLater")} title={t("moveBlockLater")} onClick={() => void nudgeBlock(s, 30)}>+30</button>
            <button
              type="button"
              className="blk-btn"
              title={t("close")}
              aria-label={t("close")}
              onClick={() => void run(() => api<{ ok: boolean; trash_id?: number }>(`/api/schedule/blocks/${s.id}`, "DELETE")).then((res) => {
                if (res) toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
              })}
            >
              <CloseIcon size={11} />
            </button>
          </div>
        )}
        {canDrag && (
          <div
            className="blk-resize"
            title={t("resizeBlock")}
            onPointerDown={(e) => {
              e.stopPropagation();
              const sm = toMinutes(s.start);
              const em = toMinutes(s.end);
              setBlockDrag({ id: s.id, mode: "resize", startMin: sm, endMin: em, origY: e.clientY, curStart: sm, curEnd: em });
            }}
          />
        )}
      </div>
    );
  };

  async function submit(form: HTMLFormElement) {
    const data = new FormData(form);
    const title = String(data.get("title") ?? "").trim();
    const start = String(data.get("start") ?? "");
    const end = String(data.get("end") ?? "");
    if (!title || !start || !end) return;
    await run(() => api("/api/schedule/blocks", "POST", { title, start, end, date: viewDate }));
    form.reset();
    setAdding(false);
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
    <div className="stack-lg">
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
                  else setMonthCursor(state.today.slice(0, 7));
                }}
              />
            </div></div></div></CabinSectionNav>
          </div>
          <div className="row-gap wrap schedule-focus">
            <span className="badge shield tnum">
              <Timer size={13} strokeWidth={1.65} /> {t("todayFocus")} · {t("focusMinutes", { n: state.focus_summary?.today_focus_min ?? 0 })}
            </span>
            <button type="button" className="btn sm" onClick={() => setFocusTarget({ durationMin: 25 })}>
              <Play size={14} strokeWidth={1.65} /> {t("startFocus")}
            </button>
          </div>
        </div>
        <div className="tz-pair">
          {departure && departure.start_date && departureVisible && (
            <button type="button" className="chip pick schedule-departure" title={`${t("jumpDeparture")} · ${b(departure.name)} · ${departure.start_date}`}
              onClick={() => { if (view === "day") setScheduleDate(departure.start_date);
                else if (view === "week") setWeekStart(mondayOf(departure.start_date));
                else setMonthCursor(departure.start_date.slice(0, 7)); }}>
              <TripIcon size={13} /><span>{t("jumpDeparture")}</span><span className="schedule-departure-name">{b(departure.name)}</span><span className="tnum">{departure.start_date}</span>
            </button>
          )}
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
        </div>
        <div className="schedule-tools" data-compact={view !== "day" || undefined}>
          <button type="button" className="btn sm span-2" data-on={drawer === "access"} onClick={() => toggleDrawer("access")}>
            <ShieldCheck size={13} strokeWidth={1.65} /> {t("delegationAccessBtn")}
          </button>
          <button type="button" className="btn sm span-2" data-on={drawer === "peers"} onClick={() => toggleDrawer("peers")}>
            <Users size={13} strokeWidth={1.65} /> {t("delegationPeersBtn")}{sharedPeerCount > 0 ? ` (${sharedPeerCount})` : ""}
          </button>
          {view === "day" && (
            <>
              <button type="button" className="btn sm span-2" data-on={drawer === "pool"} onClick={() => toggleDrawer("pool")}><ClockIcon size={13} /> {t("taskPool")} ({poolTasks.length})</button>
              <button type="button" className="btn sm span-3" data-on={drawer === "scrubber"} onClick={() => toggleDrawer("scrubber")}><GlobeIcon size={13} /> {t("worldScrubber")}</button>
              <button type="button" className="btn sm span-3" data-on={drawer === "ics"} onClick={() => toggleDrawer("ics")}><CalendarSync size={13} strokeWidth={1.65} /> {t("icsImport")}</button>
              <button type="button" className="btn sm span-3" onClick={() => setAdding(!adding)}><PlusIcon size={14} /> {t("addBlock")}</button>
              <button type="button" className="btn sm primary span-3" onClick={() => void previewReflow()}>
                <RefreshIcon size={14} /> {t("reflow")}
              </button>
            </>
          )}
        </div>
      </section>

      {drawer === "access" && <DelegationAccessDrawer />}
      {drawer === "peers" && <PeerSchedulesDrawer />}

      {view === "day" && state.tz_jump && (
        <div className="notice">
          <TripIcon size={15} /> {t("tzJumpBanner", {
            badge: state.tz_jump.badge || "FLIGHT",
            orig: state.tz_jump.origin_city, oo: state.tz_jump.origin_offset,
            dest: state.tz_jump.dest_city, do: state.tz_jump.dest_offset,
          })}
        </div>
      )}

      {view === "day" && conflicts > 0 && <div className="notice warn">{t("conflictsN", { n: conflicts })} <button type="button" className="link" onClick={() => openDock("direct", "tempo")}>{t("askTempo")}</button></div>}

      {view === "day" && drawer === "pool" && (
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
                <button type="button" className="btn sm" onClick={() => void timeboxTask(tk.id)}>{t("slotFree")}</button>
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
            <button type="button" className="btn primary sm" onClick={() => void createMeetLink()}>{t("createMeetLink")}</button>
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
          {state.booking_links.length > 0 && (
            <div className="list">
              {state.booking_links.slice(0, 3).map((bl) => {
                const href = `${window.location.origin}/?meet=${bl.token}`;
                return (
                  <div key={bl.id} className="list-row">
                    <span className="grow small tnum">{bl.target_date} · {bl.duration_min}m · {bl.peer_tz}</span>
                    <button type="button" className="btn sm" onClick={() => { navigator.clipboard?.writeText(href).catch(() => undefined); toast(t("copied")); }}><CopyIcon size={13} /> {t("copy")}</button>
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

      {view === "day" && adding && (
        <form className="card pad form-row" onSubmit={(e) => { e.preventDefault(); void submit(e.currentTarget); }}>
          <input name="title" placeholder={t("blockTitle")} required maxLength={120} />
          <input name="start" type="time" value={addStart} onChange={(e) => setAddStart(e.target.value)} required aria-label={t("start")} />
          <input name="end" type="time" value={addEnd} onChange={(e) => setAddEnd(e.target.value)} required aria-label={t("end")} />
          <button className="btn primary">{t("add")}</button>
        </form>
      )}

      {view === "week" ? <WeekMatrix start={activeWeek} onDay={showDay} onBlock={focusBlock} onTrip={openTrip} /> : view === "month" ? <MonthMatrix month={activeMonth} onDay={showDay} onBlock={focusBlock} onTrip={openTrip} /> : (
      <section className="card tl-wrap">
        {(tz.overlap_secondary.length > 0 || tz.overlap_team.length > 0) && <div className="tl-overlap-legend">
          {tz.overlap_secondary.length > 0 && <span><i data-kind="second" />{t("overlapWith", { city: tzCity(tz.secondary, locale) })}</span>}
          {tz.overlap_team.length > 0 && <span><i data-kind="team" />{t("goldenWindow")}</span>}
        </div>}
        <div className="tl-head">
          <span>{tzCity(tz.home, locale)}</span><span>{tzCity(tz.secondary, locale)}</span>
          <strong>{t("humanTrack")}</strong><strong>{t("agentTrack")}</strong>
        </div>
        <div className="tl" style={{ height: (lastHour - firstHour) * HOUR_PX }}>
          <div className="tl-gutter">
            {hours.slice(0, -1).map((h) => (
              <button
                key={h}
                type="button"
                className="tnum tl-hour-btn"
                style={{ top: (h - firstHour) * HOUR_PX }}
                title={t("addBlock")}
                onClick={() => {
                  setAddStart(`${String(h).padStart(2, "0")}:00`);
                  setAddEnd(`${String(Math.min(23, h + 1)).padStart(2, "0")}:00`);
                  setAdding(true);
                }}
              >
                {String(h).padStart(2, "0")}:00
              </button>
            ))}
          </div>
          <div className="tl-gutter sec">
            {hours.slice(0, -1).map((h) => {
              const c = convert(viewDate, `${String(h).padStart(2, "0")}:00`, tz.home.tz, tz.secondary.tz);
              return <span key={h} className="tnum" style={{ top: (h - firstHour) * HOUR_PX }}>{c.time}{c.delta !== 0 && <sup>{c.delta > 0 ? "+" : ""}{c.delta}d</sup>}</span>;
            })}
          </div>
          <div
            className="tl-tracks"
            onDragOver={(e) => { if (dragTaskId !== null) e.preventDefault(); }}
            onDrop={(e) => {
              if (dragTaskId === null) return;
              e.preventDefault();
              const rect = e.currentTarget.getBoundingClientRect();
              const offsetMin = Math.max(0, Math.round(((e.clientY - rect.top) / HOUR_PX) * 2) * 30);
              const startM = Math.min((lastHour - 1) * 60, firstHour * 60 + offsetMin);
              void timeboxTask(dragTaskId, fmtMin(startM), fmtMin(Math.min(lastHour * 60, startM + 60)));
              setDragTaskId(null);
            }}
          >
            {tz.overlap_secondary.map((w) => <Band key={`s${w.start}`} w={w} kind="second" label={t("overlapWith", { city: tzCity(tz.secondary, locale) })} firstHour={firstHour} lastHour={lastHour} />)}
            {tz.overlap_team.map((w) => <Band key={`t${w.start}`} w={w} kind="team" label={t("goldenWindow")} firstHour={firstHour} lastHour={lastHour} />)}
            {state.tz_jump && (
              <div className="tz-jump-line" style={{ top: Math.max(0, pxAt(toMinutes(state.tz_jump.start))) }}>
                <span>{state.tz_jump.badge} · {state.tz_jump.origin_city} → {state.tz_jump.dest_city}</span>
              </div>
            )}
            {viewDate === state.today && nowMin >= firstHour * 60 && nowMin <= lastHour * 60 && <div className="now" style={{ top: pxAt(nowMin) }}><span className="tnum">{tz.home.local_time}</span></div>}
            <div className="track">{state.schedule.filter((s) => s.track === "human").map(renderBlock)}</div>
            <div className="track">{state.schedule.filter((s) => s.track === "agent").map(renderBlock)}</div>
          </div>
        </div>
        {state.schedule.length === 0 && <Empty>{t("noBlocks")}</Empty>}
      </section>
      )}
      {reflowPreview && (
        <Modal title={t("reflowPreviewTitle")} closeLabel={t("close")} onClose={() => setReflowPreview(null)}>
          <div className="stack">
            <p className="muted small">{t("reflowPreviewHint", { n: reflowPreview.changes.length })}</p>
            <div className="list">
              {reflowPreview.changes.map((c) => (
                <div key={c.id} className="list-row">
                  <strong className="grow">{b({ zh: c.title_zh, en: c.title_en })}</strong>
                  <span className="badge tnum">{c.old_start}–{c.old_end}</span>
                  <span className="muted">→</span>
                  <span className="badge shield tnum">{c.new_start}–{c.new_end}</span>
                </div>
              ))}
            </div>
            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => setReflowPreview(null)}>{t("cancel")}</button>
              <button type="button" className="btn primary" onClick={async () => {
                const ok = await run(() => api("/api/schedule/reflow", "POST"));
                if (ok) { toast(t("reflowApplied")); setReflowPreview(null); }
              }}>{t("reflowApplyBtn")}</button>
            </div>
          </div>
        </Modal>
      )}
      {blockInfo && <Modal title={t("scheduleBlockDetails")} closeLabel={t("close")} onClose={() => setBlockInfo(null)}>
        <div className="stack"><strong>{b(blockInfo.title)}</strong>
          <p className="tnum">{blockInfo.start}–{blockInfo.end}</p>
          {blockInfo.local_hint && <p className="muted small">{localizeTzHint(blockInfo.local_hint, locale)}</p>}
          <div><button type="button" className="btn" onClick={() => { const selected = blockInfo; setBlockInfo(null); selected.kind === "trip" ? openTrip(selected.trip_id) : focusBlock(selected); }}>
            {t(blockInfo.kind === "trip" ? "openInTrips" : "startFocus")}</button></div>
        </div>
      </Modal>}
      {focusTarget && <FocusTimerModal target={focusTarget} onClose={() => setFocusTarget(null)} />}
    </div>
  );
}
