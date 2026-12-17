import { offsetLabel, wallTimeSeconds } from "../time";
import type { TripItem } from "../types";
import "../styles/trip-day-clock.css";

type Leg = Pick<TripItem, "start" | "end" | "day_offset" | "origin_tz" | "dest_tz" | "date" |
  "origin_code" | "dest_code" | "transport_mode">;

export function relativeDate(date: string, offset: number) {
  if (!date || !Number.isFinite(Date.parse(date))) return "";
  return new Date(Date.parse(date) + offset * 86400000).toISOString().slice(0, 10);
}

// The booking stores two wall clocks. A day belongs to the departure date,
// but the arrival offset must be resolved on the arrival date, even across DST.
export function legEndpoint(item: Leg, arrival: boolean, day = item.date) {
  const date = arrival ? relativeDate(day, item.day_offset || 0) : day;
  const zone = arrival ? item.dest_tz : item.origin_tz;
  const clock = arrival ? item.end : item.start;
  const code = item.transport_mode === "rail" ? "" : arrival ? item.dest_code : item.origin_code;
  const local = date && zone && clock ? wallTimeSeconds(date + "T" + clock, zone) : null;
  return { date, zone, clock, code, offset: local === null ? "" : offsetLabel(local * 1000, zone) };
}

export function DayTransitTime({ item, t }: { item: Leg; t: (key: string) => string }) {
  const endpoint = (arrival: boolean) => {
    const { date, zone, clock, code, offset } = legEndpoint(item, arrival);
    const label = t(arrival ? "tripArrival" : "tripDeparture");
    const delta = arrival && item.day_offset ? (item.day_offset > 0 ? "+" : "") + item.day_offset + "d" : "";
    return <span className="trip-day-end" role="group" aria-label={label} title={[label, code, date, clock, zone].filter(Boolean).join(" ")}>
      <span>{code || label} {clock || "—"}{delta && <sup>{delta}</sup>}</span>
      <small>{delta && date && <time dateTime={date}>{date.slice(5)}</time>} {offset || zone || t("tripZoneUnknown")}</small>
    </span>;
  };
  return <span className="tnum when when-range trip-day-clock">
    {endpoint(false)}
    {item.end && <><span aria-hidden="true">→</span>{endpoint(true)}</>}
  </span>;
}
