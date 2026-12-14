import type { Project, Shield, TripItem } from "./types";
import { dateIn, zonedInstant } from "./time";

type Phase = "planning" | "upcoming" | "away" | "returning" | "ended";
const DAY_MS = 86400000;

/** Keep bookings and the day timeline in sync without filtering the map or shared data. */
export function tripHistory(items: TripItem[], zone: string, now: number, closed: boolean) {
  const past = new Set<number>();
  const remainingDays = new Set<number>();
  const localDates = new Map<string, string>();
  function today(tz: string) {
    if (!localDates.has(tz)) localDates.set(tz, dateIn(now, tz));
    return localDates.get(tz)!;
  }
  for (const item of items) {
    if (item.kind === "checklist") continue;
    const stay = item.kind === "stay";
    const lastDay = stay ? Math.max(item.day + 1, item.end_day || 0) : item.day;
    const offset = stay ? lastDay - item.day : item.day_offset || 0;
    const tz = item.dest_tz || item.origin_tz || zone;
    const start = Date.parse(item.date);
    if (closed) {
      past.add(item.id);
      continue;
    }
    if (!Number.isFinite(start)) {
      // An undated plan has no trustworthy cutoff.
      for (let day = item.day; day <= lastDay; day++) remainingDays.add(day);
      continue;
    }
    const dayAt = (delta: number) => new Date(start + delta * DAY_MS).toISOString().slice(0, 10);
    const endDate = dayAt(offset);
    const localDay = today(tz);
    // Arrival is in the destination zone. Without a checkout/finish time, keep the day visible.
    const finished = endDate < localDay || (endDate === localDay && /^\d{2}:\d{2}$/.test(item.end)
      && zonedInstant(endDate, item.end, tz) <= now);
    if (finished) {
      past.add(item.id);
    } else if (stay) {
      // A multi-night booking stays visible, but earlier nights shouldn't reopen old days.
      for (let day = item.day; day <= lastDay; day++) {
        if (dayAt(day - item.day) >= localDay) remainingDays.add(day);
      }
    } else {
      remainingDays.add(item.day);
    }
  }
  return { past, remainingDays };
}

export function tripPhase(trip: Project, items: TripItem[], username: string, home: string, now: number, shield: Shield | null) {
  const mine = items.filter((item) => item.kind !== "checklist" && !item.packing_category
    && (!item.travelers?.length || item.travelers.includes(username)) && item.date);
  const flights = mine.filter((item) => item.kind === "transit" && item.travelers?.includes(username))
    .sort((a, b) => a.date.localeCompare(b.date) || a.start.localeCompare(b.start));
  // Don't mistake a connection or another person's itinerary for my trip boundary.
  const outbound = flights[0];
  const last = flights[flights.length - 1];
  const inbound = last && last !== outbound &&
    ((last.dest_tz === home && last.origin_tz && last.origin_tz !== home)
    || (outbound?.origin_code && last.dest_code === outbound.origin_code)) ? last : undefined;
  const arrival = inbound?.day_offset ? new Date(Date.parse(inbound.date) + inbound.day_offset * DAY_MS).toISOString().slice(0, 10) : inbound?.date;
  const start = shield?.start_date || outbound?.date || trip.start_date;
  const end = shield?.end_date || arrival || trip.end_date;
  const startToday = dateIn(now, shield?.departure_tz || outbound?.origin_tz || trip.timezone || home);
  const endToday = dateIn(now, inbound?.dest_tz || trip.timezone || home);
  const daysToGo = (Date.parse(start) - Date.parse(startToday)) / DAY_MS;
  const departure = shield?.starts_at ? Date.parse(shield.starts_at)
    : outbound?.start ? zonedInstant(start, outbound.start, outbound.origin_tz || trip.timezone || home) : null;
  const until = shield?.ends_at ? Date.parse(shield.ends_at)
    : inbound?.end ? zonedInstant(end, inbound.end, inbound.dest_tz || trip.timezone || home) : null;
  const closed = ["completed", "archived", "cancelled", "canceled"].includes(trip.status.toLowerCase());
  const phase: Phase = closed || (until ? now >= until : end && endToday > end) ? "ended"
    : !start || daysToGo > 7 ? "planning"
    : daysToGo > 0 || (departure && now < departure) ? "upcoming"
    : (inbound && dateIn(now, inbound.origin_tz || trip.timezone || home) >= inbound.date) || (end === endToday && start !== end) ? "returning"
    : end || start === startToday ? "away" : "planning";
  const next = phase === "ended" ? undefined : mine.map((item) => {
    const tz = item.origin_tz || item.dest_tz || trip.timezone || home;
    const time = /^\d{2}:\d{2}$/.test(item.start) ? item.start : "23:59";
    return { item, ms: zonedInstant(item.date, time, tz) };
  }).filter(({ ms }) => ms + 60000 > now).sort((a, b) => a.ms - b.ms)[0]?.item;
  return { phase, start, end, next, traveling: phase === "away" || phase === "returning" };
}
