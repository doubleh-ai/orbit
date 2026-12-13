import { useState } from "react";
import { Copy, ExternalLink } from "lucide-react";
import { useApp } from "../ctx";
import { Select } from "../ui";
import { useUiState } from "../uiCache";
import { isTemporaryDevice } from "../devicePrivacy";
import type { Project, TripItem, TripTraveler } from "../types";

type Journey = { arrival: string; flight: string; stay: string; address: string; phone: string; duration: string };
type Personal = { name: string; passport: string; nationality: string; birth: string; expiry: string };
const blankPersonal: Personal = { name: "", passport: "", nationality: "", birth: "", expiry: "" };

export function TripEntryHelper({ trip, items, travelers }: { trip: Project; items: TripItem[]; travelers: TripTraveler[] }) {
  const { state, t, b, toast } = useApp();
  const [open, setOpen] = useState(false);
  const [traveler, setTraveler] = useState(state.user.username);
  const japan = trip.timezone === "Asia/Tokyo" || /japan|日本|tokyo|東京|东京|kyoto|京都|札幌|sapporo|osaka|大阪/i.test(`${trip.destination.zh} ${trip.destination.en}`);
  const choices = travelers.some((entry) => entry.username === state.user.username)
    ? travelers : [{ username: state.user.username, display_name: state.user.display_name, role: "self" }, ...travelers];
  return <section className="card pad entry-helper">
    <div className="entry-helper-head"><div><strong>{t("entryHelperTitle")}</strong><p className="muted small">{t("entryHelperIntro")}</p></div>
      <button type="button" className="btn sm" onClick={() => setOpen((current) => !current)} aria-expanded={open}>{t(open ? "entryClose" : "entryOpen")}</button></div>
    {open && <div className="entry-helper-content">
      <div className="entry-field"><span>{t("entryTraveler")}</span><Select ariaLabel={t("entryTraveler")} value={traveler} onChange={setTraveler} options={choices.map((person) => ({ value: person.username, label: person.display_name }))} /></div>
      <EntryFields key={`${trip.id}:${traveler}`} trip={trip} items={items} traveler={traveler} own={traveler === state.user.username} japan={japan} t={t} b={b} toast={toast} uid={state.user.id} vault={state.life_vault} />
    </div>}
  </section>;
}

function EntryFields({ trip, items, traveler, own, japan, t, b, toast, uid, vault }: {
  trip: Project; items: TripItem[]; traveler: string; own: boolean; japan: boolean;
  t: (key: string) => string; b: (v: { zh: string; en: string }) => string; toast: (msg: string) => void;
  uid: number; vault: ReturnType<typeof useApp>["state"]["life_vault"];
}) {
  const visible = items.filter((item) => !item.travelers?.length || item.travelers.includes(traveler));
  // Do not infer an entry flight from a train, domestic leg or return trip.
  const japanAirports = new Set(["NRT", "HND", "KIX", "ITM", "CTS", "NGO", "FUK", "OKA", "HIJ", "KOJ", "SDJ", "TAK", "KIJ", "KMJ", "NGS", "OIT", "MMY", "ISG"]);
  const legs = visible.filter((item) => item.kind === "transit" && item.date
    && /^(?:[A-Z][A-Z0-9]|[0-9][A-Z])\s*\d{1,4}[A-Z]?$/i.test(item.badge.trim()));
  function single(options: TripItem[]) {
    const named = options.filter(item => item.travelers?.includes(traveler));
    const matches = named.length ? named : options;
    return matches.length === 1 ? matches[0] : undefined;
  }
  const japanAirport = (code?: string) => japanAirports.has((code || "").toUpperCase());
  // A shared timezone is insufficient to identify an international leg. For other
  // destinations only suggest a unique cross-zone pair, never a trip end date.
  const flight = single(legs.filter(item => item.origin_code && item.dest_code && item.origin_tz
    && (japan ? japanAirport(item.dest_code) && !japanAirport(item.origin_code) && item.origin_tz !== "Asia/Tokyo"
      : item.dest_tz === trip.timezone && item.origin_tz !== trip.timezone)));
  const stay = single(visible.filter(item => item.kind === "stay"));
  const departureDate = flight?.date || "";
  const arrivalDate = departureDate && flight?.day_offset
    ? new Date(Date.parse(departureDate) + flight.day_offset * 86400000).toISOString().slice(0, 10)
    : departureDate;
  const [stored, setStored] = useUiState<Partial<Journey>>(uid, 'entry.v3.' + trip.id + '.' + encodeURIComponent(traveler), {});
  const [temporary, setTemporary] = useState<Partial<Journey>>({});
  const [overrides, setOverrides] = isTemporaryDevice() ? [temporary, setTemporary] : [stored, setStored];
  const arrival = overrides.arrival ?? arrivalDate;
  const exit = single(legs.filter(item => item.origin_code && item.dest_code && item.dest_tz && item.date >= arrival
    && (japan ? japanAirport(item.origin_code) && !japanAirport(item.dest_code) && item.dest_tz !== "Asia/Tokyo"
      : item.origin_tz === trip.timezone && item.dest_tz !== trip.timezone)));
  const startMs = Date.parse(arrival);
  const endMs = Date.parse(exit?.date || "");
  const days = Number.isFinite(startMs) && Number.isFinite(endMs) && endMs >= startMs
    ? String(Math.floor((endMs - startMs) / 86400000) + 1) : "";
  const defaults: Journey = {
    arrival: arrivalDate, flight: flight?.badge || "", stay: stay ? b(stay.title) : "",
    address: stay?.address || "", phone: "", duration: days,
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
    return item ? [t(field === "duration" ? "entryFromExit" : "entryFromOrder"), item.badge || b(item.title), item.date].join(" · ") : t("entryUnconfirmed");
  }
  const personalFields: Array<{ field: keyof Personal; label: string; type?: string }> = [
    { field: "name", label: "entryName" }, { field: "passport", label: "entryPassport" },
    { field: "nationality", label: "entryNationality" }, { field: "birth", label: "entryBirth", type: "date" }, { field: "expiry", label: "entryExpiry", type: "date" },
  ];
  async function copy(value: string) {
    try { await navigator.clipboard.writeText(value); toast(t("copied")); }
    catch { toast(t("entryCopyFailed")); }
  }
  return <>
    <p className="muted small">{t("entryPrivacy")}</p>
    <h4>{t("entryJourney")}</h4><p className="muted small">{t("entrySuggestion")}</p><button type="button" className="btn sm entry-reset" onClick={() => setOverrides({})}>{t("entryRestore")}</button>
    <div className="entry-fields">
      {fields.map(({ field, label, type }) => <div className="entry-field" key={field}>
        <span>{t(label)}</span>
        <span className="entry-field-row">
          <input aria-label={t(label)} type={type || "text"} value={journey[field] || ""} onChange={(event) => setOverrides((old) => ({ ...old, [field]: event.target.value }))} />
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
    <p className="muted small">{t(japan ? "entryJapanHelp" : "entryGeneralHelp")}</p>
    {japan && <a className="btn" href="https://services.digital.go.jp/en/visit-japan-web/" target="_blank" rel="noopener noreferrer">{t("entryJapanOfficial")} <ExternalLink size={14} /></a>}
  </>;
}
