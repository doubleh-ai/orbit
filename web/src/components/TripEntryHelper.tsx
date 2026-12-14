import { useEffect, useState } from "react";
import { Copy, ExternalLink } from "lucide-react";
import { useApp } from "../ctx";
import { Select } from "../ui";
import { useUiState } from "../uiCache";
import { isTemporaryDevice } from "../devicePrivacy";
import type { Project, TripItem, TripTraveler } from "../types";
import { JapanEntrySheet } from "./JapanEntrySheet";
import { EntryDestinationSheet, EntryTemplateNotice } from "./EntryDestinationSheet";
import { entryArrival, entryDestination, entryTemplates, firstNightMatch, localEntryDate, type EntryDestination } from "./entryPreparation";
import "./entry-preparation.css";

export type Journey = { arrival: string; flight: string; stay: string; address: string; phone: string; duration: string };
export type Personal = { name: string; family: string; given: string; passport: string; nationality: string; birth: string; expiry: string };
const blankPersonal: Personal = { name: "", family: "", given: "", passport: "", nationality: "", birth: "", expiry: "" };
const japanAirports = new Set(["NRT", "HND", "KIX", "ITM", "CTS", "NGO", "FUK", "OKA", "HIJ", "KOJ", "SDJ", "TAK", "KIJ", "KMJ", "NGS", "OIT", "MMY", "ISG"]);
const thaiAirports = new Set(["BKK", "DMK", "CNX", "HKT", "KBV", "USM"]);
const singaporeAirports = new Set(["SIN"]);
const japanAirport = (code?: string) => japanAirports.has((code || "").toUpperCase());

export function TripEntryHelper({ trip, items, travelers }: { trip: Project; items: TripItem[]; travelers: TripTraveler[] }) {
  const { state, t, b, toast } = useApp();
  const [open, setOpen] = useState(false);
  const [traveler, setTraveler] = useState(state.user.username);
  const destination = entryDestination(trip);
  const intro = destination === "jp" ? "entryJapanIntro"
    : destination === "th" ? "entryTdacIntro" : destination === "sg" ? "entrySgacIntro" : "entryHelperIntro";
  const choices = travelers.some((entry) => entry.username === state.user.username)
    ? travelers : [{ username: state.user.username, display_name: state.user.display_name, role: "self" }, ...travelers];
  return <section className="card pad entry-helper">
    <div className="entry-helper-head"><div><strong>{t("entryHelperTitle")}</strong><p className="muted small">{t(intro)}</p></div>
      <button type="button" className="btn sm" onClick={() => setOpen((current) => !current)} aria-expanded={open}>{t(open ? "entryClose" : "entryOpen")}</button></div>
    {open && <div className="entry-helper-content">
      <div className="entry-field"><span>{t("entryTraveler")}</span><Select ariaLabel={t("entryTraveler")} value={traveler} onChange={setTraveler} options={choices.map((person) => ({ value: person.username, label: person.display_name }))} /></div>
      <EntryFields key={`${trip.id}:${traveler}:${destination || ""}`} trip={trip} items={items} traveler={traveler} own={traveler === state.user.username} destination={destination} t={t} b={b} toast={toast} uid={state.user.id} vault={state.life_vault} />
    </div>}
  </section>;
}

function EntryFields({ trip, items, traveler, own, destination, t, b, toast, uid, vault }: {
  trip: Project; items: TripItem[]; traveler: string; own: boolean; destination?: EntryDestination;
  t: ReturnType<typeof useApp>["t"]; b: (v: { zh: string; en: string }) => string; toast: (msg: string) => void;
  uid: number; vault: ReturnType<typeof useApp>["state"]["life_vault"];
}) {
  const japan = destination === "jp";
  const southeast = destination === "sg" || destination === "th";
  const template = destination ? entryTemplates[destination] : undefined;
  const timezone = template?.timezone || trip.timezone;
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!template) return;
    const timer = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(timer);
  }, [template]);
  const today = template ? localEntryDate(now, template.timezone) : "";
  const stale = !!template && today >= template.expires;
  const [flightChoice, setFlightChoice] = useState("");
  const [stayChoice, setStayChoice] = useState("");
  const visible = items.filter((item) => !item.travelers?.length || item.travelers.includes(traveler));
  const legs = visible.filter((item) => item.kind === "transit" && entryArrival(item)
    && /^(?:[A-Z][A-Z0-9]|[0-9][A-Z])\s*\d{1,4}[A-Z]?$/i.test(item.badge.trim()));
  function single(options: TripItem[]) {
    const named = options.filter(item => item.travelers?.includes(traveler));
    const matches = named.length ? named : options;
    return matches.length === 1 ? matches[0] : undefined;
  }
  const destinationAirports = japan ? japanAirports : destination === "th" ? thaiAirports
    : destination === "sg" ? singaporeAirports : undefined;
  // Country-specific suggestions require a known destination airport as well as an overseas origin.
  const confirmedInbound = legs.filter((item) => {
    if (!item.origin_code || !item.dest_code || !item.origin_tz || item.origin_tz === timezone) return false;
    if (!destinationAirports) return item.dest_tz === timezone;
    return destinationAirports.has(item.dest_code.toUpperCase()) && !destinationAirports.has(item.origin_code.toUpperCase());
  });
  const flights = japan ? legs.filter(item => !japanAirport(item.origin_code) && item.origin_tz !== timezone
    && (japanAirport(item.dest_code) || item.dest_tz === timezone)) : confirmedInbound;
  const stays = visible.filter(item => item.kind === "stay");
  const flight = flightChoice ? flights.find((item) => String(item.id) === flightChoice) : stale ? undefined : single(confirmedInbound);
  const stay = stayChoice ? stays.find((item) => String(item.id) === stayChoice) : stale ? undefined : single(stays);
  const arrivalDate = entryArrival(flight);
  const [stored, setStored] = useUiState<Partial<Journey>>(uid, 'entry.v3.' + trip.id + '.' + encodeURIComponent(traveler), {});
  const [temporary, setTemporary] = useState<Partial<Journey>>({});
  const [overrides, setOverrides] = isTemporaryDevice() || southeast ? [temporary, setTemporary] : [stored, setStored];
  const arrival = overrides.arrival ?? arrivalDate;
  const exit = single(legs.filter(item => item.origin_code && item.dest_code && item.dest_tz && item.date >= arrival
    && (japan ? japanAirport(item.origin_code) && !japanAirport(item.dest_code) && item.dest_tz !== "Asia/Tokyo"
      : item.origin_tz === timezone && item.dest_tz !== timezone)));
  const startMs = Date.parse(arrival);
  const endMs = Date.parse(exit?.date || "");
  const days = Number.isFinite(startMs) && Number.isFinite(endMs) && endMs >= startMs
    ? String(Math.floor((endMs - startMs) / 86400000) + 1) : "";
  const defaults: Journey = {
    arrival: arrivalDate, flight: flight?.badge || "", stay: stay ? b(stay.title) : "",
    address: stay?.address || "", phone: "", duration: stale ? "" : days,
  };
  // Only explicit overrides are persisted; suggestions follow live booking edits.
  const journey = { ...defaults, ...overrides };
  const [personal, setPersonal] = useState<Personal>(blankPersonal);
  const [documentId, setDocumentId] = useState("");
  const fields: Array<{ field: keyof Journey; label: string; type?: string }> = [
    { field: "arrival", label: "entryArrival", type: "date" }, { field: "flight", label: "entryFlight" },
    { field: "duration", label: "entryDuration", type: "number" }, { field: "stay", label: "entryStay" }, { field: "address", label: "entryAddress" }, { field: "phone", label: "entryPhone" },
  ];
  function source(field: keyof Journey) {
    if (field in overrides) return t("entryManualSource");
    if (!journey[field]) return t("entryUnconfirmed");
    const item = field === "duration" ? exit : field === "flight" || field === "arrival" ? flight : stay;
    const selected = field === "arrival" || field === "flight" ? flightChoice : field === "stay" || field === "address" ? stayChoice : "";
    return item ? [t(field === "duration" ? "entryFromExit" : selected ? "entrySelectedBooking" : "entryFromOrder"),
      item.badge || b(item.title), item.date].join(" · ") : t("entryUnconfirmed");
  }
  function setJourney(field: keyof Journey, value: string) {
    setOverrides((old) => ({ ...old, [field]: value }));
  }
  function clearOverrides(fields: Array<keyof Journey>) {
    setOverrides((old) => {
      const next = { ...old };
      fields.forEach((field) => delete next[field]);
      return next;
    });
  }
  const nightsLabel = (item: TripItem) => {
    const matches = firstNightMatch(item, arrival);
    return t(matches === undefined ? "entryNightUnknown" : matches ? "entryNightMatch" : "entryNightOutside");
  };
  function restore() {
    setFlightChoice("");
    setStayChoice("");
    setOverrides({});
  }
  const personalFields: Array<{ field: keyof Personal; label: string; type?: string }> = japan
    ? [{ field: "family", label: "entryFamily" }, { field: "given", label: "entryGiven" }]
    : [{ field: "name", label: "entryName" }];
  personalFields.push(
    { field: "passport", label: "entryPassport" },
    { field: "nationality", label: "entryNationality" }, { field: "birth", label: "entryBirth", type: "date" }, { field: "expiry", label: "entryExpiry", type: "date" },
  );
  async function copy(value: string) {
    try { await navigator.clipboard.writeText(value); toast(t("copiedGeneric")); }
    catch { toast(t("entryCopyFailed")); }
  }
  const originals = <>
    <h4>{t("entryJourney")}</h4><p className="muted small">{t("entrySuggestion")}</p><button type="button" className="btn sm entry-reset" onClick={restore}>{t("entryRestore")}</button>
    <div className="entry-fields">
      {fields.map(({ field, label, type }) => <div className="entry-field" key={field}>
        <span>{t(label)}</span>
        <span className="entry-field-row">
          <input aria-label={t(label)} type={type || "text"} value={journey[field] || ""} onChange={(event) => setJourney(field, event.target.value)} />
          <button className="btn sm" type="button" disabled={!journey[field]} aria-label={`${t("entryCopy")} ${t(label)}`} onClick={() => void copy(journey[field])}><Copy size={14} />{t("entryCopy")}</button>
        </span>
        <small className="muted">{source(field)}</small>
      </div>)}
    </div>
    <h4>{t("entryPersonal")}</h4>
    {own && <div className="entry-field"><span>{t("entrySelectDocument")}</span><Select ariaLabel={t("entrySelectDocument")} value={documentId} onChange={(id) => {
      setDocumentId(id);
      const doc = vault.find((item) => String(item.id) === id);
      setPersonal((old) => ({ ...old, expiry: doc?.expiry_date || "" }));
    }} options={[{ value: "", label: t("entryNoDocument") }, ...vault.filter((item) => item.kind === "document").map((item) => ({ value: String(item.id), label: b(item.title) }))]} /></div>}
    <div className="entry-fields">
      {personalFields.map(({ field, label, type }) => <div className="entry-field" key={field}>
        <span>{t(label)}</span>
        <span className="entry-field-row">
          <input aria-label={t(label)} autoComplete="off" type={type || "text"} value={personal[field]} onChange={(event) => { if (field === "expiry") setDocumentId(""); setPersonal((old) => ({ ...old, [field]: event.target.value })); }} />
          <button className="btn sm" type="button" disabled={!personal[field]} aria-label={`${t("entryCopy")} ${t(label)}`} onClick={() => void copy(personal[field])}><Copy size={14} />{t("entryCopy")}</button>
        </span>
        <small className="muted">{field === "expiry" && documentId ? t("entryVaultSource") : t(personal[field] ? "entryManualSource" : "entryUnconfirmed")}</small>
      </div>)}
    </div>
  </>;
  const origin = overrides.flight === undefined ? flight?.origin_code : undefined;
  if (southeast) return <EntryDestinationSheet destination={destination} stale={stale} today={today}
    journey={journey} personal={personal} origin={origin} source={source} setJourney={setJourney}
    setPersonal={(field, value) => setPersonal((old) => ({ ...old, [field]: value }))} copy={copy} />;
  return <>
    <p className="muted small">{t("entryPrivacy")}</p>
    {japan && <EntryTemplateNotice destination="jp" stale={stale} />}
    {japan && (flights.length || stays.length) > 0 && <div className="entry-bookings">
      <strong>{t("entryBookingHeading")}</strong>
      <div className="entry-booking-pickers">
        {flights.length > 0 && <div className="entry-field">
          <span>{t("entryChooseFlight")}</span>
          <Select value={flight ? String(flight.id) : ""} ariaLabel={t("entryChooseFlight")} onChange={(id) => {
            setFlightChoice(id || "none");
            clearOverrides(["arrival", "flight", "duration"]);
          }} options={[{ value: "", label: t("entryUnconfirmed") }, ...flights.map((item) => ({
            value: String(item.id), label: [item.badge, [item.origin_code, item.dest_code].filter(Boolean).join(" → "),
              t("entryArrivesOn", { date: entryArrival(item) }), confirmedInbound.includes(item) ? "" : t("entryCheckInbound")].filter(Boolean).join(" · "),
          }))]} />
          {flight && <small className="muted entry-working-value">{source("arrival")}</small>}
        </div>}
        {stays.length > 0 && <div className="entry-field">
          <span>{t("entryChooseStay")}</span>
          <Select value={stay ? String(stay.id) : ""} ariaLabel={t("entryChooseStay")} onChange={(id) => {
            setStayChoice(id || "none");
            clearOverrides(["stay", "address", "phone"]);
          }} options={[{ value: "", label: t("entryUnconfirmed") }, ...stays.map((item) => ({
            value: String(item.id), label: [b(item.title) || item.badge, item.date, nightsLabel(item)].filter(Boolean).join(" · "),
          }))]} />
          {stay && <small className="muted entry-working-value">{source("stay")} · {nightsLabel(stay)}</small>}
        </div>}
      </div>
      <p className="small muted">{t("entryBookingHint")}</p>
    </div>}
    {japan ? <JapanEntrySheet journey={journey} personal={personal} source={source}
      tripId={trip.id} flightId={flight?.id} stayId={stay?.id}
      setJourney={setJourney}
      setPersonal={(field, value) => setPersonal((old) => ({ ...old, [field]: value }))}
      origin={origin}
      hotelEnglish={overrides.stay === undefined ? stay?.title.en : undefined}
      copy={copy}>{originals}</JapanEntrySheet> : originals}
    <p className="muted small">{t(japan ? "entryJapanHelp" : "entryGeneralHelp")}</p>
    {japan && <div className="entry-links">
      <a className="btn" href={entryTemplates.jp.official} target="_blank" rel="noopener noreferrer">{t("entryJapanPortal")} <ExternalLink size={14} /></a>
      <a className="small" href={entryTemplates.jp.guide} target="_blank" rel="noopener noreferrer">{t("entryJapanOfficial")} <ExternalLink size={14} /></a>
    </div>}
  </>;
}
