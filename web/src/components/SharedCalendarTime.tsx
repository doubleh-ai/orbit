import type { SharedFreeSlot, SharedScheduleBlock } from "../types";

export function shiftDate(iso: string, delta: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
}

/** The column belongs to the host. The times and proposal form belong to the viewer. */
export function SharedCalendarTime({ date, slot, city }: {
  date: string;
  slot: SharedFreeSlot | SharedScheduleBlock;
  city?: string;
}) {
  const { day_delta: start, viewer_start: from, viewer_end: to } = slot;
  const end = "end_day_delta" in slot ? slot.end_day_delta ?? start : start;
  if (end !== start) {
    return <span className="tnum">
      {city}<br />
      {shiftDate(date, start).slice(5)} {from}–<br />
      {shiftDate(date, end).slice(5)} {to}
    </span>;
  }
  return <span className="tnum">
    {start !== 0 && <>{shiftDate(date, start).slice(5)}<br /></>}
    {from}–{to}{city && ` ${city}`}
  </span>;
}
