import { useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { clockIn, fmtDuration, offsetLabel, shortDate, zonedInstant } from "../time";
import type { TripItem } from "../types";
import { Empty, Modal, TzDot } from "../ui";
import { Monogram } from "./MascotAvatar";
import { BedIcon, CheckIcon, MapPinIcon, PlusIcon, ShieldIcon, TripIcon } from "./Icons";

function Transit({ item, date }: { item: TripItem; date: string }) {
  const { b, t, locale } = useApp();
  const codes = `${item.title.en} ${item.title.zh}`.match(/\b[A-Z]{3}\b/g) ?? [];
  const depart = zonedInstant(date, item.start, item.origin_tz);
  const arriveDate = item.day_offset ? new Date(Date.parse(date) + item.day_offset * 86400000).toISOString().slice(0, 10) : date;
  const arrive = zonedInstant(arriveDate, item.end, item.dest_tz);
  return (
    <article className="pass card" aria-label={b(item.title)}>
      <div className="pass-main">
        <div className="pass-end">
          <small>{item.origin_tz.split("/").pop()?.replace("_", " ")}</small>
          <strong className="tnum">{codes[0] ?? "—"}</strong>
          <span className="tnum big">{clockIn(depart, item.origin_tz)}</span>
          <small className="tnum">{offsetLabel(depart, item.origin_tz)}</small>
        </div>
        <div className="pass-mid">
          <span className="badge tnum">{item.badge}</span>
          <div className="route"><i /><TripIcon size={18} /><i /></div>
          <small className="tnum">{item.duration_min !== null ? fmtDuration(item.duration_min) : ""}</small>
        </div>
        <div className="pass-end right">
          <small>{item.dest_tz.split("/").pop()?.replace("_", " ")}</small>
          <strong className="tnum">{codes[1] ?? "—"}</strong>
          <span className="tnum big">{clockIn(arrive, item.dest_tz)}{item.day_offset > 0 && <sup>+{item.day_offset}d</sup>}</span>
          <small className="tnum">{offsetLabel(arrive, item.dest_tz)}</small>
        </div>
      </div>
      <footer><span>{b(item.title)}</span><span className="muted">{b(item.meta)} · {shortDate(date, locale)} · {t("localTimes")}</span></footer>
    </article>
  );
}

export function TripsView() {
  const { state, t, b, locale, run, toast } = useApp();
  const trips = state.projects.filter((p) => p.domain === "trip");
  const [pid, setPid] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const trip = trips.find((p) => p.id === pid) ?? trips[0];
  const items = trip ? state.trip_items.filter((i) => i.project_id === trip.id) : [];
  const canWrite = trip ? trip.role !== "viewer" : false;

  async function create(form: HTMLFormElement) {
    const d = new FormData(form);
    const body = {
      name: String(d.get("name")).trim(), domain: "trip", timezone: String(d.get("timezone")), destination: String(d.get("destination")).trim(),
      start_date: String(d.get("start") ?? ""), end_date: String(d.get("end") ?? ""),
    };
    if (!body.name) return;
    const made = await run(() => api<{ id: number }>("/api/projects", "POST", body));
    if (made) setPid(made.id);
    setCreating(false);
  }

  const modal = creating && (
    <Modal title={t("newTrip")} closeLabel={t("close")} onClose={() => setCreating(false)}>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); void create(e.currentTarget); }}>
        <input name="name" placeholder={t("tripName")} required maxLength={60} autoFocus />
        <input name="destination" placeholder={t("destination")} maxLength={60} />
        <label className="field">{t("destTz")}<select name="timezone" defaultValue="Asia/Tokyo">{state.timezones.catalog.map((c) => <option key={c.tz} value={c.tz}>{c.city} · {c.tz} · {c.offset}</option>)}</select></label>
        <div className="form-row"><input name="start" type="date" aria-label={t("start")} /><input name="end" type="date" aria-label={t("end")} /></div>
        <div className="row-gap end"><button type="button" className="btn" onClick={() => setCreating(false)}>{t("cancel")}</button><button className="btn primary">{t("create")}</button></div>
      </form>
    </Modal>
  );

  if (!trip) return <div className="stack-lg"><Empty>{t("noTrips")}</Empty><button type="button" className="btn primary" onClick={() => setCreating(true)}><PlusIcon size={16} /> {t("newTrip")}</button>{modal}</div>;

  const transit = items.filter((i) => i.kind === "transit");
  const stays = items.filter((i) => i.kind === "stay");
  const checklist = items.filter((i) => i.kind === "checklist");
  const days = Array.from(new Set(items.filter((i) => i.kind === "activity" || i.day >= 1).map((i) => i.day).filter((d) => d >= 1))).sort((a, c) => a - c);
  const dayDate = (n: number) => (trip.start_date ? new Date(Date.parse(trip.start_date) + (n - 1) * 86400000).toISOString().slice(0, 10) : "");
  const shield = state.travel_shield?.project_id === trip.id ? state.travel_shield : null;
  const home = state.timezones.home.city;

  async function addItem(form: HTMLFormElement, kind: "activity" | "checklist", day: number) {
    const d = new FormData(form);
    const title = String(d.get("title") ?? "").trim();
    if (!title) return;
    await run(() => api(`/api/trips/${trip.id}/items`, "POST", { kind, title, day_index: day, start_time: String(d.get("time") ?? "") }));
    form.reset();
  }

  return (
    <div className="stack-lg">
      <section className="toolbar wrap">
        <div className="chips">
          {trips.map((p) => <button type="button" key={p.id} className="chip pick" data-on={p.id === trip.id} onClick={() => setPid(p.id)}><TripIcon size={14} /> {b(p.name)}</button>)}
        </div>
        <button type="button" className="btn" onClick={() => setCreating(true)}><PlusIcon size={16} /> {t("newTrip")}</button>
      </section>

      <section className="card pad trip-head">
        <div className="grow">
          <h2>{b(trip.name)}</h2>
          <p className="muted"><MapPinIcon size={14} /> {b(trip.destination)} · <span className="tnum">{shortDate(trip.start_date, locale)} – {shortDate(trip.end_date, locale)}</span></p>
          <div className="row-gap wrap">
            <span className="badge pin">{t("pinned")} {trip.timezone} · {offsetLabel(Date.now(), trip.timezone)}</span>
            {shield && <span className="badge shield"><ShieldIcon size={13} /> {t("shieldOn")}</span>}
            {trip.visibility === "shared" && <span className="badge">{t("sharedLive")}</span>}
          </div>
        </div>
        <div className="members">
          {trip.members.map((m) => (
            <span key={m.username} className="member"><Monogram name={m.display_name} size={30} />
              <span className="member-meta"><strong>{m.display_name}</strong><small className="tnum"><TzDot state={m.timezone.state} /> {m.timezone.city} {m.timezone.local_time}</small></span></span>
          ))}
        </div>
      </section>

      <div className="grid-2 trip-grid">
        <section className="stack">
          <div className="sec-hd"><h3>{t("flightsStays")}</h3></div>
          {transit.map((i) => <Transit key={i.id} item={i} date={dayDate(i.day)} />)}
          {stays.map((i) => (
            <article key={i.id} className="card pad stay">
              <span className="kpi-ic"><BedIcon size={18} /></span>
              <div className="grow"><strong>{b(i.title)}</strong><p className="muted">{b(i.meta)}</p></div>
              <span className="badge tnum">{i.badge}</span>
            </article>
          ))}
          {transit.length + stays.length === 0 && <Empty>{t("noBookings")}</Empty>}

          <div className="sec-hd"><h3>{t("checklist")}</h3><span className="muted tnum">{checklist.filter((c) => c.checked).length}/{checklist.length}</span></div>
          <div className="card list">
            {checklist.map((c) => (
              <label key={c.id} className="list-row check">
                <input type="checkbox" checked={c.checked} disabled={!canWrite} onChange={(e) => run(() => api(`/api/trips/items/${c.id}`, "PATCH", { checked: e.target.checked }))} />
                <span className="box"><CheckIcon size={14} /></span>
                <span className="grow" data-done={c.checked}>{b(c.title)}</span>
                {c.assignee && <small className="muted">{c.assignee}</small>}
              </label>
            ))}
            {canWrite && (
              <form className="list-row" onSubmit={(e) => { e.preventDefault(); void addItem(e.currentTarget, "checklist", 0); }}>
                <input name="title" className="plain" placeholder={t("addItem")} maxLength={120} aria-label={t("addItem")} />
                <button className="btn ghost sm"><PlusIcon size={14} /></button>
              </form>
            )}
          </div>
        </section>

        <section className="stack">
          <div className="sec-hd"><h3>{t("itinerary")}</h3><span className="muted">{t("destLocal", { tz: trip.timezone.split("/").pop() ?? "" })}</span></div>
          {days.length === 0 && <Empty>{t("noStops")}</Empty>}
          {days.map((n) => (
            <div key={n} className="card day">
              <header><strong>{t("dayN", { n })}</strong><small className="tnum">{shortDate(dayDate(n), locale)}</small></header>
              <ol>
                {items.filter((i) => i.day === n && i.kind !== "checklist").map((i) => (
                  <li key={i.id} data-kind={i.kind}>
                    <span className="tnum when">{i.start || "—"}</span>
                    <span className="grow"><strong>{b(i.title)}</strong>{(i.meta.zh || i.meta.en) && <small className="muted"> · {b(i.meta)}</small>}</span>
                    {i.home_hint && <small className="tnum hint">{i.home_hint.time} {i.home_hint.city}{i.home_hint.day_delta !== 0 && ` ${i.home_hint.day_delta > 0 ? "+" : ""}${i.home_hint.day_delta}d`}</small>}
                  </li>
                ))}
              </ol>
              {canWrite && (
                <form className="form-row compact" onSubmit={(e) => { e.preventDefault(); void addItem(e.currentTarget, "activity", n); }}>
                  <input name="time" type="time" aria-label={t("start")} />
                  <input name="title" placeholder={t("addStop")} maxLength={120} aria-label={t("addStop")} />
                  <button className="btn ghost sm"><PlusIcon size={14} /></button>
                </form>
              )}
            </div>
          ))}
          <p className="muted small">{t("homeHint", { city: home })}</p>
          {canWrite && days.length === 0 && <button type="button" className="btn" onClick={() => toast(t("askRoamHint"))}>{t("askRoam")}</button>}
        </section>
      </div>
      {modal}
    </div>
  );
}
