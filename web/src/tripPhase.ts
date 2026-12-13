import type { Project, Shield, TripItem } from "./types";
import { dateIn, zonedInstant } from "./time";

type Phase = "planning" | "upcoming" | "away" | "returning" | "ended";
const DAY_MS = 86400000;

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
