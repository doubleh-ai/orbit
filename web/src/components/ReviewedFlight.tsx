import { useLayoutEffect, useRef, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { currentOfflineEpoch, workspaceSnapshotTime } from "../offlineVault";
import { savedMail, type ReviewedMail } from "../privateInbox";
import type { AppState, TripItem, TripTraveler } from "../types";
import { shortDate } from "../time";
import { mailConnection } from "../mailFacts";
import { shiftDate } from "./SharedCalendarTime";

export function candidates(state: AppState, refs: Set<string>) {
  return state.trip_items.flatMap(item => {
    if (item.kind !== "transit" || item.transport_mode === "rail") return [];
    // Older snapshots have the entry form check but no normalized mail code.
    const code = item.mail_flight_code ?? (item.entry_flight_eligible ? item.badge.toUpperCase().replace(/\s/g, "") : "");
    if (!code || !refs.has(code)) return [];
    const trip = state.projects.find(p => p.id === item.project_id && p.domain === "trip");
    if (!trip) return [];
    const roster: TripTraveler[] = trip.travelers?.length ? trip.travelers : trip.members;
    const assigned = item.travelers || [];
    const people = assigned.length ? roster.filter(p => assigned.includes(p.username)) : roster;
    const stamp = JSON.stringify([trip.id, trip.name, item.id, item.version, item.badge, item.date, item.title,
      item.start, item.end, item.day_offset, item.origin_tz, item.dest_tz, item.travelers,
      trip.members_version, people.map(p => [p.username, p.display_name, p.guest_id, p.role])]);
    return [{ item, trip, people, stamp }];
  });
}

export function FlightTimes({ item }: { item: TripItem }) {
  const { t } = useApp();
  const arrival = item.date ? shiftDate(item.date, item.day_offset) : "";
  return <>
    <small>{t("tripDeparture")} · {item.date} {item.start || "—"} · {item.origin_tz || t("tripZoneUnknown")}</small>
    <small>{t("tripArrival")} · {arrival} {item.end || "—"} · {item.dest_tz || t("tripZoneUnknown")}</small>
  </>;
}

// The normal /state GET can replay an offline snapshot. That cannot confirm an old flight.
export async function latestState(signal: AbortSignal) {
  const fresh = await api<AppState>("/api/state", "GET", undefined, undefined, signal);
  if (signal.aborted || workspaceSnapshotTime(fresh) !== undefined) throw new Error("Offline itinerary");
  return fresh;
}

type Flight = NonNullable<ReviewedMail["flight"]>;

export function flightSelection(match: ReturnType<typeof candidates>[number], checked: string[]): Flight {
  const { trip, item, people } = match;
  const chosen = people.filter(p => people.length === 1 || checked.includes(p.username))
    .sort((a,b) => a.username < b.username ? -1 : a.username > b.username ? 1 : 0);
  return {
    itemId: item.id, version: item.version!, date: item.date, badge: item.badge,
    travelers: chosen.map(p => p.username), membersVersion: trip.members_version,
    guests: chosen.map(p => p.guest_id ?? null),
  };
}

function stillLinked(state: AppState, tripId: number, leg: Flight) {
  const ref = leg.badge.toUpperCase().replace(/[ \t‐-]/g, "");
  const linked = candidates(state, new Set([ref])).find(c => c.item.id === leg.itemId && c.trip.id === tripId);
  if (!linked || !leg.version || !leg.travelers.length) return;
  const current = flightSelection(linked, leg.travelers);
  if (current.version !== leg.version || current.membersVersion !== leg.membersVersion || current.date !== leg.date ||
      current.travelers.length !== leg.travelers.length || current.travelers.some((u,i) =>
        u !== leg.travelers[i] || current.guests[i] !== leg.guests[i])) return;
  return linked;
}

type Connection = NonNullable<ReturnType<typeof mailConnection>>;

export function ConnectionPreview({ value }: { value: Connection }) {
  const { t, locale } = useApp();
  const { next, minutes, scenario } = value;
  return <div className="mail-connection tnum">
    <span title={next.origin_tz}>{next.badge} · {t("gConnectLocal", { day: shortDate(next.date, locale), time: next.start })}</span>
    <span>{t("gConnectPlan", { time: value.original, min: minutes })}</span>
    {scenario && <strong className={scenario.gap <= 0 ? "mail-conflict" : undefined}>
      {t(scenario.gap < 0 ? "gConnectMissed" : scenario.gap === 0 ? "gConnectSame" : "gConnectGap",
        { time: scenario.time, min: Math.abs(scenario.gap) })}
    </strong>}
  </div>;
}

export function ReviewedFlight({ id, tripId, flight, text, excerpt, connectionChanged, onOpen }: {
  id: string; tripId: number; flight: Flight; text: string; excerpt?: boolean; connectionChanged?: boolean; onOpen?: () => void;
}) {
  const { state, t, b, openRecord, offline, reload } = useApp();
  const [notice, setNotice] = useState(connectionChanged ? "gConnectionChanged" : "");
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController>();
  const linked = stillLinked(state, tripId, flight);
  const openingConnection = useRef(false);
  const available = linked && !offline && !excerpt
    ? mailConnection(state, linked.item, flight.travelers, text) : undefined;
  const preview = notice === "gConnectionChanged" ? undefined : available;
  const stale = !linked || notice === "gMailLegChanged";
  // A newer workspace can invalidate this flight while its earlier check is
  // still on the wire or waiting for the local inbox. Never navigate from it.
  useLayoutEffect(() => {
    if (!stale && !offline) return;
    active.current?.abort();
    active.current = undefined;
    setBusy(false);
  }, [stale, offline]);
  useLayoutEffect(() => () => active.current?.abort(), []);
  useLayoutEffect(() => {
    if (!active.current || !openingConnection.current) return;
    active.current.abort();
    active.current = undefined;
    setBusy(false);
    setNotice("gConnectionChanged");
  }, [available?.next.id, available?.next.version, text]);
  async function open(connection?: Connection) {
    if (stale || offline || active.current) return;
    const uid = state.user.id;
    const epoch = currentOfflineEpoch();
    const controller = new AbortController();
    active.current = controller;
    openingConnection.current = !!connection;
    setBusy(true);
    setNotice("");
    const current = () => !controller.signal.aborted && currentOfflineEpoch() === epoch;
    const timer = window.setTimeout(() => {
      if (!current()) return;
      controller.abort();
      active.current = undefined;
      setBusy(false);
      setNotice("gMailVerifyFailed");
    }, 16000);
    try {
      const fresh = await latestState(controller.signal);
      if (!current()) return;
      const currentLeg = stillLinked(fresh, tripId, flight);
      if (fresh.user.id !== uid || !currentLeg) {
        setNotice("gMailLegChanged"); void reload(); return;
      }
      const saved = await savedMail(uid, id);
      if (!current()) return;
      if (!saved || saved.text !== text.trim() || saved.tripId !== tripId ||
          saved.mail?.flight?.itemId !== flight.itemId || saved.mail.flight.version !== flight.version) {
        setNotice("gMailMissing"); return;
      }
      if (connection) {
        const now = mailConnection(fresh, currentLeg.item, flight.travelers, saved.text);
        if (!now || now.next.id !== connection.next.id || now.next.version !== connection.next.version) {
          setNotice("gConnectionChanged"); void reload(); return;
        }
      }
      onOpen?.();
      openRecord({ cabin: "trips", id: tripId, itemId: flight.itemId,
        reviewedConnection: connection && { id: connection.next.id, version: connection.next.version! },
        reviewedArrivalVersion: flight.travelers.includes(fresh.user.username) ? flight.version : undefined });
    } catch { if (current()) setNotice("gMailVerifyFailed"); }
    finally {
      clearTimeout(timer);
      if (active.current === controller) { active.current=undefined; setBusy(false); }
    }
  }
  return <div className="mail-linked-flight stack">
    <strong>{flight.badge} · {flight.date} <span> · {flight.travelers.map(name => "@"+name).join(" / ")}</span></strong>
    {stale ? <span role="alert" className="mail-stale">{t("gMailLegChanged")}</span> : <>
      {onOpen && <><span>{b(linked.trip.name)} · {b(linked.item.title)}</span><FlightTimes item={linked.item}/></>}
      {notice && <span role="alert">{t(notice)}</span>}
      {offline && <small>{t("searchOffline")}</small>}
      {preview && <ConnectionPreview value={preview}/>}
      <div className="mail-flight-actions">
        <button type="button" className={`btn sm mail-original-flight${preview ? "" : " primary"}`}
          disabled={busy || offline || notice==="gMailMissing"} onClick={() => void open()}>{t(busy?"gLoading":"gGoTrip")}</button>
        {preview && <button type="button" className="btn sm primary mail-check-connection"
          disabled={busy || notice==="gMailMissing"} onClick={() => void open(preview)}>{t("gCheckConnection")}</button>}
      </div>
    </>}
  </div>;
}
