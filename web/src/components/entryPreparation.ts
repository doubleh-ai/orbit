import type { Project, TripItem } from "../types";

export type EntryDestination = "jp" | "th" | "sg";
export const entryTemplates = {
  jp: {
    timezone: "Asia/Tokyo", revision: "1", reviewed: "2026-12-14", expires: "2027-03-14",
    official: "https://www.vjw.digital.go.jp/",
    guide: "https://services.digital.go.jp/en/visit-japan-web/guide/",
  },
  th: {
    timezone: "Asia/Bangkok", revision: "1", reviewed: "2026-12-14", expires: "2027-03-14",
    official: "https://tdac.immigration.go.th/arrival-card/#/home",
    guide: "https://tdac.immigration.go.th/manual/en/",
    faq: "https://tdac.immigration.go.th/manual/en/faq.html",
    alternateTiming: "https://hongkong.thaiembassy.org/en/page/entry-regulation?menu=5d84804a15e39c03c800281b",
  },
  sg: {
    timezone: "Asia/Singapore", revision: "1", reviewed: "2026-12-14", expires: "2027-03-14",
    official: "https://eservices.ica.gov.sg/sgarrivalcard/",
    guide: "https://www.ica.gov.sg/information-and-e-services/entry-and-departure/entering-singapore/sg-arrival-card-with-electronic-health-declaration",
    advisory: "https://www.ica.gov.sg/about-ica/news-and-publications/public-advisories/visiting-singapore",
  },
} as const;

export function entryDestination(trip: Project): EntryDestination | undefined {
  const name = `${trip.destination.zh} ${trip.destination.en}`;
  if (/\b(?:japan|tokyo|kyoto|sapporo|osaka)\b|日本|東京|东京|京都|札幌|大阪/i.test(name)) return "jp";
  if (/\b(?:thailand|bangkok|phuket|chiang mai|pattaya|krabi|koh samui)\b|泰国|泰國|曼谷|普吉|清迈|清邁|芭堤雅|苏梅/i.test(name)) return "th";
  if (/\bsingapore\b|新加坡/i.test(name)) return "sg";
  if (trip.timezone === "Asia/Tokyo") return "jp";
  if (trip.timezone === "Asia/Singapore") return "sg";
  // Bangkok's IANA zone can also represent nearby countries. Require a destination match.
}

const DAY_MS = 86400000;

export function shiftEntryDate(date: string, days: number): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date) || !Number.isInteger(days)) return "";
  const stamp = Date.parse(date);
  if (!Number.isFinite(stamp) || new Date(stamp).toISOString().slice(0, 10) !== date) return "";
  const shifted = new Date(stamp + days * DAY_MS);
  return Number.isFinite(shifted.getTime()) ? shifted.toISOString().slice(0, 10) : "";
}

export function localEntryDate(timestamp: number, timezone: string): string {
  const parts = new Intl.DateTimeFormat("en", {
    timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(timestamp);
  const values = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return `${values.year}-${values.month}-${values.day}`;
}

export function entryWindow(arrival: string, today: string) {
  const from = shiftEntryDate(arrival, -2);
  if (!from) return null;
  return { from, to: arrival, status: today < from ? "early" : today > arrival ? "past" : "open" } as const;
}

export function entryArrival(item?: TripItem) {
  return item ? shiftEntryDate(item.date, item.day_offset || 0) : "";
}

export function firstNightMatch(item: TripItem, arrival: string): boolean | undefined {
  if (!shiftEntryDate(arrival, 0)) return undefined;
  const nights = Math.max(1, (item.end_day || 0) - item.day);
  const checkout = shiftEntryDate(item.date, nights);
  return checkout ? item.date <= arrival && arrival < checkout : undefined;
}
