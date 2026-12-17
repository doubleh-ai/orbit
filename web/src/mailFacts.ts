import type { AppState, TripItem } from "./types";
import { localInstants } from "./time";
import { shiftDate } from "./components/SharedCalendarTime";

function flightCodes(raw: string) {
  const refs = new Set<string>();
  const reference = /(?:\b(?:pnr|record locator|booking (?:ref(?:erence)?|code|id|no\.?|number)|confirmation (?:code|number)|ticket (?:no\.?|number)|passport)|订座(?:编号)?|预订(?:号|编号)|票号|订单号|护照号|予約番号)[ \t]*[:=#]?[ \t]*$/i;
  const cue = /(?:\bflight(?: (?:no\.?|number))?|航班号?|便名)[ \t]*[:#]?[ \t]*$/i;
  for (const hit of raw.matchAll(/\b([a-z][a-z0-9]|\d[a-z])([ \t]+|[-‐]?)(\d{1,4}[a-z]?)\b/gi)) {
    const [, carrier, gap, number] = hit;
    const before = raw.slice(Math.max(0, hit.index! - 64), hit.index);
    if (reference.test(before)) continue;
    if (gap) {
      const after = raw.slice(hit.index! + hit[0].length, hit.index! + hit[0].length + 24);
      if (/^(?::\d{2}|[-/.]\d{1,2}\b|[ \t]*(?:minutes?|mins?|hours?|hrs?|days?|kg|km)\b)/i.test(after)) continue;
      // IN and AT can also be carrier codes. Keep compact codes and explicit
      // flight labels, but don't offer an itinerary match for "in 20 minutes".
      if (/^[ \t]/.test(gap) && /^(?:in|on|at|by|to|of|or|is|as|if|an|am|pm|up|no|id)$/i.test(carrier)
          && !cue.test(before)) continue;
    }
    refs.add((carrier + number).toUpperCase());
  }
  return refs;
}

// Extract evidence only. Repeated flight numbers and arrow-separated ranges do not establish
// a passenger, change type or date, and never authorize an itinerary edit.
export function facts(text: string) {
  const raw = text.normalize("NFKC");
  const flights = flightCodes(raw);
  const passengers = Array.from(raw.matchAll(/(?:passenger(?: name)?|旅客(?:姓名)?|乘机人|乗客)\s*:\s*([^\n,|;·]{1,60})/gi))
    .map(([, who]) => who.trim());
  // Read each complete timestamp once. An offset such as +08:00 is part of
  // the preceding clock, never a second departure. Keep explicit day markers.
  const day = /(?:\+[12](?:[ \t]*(?:d(?:ays?)?\b|天))?(?![\d:])|次日|翌日|next day\b)/.source;
  const zone = /(?:Z\b|(?:GMT|UTC)(?:[ \t]*[+−-][ \t]*\d{1,2}(?::?[0-5]\d)?)?\b|[+−-]\d{2}:?[0-5]\d(?!\d)|(?:JST|KST|CST|[EPCM][SD]T)\b|北京时间|东京时间|当地时间)/.source;
  const marker = "(?:" + zone + "|" + day + ")";
  const point = new RegExp([
    /(?<![\d+−-])(?<!\d:)(?:(?:次日|翌日|当日|next day\b)[ \t]*)?/.source,
    /(?:(?:\d{4}[-/.年])?\d{1,2}[-/.月]\d{1,2}日?[T ]*)?/.source,
    /(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:\.\d+)?)?(?!\d)(?:[ \t]?[AP]M\b)?/.source,
    "(?:[ \\t]*(?:" + marker + "|\\([ \\t]*" + marker + "[ \\t]*\\))){0,2}",
  ].join(""), "gi");
  const points = Array.from(raw.matchAll(point)).filter(hit =>
    !/(?:GMT|UTC)[ \t]*[+−-][ \t]*$/i.test(raw.slice(Math.max(0, hit.index! - 16), hit.index)));
  const pairs = new Set<string>();
  const times: string[] = [];
  for (let i = 0; i < points.length; i++) {
    const from = points[i], to = points[i + 1];
    const gap = to && raw.slice(from.index! + from[0].length, to.index);
    if (gap && /^\s*(?:→|->|改为|改至|改成|变更为|调整至|to)\s*$/i.test(gap)) {
      pairs.add(from[0] + " → " + to[0]);
      i++;
    } else times.push(from[0]);
  }
  const routes = raw.match(/\b[A-Z]{3}\s*(?:→|->|–|-)\s*[A-Z]{3}\b/g) || [];
  const fields = [...new Set([...passengers, ...flights, ...routes, ...times])];
  return { flights, fields, pairs: [...pairs], routes, clocks: points.length };
}

function minute(date: string, clock: string, zone: string) {
  const instants = localInstants(date + "T" + clock, zone);
  return instants.length === 1 ? instants[0] / 60000 : undefined;
}

function startsAt(item: TripItem, airport: string) {
  if (item.origin_code && item.origin_code !== airport) return false;
  // City aliases may resolve to the wrong airport. Require a literal code on the origin side.
  const origins = [item.title.zh, item.title.en].flatMap(title => {
    const route = title.toUpperCase().split(/\s*(?:→|->|⇒|—|–)\s*/);
    return route.length === 2 ? route[0].match(/\b[A-Z]{3}\b/g) ?? [] : [];
  });
  return origins.includes(airport);
}

// Only the itinerary is used to select a leg. Mail stays on this device and can
// illustrate a timing conflict, never set the actual arrival or start tracking.
export function mailConnection(state: AppState, item: TripItem, travelers: string[], text: string) {
  const user = state.user.username;
  const airport = item.dest_code;
  if (!travelers.includes(user) || !airport || !item.version || !item.date || !item.start || !item.end ||
      !item.mail_flight_code || !item.duration_min || item.duration_min <= 0) return;
  const trip = state.projects.find(p => p.id === item.project_id);
  if (!trip || ["completed", "archived", "cancelled", "canceled"].includes(trip.status)) return;
  const day = shiftDate(item.date, item.day_offset);
  const arrival = minute(day, item.end, item.dest_tz);
  if (arrival === undefined) return;
  const nearby = state.trip_items.flatMap(c => {
    if (c.project_id !== item.project_id || c.id === item.id || c.kind !== "transit" || c.date !== day ||
        (c.travelers?.length && !c.travelers.includes(user)) || c.origin_tz !== item.dest_tz) return [];
    const departure = minute(day, c.start, c.origin_tz);
    return departure !== undefined && departure >= arrival && departure - arrival <= 360 ? [{ next: c, departure }] : [];
  });
  if (nearby.length !== 1) return;
  const { next, departure } = nearby[0];
  if (!next.version || !next.end || !next.badge || !startsAt(next, airport) ||
      !(next.transport_mode === "rail" || next.mail_flight_code)) return;
  const end = minute(shiftDate(next.date, next.day_offset), next.end, next.dest_tz);
  if (end === undefined || departure >= end || departure * 60000 <= Date.now()) return;

  const evidence = facts(text);
  if (evidence.flights.size !== 1 || !evidence.flights.has(item.mail_flight_code) ||
      evidence.routes.some(r => !r.startsWith(item.origin_code || "?") || !r.endsWith(airport))) return;
  const base = { next, original: item.end, minutes: departure - arrival };
  // Avoid treating a departure range, another date, an explicit zone or
  // multiple clocks as a same-day change. The booking remains the baseline.
  const pair = evidence.pairs[0]?.match(/^(\d\d:\d\d) → (\d\d:\d\d)$/);
  let scenario: { time: string; gap: number } | undefined;
  if (evidence.clocks === 2 && pair && pair[1] === item.end && pair[2] > item.end &&
      !/(?:\d{1,4}[-/.月]\d{1,2}|次日|翌日|next day|\bto\b|[A-Za-z]+\/[A-Za-z_]+)/i.test(text)) {
    const proposed = minute(day, pair[2], item.dest_tz);
    if (proposed !== undefined) scenario = { time: pair[2], gap: departure - proposed };
  }
  return { ...base, scenario };
}
