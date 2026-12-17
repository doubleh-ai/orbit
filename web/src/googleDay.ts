import { clockIn, dateIn, offsetLabel, offsetMs } from "./time";
import type { Message } from "./types";

export type Query = NonNullable<NonNullable<Message["meta"]>["google_day"]>;
export type Day = { checked?: number; events?: { title: string; start: string; end: string }[]; intervals?: number[][] };
export type Row = { start: number; when: string; title?: string };

// A slow response or a cache hit must not restart the five-minute privacy window.
export function dayPreviewExpiry(checked: number | undefined, started: number, until: number): number {
  const source = checked === undefined ? started : checked * 1000;
  if (!Number.isFinite(source) || source <= 0) return 0;
  return Math.min(Math.min(started, source) + 300000, until ? until * 1000 : Infinity);
}

export function busyIntervals(result: Day) {
  if (!Array.isArray(result.intervals) || !result.intervals.every(pair => Array.isArray(pair) &&
      pair.length === 2 && pair.every(Number.isSafeInteger) && pair[0] < pair[1])) throw new Error();
  return result.intervals;
}

// Normalize to display rows only. Dates without a time are all-day events with an exclusive end date.
export function rowsFor(result: Day, { day, zone, details }: Query): Row[] {
  // Two meetings can share the same wall time even when neither crosses
  // the rollback. Test the alternative instant, including half-hour changes.
  const utcDay = 86400000;
  const boundaries = new Map<number, number>();
  const boundaryOffset = (ms: number) => {
    if (!boundaries.has(ms)) boundaries.set(ms, offsetMs(ms, zone));
    return boundaries.get(ms)!;
  };
  const clock = (ms: number) => {
    const midnight = Math.floor(ms / utcDay) * utcDay;
    const before = boundaryOffset(midnight - utcDay);
    const after = boundaryOffset(midnight + 2 * utcDay);
    if (before === after) return { offset: before, repeated: false };
    const offset = offsetMs(ms, zone);
    const other = offset === before ? after : before;
    return { offset, repeated: offset !== other && offsetMs(ms + offset - other, zone) === other };
  };
  const stamp = (ms: number) => {
    const local = dateIn(ms, zone);
    return (day === local ? "" : local + " ") + clockIn(ms, zone);
  };
  const range = (start: number, end: number) => {
    if (!(start < end)) throw new Error();
    const from = clock(start), to = clock(end);
    const changes = from.offset !== to.offset;
    const left = stamp(start) + (changes ? " " + offsetLabel(start, zone) : "");
    const right = stamp(end) + (changes || from.repeated || to.repeated ? " " + offsetLabel(end, zone) : "");
    return left + " – " + right;
  };
  if (!details) {
    return busyIntervals(result).map(([a, b]) => ({ start: a, when: range(a * 1000, b * 1000) }));
  }
  if (!Array.isArray(result.events)) throw new Error();
  return result.events.map(({ start, end, title }) => {
    const allDay = start.length === 10 && end.length === 10;
    const ms = Date.parse(start);
    return { start: allDay ? -Infinity : ms, title: title.trim(), when: allDay ? "" : range(ms, Date.parse(end)) };
  }).sort((a, b) => a.start - b.start);
}
