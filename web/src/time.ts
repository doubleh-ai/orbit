/** IANA-timezone helpers built on Intl (DST-correct, no tz database shipped). */

const parts = (ms: number, tz: string) => {
  const out: Record<string, string> = {};
  new Intl.DateTimeFormat("en-US", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  }).formatToParts(new Date(ms)).forEach((p) => (out[p.type] = p.value));
  return out;
};

export function offsetMs(ms: number, tz: string): number {
  const p = parts(ms, tz);
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second) - Math.floor(ms / 1000) * 1000;
}

/** Instant (epoch ms) of a wall-clock time `date HH:MM` in `tz`. */
export function zonedInstant(date: string, hhmm: string, tz: string): number {
  const [y, m, d] = date.split("-").map(Number);
  const [h, mi] = hhmm.split(":").map(Number);
  const wall = Date.UTC(y, m - 1, d, h, mi);
  let guess = wall - offsetMs(wall, tz);
  guess = wall - offsetMs(guess, tz);
  return guess;
}

export function clockIn(ms: number, tz: string): string {
  const p = parts(ms, tz);
  return `${p.hour}:${p.minute}`;
}

export function dateIn(ms: number, tz: string): string {
  const p = parts(ms, tz);
  return `${p.year}-${p.month}-${p.day}`;
}

export function offsetLabel(ms: number, tz: string): string {
  const total = Math.round(offsetMs(ms, tz) / 60000);
  const sign = total >= 0 ? "+" : "-";
  const h = Math.floor(Math.abs(total) / 60);
  const m = Math.abs(total) % 60;
  return `UTC${sign}${h}${m ? ":" + String(m).padStart(2, "0") : ""}`;
}

/** Convert a wall-clock time between zones; returns time and day delta. */
export function convert(date: string, hhmm: string, from: string, to: string): { time: string; delta: number } {
  const ms = zonedInstant(date, hhmm, from);
  const target = dateIn(ms, to);
  const delta = Math.round((Date.parse(target) - Date.parse(date)) / 86400000);
  return { time: clockIn(ms, to), delta };
}

export const toMinutes = (hhmm: string): number => {
  const [h, m] = hhmm.split(":").map(Number);
  return h * 60 + m;
};

export const fmtDuration = (minutes: number): string => `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m`;

export function longDate(date: string, locale: "zh" | "en"): string {
  return new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", {
    timeZone: "UTC", month: "long", day: "numeric", weekday: "long",
  }).format(new Date(date + "T00:00:00Z"));
}

export function shortDate(date: string, locale: "zh" | "en"): string {
  if (!date) return "";
  return new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(
    new Date(date + "T00:00:00Z"),
  );
}
