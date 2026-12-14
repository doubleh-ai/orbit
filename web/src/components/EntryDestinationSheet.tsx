import { useState } from "react";
import { Copy, ExternalLink } from "lucide-react";
import { useApp } from "../ctx";
import type { Journey, Personal } from "./TripEntryHelper";
import { entryTemplates, entryWindow, type EntryDestination } from "./entryPreparation";

export function EntryTemplateNotice({ destination, stale }: { destination: EntryDestination; stale: boolean }) {
  const { t } = useApp();
  const template = entryTemplates[destination];
  return <div className="entry-template small muted">
    <p>{t("entryTemplateDates", { version: template.revision, review: template.reviewed, expiry: template.expires })}</p>
    {stale && <p className="entry-template-warning" role="status">{t("entryTemplateExpired")}</p>}
  </div>;
}

type Destination = Exclude<EntryDestination, "jp">;
type Extra = "occupation" | "residence" | "email" | "contact" | "mode" | "purpose" | "departure" | "stayType" | "stayArea";
type Field = { label: string; personal?: keyof Personal; journey?: keyof Journey; extra?: Extra; type?: string; origin?: true };
type Section = { title: string; fields?: Field[]; hint?: string };

const passport: Field[] = [
  { label: "entryName", personal: "name" }, { label: "entryPassport", personal: "passport" },
  { label: "entryNationality", personal: "nationality" }, { label: "entryBirth", personal: "birth", type: "date" },
];
const arrival: Field = { label: "entryArrival", journey: "arrival", type: "date" };
const mode: Field = { label: "entryTravelMode", extra: "mode" };
const transport: Field = { label: "entryTransportRef", journey: "flight" };
const boarding: Field = { label: "entryOrigin", origin: true };
const address: Field = { label: "entryAddress", journey: "address" };
const email: Field = { label: "entryEmail", extra: "email", type: "email" };

const sections: Record<Destination, Section[]> = {
  th: [
    { title: "entryTdacPassport", fields: [...passport,
      { label: "entryOccupation", extra: "occupation" },
      { label: "entryResidence", extra: "residence" },
      { label: "entryTravelerPhone", extra: "contact", type: "tel" },
    ] },
    { title: "entryTdacTrip", fields: [arrival, boarding,
      { label: "entryPurpose", extra: "purpose" }, mode, transport,
      { label: "entryDeparture", extra: "departure", type: "date" },
    ] },
    { title: "entryTdacStay", fields: [
      { label: "entryStayType", extra: "stayType" },
      { label: "entryThaiStayArea", extra: "stayArea" },
      address,
    ], hint: "entryTdacStayHint" },
    { title: "entryTdacHealth", hint: "entryTdacHealthHint" },
    { title: "entryTdacReview", fields: [email], hint: "entryTdacReviewHint" },
  ],
  sg: [
    { title: "entrySgacProfile", hint: "entrySgacProfileHint" },
    { title: "entrySgacPersonal", fields: [...passport,
      { label: "entryExpiry", personal: "expiry", type: "date" },
      { label: "entryResidence", extra: "residence" },
      { label: "entryTravelerPhone", extra: "contact", type: "tel" }, email,
    ] },
    { title: "entrySgacTrip", fields: [arrival, mode, transport, boarding,
      { label: "entryDeparture", extra: "departure", type: "date" },
      { label: "entryStayType", extra: "stayType" },
      { label: "entryStay", journey: "stay" }, address,
    ], hint: "entrySgacTripHint" },
    { title: "entrySgacHealth", hint: "entrySgacHealthHint" },
    { title: "entrySgacReview", hint: "entrySgacReviewHint" },
  ],
};

export function EntryDestinationSheet({ destination, stale, today, journey, personal, origin, source, setJourney, setPersonal, copy }: {
  destination: Destination; stale: boolean; today: string; journey: Journey; personal: Personal; origin?: string;
  source: (field: keyof Journey) => string;
  setJourney: (field: keyof Journey, value: string) => void;
  setPersonal: (field: keyof Personal, value: string) => void;
  copy: (value: string) => Promise<void>;
}) {
  const { t } = useApp();
  const [extra, setExtra] = useState<Partial<Record<Extra | "origin", string>>>({});
  const thai = destination === "th";
  const template = entryTemplates[destination];
  const window = stale ? null : entryWindow(journey.arrival, today);
  return <div className="entry-destination" data-entry-destination={destination}>
    <div className="entry-destination-heading">
      <h3>{t(thai ? "entryTdacTitle" : "entrySgacTitle")}</h3>
      <p>{t(thai ? "entryTdacApplicability" : "entrySgacApplicability")}</p>
      <p className="small muted">{t(thai ? "entryTdacRules" : "entrySgacRules")}</p>
      <EntryTemplateNotice destination={destination} stale={stale} />
      <div className="entry-links">
        <a className="btn sm" href={template.official} target="_blank" rel="noopener noreferrer">
          {t(thai ? "entryTdacOpen" : "entrySgacOpen")} <ExternalLink size={14} />
        </a>
        <a href={template.guide} target="_blank" rel="noopener noreferrer">{t("entryOfficialGuidance")} <ExternalLink size={13} /></a>
        <a href={thai ? entryTemplates.th.faq : entryTemplates.sg.advisory} target="_blank" rel="noopener noreferrer">
          {t(thai ? "entryTdacFaq" : "entrySgacAdvisory")} <ExternalLink size={13} />
        </a>
      </div>
    </div>
    <div className="entry-window" aria-live="polite">
      <strong>{t("entryLocalWindow")}</strong>
      {!stale && <p data-entry-window={window?.status || "unknown"}>
        {window
          ? t("entryWindowRange", { from: window.from, to: window.to, zone: template.timezone })
          : t("entryWindowUnknown")}
      </p>}
      {window && <p className="small">{t(window.status === "early" ? "entryWindowEarly" : window.status === "past" ? "entryWindowPast" : "entryWindowOpen")}</p>}
      {stale && <p className="small">{t("entryWindowStale")}</p>}
      {thai && <p className="small">
        {t("entryTdacWindowCaveat")}{" "}
        <a href={entryTemplates.th.alternateTiming} target="_blank" rel="noopener noreferrer">{t("entryTdacConsulate")}</a>
      </p>}
    </div>
    <p className="small muted">{t("entryWorksheetPrivacy")}</p>
    <ol className="entry-destination-steps">
      {sections[destination].map(({ title, fields, hint }) => <li key={title} data-entry-section={title}>
        <h4>{t(title)}</h4>
        {hint && <p className="small muted">{t(hint)}</p>}
        {fields && <div className="entry-fields">
          {fields.map((field) => {
            const label = t(field.label);
            const local = field.origin ? "origin" : field.extra;
            const value = field.journey ? journey[field.journey]
              : field.personal ? personal[field.personal]
              : local ? extra[local] ?? (field.origin ? origin : "") ?? "" : "";
            return <div className="entry-field" key={field.label}>
              <span>{label}</span>
              <div className="entry-field-row">
                <input aria-label={label} autoComplete="off" type={field.type || "text"} value={value} onChange={(event) => {
                  const next = event.target.value;
                  if (field.journey) setJourney(field.journey, next);
                  if (field.personal) setPersonal(field.personal, next);
                  if (local) setExtra((old) => ({ ...old, [local]: next }));
                }} />
                <button type="button" className="btn sm" disabled={!value} aria-label={`${t("entryCopy")} ${label}`} onClick={() => void copy(value)}>
                  <Copy size={14} />{t("entryCopy")}
                </button>
              </div>
              {field.journey && <small className="muted">{source(field.journey)}</small>}
            </div>;
          })}
        </div>}
      </li>)}
    </ol>
  </div>;
}
