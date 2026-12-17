import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { longDate, toMinutes, wallTimeSeconds } from "../time";
import type { Bi, ScheduleSlot, TriageItem } from "../types";
import { CalendarCheck } from "./CalendarCheck";
import { Modal } from "../ui";
import "../styles/today-slot.css";

interface Options {
  original: ScheduleSlot;
  original_timezone?: string;
  duration_min: number;
  timezone: string;
  title: Bi;
  slots: ScheduleSlot[];
  slot_version?: string | null;
  check_day?: string;
  reason?: string;
}

export type SlotReceipt = ScheduleSlot & { block_id: number };

export function TodaySlotSheet({ item, close, saved }: {
  item: TriageItem;
  close: () => void;
  saved: (block: SlotReceipt) => void;
}) {
  const { state, t, b, locale, offline, reload } = useApp();
  const [options, setOptions] = useState<Options>();
  const [day, setDay] = useState("");
  const [start, setStart] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [failed, setFailed] = useState(false);
  const request = useRef(0);
  const base = `/api/triage/${item.id}`;

  async function load(date = "", message = "") {
    const seq = ++request.current;
    setLoading(true);
    setFailed(false);
    setError(message);
    setStart("");
    try {
      const next = await api<Options>(base + "/slots" + (date ? "?date=" + date : ""));
      if (seq !== request.current) return;
      setOptions(next);
      setDay(date || next.slots[0]?.date || next.check_day || state.today);
    } catch (err) {
      if (seq !== request.current) return;
      const gone = err instanceof ApiError && [403, 404, 409, 422].includes(err.status);
      setFailed(true);
      setError(gone ? "todaySlotGone" : "todaySlotLoadFailed");
      if (gone) void reload();
    } finally {
      if (seq === request.current) setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    return () => { request.current++; };
  }, [item.id]);

  const duration = options?.duration_min ?? 0;
  const endMinutes = start ? toMinutes(start) + duration : 0;
  const end = endMinutes > 0 && endMinutes < 1440
    ? String(Math.floor(endMinutes / 60)).padStart(2, "0") + ":" + String(endMinutes % 60).padStart(2, "0") : "";
  const when = options && day && start ? wallTimeSeconds(day + "T" + start, options.timezone) : null;
  const invalid = !start ? "" : !end ? "todaySlotOvernight" : !when || when * 1000 <= Date.now() ? "todayNextTime" : "";
  const busy = loading || saving || offline;
  const canSave = !!options && !!day && !!start && !invalid && !busy && !failed;
  async function confirm() {
    if (!canSave || !options) return;
    setSaving(true);
    setError("");
    try {
      const result = await api<SlotReceipt>(base + "/decide", "POST", {
        action: "approve", slot: { date: day, start, end, timezone: options.timezone },
        slot_version: options.slot_version ?? undefined,
      });
      saved(result);
      await reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        const message = err.message === "occupied" ? "todaySlotConflict"
          : err.message === "calendar changed" ? "todaySlotCalendarChanged"
          : err.message === "unchecked" ? "todaySlotReason_unchecked"
          : err.message === "capacity" ? "todaySlotFull" : "todaySlotChanged";
        await load(day, message);
      } else if (err instanceof ApiError && [403, 404].includes(err.status)) {
        setError("todaySlotGone");
        setFailed(true);
        await reload();
      } else {
        setError(err instanceof ApiError && err.status === 422 ? "todaySlotChanged" : "gUnknown");
        await reload();
      }
    } finally { setSaving(false); }
  }
  const days = [...new Set(options?.slots.map((slot) => slot.date))];
  return <Modal title={t(item.stale ? "todaySlotAction" : "todaySlotChange")} closeLabel={t("close")}
    onClose={() => { if (!saving) close(); }}>
    <form className="today-slot-form" aria-busy={loading || saving} onSubmit={(event) => {
      event.preventDefault();
      void confirm();
    }}>
      <div className="today-slot-info">
        <strong>{b(options?.title ?? item.title)}</strong>
        {options && <small>{t("todaySlotFrom")} · {options.original.date} {options.original.start}–{options.original.end}
          {options.original_timezone && options.original_timezone !== options.timezone && " " + options.original_timezone}</small>}
      </div>
      {error && <p role="alert">{t(error)}</p>}
      {failed && <button type="button" className="btn" disabled={busy} onClick={() => void load(day)}>{t("todaySlotRefresh")}</button>}
      {loading && <p role="status" className="muted small">{t("loading")}</p>}
      {options && <>
        <div className="today-slot-label"><strong>{t("todaySlotHeading")}</strong>
          <span>{t("focusMinutes", { n: duration })} · {options.timezone}</span>
        </div>
        {!failed && !loading && (days.length ? <div className="today-slot-days">
          {days.map((date) => <div key={date} role="group" aria-label={longDate(date, locale)}>
            <div className="today-slot-date">{longDate(date, locale)}</div>
            <div className="today-slot-choices">
              {options.slots.filter((slot) => slot.date === date).map((slot) =>
                <button key={slot.start} type="button" className="today-slot-choice tnum" disabled={busy}
                  aria-pressed={slot.date === day && slot.start === start}
                  onClick={() => { setDay(date); setStart(slot.start); setError(""); }}>
                  {slot.start}–{slot.end}
                </button>)}
            </div>
          </div>)}
        </div> : !options.check_day && !error && <p className="muted small">{t(options.reason === "capacity" ? "todaySlotFull" : "todaySlotNone")}</p>)}
        {!failed && !loading && day && (day === options.check_day || error === "todaySlotReason_unchecked") &&
          <CalendarCheck day={day} zone={options.timezone} disabled={busy} onChecked={() => void load(day)} />}
        <div className="today-slot-fields">
          <label className="field">{t("scheduleDateField")}
            <input type="date" required min={state.today} value={day} disabled={saving || offline}
              onChange={(e) => {
                const value = e.target.value;
                setDay(value);
                setStart("");
                if (value && value >= state.today) void load(value);
                else { request.current++; setLoading(false); setError("todayNextTime"); }
              }} />
          </label>
          <label className="field">{t("todaySlotStart")}
            <input type="time" required value={start} disabled={busy || failed}
              onChange={(e) => { setStart(e.target.value); setError(""); }} />
          </label>
        </div>
      </>}
      {invalid && <p role="alert">{t(invalid)}</p>}
      <div className="today-slot-footer">
        <span className="tnum" aria-live="polite">{canSave ? t("todaySlotEnd", { end }) : ""}</span>
        <button type="button" className="btn ghost" disabled={saving} onClick={close}>{t("cancel")}</button>
        <button type="submit" className="btn primary" disabled={!canSave}>{t("todaySlotSubmit")}</button>
      </div>
    </form>
  </Modal>;
}
