import { useEffect, useState } from "react";
import { Copy, ExternalLink } from "lucide-react";
import { useApp } from "../ctx";
import { shortDate } from "../time";
import { Modal, Select } from "../ui";
import { useUiState } from "../uiCache";
import { isTemporaryDevice } from "../devicePrivacy";
import type { Project, TripItem, TripTraveler } from "../types";
import { JapanEntrySheet } from "./JapanEntrySheet";
import { EntryDestinationSheet, EntryTemplateNotice } from "./EntryDestinationSheet";
import { entryArrival, entryDestination, entryTemplates, firstNightMatch, localEntryDate, shiftEntryDate, type EntryDestination } from "./entryPreparation";
import "./entry-preparation.css";

export type Journey = { arrival: string; flight: string; stay: string; address: string; phone: string; duration: string };
type JourneyDraft = Partial<Journey> & { stayBooking?: number | null; addressBooking?: number | null };
export type Personal = { name: string; family: string; given: string; passport: string; nationality: string; birth: string; expiry: string };
const blankPersonal: Personal = { name: "", family: "", given: "", passport: "", nationality: "", birth: "", expiry: "" };
const japanAirports = new Set(["NRT", "HND", "KIX", "ITM", "CTS", "NGO", "FUK", "OKA", "HIJ", "KOJ", "SDJ", "TAK", "KIJ", "KMJ", "NGS", "OIT", "MMY", "ISG", "HKD", "AKJ", "MYJ", "OKJ", "TOY", "KMQ", "AOJ", "KUH", "MMB", "OBO", "WKJ", "FSZ"]);
const thaiAirports = new Set(["BKK", "DMK", "CNX", "HKT", "KBV", "USM"]);
const singaporeAirports = new Set(["SIN"]);
const japanAirport = (code?: string) => japanAirports.has((code || "").toUpperCase());

export function TripEntryHelper({ trip, items, travelers }: { trip: Project; items: TripItem[]; travelers: TripTraveler[] }) {
  const { state, t, b, toast } = useApp();
  const [open, setOpen] = useState(false);
  const [selection, select] = useState("account:" + state.user.username);
  const destination = entryDestination(trip);
  const intro = destination === "jp" ? "entryJapanIntro"
    : destination === "th" ? "entryTdacIntro" : destination === "sg" ? "entrySgacIntro" : "entryHelperIntro";
  const choices: TripTraveler[] = travelers.some((entry) => entry.username === state.user.username)
    ? travelers : [{ username: state.user.username, display_name: state.user.display_name, role: "self" }, ...travelers];
  // A name can be reused after removal. Keep both the active form and saved
  // overrides tied to this guest, while retaining the signed-in user’s own draft.
  const identity = (person: TripTraveler) => person.guest_id ? "guest:" + person.guest_id
    : (person.is_external ? "legacy:" : "account:") + person.username;
  const selected = choices.find(person => identity(person) === selection);
  return <section className="card pad entry-helper">
    <div className="entry-helper-head"><div><strong>{t("entryHelperTitle")}</strong><p className="muted small">{t(intro)}</p></div>
      <button type="button" className="btn sm" onClick={() => setOpen((current) => !current)} aria-expanded={open}>{t(open ? "entryClose" : "entryOpen")}</button></div>
    {open && <div className="entry-helper-content">
      <div className="entry-field"><span>{t("entryTraveler")}</span>
        <Select ariaLabel={t("entryTraveler")} wrapLabels value={selected ? selection : ""} onChange={select}
          options={[...(!selected ? [{ value: "", label: t("entryTraveler") }] : []),
            ...choices.map(person => ({ value: identity(person), label: person.display_name }))]} />
      </div>
      {selected ? <EntryFields key={`${trip.id}:${selection}:${destination || ""}`} trip={trip} items={items}
        traveler={selected.username} identity={selection} own={!selected.is_external && selected.username === state.user.username}
        destination={destination} t={t} b={b} toast={toast} uid={state.user.id} vault={state.life_vault} />
        : <p role="alert">{t("tripTravelerChanged")}</p>}
    </div>}
  </section>;
}

function EntryFields({ trip, items, traveler, identity, own, destination, t, b, toast, uid, vault }: {
  trip: Project; items: TripItem[]; traveler: string; identity: string; own: boolean; destination?: EntryDestination;
  t: ReturnType<typeof useApp>["t"]; b: (v: { zh: string; en: string }) => string; toast: (msg: string) => void;
  uid: number; vault: ReturnType<typeof useApp>["state"]["life_vault"];
}) {
  const { locale } = useApp();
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
  const [manualCopy, setManualCopy] = useState("");
  const [flightChoice, setFlightChoice] = useState("");
  const [stayChoice, setStayChoice] = useState("");
  const visible = items.filter((item) => !item.travelers?.length || item.travelers.includes(traveler));
  const legs = visible.filter((item) => item.kind === "transit" && item.transport_mode !== "rail" && item.entry_flight_eligible !== false && entryArrival(item)
    && /^(?:[A-Z][A-Z0-9]|[0-9][A-Z])\s*\d{1,4}[A-Z]?$/i.test(item.badge.trim()));
  function single(options: TripItem[]) {
    const named = options.filter(item => item.travelers?.includes(traveler));
    const matches = named.length ? named : options;
    return matches.length === 1 ? matches[0] : undefined;
  }
  const destinationAirports = japan ? japanAirports : destination === "th" ? thaiAirports
    : destination === "sg" ? singaporeAirports : undefined;
  // Older bookings without airport codes require server verification and both booked zones.
  const confirmedInbound = legs.filter((item) => {
    if (!destinationAirports || !item.origin_tz || item.origin_tz === timezone || item.dest_tz !== timezone) return false;
    if (!item.origin_code || !item.dest_code) return item.entry_flight_eligible === true && !item.origin_code && !item.dest_code;
    return destinationAirports.has(item.dest_code.toUpperCase()) && !destinationAirports.has(item.origin_code.toUpperCase());
  });
  const flights = japan ? legs.filter(item => !japanAirport(item.origin_code) && item.origin_tz !== timezone
    && (japanAirport(item.dest_code) || item.dest_tz === timezone))
    : destination ? confirmedInbound : legs.filter(item => item.origin_tz !== timezone && item.dest_tz === timezone);
  const stays = visible.filter(item => item.kind === "stay");
  const flight = flightChoice ? flights.find((item) => String(item.id) === flightChoice) : stale ? undefined : single(confirmedInbound);
  const inboundDates = new Set(confirmedInbound.map(entryArrival));
  const arrivalDate = flight ? entryArrival(flight) : !stale && !flightChoice && inboundDates.size === 1
    ? entryArrival(confirmedInbound[0]) : "";
  const [stored, setStored] = useUiState<JourneyDraft>(uid, 'entry.v3.' + trip.id + '.' +
    encodeURIComponent(own ? traveler : identity), {});
  const [temporary, setTemporary] = useState<JourneyDraft>({});
  const [draft, setOverrides] = isTemporaryDevice() || southeast ? [temporary, setTemporary] : [stored, setStored];
  const { stayBooking, addressBooking, ...overrides } = draft;
  const arrival = overrides.arrival ?? arrivalDate;
  // Keep the choice, but revalidate it against the current arrival on every
  // render. Even the only booking can be for a later stop or end that morning.
  const candidate = stayChoice ? stays.find((item) => String(item.id) === stayChoice) : stale ? undefined : single(stays);
  const stay = candidate && firstNightMatch(candidate, arrival) ? candidate : undefined;
  const stayHint = !arrival ? "entryNeedArrival" : "entryCheckNight";
  const exit = single(legs.filter(item => item.origin_code && item.dest_code && item.dest_tz && item.date >= arrival
    && (japan ? japanAirport(item.origin_code) && !japanAirport(item.dest_code) && item.dest_tz !== "Asia/Tokyo"
      : item.origin_tz === timezone && item.dest_tz !== timezone)));
  const startMs = Date.parse(arrival);
  const endMs = Date.parse(exit?.date || "");
  const days = Number.isFinite(startMs) && Number.isFinite(endMs) && endMs >= startMs
    ? String(Math.floor((endMs - startMs) / 86400000) + 1) : "";
  // A typed replacement must not silently acquire the address (or name)
  // of a different booking when the arrival date changes.
  const typedName = overrides.stay !== undefined && stayBooking !== stay?.id;
  const typedAddress = overrides.address !== undefined && addressBooking !== stay?.id;
  const defaults: Journey = {
    arrival: arrivalDate, flight: flight?.badge || "", stay: stay && !typedAddress ? b(stay.title) : "",
    address: typedName ? "" : stay?.address || "", phone: "", duration: stale ? "" : days,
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
    if (!journey[field]) {
      if ((field === "stay" || field === "address") && candidate && !stay) return t(stayHint);
      return t("entryUnconfirmed");
    }
    if (field === "arrival" && !flight) return t("entrySharedArrival");
    const item = field === "duration" ? exit : field === "flight" || field === "arrival" ? flight : stay;
    const selected = field === "arrival" || field === "flight" ? flightChoice : field === "stay" || field === "address" ? stayChoice : "";
    return item ? [t(field === "duration" ? "entryFromExit" : selected ? "entrySelectedBooking" : "entryFromOrder"),
      item.badge || b(item.title), field === "arrival" ? t("entryArrivesOn", { date: entryArrival(item) })
        : item.kind === "transit" ? t("entryDepartsOn", { date: item.date }) : t("entryCheckInOn", { date: item.date }),
    ].join(" · ") : t("entryUnconfirmed");
  }
  function setJourney(field: keyof Journey, value: string) {
    setOverrides((old) => {
      const next = { ...old, [field]: value };
      if (field === "stay") next.stayBooking = stay?.id ?? null;
      if (field === "address") next.addressBooking = stay?.id ?? null;
      return next;
    });
  }
  function clearOverrides(fields: Array<keyof JourneyDraft>) {
    setOverrides((old) => {
      const next = { ...old };
      fields.forEach((field) => delete next[field]);
      return next;
    });
  }
  function flightLabel(item: TripItem) {
    return [item.badge, [item.origin_code, item.dest_code].filter(Boolean).join(" → ")].filter(Boolean).join(" · ");
  }
  const checkout = stay && stay.end_day && stay.end_day > stay.day
    ? shiftEntryDate(stay.date, stay.end_day - stay.day) : "";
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
    catch { setManualCopy(value); }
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
  const fallback = manualCopy && <Modal title={t("entryManualCopy")} closeLabel={t("close")} onClose={() => setManualCopy("")}>
    <p className="small muted">{t("entrySelectText")}</p>
    <textarea className="area entry-copy-text" rows={Math.min(10, manualCopy.split("\n").length + 1)}
      aria-label={t("entryManualCopy")} value={manualCopy} readOnly autoFocus spellCheck={false}
      onFocus={(event) => event.currentTarget.select()} />
  </Modal>;
  if (southeast) return <>{fallback}<EntryDestinationSheet destination={destination} stale={stale} today={today}
    journey={journey} personal={personal} origin={origin} source={source} setJourney={setJourney}
    setPersonal={(field, value) => setPersonal((old) => ({ ...old, [field]: value }))} copy={copy} /></>;
  return <>
    {fallback}
    <p className="muted small">{t("entryPrivacy")}</p>
    {japan && <EntryTemplateNotice destination="jp" stale={stale} />}
    {(flights.length || stays.length) > 0 && <div className="entry-bookings">
      <strong>{t("entryBookingHeading")}</strong>
      <div className="entry-booking-pickers">
        {flights.length > 0 && <div className="entry-field">
          <span>{t("entryChooseFlight")}</span>
          <Select wrapLabels value={flight ? String(flight.id) : ""} ariaLabel={t("entryChooseFlight")} onChange={(id) => {
            setFlightChoice(id || "none");
            clearOverrides(["arrival", "flight", "duration"]);
          }} options={[{ value: "", label: t("entryUnconfirmed") }, ...flights.map((item) => ({
            value: String(item.id), selectedLabel: flightLabel(item), label: [flightLabel(item),
              t("entryArrivesOn", { date: entryArrival(item) }), confirmedInbound.includes(item) ? "" : t("entryCheckInbound")].filter(Boolean).join(" · "),
          }))]} />
          {flight && <small className="muted entry-working-value">
            {t("entryDepartsOn", { date: shortDate(flight.date, locale) })} · {t("entryArrivesOn", { date: shortDate(arrivalDate, locale) })}
          </small>}
        </div>}
        {stays.length > 0 && <div className="entry-field">
          <span>{t("entryChooseStay")}</span>
          <Select wrapLabels value={stay ? String(stay.id) : ""} ariaLabel={t("entryChooseStay")} onChange={(id) => {
            const next = stays.find((item) => String(item.id) === id);
            if (next && !firstNightMatch(next, arrival)) {
              toast(t(stayHint));
              return;
            }
            setStayChoice(id || "none");
            clearOverrides(["stay", "address", "phone", "stayBooking", "addressBooking"]);
          }} options={[{ value: "", label: t("entryUnconfirmed") }, ...stays.map((item) => ({
            value: String(item.id), selectedLabel: b(item.title) || item.badge,
            label: [b(item.title) || item.badge, item.date, nightsLabel(item)].filter(Boolean).join(" · "),
          }))]} />
          {stay && <small className="muted entry-working-value">
            {t("entryCheckInOn", { date: shortDate(stay.date, locale) })} · {checkout
              ? t("entryCheckOutOn", { date: shortDate(checkout, locale) }) : nightsLabel(stay)}
          </small>}
          {candidate && !stay && <small role="status" className="muted entry-working-value">{t(stayHint)}</small>}
        </div>}
      </div>
      {(!flight && flights.length > 1 || !stay && stays.length > 1) &&
        <p className="small muted">{t("entryBookingHint")}</p>}
    </div>}
    {japan ? <JapanEntrySheet journey={journey} personal={personal} source={source}
      tripId={trip.id} travelerKey={identity} flightId={flight?.id} stayId={stay?.id}
      setJourney={setJourney}
      setPersonal={(field, value) => setPersonal((old) => ({ ...old, [field]: value }))}
      origin={origin}
      hotelEnglish={overrides.stay === undefined && journey.stay ? stay?.title.en : undefined}
      copy={copy}>{originals}</JapanEntrySheet> : originals}
    <p className="muted small">{t(japan ? "entryJapanHelp" : "entryGeneralHelp")}</p>
    {japan && <div className="entry-links">
      <a className="btn" href={entryTemplates.jp.official} target="_blank" rel="noopener noreferrer">{t("entryJapanPortal")} <ExternalLink size={14} /></a>
      <a className="small" href={entryTemplates.jp.guide} target="_blank" rel="noopener noreferrer">{t("entryJapanOfficial")} <ExternalLink size={14} /></a>
    </div>}
  </>;
}
