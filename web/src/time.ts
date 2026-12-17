import { useEffect, useState } from "react";
import type { Shield, TzSnap, TzState } from "./types";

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

/** Return null for nonexistent wall times (including spring-forward gaps). */
export function wallTimeSeconds(value: string, tz: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return null;
  const [date, time] = value.split("T");
  const ms = zonedInstant(date, time, tz);
  return dateIn(ms, tz) === date && clockIn(ms, tz) === time ? ms / 1000 : null;
}

export function wallTimeField(seconds: number, tz: string) {
  const ms = seconds * 1000;
  return dateIn(ms, tz) + "T" + clockIn(ms, tz);
}

/** All valid instants for a local minute: none in a DST gap, two in a fold. */
export function localInstants(value: string, tz: string) {
  const wall = Date.parse(value + "Z");
  if (!Number.isFinite(wall) || !tz) return [];
  try {
    return [...new Set([-1, 1].map(day => offsetMs(wall + day * 86400000, tz)))]
      .map(difference => wall - difference)
      .filter(instant => wallTimeField(instant / 1000, tz) === value);
  } catch { return []; }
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

const CITY_ZH: Record<string, string> = {
  SHA: "上海", HKG: "香港", TYO: "东京", SEL: "首尔", ICN: "首尔", SIN: "新加坡",
  LON: "伦敦", PAR: "巴黎", BER: "柏林", NYC: "纽约", LAX: "洛杉矶",
  SYD: "悉尼", AKL: "奥克兰", TPE: "台北", BKK: "曼谷", DXB: "迪拜", UTC: "UTC",
};

export function tzCity(snap: { city: string; city_name?: { zh: string; en: string } }, locale: "zh" | "en"): string {
  if (locale === "zh") return snap.city_name?.zh || CITY_ZH[snap.city] || snap.city;
  return snap.city;
}

const CODE_RE = /\b(SHA|HKG|TYO|SEL|ICN|SIN|LON|PAR|BER|NYC|LAX|SYD|AKL|TPE|BKK|DXB)\b/g;

export function localizeTzHint(hint: string, locale: "zh" | "en"): string {
  if (!hint || locale !== "zh") return hint;
  return hint.replace(CODE_RE, (code) => CITY_ZH[code] || code);
}

const IANA_CITY: Record<string, { zh: string; en: string }> = {
  "Asia/Shanghai": { zh: "上海", en: "Shanghai" },
  "Asia/Hong_Kong": { zh: "香港", en: "Hong Kong" },
  "Asia/Tokyo": { zh: "东京", en: "Tokyo" },
  "Asia/Seoul": { zh: "首尔", en: "Seoul" },
  "Asia/Singapore": { zh: "新加坡", en: "Singapore" },
  "Asia/Taipei": { zh: "台北", en: "Taipei" },
  "Asia/Bangkok": { zh: "曼谷", en: "Bangkok" },
  "Asia/Dubai": { zh: "迪拜", en: "Dubai" },
  "Europe/London": { zh: "伦敦", en: "London" },
  "Europe/Paris": { zh: "巴黎", en: "Paris" },
  "Europe/Berlin": { zh: "柏林", en: "Berlin" },
  "America/New_York": { zh: "纽约", en: "New York" },
  "America/Los_Angeles": { zh: "洛杉矶", en: "Los Angeles" },
  "Australia/Sydney": { zh: "悉尼", en: "Sydney" },
  "Pacific/Auckland": { zh: "奥克兰", en: "Auckland" },
  UTC: { zh: "UTC", en: "UTC" },
};

export function ianaCity(tz: string, locale: "zh" | "en"): string {
  return IANA_CITY[tz]?.[locale] ?? tz.split("/").pop()!.replace(/_/g, " ");
}

/** Format an IANA timezone ID (e.g. "Asia/Shanghai") into a human-friendly localized label ("上海 · UTC+8"). */
export function formatIanaTz(tz: string, locale: "zh" | "en", nowMs: number = Date.now()): string {
  if (!tz) return "";
  const city = ianaCity(tz, locale);
  try {
    const off = offsetLabel(nowMs, tz);
    return city === "UTC" ? "UTC" : `${city} · ${off}`;
  } catch {
    return city;
  }
}

/** Recompute a TzSnap's wall-clock local_time, date, offset, and work/evening/quiet state at `nowMs`. */
export function liveTzSnap(snap: TzSnap, nowMs: number = Date.now()): TzSnap {
  try {
    const local_time = clockIn(nowMs, snap.tz);
    const date = dateIn(nowMs, snap.tz);
    const offset = offsetLabel(nowMs, snap.tz);
    const minute = toMinutes(local_time);
    const state: TzState =
      minute >= 510 && minute < 1170
        ? "work"
        : (minute >= 420 && minute < 510) || (minute >= 1170 && minute < 1380)
          ? "evening"
          : "quiet";
    if (snap.local_time === local_time && snap.date === date && snap.offset === offset && snap.state === state) {
      return snap;
    }
    return { ...snap, local_time, date, offset, state };
  } catch {
    return snap;
  }
}

/** Minute-boundary aligned live epoch ms hook with instant foreground wakeup (iOS PWA / tab resume). */
export function useNowTick(): number {
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    let timer: number | null = null;
    const arm = () => {
      if (timer !== null) window.clearTimeout(timer);
      const now = Date.now();
      const delay = 60_000 - (now % 60_000) + 50;
      timer = window.setTimeout(() => {
        setNowMs(Date.now());
        arm();
      }, delay);
    };
    const onWake = () => {
      if (document.visibilityState === "hidden") return;
      setNowMs(Date.now());
      arm();
    };
    arm();
    document.addEventListener("visibilitychange", onWake);
    window.addEventListener("focus", onWake);
    window.addEventListener("pageshow", onWake);
    return () => {
      if (timer !== null) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onWake);
      window.removeEventListener("focus", onWake);
      window.removeEventListener("pageshow", onWake);
    };
  }, []);
  return nowMs;
}

export function tripStatusLabel(shield: Shield) {
  if (shield.active) return "shieldActive";
  if (shield.days_until === 0) return "shieldToday";
  return shield.days_until === 1 ? "shieldTomorrow" : "shieldIn";
}

export function liveTravelShield(shield: Shield | null, nowMs: number): Shield | null {
  if (!shield?.starts_at || !shield.ends_at || !shield.departure_tz) return shield;
  if (nowMs >= Date.parse(shield.ends_at)) return null;
  const days = (Date.parse(shield.start_date) - Date.parse(dateIn(nowMs, shield.departure_tz))) / 86400000;
  return { ...shield, active: nowMs >= Date.parse(shield.starts_at), days_until: Math.max(0, days) };
}
