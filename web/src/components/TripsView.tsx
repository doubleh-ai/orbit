import { ALL_TRACKS, needsTravelerReview, travelerName } from "../tripTracks";
import { AddTraveler } from "./AddTraveler";
import { ledgerPeople } from "../ledgerPeople";
import { useExpenseDeletion } from "./useExpenseDeletion";
import { assistantOf } from "../assistant";
import { EntryLink, LedgerEntryDetails } from "./LedgerEntryDetails";
import { TripExpenseForm } from "./TripExpenseForm";
import { EntryFilters, ExpenseStatus, matchesFilter, type EntryFilter } from "./ExpenseWorkflow";
import { requestId } from "../ledgerFields";
import { RecentBookingImports } from "./RecentBookingImports";
import { checkSave, forgetSave, SAVE_CHECKED } from "../saveRecovery";
import { finishBookingSource, matchesBooking, readBooking, rememberBooking, type BookingRetry } from "../bookingRecovery";
import { LedgerReportButton } from "./LedgerReport";
import { ExpenseShareModal, TripExpensePeople } from "./TripExpenseSummary";
import { TripEntryHelper } from "./TripEntryHelper";
import { DayTransitTime, legEndpoint, relativeDate } from "./DayTransitTime";
import { TripWatch } from "./TripWatch";
import type { FlightNotice } from "../directPush";
import { EntityPicker } from "./EntityPicker";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ClipboardEvent } from "react";
import { AttachmentTile } from "./AttachmentTile";
import { AlertTriangle, Check, ChevronDown, Download, FileText, GitBranch, GitMerge, HardDrive, History, Link2, PackageCheck, Pencil, Sparkles, TrainFront, Trash2, UserPlus, Users, X } from "lucide-react";
import { createPortal } from "react-dom";
import { useTripPhoneDock } from "../useTripPhoneDock";
import { keepEdit, pendingEdits, removeLocalDraft } from "../privateInbox";
import { api, ApiError } from "../api";
import { bookingFile, discardBookingStage, stageBookingFile, takeBookingReview, type BookingFile, type BookingStage } from "../bookingImport";
import { isTripPdf, TRIP_FILE_ACCEPT, tripVaultFileFailure } from "../tripVaultUpload";
import { uploadFailureReason } from "../uploadUi";
import { isTemporaryDevice } from "../devicePrivacy";
import { useAgentPage, useApp, useRecordTarget } from "../ctx";
import { currentOfflineEpoch, OfflineSaveError, cacheTripOfflinePack, canonicalFileCacheUrl, useOfflineVaultStats } from "../offlineVault";
import { dateIn, fmtDuration, formatIanaTz, wallTimeSeconds, offsetLabel, tzCity, useNowTick } from "../time";
import { itemStubs, linkedTripItemIds, tripDocumentsByItem } from "../tripDocuments";
import { buildExternalMapLinks, searchExternalMapLinks } from "../geo/worldLand";
import { RouteMapCanvas, type MapStyleMode } from "./RouteMapCanvas";
import type { BookingDraft, BookingParseResponse, ChatEngineMeta, DocumentVisibility, FlightSearchResult, RadarAlert, RadarData, RouteMapData, RouteStop, TripDocument, TripExpenseItem, TripHubState, TripItem, TripLinkedDoc, TripTraveler, UnlocatedRouteStop } from "../types";
import { Empty, Modal, Seg, Select, Switch, TzDot } from "../ui";
import { readUiCache, useUiState, writeUiCache } from "../uiCache";
import { MissingScope } from "./MissingScope";
import { useTripDraft } from "./useTripDraft";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { tripHistory, tripPhase } from "../tripPhase";
import "../styles/trip-journey.css";
import { TripVisibilityChoice } from "./TripFileVisibility";
import { TripCoopShareModal, TripDocPreviewModal, TripPassShareModal, TripStubButtons, TripTodosMemoPanel, TripVaultPanel, TripUploadSummary } from "./TripHubPanels";
import {
  BedIcon, CheckIcon, CloudIcon, CopyIcon, ExternalIcon, MapPinIcon, PaperclipIcon, PlusIcon, RadarIcon, SearchIcon, ShieldIcon, TripIcon,
} from "./Icons";

const PACKING_CATEGORIES = [
  { id: "", label: "" },
  { id: "essentials", label: "packingEssentials" },
  { id: "clothing", label: "packingClothing" },
  { id: "tech", label: "packingTech" },
  { id: "weather", label: "packingWeather" },
];

function TravelerTrackChips({
  assigned,
  roster,
  sharedLabel,
}: {
  assigned?: string[];
  roster: TripTraveler[];
  sharedLabel: string;
}) {
  const { t } = useApp();
  if (roster.length < 2 && (!assigned || assigned.length === 0)) return null;
  const list = assigned ?? [];
  if (list.length === 0) {
    return (
      <span className="trip-track-pill is-shared">
        <Users size={11} strokeWidth={1.8} /> {sharedLabel}
      </span>
    );
  }
  return (
    <span className="trip-track-chips">
      {list.map((u) => {
        const idx = roster.findIndex((tv) => tv.username === u);
        if (idx < 0) return <span key={u} className="trip-track-pill">{travelerName(u, t, t("tripFormerTraveler"))}</span>;
        const name = roster[idx].display_name;
        return (
          <span key={u} className="trip-track-pill" data-track-idx={idx % 4}>
            <i className="trip-track-dot" /> {name}
          </span>
        );
      })}
    </span>
  );
}

function TravelerAssignPicker({
  value,
  roster,
  onChange,
  label,
  everyoneLabel,
  reselect = false,
}: {
  value: string[];
  roster: TripTraveler[];
  onChange: (next: string[]) => void;
  label: string;
  everyoneLabel: string;
  reselect?: boolean;
}) {
  const { t } = useApp();
  const activeKeys = reselect ? [] : value.filter(key => roster.some(tv => tv.username === key));
  const missing = activeKeys.length !== value.length;
  if (roster.length < 2 && !value.length && !reselect) return null;
  const isEveryone = !reselect && value.length === 0;
  function toggleOne(uname: string) {
    const exists = activeKeys.includes(uname);
    const next = exists ? activeKeys.filter((x) => x !== uname) : [...activeKeys, uname];
    // An explicit list stays limited to these people even when someone joins later.
    // Only the Everyone control can broaden the scope to future travelers.
    if (next.length) onChange(next);
    else if (missing) onChange(activeKeys);
  }
  return (
    <div className="field">
      <span>{label}</span>
      {reselect ? <small role="alert">{t("tripReviewScope")}</small> :
        missing && <small role="status">{t(value.some(needsTravelerReview) ? "tripReviewTravelers" : "tripTravelerChanged")}</small>}
      <div className="chips trip-traveler-picks">
        <button
          type="button"
          className="chip pick"
          data-on={isEveryone}
          aria-pressed={isEveryone}
          onClick={() => onChange([])}
        >
          <Users size={12} strokeWidth={1.75} /> {everyoneLabel}
        </button>
        {roster.map((tv, idx) => {
          const active = activeKeys.includes(tv.username);
          return (
            <button
              key={tv.username}
              type="button"
              className="chip pick"
              data-on={active}
              aria-pressed={active}
              aria-disabled={active && !missing && value.length === 1}
              onClick={() => toggleOne(tv.username)}
            >
              <i className="trip-track-dot" data-track-idx={idx % 4} /> {tv.display_name}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function calendarDay(start: string | undefined, day: number) {
  if (!start || !Number.isInteger(day) || day < 1) return "";
  return relativeDate(start, day - 1);
}

function dayIndexForDate(start: string | undefined, date: string, fallback: number) {
  if (!start || !date) return fallback;
  return Math.max(1, Math.min(60, 1 + Math.round((Date.parse(date) - Date.parse(start)) / 86400000)));
}

type MapStop = RouteStop | UnlocatedRouteStop;

function consistentLocalStops(map: RouteMapData, items: TripItem[]) {
  const byId = new Map(items.map((item) => [item.id, item]));
  // Ground transfers without coordinates share the unlocated list with local
  // stops. Verify their identity without counting them as a stay or activity.
  const unlocated = map.unlocated_stops ?? [];
  for (const stop of unlocated) {
    if (stop.kind !== "transit") continue;
    const item = byId.get(stop.id);
    if (item?.kind !== "transit" || stop.day !== item.day || stop.title.zh !== item.title.zh ||
        stop.title.en !== (item.title.en || item.title.zh)) return false;
  }
  const locals = [...map.stops, ...unlocated].filter((s) => s.kind !== "transit");
  return locals.length === items.filter((i) => i.kind === "stay" || i.kind === "activity").length && locals.every((stop) => {
    const item = byId.get(stop.id);
    if (!item || item.kind !== stop.kind || stop.day !== item.day || stop.title.zh !== item.title.zh || stop.title.en !== item.title.en) return false;
    byId.delete(stop.id);
    if (item.address) return item.address === stop.address;
    return !stop.address || [item.meta.zh, item.meta.en].some((note) => note.includes(stop.address!));
  });
}

type LocalLeg = {
  day: number; date: string; arrivalDate?: string; day_offset: number;
  origin_tz: string; dest_tz: string; start: string; end: string;
};

function transitTiming(leg: LocalLeg | null) {
  const arrivalDate = leg ? leg.arrivalDate ?? relativeDate(leg.date, leg.day_offset) : "";
  const arrivalOffset = leg?.date && arrivalDate
    ? (Date.parse(arrivalDate) - Date.parse(leg.date)) / 86400000 : leg?.day_offset ?? 0;
  const departAt = leg?.date && leg.start ? wallTimeSeconds(leg.date + "T" + leg.start, leg.origin_tz) : null;
  const arriveAt = leg && arrivalDate && leg.end ? wallTimeSeconds(arrivalDate + "T" + leg.end, leg.dest_tz) : null;
  const elapsed = departAt !== null && arriveAt !== null ? (arriveAt - departAt) / 60 : null;
  const transitError = arrivalOffset < -1 || arrivalOffset > 3 ? "tripArrivalRange"
    : (leg?.date && leg.start && departAt === null) || (leg && arrivalDate && leg.end && arriveAt === null)
      ? "tripInvalidClock" : elapsed !== null && elapsed <= 0 ? "tripArrivalEarly" : "";
  return { arrivalDate, arrivalOffset, elapsed, transitError };
}

function useLegZones(current: string, day: string, time: string) {
  const { state, locale } = useApp();
  const catalog = state.timezones.catalog;
  return useMemo(() => {
    const zones = catalog.map(c => c.tz);
    if (current && !zones.includes(current)) zones.push(current);
    return zones.map(value => {
      const local = day ? wallTimeSeconds(day + "T" + (time || "12:00"), value) : null;
      return { value, label: formatIanaTz(value, locale, local === null ? undefined : local * 1000) };
    });
  }, [catalog, current, day, time, locale]);
}

function TransitTimes({ leg, tripStart, routeChanged, change }: {
  leg: LocalLeg; tripStart?: string; routeChanged?: boolean; change: (value: LocalLeg) => void;
}) {
  const { t } = useApp();
  const { arrivalDate, elapsed, transitError, arrivalOffset } = transitTiming(leg);
  const departZones = useLegZones(leg.origin_tz, leg.date, leg.start);
  const arriveZones = useLegZones(leg.dest_tz, arrivalDate, leg.end);
  return <>
    <div className="grid-2">
      {tripStart || leg.date ? <>
        <label className="field">{t("tripLocalDepartureDate")}
          <input type="date" required value={leg.date} onChange={(e) => change({ ...leg, date: e.target.value,
            arrivalDate: undefined, day_offset: arrivalOffset, day: dayIndexForDate(tripStart, e.target.value, leg.day) })} />
        </label>
        <label className="field">{t("tripLocalArrivalDate")}
          <input type="date" required min={relativeDate(leg.date, -1)} max={relativeDate(leg.date, 3)} value={arrivalDate}
            onChange={(e) => change({ ...leg, arrivalDate: e.target.value })} />
        </label>
      </> : <>
        <label className="field">{t("dayIndexLabel")}
          <input type="number" min={1} max={60} value={leg.day} onChange={(e) => change({ ...leg, day: Number(e.target.value) || 1 })} />
        </label>
        <label className="field">{t("tripDateOffset")}
          <input type="number" min={-1} max={3} value={leg.day_offset} onChange={(e) => change({ ...leg, day_offset: Number(e.target.value) || 0 })} />
        </label>
      </>}
    </div>
    <div className="grid-2">
      <label className="field">{t("tripDepartClock")}
        <input type="time" value={leg.start} onChange={(e) => change({ ...leg, start: e.target.value })} />
      </label>
      <label className="field">{t("tripArriveClock")}
        <input type="time" value={leg.end} onChange={(e) => change({ ...leg, end: e.target.value })} />
      </label>
    </div>
    <div className="grid-2 trip-local-zones">
      <div className="field"><span>{t("originTz")}</span>
        <Select ariaLabel={t("originTz")} value={leg.origin_tz} onChange={(v) => change({ ...leg, origin_tz: v })} options={departZones} />
      </div>
      <div className="field"><span>{t("destTz")}</span>
        <Select ariaLabel={t("destTz")} value={leg.dest_tz} onChange={(v) => change({ ...leg, dest_tz: v })} options={arriveZones} />
      </div>
    </div>
    {routeChanged && <span className="small muted">{t("tripCheckZones")}</span>}
    {transitError ? <div className="trip-transit-feedback notice warn small" role="alert" tabIndex={-1}>
      <span>{t(transitError)}</span>
      {elapsed !== null && elapsed <= 0 && arrivalOffset === 0 &&
        <button type="button" className="btn sm trip-arrive-next" onClick={() => change({ ...leg, arrivalDate: relativeDate(leg.date, 1) })}>{t("tripArriveNext")}</button>}
    </div> : elapsed !== null && <div className="trip-transit-feedback small tnum" role="status">
      <strong>{t("tripElapsed", { duration: fmtDuration(elapsed) })}</strong>
      <span className="muted">{leg.start} → {leg.end}{arrivalOffset !== 0 && ` (${arrivalOffset > 0 ? "+" : ""}${arrivalOffset}d)`}</span>
    </div>}
  </>;
}

type CalendarTarget = { day: string; block_id: number };
type TransitReceipt = { id: number; version?: string; calendar?: CalendarTarget | null; dismiss: () => void };

// Split only a single explicit route. Keep a free-form or multi-stop title intact.
function railEndpoints(title: string) {
  const stops = title.split(/→|\u279c|->|—>|—|–|\s+(?:to|-)\s+|至|到/i).map(stop => stop.trim());
  return stops.length === 2 && stops.every(Boolean) ? stops : undefined;
}

function Transit({
  item, date, canWrite, roster, onEdit, onDelete, onOpenStub, receipt, reminder, onWatch,
}: {
  reminder?: FlightNotice; onWatch: () => void;
  receipt?: TransitReceipt;
  item: TripItem; date: string; canWrite: boolean; roster: TripTraveler[]; onEdit: () => void; onDelete: () => void; onOpenStub?: (doc: TripLinkedDoc) => void;
}) {
  const { b, t, locale, openScheduleDay, offline } = useApp();
  const meetup = reminder?.kind === "meetup" || reminder?.kind === "landing_meetup";
  const calendar = receipt?.calendar;
  const rail = item.transport_mode === "rail";
  const stations = rail ? railEndpoints(b(item.title)) : undefined;
  const codes = rail ? [] : `${item.title.en} ${item.title.zh}`.match(/\b[A-Z]{3}\b/g) ?? [];
  const origin = rail ? stations?.[0] : item.origin_code || codes[0] || "—";
  const destination = rail ? stations?.[1] : item.dest_code || codes[1] || "—";
  const depart = legEndpoint(item, false, date);
  const arrive = legEndpoint(item, true, date);
  const metaLine = [b(item.meta), t("localTimes")].filter(Boolean).join(" · ");
  return (
    <article className="pass card" tabIndex={-1} data-transport={item.transport_mode} data-trip-item-id={item.id} aria-label={b(item.title)}>
      <div className="pass-main">
        <div className="pass-end">
          <small>{t("tripDeparture")}</small>
          {origin && <strong className="tnum">{origin}</strong>}
          <span className="tnum big">{item.start || "—"}</span>
          {date && <time className="small tnum" dateTime={date}>{date}</time>}
          <small className="tnum">{depart.offset || depart.zone || t("tripZoneUnknown")}</small>
        </div>
        <div className="pass-mid">
          <span className="badge tnum">{item.badge || (rail ? t("tripRail") : "")}</span>
          <div className="route"><i />{rail ? <TrainFront size={16} strokeWidth={1.65} aria-label={t("tripRail")} /> : <TripIcon size={16} />}<i /></div>
          <small className="tnum">{item.duration_min !== null ? fmtDuration(item.duration_min) : ""}</small>
        </div>
        <div className="pass-end right">
          <small>{t("tripArrival")}</small>
          {destination && <strong className="tnum">{destination}</strong>}
          <span className="tnum big">{item.end || "—"}{!!item.day_offset && <sup>{item.day_offset > 0 ? "+" : ""}{item.day_offset}d</sup>}</span>
          {arrive.date && <time className="small tnum" dateTime={arrive.date}>{arrive.date}</time>}
          <small className="tnum">{arrive.offset || arrive.zone || t("tripZoneUnknown")}</small>
        </div>
      </div>
      <footer>
        <div className="pass-foot-info">
          <div className="row-gap wrap">
            {!stations && <strong>{b(item.title)}</strong>}
            <TravelerTrackChips assigned={item.travelers} roster={roster} sharedLabel={t("tripTrackSharedBadge")} />
          </div>
          <span className="muted">{metaLine}</span>
        </div>
        <div className="row-gap">
          {onOpenStub && <TripStubButtons docs={itemStubs(item)} label={t("tripStubBtn")} onOpen={onOpenStub} />}
          {canWrite && (
            <div className="pass-actions">
              <button type="button" className="icon-btn sm" onClick={onEdit} aria-label={t("editBooking")} title={t("editBooking")}>
                <Pencil size={14} strokeWidth={1.65} />
              </button>
              <button type="button" className="icon-btn sm trip-del-btn" onClick={onDelete} aria-label={t("deleteBooking")} title={t("deleteBooking")}>
                <Trash2 size={14} strokeWidth={1.65} />
              </button>
            </div>
          )}
        </div>
      </footer>
      {reminder && reminder.kind !== "departure" && <div className="trip-transit-receipt">
        {meetup && <span className="small tnum">{t("flightNoticeMeet", {
          time: new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-GB", {
            timeZone: item.dest_tz || "UTC", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
            hourCycle: "h23", timeZoneName: "shortOffset",
          }).format(reminder.at * 1000),
        })}</span>}
        <button type="button" className="btn sm" disabled={offline} onClick={onWatch}>{t("flightNoticeWatch")}</button>
      </div>}
      {receipt && <div className="trip-transit-receipt">
        <span className="row-gap small" role="status"><Check size={15} />{t("bookingUpdated")}</span>
        {calendar && <button type="button" className="btn sm trip-change-calendar"
          onClick={() => openScheduleDay(calendar.day, calendar.block_id)}>{t("tripSeeCalendar")}</button>}
        <button type="button" className="icon-btn sm" onClick={receipt.dismiss} aria-label={t("close")}><X size={15} /></button>
      </div>}
    </article>
  );
}

type FlightLookup = NonNullable<RadarAlert["suggested_search"]>;

function ReturnFlightModal({ tripId, lookup, onClose }: { tripId: number; lookup: FlightLookup; onClose: () => void }) {
  const { t } = useApp();
  const [result, setResult] = useState<Pick<FlightSearchResult, "links" | "date"> | "failed" | null>(null);

  useEffect(() => {
    let current = true;
    api<Pick<FlightSearchResult, "links" | "date">>(`/api/trips/${tripId}/flights/search`, "POST", lookup)
      .then((data) => { if (current) setResult(data); })
      .catch(() => { if (current) setResult("failed"); });
    return () => { current = false; };
  }, [tripId, lookup]);

  return (
    <Modal title={t("queryReturnBtn", { o: lookup.origin, d: lookup.destination })} closeLabel={t("close")} onClose={onClose}>
      {result === null ? <p role="status" className="muted">{t("loading")}</p>
        : result === "failed" ? <p role="alert" className="muted">{t("actionFailed")}</p>
        : (
          <div className="stack">
            <div className="small muted tnum">{result.date}</div>
            <p className="small muted">{t("tripReturnSearchHint")}</p>
            <div className="row-gap wrap">
              <a className="btn" href={result.links.google_flights} target="_blank" rel="noopener noreferrer"><ExternalIcon size={13} /> {t("googleFlights")}</a>
              <a className="btn" href={result.links.trip_com} target="_blank" rel="noopener noreferrer"><ExternalIcon size={13} /> {t("tripCom")}</a>
            </div>
          </div>
        )}
    </Modal>
  );
}

// Fixed phone controls sit outside the list. Reserve their measured height so
// native focus, scrollIntoView and touch scrolling use the same visible area.
function useTripViewport(phone: HTMLElement | null, desktop: HTMLElement | null, section: string, tripId?: number) {
  const stage = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const scroll = stage.current?.closest<HTMLElement>(".main-scroll");
    const bars = phone?.closest<HTMLElement>(".orbit-bottom-bars") ?? desktop;
    if (!scroll || !bars || !tripId) return;
    const viewport = window.visualViewport;
    const update = () => {
      const field = document.activeElement;
      const editing = field instanceof HTMLElement && scroll.contains(field) &&
        field.matches("input:not([type=checkbox], [type=radio], [type=file]), textarea, [contenteditable=true]");
      // Narrow desktop windows already reserve their navigation via flex layout.
      const barTop = bars.getBoundingClientRect().top;
      const bottom = editing && viewport ? Math.min(barTop, viewport.offsetTop + viewport.height) : barTop;
      const inset = Math.max(0, (phone ? window.innerHeight : barTop) - bottom);
      scroll.style.setProperty("--trip-dock-inset", Math.ceil(inset) + "px");
      if (editing) {
        const rect = field.getBoundingClientRect();
        const top = Math.max(scroll.getBoundingClientRect().top, viewport?.offsetTop ?? 0);
        if (rect.bottom > bottom - 12) scroll.scrollTop += rect.bottom - bottom + 12;
        else if (rect.top < top + 12) scroll.scrollTop += rect.top - top - 12;
      }
    };
    const observer = new ResizeObserver(update);
    observer.observe(bars, { box: "border-box" });
    window.addEventListener("resize", update);
    viewport?.addEventListener("resize", update);
    scroll.addEventListener("focusin", update);
    scroll.addEventListener("focusout", update);
    update();
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", update);
      viewport?.removeEventListener("resize", update);
      scroll.removeEventListener("focusin", update);
      scroll.removeEventListener("focusout", update);
      scroll.style.removeProperty("--trip-dock-inset");
    };
  }, [phone, desktop, tripId, section]);
  return stage;
}

function TripItemForm({ tripId, plan, children }: {
  tripId: number;
  plan: { kind: "checklist"; scope: "shared" | "personal" }
    | { kind: "activity"; track: string; day: number; date: string; membersVersion?: string; label: string };
  children?: React.ReactNode;
}) {
  const { drafts, t, run } = useApp();
  const packing = plan.kind === "checklist";
  const slot = packing ? "packing/" + plan.scope : "stop/" + (plan.date || plan.day) + "/" + plan.track;
  const { fields, change, submit, busy } = useTripDraft<{ title: string; time: string; membersVersion?: string }>(tripId, slot);
  const membersVersion = packing ? undefined : plan.membersVersion;
  const changed = !!fields && fields.membersVersion !== membersVersion;
  const { title = "", time = "" } = fields ?? {};
  const edit = (title: string, time: string) => change(title || time ? {
    title, time, membersVersion: fields ? fields.membersVersion : membersVersion,
  } : undefined);
  const label = t(packing ? "addItem" : "addStop");
  function add() {
    if (!title.trim() || changed) return;
    const payload = {
      members_version: fields?.membersVersion,
      kind: plan.kind, title: title.trim(), day_index: packing ? 0 : plan.day, start_time: time,
      packing_scope: packing ? plan.scope : "personal", travelers: !packing && plan.track !== ALL_TRACKS ? [plan.track] : [],
    };
    submit(async () => !!await run(() => drafts.creations.submit(`/api/trips/${tripId}/items`, payload)));
  }
  return <form className={packing ? "list-row trip-packing-add-row" : "form-row compact"}
    onSubmit={event => { event.preventDefault(); add(); }}>
    {children}
    {changed && !packing && <div className="notice warn row-gap wrap" role="alert" style={{ flexBasis: "100%" }}>
      <span className="grow" style={{ overflowWrap: "anywhere" }}>{t("tripReviewRoster")} · {plan.label}</span>
      <button type="button" className="btn sm" disabled={busy}
        onClick={() => change({ title, time, membersVersion })}>{t("tripConfirmRoster")}</button>
    </div>}
    {!packing && <input name="time" type="time" aria-label={t("start")} value={time} readOnly={busy}
      onChange={e => edit(title, e.target.value)} />}
    <input name="title" className={packing ? "plain" : undefined} placeholder={label} maxLength={120} aria-label={label}
      value={title} readOnly={busy} onChange={e => edit(e.target.value, time)} />
    <button type="submit" className="btn ghost sm" aria-label={label} disabled={busy || changed || !title.trim()}><PlusIcon size={14} /></button>
  </form>;
}

// Only navigation survives a change of trip or permission. Editors, pending
// dialogs and remote responses belong to a single instance of TripWorkspace.
function useTripSelection() {
  const { state, t, toast, pendingRecord } = useApp();
  const uid = state.user.id;
  const now = useNowTick();
  const isClosedTrip = (p: typeof state.projects[number]) => ["completed", "archived", "cancelled", "canceled"].includes(p.status.toLowerCase());
  const localDates = new Map<string, string>();
  const todayAt = (zone: string) => {
    if (!localDates.has(zone)) localDates.set(zone, dateIn(now, zone));
    return localDates.get(zone)!;
  };
  const tripGroup = (p: typeof state.projects[number]) => {
    if (isClosedTrip(p)) return 3;
    const today = todayAt(p.timezone || state.timezones.home.tz);
    const shield = state.travel_shield;
    if (shield?.project_id === p.id && shield.active && (!shield.ends_at || now < Date.parse(shield.ends_at))) return 1;
    if (p.end_date && p.end_date < today) return 3;
    if (p.start_date && p.start_date > today) return 0;
    if (p.start_date && p.end_date && p.start_date <= today && p.end_date >= today) return 1;
    return 2;
  };
  const trips = state.projects.filter((p) => p.domain === "trip").sort((a, c) => {
    const group = tripGroup(a) - tripGroup(c);
    if (group) return group;
    const dateA = tripGroup(a) === 3 ? a.end_date : a.start_date;
    const dateB = tripGroup(c) === 3 ? c.end_date : c.start_date;
    return (tripGroup(a) === 3 ? dateB.localeCompare(dateA) : dateA.localeCompare(dateB)) || a.id - c.id;
  });
  const [subTab, setSubTab] = useUiState<"overview" | "vault" | "memo" | "map" | "ledger">(uid, "trips.subTab", "overview");
  const currentTrip = trips.find((p) => p.id === state.travel_shield?.project_id && tripGroup(p) === 1)
    ?? trips.find((p) => tripGroup(p) === 1) ?? trips.find((p) => tripGroup(p) !== 3);
  const [selectedId, select] = useState(() => {
    const saved = readUiCache<number | null>(uid, "trips.pid", null);
    const last = trips.find(p => p.id === saved);
    // On a fresh visit prefer an upcoming trip over an ended overview.
    // Never replace a missing or revoked destination with a writable one.
    return last && subTab === "overview" && tripGroup(last) === 3 && currentTrip ? currentTrip.id : saved;
  });
  // Mount the destination before the keyed workspace consumes the focus
  // request. A remount after consumption would lose its pending row selector.
  const incoming = pendingRecord?.userId === uid && pendingRecord.cabin === "trips"
    ? trips.find(p => p.id === pendingRecord.id) : undefined;
  const trip = incoming ?? (selectedId == null ? (currentTrip ?? trips[0]) : trips.find(p => p.id === selectedId));
  const tripId = trip?.id;
  useLayoutEffect(() => {
    if (selectedId == null && tripId != null) select(tripId);
    writeUiCache(uid, "trips.pid", selectedId ?? tripId ?? null);
  }, [uid, selectedId, tripId]);

  const [mapDay, setMapDay] = useUiState<number>(uid, "trips.mapDay", 0);
  const [mapScope, setMapScope] = useUiState<"local" | "transit">(uid, "trips.mapScope", "local");
  const [focusStop, setFocusStop] = useState<number | null>(null);
  const [shareFor, setShareFor] = useState<number | null>(null);
  const [focusItemId, setFocusItemId] = useState<number | "project" | "vault" | null>(null);
  const [focusTodo, setFocusTodo] = useState<number | null>(null);
  const [review, setReview] = useState<ReturnType<typeof takeBookingReview>>(null);
  const [historyFor, setHistoryFor] = useState<number | null>(null);
  const setPid = useCallback((id: number | null) => {
    select(id);
    setHistoryFor(null);
    setFocusItemId(null);
    setFocusTodo(null);
    setShareFor(null);
    setFocusStop(null);
    setReview(null);
  }, []);
  useEffect(() => {
    const receive = () => {
      const next = takeBookingReview(uid);
      if (!next) return;
      if (!trips.some(p => p.id === next.tripId && p.role !== "viewer")) {
        toast(t("tripUnavailable"));
        return;
      }
      setPid(next.tripId);
      setReview(next);
    };
    receive();
    window.addEventListener("orbit:booking-review", receive);
    return () => window.removeEventListener("orbit:booking-review", receive);
  }, [uid, state.projects, t, toast, setPid]);

  return { uid, now, isClosedTrip, todayAt, tripGroup, trips, trip, currentTrip, setPid, missing: selectedId != null && !trip,
    subTab, setSubTab, historyFor, setHistoryFor, mapDay, setMapDay, mapScope, setMapScope, focusStop, setFocusStop,
    shareFor, setShareFor, focusItemId, setFocusItemId, focusTodo, setFocusTodo, review, setReview };
}

// A traveler's rebooking can change a meetup without changing my ticket.
function flightRevisions(items: TripItem[], projectId: number) {
  return items.filter(it => it.project_id === projectId && it.kind === "transit")
    .map(it => it.id + ":" + it.version).sort().join(",");
}

export function TripsView() {
  const selection = useTripSelection();
  const { uid, trip } = selection;
  return <TripWorkspace key={`${uid}/${trip?.id}/${trip?.role}`} {...selection} />;
}

function TripWorkspace({
  uid, now, isClosedTrip, todayAt, tripGroup, trips, trip, currentTrip, setPid, missing,
  subTab, setSubTab, historyFor, setHistoryFor, mapDay: preferredMapDay, setMapDay, mapScope, setMapScope, focusStop, setFocusStop,
  shareFor, setShareFor, focusItemId, setFocusItemId, focusTodo, setFocusTodo, review, setReview,
}: ReturnType<typeof useTripSelection>) {
  const { state, drafts: workspaceDrafts, t, b, locale, run, reload, go, toast, openDock } = useApp();
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const [watchHint, setWatchHint] = useState<{ id: number; version: string; reveal?: boolean; connection?: { id: number; version: string } }>();
  const [clickedFlight, setClickedFlight] = useState<{ notice: FlightNotice; revisions: string }>();
  const flightNotice = clickedFlight && clickedFlight.revisions === flightRevisions(state.trip_items, clickedFlight.notice.project_id)
    ? clickedFlight.notice : undefined;
  const [creating, setCreating] = useState(false);
  const [submittingTrip, setSubmittingTrip] = useState(false);
  const creatingRequest = useRef(0);
  useLayoutEffect(() => () => { creatingRequest.current++; }, []);
  function closeCreation() {
    creatingRequest.current++;
    setCreating(false);
    setSubmittingTrip(false);
  }
  const [importing, setImporting] = useState<number | null>(null);
  const importRequest = useRef(0);
  const parsingRequest = useRef<AbortController>();
  const [retry, setRetry] = useState<BookingRetry | null>(null);
  const source = useRef<BookingRetry["source"]>();
  const audience = useRef<string>();
  const [pendingDoc, setPendingDoc] = useState<{ id: string; after: number }>();
  const [hubRead, setHubRead] = useState(0);
  const [upload, setUpload] = useState<BookingFile | null>(null);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [importError, setImportError] = useState("");
  const inboxId = useRef<string>();
  const finishDraft = useRef<(fileOnly: boolean, reviewText: string) => void>();
  const incomingId = useRef<string | null>(null);
  const [importVisibility, setImportVisibility] = useState<DocumentVisibility | null>(null);
  const bookingVisibility = importVisibility ?? state.user.trip_document_visibility ?? "private";
  const [rawText, setRawText] = useState("");
  const temporary = isTemporaryDevice();
  const shotName = upload?.file.name;
  const [retryingPhoto, setRetryingPhoto] = useState(false);
  const photo = upload && !isTripPdf(upload.file);
  const [drafts, setDrafts] = useState<(BookingDraft & { arrivalDate?: string })[]>([]);
  const [stageId, setStageId] = useState("");
  const transferring = !!upload && !stageId && (uploadProgress ?? 0) < 100;
  const stage = useRef<BookingStage>();
  const [fromCapture, setFromCapture] = useState(false);
  const [parseEngine, setParseEngine] = useState<ChatEngineMeta | null>(null);
  const [parsing, setParsing] = useState(false);
  const [committing, setCommitting] = useState(false);

  const [radarData, setRadarData] = useState<{ key: string; data: RadarData } | null>(null);
  const [routeSnapshot, setRouteSnapshot] = useState<{ key: string; map: RouteMapData | null } | null>(null);
  const [routeAttempt, setRouteAttempt] = useState(0);
  const [hubSnapshot, setHub] = useState<TripHubState | null>(null);
  const [hubFailedFor, setHubFailedFor] = useState<number | null>(null);
  const hubRequest = useRef(0);
  const activeHub = useRef(trip?.id);
  activeHub.current = trip?.id;
  const [expenseDetail, setExpenseDetail] = useState<number | null>(null);
  const [expenseShareOpen, setExpenseShareOpen] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const [radarOverride, setRadarOverride] = useState<number | null>(null);
  const [sharingPanel, setSharingPanel] = useState<"choose" | "collaboration" | "pass" | null>(null);
  const [previewDoc, setPreviewDoc] = useState<(TripDocument | TripLinkedDoc) | null>(null);
  const { phone: phoneDock, desktop: desktopDock } = useTripPhoneDock();
  const sectionAnchor = useRef<HTMLDivElement>(null);
  const phoneTrackScroll = useRef<HTMLDivElement>(null);

  const [mapStyle, setMapStyle] = useState<MapStyleMode>(() => {
    try {
      const saved = localStorage.getItem("orbit.map_style");
      if (saved === "real" || saved === "amap" || saved === "vector") return saved;
    } catch { /* ignore */ }
    return "real";
  });
  const [activeLegSeq, setActiveLegSeq] = useState<number | null>(null);
  const [driverSelection, setDriverSelection] = useState<{ tripId: number; id: number; kind: string } | null>(null);
  const [focusAddressId, setFocusAddressId] = useState<number | null>(null);
  const [expenseFilter, setExpenseFilter] = useState<EntryFilter>("all");
  const [returnLookup, setReturnLookup] = useState<FlightLookup | null>(null);
  const [packing, setPacking] = useState(false);
  const [expenseToDelete, setExpenseToDelete] = useState<TripExpenseItem | null>(null);
  const { removing: deletingExpense, removeExpense } = useExpenseDeletion();
  const liveExpense = expenseToDelete && state.trip_expenses[expenseToDelete.project_id]?.items.find(e => e.id === expenseToDelete.id);
  const expenseChanged = !deletingExpense && !!expenseToDelete && (!liveExpense?.can_delete || liveExpense.delete_version !== expenseToDelete.delete_version);
  const [editingItem, setEditingItem] = useState<{
    version?: string; id: number; kind: TripItem["kind"]; day: number; date: string; end_day: number; badge: string; title: string;
    start: string; end: string; origin_tz: string; dest_tz: string; day_offset: number; meta: string;
    travelers: string[]; membersVersion?: string; address: string; initialAddress: string;
    initialTitle?: string; initialMeta?: string; arrivalDate?: string;
  } | null>(null);
  const [transitReceipt, setTransitReceipt] = useState<Omit<TransitReceipt, "dismiss">>();
  const [savingItem, setSavingItem] = useState(false);
  const [itemToDelete, setItemToDelete] = useState<TripItem | null>(null);
  const [deletingItem, setDeletingItem] = useState(false);
  const [editingTrip, setEditingTrip] = useState<{
    version?: string; id: number; name: string; destination: string; timezone: string; start_date: string; end_date: string;
  } | null>(null);
  const [savingTrip, setSavingTrip] = useState(false);
  const [deletingTripOpen, setDeletingTripOpen] = useState(false);
  const [deletingTrip, setDeletingTrip] = useState(false);
  const [cachingTripHead, setCachingTripHead] = useState(false);
  const [activeTrack, setActiveTrack] = useState<string>(ALL_TRACKS);
  const [companionModalOpen, setCompanionModalOpen] = useState(false);
  const [packingFilter, setPackingFilter] = useState<"all" | "shared" | "personal">("all");
  const [mergePair, setMergePair] = useState<{ srcId: number; dstId: number } | null>(null);
  const [mergeStaysShared, setMergeStaysShared] = useState(true);
  const [merging, setMerging] = useState(false);
  const [newPackingScope, setNewPackingScope] = useState<"shared" | "personal">("shared");
  const offlineVault = useOfflineVaultStats();

  const tripStage = useTripViewport(phoneDock, desktopDock, subTab, trip?.id);
  const hub = hubSnapshot?.project_id === trip?.id ? hubSnapshot : null;
  const tripItems = trip ? state.trip_items.filter((i) => i.project_id === trip.id) : [];
  const routeItems = tripItems.filter((i) => !i.packing_category && i.kind !== "checklist" && (activeTrack === ALL_TRACKS || !i.travelers?.length || i.travelers.includes(activeTrack)));
  const routeKey = JSON.stringify([uid, trip?.id, trip?.members_version, activeTrack, trip?.name, trip?.destination, trip?.timezone, routeItems.map((i) =>
    [i.id, i.kind, i.day, i.end_day, i.title, i.meta, i.address, i.badge, i.start, i.end, i.origin_code, i.dest_code, i.travelers])]);
  const routeMap = routeSnapshot?.key === routeKey ? routeSnapshot.map : null;
  const driverStop: MapStop | null = routeMap && driverSelection?.tripId === trip?.id
    ? [...routeMap.stops, ...(routeMap.transit_stops ?? []), ...(routeMap.unlocated_stops ?? [])]
      .find((s) => s.id === driverSelection?.id && s.kind === driverSelection.kind) ?? null : null;
  function setDriverStop(stop: MapStop | null) {
    setDriverSelection(stop && trip ? { tripId: trip.id, id: stop.id, kind: stop.kind } : null);
  }
  const visibleStubs = hub ? tripDocumentsByItem(hub.documents) : null;
  const items = visibleStubs
    ? tripItems.map((item) => ({ ...item, linked_docs: visibleStubs.get(item.id) ?? [] }))
    : tripItems;
  type Unsynced = NonNullable<typeof editingTrip | typeof editingItem>;
  const editScope = "itinerary." + trip?.id;
  const editKey = (edit: Unsynced) => editScope + (("kind" in edit) ? ":item." : ":trip.") + edit.id;
  const [draftsFor, setDraftsFor] = useState<{ scope: string; rows: Unsynced[] } | null>(null);
  const [editRevision, setEditRevision] = useState(0);
  useEffect(() => {
    let live = true;
    void pendingEdits<Unsynced>(uid, editScope).then(rows => {
      if (live) setDraftsFor({ scope: editScope, rows });
    }).catch(() => undefined);
    return () => { live = false; };
  }, [uid, editScope, editRevision]);
  const latestItem = tripItems.find(item => item.id === editingItem?.id);
  const rosterChanged = !!editingItem && editingItem.membersVersion !== trip?.members_version;
  const itemConflict = !!editingItem && (!latestItem || (!!editingItem.version && editingItem.version !== latestItem.version));
  const tripConflict = !!editingTrip && (!!editingTrip.version && editingTrip.version !== trip?.version);
  async function clearEdit(edit: Unsynced) {
    await keepEdit(uid, editKey(edit), null).catch(() => undefined);
    setEditRevision(n => n + 1);
  }
  async function patch(path: string, body: object, edit: Unsynced) {
    let result;
    try {
      result = await api<{ version?: string; calendar_target?: CalendarTarget | null }>(path, "PATCH", { ...body, base_version: edit.version });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        toast(t(err.message === "project members changed" ? "tripReviewScope" : "tripVersionConflict"));
        await reload();
      } else if (err instanceof TypeError || !navigator.onLine || (err instanceof ApiError && !err.status)) {
        try {
          await keepEdit(uid, editKey(edit), edit);
          setEditRevision(n => n + 1);
          toast(t("tripDraftKept"));
        } catch { toast(t("tripDraftNotStored")); }
      } else toast(t("actionFailed"));
      return false;
    }
    await clearEdit(edit);
    await reload();
    return result;
  }
  const canWrite = trip ? trip.role !== "viewer" : false;
  const rawRoster: TripTraveler[] = trip
    ? (trip.travelers && trip.travelers.length > 0
      ? trip.travelers
      : trip.members.map((m) => ({ username: m.username.toLowerCase(), display_name: m.display_name, role: m.role })))
    : [];
  const expensePeople = ledgerPeople(state.ledgers?.find(l => l.project_id === trip?.id)?.participants ?? [], t, rawRoster);
  const tripPeople = ledgerPeople([], t, rawRoster, "tripTrackNameOnly");
  const roster = rawRoster.map(person => ({ ...person, display_name: tripPeople.label(person.username) }));
  const myUsername = state.user.username.toLowerCase();
  const shield = trip && !isClosedTrip(trip) && state.travel_shield?.project_id === trip.id ? state.travel_shield : null;
  const journey = trip && tripPhase(trip, items, myUsername, state.timezones.home.tz, now, shield);
  const showRadar = subTab === "overview" && (journey?.phase !== "ended" || radarOverride === trip?.id);
  const radarKey = JSON.stringify([uid, trip?.id, state.today]);
  const radar = showRadar && radarData?.key === radarKey ? radarData.data : null;
  const [radarFailed, setRadarFailed] = useState(false);
  useEffect(() => {
    const scroll = phoneTrackScroll.current;
    if ((!phoneDock && !desktopDock) || !scroll) return;
    const reveal = () => {
      const selected = scroll.querySelector<HTMLElement>('[aria-pressed="true"]');
      if (!selected) return;
      const outer = scroll.getBoundingClientRect(), inner = selected.getBoundingClientRect();
      if (inner.left < outer.left) scroll.scrollLeft -= outer.left - inner.left;
      else if (inner.right > outer.right) scroll.scrollLeft += inner.right - outer.right;
    };
    let frame = 0;
    const scheduleReveal = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(reveal);
    };
    const observer = new ResizeObserver(scheduleReveal);
    observer.observe(scroll);
    window.addEventListener("resize", scheduleReveal);
    scheduleReveal();
    return () => { cancelAnimationFrame(frame); observer.disconnect(); window.removeEventListener("resize", scheduleReveal); };
  }, [phoneDock, desktopDock, activeTrack, roster.length, subTab]);
  const previewBelongsToTrip = previewDoc && (hub
    ? hub.documents.some((doc) => doc.id === previewDoc.id)
    : hubFailedFor !== trip?.id && items.some((item) => itemStubs(item).some((doc) => doc.id === previewDoc.id)));
  useAgentPage({
    project_id: trip?.id,
    tab: subTab,
    traveler: roster.find((member) => member.username === activeTrack)?.username,
    document_id: previewBelongsToTrip ? previewDoc.id : undefined,
  });

  useEffect(() => {
    const focusAddress = (event: Event) => {
      const id = (event as CustomEvent<number>).detail;
      if (Number.isSafeInteger(id) && id > 0) setFocusAddressId(id);
    };
    window.addEventListener("orbit:focus-trip-address", focusAddress);
    return () => window.removeEventListener("orbit:focus-trip-address", focusAddress);
  }, []);
  useEffect(() => {
    if (focusAddressId === null) return;
    const item = state.trip_items.find((it) => it.id === focusAddressId && (it.kind === "stay" || it.kind === "activity"));
    if (!item) return;
    setPid(item.project_id);
    setActiveTrack((track) => !item.travelers?.length || item.travelers.includes(track) ? track : ALL_TRACKS);
    setMapDay(item.day);
    setMapScope("local");
    setActiveLegSeq(null);
    setDriverSelection(null);
    setSubTab("map");
    setFocusStop(item.id);
    setFocusAddressId(null);
  }, [focusAddressId, state.trip_items, setPid, setMapDay, setMapScope, setSubTab]);
  useEffect(() => {
    if (focusStop === null) return;
    if (subTab === "map" && routeSnapshot?.key !== routeKey) return;
    const stage = tripStage.current;
    const target = stage?.querySelector<HTMLElement>(`[data-route-item-id="${focusStop}"]`);
    if (target && !stage?.closest(".is-agent-controlling")) {
      target.scrollIntoView({ block: "center", inline: "nearest" });
      target.focus({ preventScroll: true });
    }
    setFocusStop(null);
  }, [focusStop, subTab, routeKey, routeSnapshot, tripStage]);
  useEffect(() => {
    if (activeTrack !== ALL_TRACKS && !roster.some((tv) => tv.username === activeTrack)) {
      setActiveTrack(ALL_TRACKS);
    }
  }, [trip?.id, trip?.members_version, roster.length, activeTrack]);

  const openTrip = useCallback((id: number, itemId?: number, share = false) => {
    if (!trips.some(p => p.id === id) || (itemId !== undefined &&
        !state.trip_items.some(item => item.project_id === id && item.id === itemId))) return null;
    setPid(id);
    setShareFor(share ? id : null);
    setSubTab("overview");
    setActiveTrack(ALL_TRACKS);
    setPackingFilter("all");
    setFocusItemId(share ? null : itemId ?? "project");
  }, [state.projects, state.trip_items, setPid, setSubTab]);
  useEffect(() => {
    const focusTrip = () => {
      try {
        const id = Number(sessionStorage.getItem("orbit.focus_trip_id"));
        if (!id) return;
        const target = Number(sessionStorage.getItem("orbit.focus_trip_item_id"));
        const share = sessionStorage.getItem("orbit.open_trip_share") === uid + ":" + id;
        sessionStorage.removeItem("orbit.open_trip_share");
        sessionStorage.removeItem("orbit.focus_trip_id");
        sessionStorage.removeItem("orbit.focus_trip_item_id");
        if (openTrip(id, target || undefined, share) === null) toast(t("searchRecordMissing"));
      } catch { /* storage may be disabled */ }
    };
    focusTrip();
    window.addEventListener("orbit:focus-trip", focusTrip);
    return () => window.removeEventListener("orbit:focus-trip", focusTrip);
  }, [uid, openTrip, t, toast]);
  useRecordTarget("trips", target => {
    if (target.entryId != null || target.expenseId != null) {
      if (!trips.some(p => p.id === target.id)) return null;
      setPid(target.id);
      setSubTab("ledger");
      setExpenseFilter("all");
      setExpenseDetail(null);
      setFocusItemId(null);
      return target.entryId != null ? `[data-trip-entry="${target.entryId}"]` : `[data-trip-expense="${target.expenseId}"]`;
    }
    if (target.bookingRetry) {
      if (!canWrite || trip?.id !== target.id || importing) return null;
      setPid(target.id);
      resetImportModal();
      setImporting(target.id);
      setRawText(target.bookingRetry.note ?? "");
      setRetry(target.bookingRetry);
      setImportError("bookingRetrySaved");
      return;
    }
    if (target.vault) {
      if (target.documentId) locateOriginal(target.documentId);
      if (!trips.some(p => p.id === target.id)) return null;
      setPid(target.id);
      setSubTab("vault");
      setFocusItemId("vault");
      setActiveTrack(ALL_TRACKS);
      return;
    }
    if (target.todoId == null) {
      if (target.flight && !state.trip_items.some(i => i.id === target.itemId &&
          i.project_id === target.id && i.version === target.flight?.version)) return null;
      setClickedFlight(target.flight && {
        notice: target.flight, revisions: flightRevisions(state.trip_items, target.id),
      });
      const missing = openTrip(target.id, target.itemId);
      if (missing !== null && target.reviewedConnection) setFocusItemId(null);
      setWatchHint(missing !== null && target.itemId && target.reviewedArrivalVersion
        ? { id: target.itemId, version: target.reviewedArrivalVersion, connection: target.reviewedConnection } : undefined);
      return missing;
    }
    if (!trips.some(p => p.id === target.id)) return null;
    setPid(target.id);
    setSubTab("memo");
    setFocusTodo(target.todoId);
  });
  const [itemAnchor, setItemAnchor] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => {
    const stage = tripStage.current;
    const scroll = stage?.closest<HTMLElement>(".main-scroll");
    if (!itemAnchor || !stage || !scroll) return;
    // The radar and other summaries can load above an already focused ticket.
    // Keep that ticket visible only until the user takes over navigation.
    const listeners = new AbortController();
    const release = () => {
      observer.disconnect();
      listeners.abort();
      setItemAnchor(null);
    };
    const observer = new ResizeObserver(() => {
      if (document.activeElement !== itemAnchor || !stage.contains(itemAnchor)) return release();
      const bounds = scroll.getBoundingClientRect();
      const rect = itemAnchor.getBoundingClientRect();
      if (rect.top < bounds.top || rect.bottom > bounds.bottom) {
        itemAnchor.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
      }
    });
    observer.observe(stage);
    observer.observe(scroll);
    const options = { capture: true, passive: true, signal: listeners.signal };
    itemAnchor.addEventListener("blur", release, options);
    for (const event of ["pointerdown", "wheel", "touchmove", "keydown"]) {
      window.addEventListener(event, release, options);
    }
    return () => { observer.disconnect(); listeners.abort(); };
  }, [itemAnchor, tripStage]);
  useEffect(() => {
    if (!focusItemId || !trip) return;
    if (focusItemId === "vault") {
      if (subTab === "vault") {
        const bar = tripStage.current?.querySelector<HTMLElement>(".trip-storage-bar");
        if (bar) {
          bar.tabIndex = -1;
          bar.focus({ preventScroll: true });
          bar.scrollIntoView({ block: "center" });
        }
      }
      setFocusItemId(null);
      return;
    }
    if (subTab !== "overview") return;
    if (focusItemId === "project") {
      tripStage.current?.closest(".main-scroll")?.scrollTo({ top: 0, behavior: "instant" });
      tripStage.current?.querySelector<HTMLElement>(".trip-head")?.focus({ preventScroll: true });
      setFocusItemId(null);
      return;
    }
    const target = tripStage.current?.querySelector<HTMLElement>(`[data-trip-item-id="${focusItemId}"]`);
    if (!target?.getClientRects().length && historyFor !== trip.id) {
      setHistoryFor(trip.id);
      return;
    }
    if (target?.getClientRects().length) {
      target.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
      if (!target.hasAttribute("tabindex")) target.tabIndex = -1;
      target.focus({ preventScroll: true });
      setItemAnchor(target);
      target.classList.add("agent-focus-pulse");
      window.setTimeout(() => target.classList.remove("agent-focus-pulse"), 1450);
    } else toast(t("searchRecordMissing"));
    setFocusItemId(null);
  }, [focusItemId, subTab, trip?.id, historyFor]);
  useEffect(() => {
    const consumeReminder = () => {
      const url = new URL(window.location.href);
      const reminder = url.searchParams.get("trip_reminder");
      if (reminder === null) return;
      url.searchParams.delete("trip_reminder");
      window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
      if (!/^[1-9]\d*$/.test(reminder)) return;
      const target = Number(reminder);
      if (Number.isSafeInteger(target) && trips.some((entry) => entry.id === target)) {
        setPid(target);
        setActiveTrack(ALL_TRACKS);
        setSubTab("overview");
      }
    };
    const initial = window.setTimeout(consumeReminder, 0);
    window.addEventListener("orbit:trip-reminder", consumeReminder);
    return () => { window.clearTimeout(initial); window.removeEventListener("orbit:trip-reminder", consumeReminder); };
  }, [uid, state.projects]);

  const canShare = trip?.role === "owner";
  useEffect(() => {
    if (!shareFor || shareFor !== trip?.id) return;
    if (canShare) setSharingPanel("choose");
    setShareFor(null);
  }, [shareFor, trip?.id, canShare]);

  useEffect(() => {
    const onBack = (e: Event) => {
      if (returnLookup || sharingPanel) {
        e.preventDefault();
        setReturnLookup(null);
        setSharingPanel(null);
      } else if (subTab !== "overview") {
        e.preventDefault();
        setSubTab("overview");
      }
    };
    window.addEventListener("orbit:navigate-back", onBack);
    return () => window.removeEventListener("orbit:navigate-back", onBack);
  }, [returnLookup, sharingPanel, subTab]);

  const refreshHub = useCallback(async () => {
    // Transfers can complete in a different trip. Never replace that trip's
    // live view or invalidate its newer request with a background callback.
    if (!trip || activeHub.current !== trip.id) return;
    const request = ++hubRequest.current;
    try {
      const nextHub = await api<TripHubState>(`/api/trips/${trip.id}/hub`);
      if (request !== hubRequest.current) return;
      setHub(nextHub);
      setPreviewDoc((doc) => doc && nextHub.documents.some(({ id }) => id === doc.id) ? doc : null);
      setHubFailedFor(null);
    } catch {
      if (request !== hubRequest.current) return;
      setHub(null);
      setHubFailedFor(trip.id);
    } finally {
      if (request === hubRequest.current) setHubRead(request);
    }
  }, [uid, trip?.id]);

  useEffect(() => {
    void refreshHub();
    return () => { hubRequest.current++; };
  }, [refreshHub, state.revision]);

  useEffect(() => {
    if (!pendingDoc) return;
    if (subTab === "vault" && hubRead < pendingDoc.after) return;
    const doc = hub?.documents.find(d => d.id === pendingDoc.id);
    if (subTab === "vault" && doc) setPreviewDoc(doc);
    else if (subTab === "vault") toast(t("searchRecordMissing"));
    setPendingDoc(undefined);
  }, [pendingDoc, hubRead, hub, subTab, t, toast]);

  function locateOriginal(id: string) {
    // Another device can commit after this tab read the vault. Only a hub
    // response started after selection can determine if this original exists.
    setPendingDoc({ id, after: hubRequest.current + 1 });
    void refreshHub();
  }

  useEffect(() => {
    const onHubEvt = () => { void refreshHub(); };
    window.addEventListener("orbit:trip-hub-refresh", onHubEvt);
    return () => window.removeEventListener("orbit:trip-hub-refresh", onHubEvt);
  }, [refreshHub]);

  useEffect(() => {
    setRadarFailed(false);
    if (!trip || !showRadar) {
      setRadarData(null);
      return;
    }
    // Keep the same day's radar in place during a background refresh. Removing
    // it briefly can move the form below it by a full screen mid-selection.
    let alive = true;
    api<RadarData>(`/api/trips/${trip.id}/radar`).then((next) => {
      if (alive) setRadarData({ key: radarKey, data: next });
    }).catch(() => {
      if (!alive) return;
      setRadarData(null);
      setRadarFailed(true);
    });
    return () => { alive = false; };
  }, [trip?.id, radarKey, state.revision, showRadar]);

  useEffect(() => {
    if (!trip) return;
    let alive = true;
    const qs = new URLSearchParams({ location_schema: "2" });
    if (activeTrack !== ALL_TRACKS) qs.set("traveler", activeTrack);
    api<RouteMapData>(`/api/trips/${trip.id}/route-map?${qs}`).then((next) => {
      if (alive) setRouteSnapshot({ key: routeKey, map: consistentLocalStops(next, routeItems) ? next : null });
    }).catch(() => { if (alive) setRouteSnapshot({ key: routeKey, map: null }); });
    return () => { alive = false; };
  }, [routeKey, state.revision, routeAttempt]);

  async function create(form: HTMLFormElement) {
    const d = new FormData(form);
    const body = {
      name: String(d.get("name")).trim(), domain: "trip", timezone: String(d.get("timezone")), destination: String(d.get("destination")).trim(),
      start_date: String(d.get("start") ?? ""), end_date: String(d.get("end") ?? ""),
    };
    if (!body.name || submittingTrip) return;
    const request = ++creatingRequest.current;
    setSubmittingTrip(true);
    const made = await run(() => workspaceDrafts.creations.submit("/api/projects", body));
    if (request !== creatingRequest.current) return;
    setSubmittingTrip(false);
    if (made) { setPid(made.id); setCreating(false); }
  }

  function releaseStage() {
    discardBookingStage(stage.current);
    stage.current = undefined;
  }

  function restartReview(status: number) {
    releaseStage();
    setStageId("");
    setDrafts([]);
    setParseEngine(null);
    if (upload) {
      setUpload(bookingFile(upload.file));
      setImportVisibility("private");
    }
    setImportError(status === 412 ? "tripStageChanged" : "tripStageExpired");
    if (status === 412) void reload();
  }

  function stopPreview() {
    importRequest.current++;
    parsingRequest.current?.abort();
    parsingRequest.current = undefined;
  }

  function pausePreview() {
    stopPreview();
    setParsing(false);
    setUploadProgress(null);
    setImportError("uploadReviewPaused");
  }

  function clearImportFile() {
    releaseStage();
    setFromCapture(false);
    setRetry(null);
    source.current = undefined;
    audience.current = undefined;
    stopPreview();
    setUploadProgress(null);
    setImportError("");
    incomingId.current = null;
    inboxId.current = undefined;
    finishDraft.current = undefined;
    setUpload(null);
    setParsing(false);
    setImportVisibility(null);
    setDrafts([]);
    setStageId("");
    setParseEngine(null);
  }

  function resetImportModal() {
    clearImportFile();
    setImporting(null);
    setRawText("");
  }

  useEffect(() => {
    if (!review) return;
    setReview(null);
    if (review.tripId !== trip?.id || !canWrite) return;
    if (review.upload && isTemporaryDevice()) { toast(t("uploadTemporary")); return; }
    clearImportFile();
    if (review.onConfirmed) setActiveTrack(ALL_TRACKS);
    setRawText(review.text);
    setUpload(review.upload);
    setFromCapture(!!review.onConfirmed);
    setImportVisibility(review.visibility ?? "private");
    setImporting(review.tripId);
    incomingId.current = review.upload?.id ?? "paste";
    inboxId.current = review.draftId;
    finishDraft.current = review.onConfirmed;
    source.current = review.source;
  }, [review, trip?.id, canWrite, setReview]);
  useEffect(() => {
    if (!importing) return;
    if (trip?.id !== importing || !canWrite) {
      if (!incomingId.current || !canWrite) resetImportModal();
      return;
    }
    if (incomingId.current === (upload?.id ?? "paste")) {
      incomingId.current = null;
      void runParse();
    }
  }, [importing, trip?.id, canWrite, upload]);
  useLayoutEffect(() => () => { stopPreview(); releaseStage(); }, [uid, trip?.id]);

  function updateDraft(idx: number, patch: Partial<(typeof drafts)[number]>) {
    setImportError("");
    setDrafts((prev) => prev.map((d, i) => (i === idx ? { ...d, ...patch } : d)));
  }

  function removeDraft(idx: number) {
    setImportError("");
    setDrafts((prev) => prev.filter((_, i) => i !== idx));
  }

  async function runParse(sampleText?: string) {
    if (!trip || !canWrite || trip.id !== importing || parsing || committing) return;
    const textVal = (sampleText ?? rawText).trim();
    if (!textVal && !upload) return;
    if (upload && isTemporaryDevice()) { setImportError("uploadTemporary"); return; }
    const request = ++importRequest.current;
    const controller = new AbortController();
    parsingRequest.current = controller;
    setRetryingPhoto(!!importError);
    setParsing(true);
    setImportError("");
    setDrafts([]);
    setParseEngine(null);
    try {
      let id = stageId;
      if (upload && !id) {
        const saved = await stageBookingFile(upload, uid, trip.id, bookingVisibility, (n) => {
          if (request !== importRequest.current) return;
          setUploadProgress(n);
          if (n > 0) setRetryingPhoto(false);
        }, controller.signal, () => {
          if (request === importRequest.current) setRetryingPhoto(true);
        });
        if (request !== importRequest.current) { discardBookingStage(saved); return; }
        stage.current = saved;
        id = saved.id;
        setStageId(id);
        setUploadProgress(null);
      }
      const res = await api<BookingParseResponse>(`/api/trips/${trip.id}/ingest/parse`, "POST", {
        text: textVal, ...(id ? { stage_id: id } : {}),
      }, undefined, controller.signal);
      if (request !== importRequest.current) return;
      audience.current = res.audience_version;
      const rawList = Array.isArray(res.drafts) && res.drafts.length > 0 ? res.drafts : (res.draft ? [res.draft] : []);
      const list = rawList.map((d) => ({
        ...d,
        date: d.date || calendarDay(trip.start_date, d.day_index),
        end_day: d.kind === "stay" ? (d.end_day || 0) : 0,
        travelers: d.travelers ?? (
          d.kind === "transit"
            ? (activeTrack !== ALL_TRACKS ? [activeTrack] : (roster.length >= 2 ? [myUsername] : []))
            : []
        ),
      }));
      setDrafts(list);
      setParseEngine(res.engine ?? null);
      if (!list.length) setImportError(upload ? "tripStageNoItems" : "tripNoBookingFound");
    } catch (error) {
      if (request !== importRequest.current) return;
      if (error instanceof ApiError && [410, 412].includes(error.status)) restartReview(error.status);
      else setImportError(uploadFailureReason(error));
    } finally {
      if (request === importRequest.current) {
        parsingRequest.current = undefined;
        setParsing(false);
        setUploadProgress(null);
      }
    }
  }

  function importBatch(timezone: string, fileOnly: boolean) {
    const items = (fileOnly ? [] : drafts).map((d, idx) => {
      const bookingLeg = draftLegs[idx];
      return {
        kind: d.kind,
        day_index: Math.max(1, Math.min(60, d.day_index || 1)),
        date: d.date || undefined,
        end_day: d.kind === "stay" ? Math.max(0, Math.min(60, d.end_day || 0)) : 0,
        badge: d.badge,
        title_zh: d.title_zh, title_en: d.title_en || d.title_zh,
        start_time: d.start_time, end_time: d.end_time,
        origin_tz: bookingLeg?.origin_tz || "",
        dest_tz: bookingLeg?.dest_tz || d.dest_tz || timezone,
        day_offset: transitTiming(bookingLeg).arrivalOffset,
        meta_zh: d.meta_zh, meta_en: d.meta_en || d.meta_zh,
        address: d.kind !== "transit" ? d.address?.trim() || undefined : undefined,
        travelers: d.travelers ?? [],
      };
    });
    return { items, request_id: requestId(), audience_version: audience.current, ...(stageId ? { stage_id: stageId } : {}) };
  }

  async function commitDrafts(fileOnly = false) {
    if (!trip || !canWrite || parsing || committing || trip.id !== importing) return;
    if (!retry && (fileOnly ? !stageId : invalidDraft || !drafts.length || (upload && !stageId))) return;
    const submission: BookingRetry = retry ?? {
      batch: importBatch(trip.timezone, fileOnly), source: source.current, inboxId: inboxId.current,
      filename: shotName, visibility: upload ? bookingVisibility : undefined,
      note: fileOnly ? rawText : undefined,
    };
    const { batch } = submission;
    const request = importRequest.current;
    const known = new Set(tripItems.map(i => i.id));
    const epoch = currentOfflineEpoch();
    const active = () => request === importRequest.current && epoch === currentOfflineEpoch();
    setCommitting(true);
    setImportError("");
    const originalStage = stage.current;
    try {
      if (!retry) {
        const saved = await rememberBooking(trip.id, submission, upload?.file);
        if (!active()) {
          if (saved && !saved.retry) forgetSave(saved.id);
          return;
        }
        if (saved?.prior) {
          // A second tab or a re-parsed copy must not replace the first approved batch.
          const previous = await readBooking(saved.prior);
          if (!active()) return;
          if (previous) {
            if (stage.current?.id === previous.batch.stage_id) stage.current = undefined;
            else releaseStage();
            finishDraft.current = undefined;
            setRetry(previous);
          } else {
            resetImportModal();
            window.dispatchEvent(new Event(SAVE_CHECKED));
          }
          setImportError("bookingPrevious");
          return;
        }
      }
      // Unmounting a workspace while awaiting a receipt must not discard the
      // staged bytes. Expiry still applies if this request never arrives.
      stage.current = undefined;
      let ids: number[];
      try {
        const data = await api<{ ids: number[]; document_id?: string }>(
          `/api/trips/${trip.id}/ingest/commit-batch`, "POST", batch);
        if (!Array.isArray(data?.ids) || data.ids.length !== batch.items.length ||
            !data.ids.every(id => Number.isSafeInteger(id) && id > 0) ||
            !!batch.stage_id !== !!data.document_id) throw new Error("Missing booking receipt");
        ids = data.ids;
      } catch (error) {
        if (!active()) return;
        const status = error instanceof ApiError ? error.status : 0;
        const rejected = status >= 400 && status < 500 && ![408, 425, 429].includes(status);
        if (!retry && rejected) {
          forgetSave(batch.request_id);
          stage.current = originalStage;
          if (status === 410 || status === 412) restartReview(status);
          else setImportError(status === 403 ? "readOnly" : status === 409 ? "tripImportConflict" : "tripImportRejected");
          if ([401, 403, 409].includes(status)) void reload();
          return;
        }
        // Reconcile a lost response with a read only. Never resubmit on reconnect.
        const receipt = await checkSave({ id: batch.request_id, trip: trip.id });
        if (!active()) return;
        if (receipt.status === "saved" && receipt.kind === "booking" && matchesBooking(receipt, trip.id, submission)) {
          ids = receipt.ids;
        } else {
          setRetry(submission);
          if (receipt.status === "unknown" && (status === 410 || status === 412)) {
            // This preview can no longer be submitted. Keep the source draft.
            forgetSave(batch.request_id);
            setImportError("bookingRetryStale");
          } else if (receipt.status === "removed") setImportError("bookingRemoved");
          else if (receipt.status === "unavailable" && status === 403) setImportError("bookingUnavailable");
          else if (status === 429) setImportError("tripImportBusy");
          else if (rejected) setImportError("tripImportCheckFirst");
          if ([401, 403, 409, 412].includes(status)) void reload();
          return;
        }
      }
      if (!active()) return;
      const savedFileOnly = !batch.items.length;
      if (finishDraft.current) {
        finishDraft.current(savedFileOnly, rawText);
        if (submission.inboxId) await removeLocalDraft(uid, submission.inboxId).catch(() => undefined);
      } else await finishBookingSource(uid, submission);
      if (!active()) return;
      forgetSave(batch.request_id);
      const added = [...new Set(ids)].filter(id => !known.has(id)).length;
      if (savedFileOnly && rawText.trim() && !submission.source) clearImportFile();
      else resetImportModal();
      if (savedFileOnly) selectSection("vault");
      toast(savedFileOnly ? t("pwaTripImageArchived") : !added ? t("tripLegReused") : ids.length > 1 ? t("bookingsAddedCount", { n: added }) : t("bookingAdded"), { dismissOnAction: true });
      await reload();
    } finally {
      setCommitting(false);
    }
  }

  function closeBookingReview() {
    if (committing) return;
    if (retry) {
      // The original request could still complete. Only an unused stage expires.
      stage.current = undefined;
      if (!retry.batch.items.length) selectSection("vault");
      window.dispatchEvent(new Event(SAVE_CHECKED));
      void reload();
    }
    resetImportModal();
  }

  function onFile(file: File | undefined) {
    if (!file || parsing || committing) return;
    if (isTemporaryDevice()) { toast(t("uploadTemporary")); return; }
    if (fromCapture || upload || drafts.length) { toast(t("tripReviewOriginal"), { dismissOnAction: true }); return; }
    const invalid = tripVaultFileFailure(file);
    if (invalid) { toast(t(invalid.reason)); return; }
    clearImportFile();
    setImportVisibility("private");
    setUpload(bookingFile(file));
  }

  function onPasteBooking(e: ClipboardEvent<HTMLTextAreaElement>) {
    if (e.clipboardData.files.length > 1) { e.preventDefault(); toast(t("inputOneFile"), { dismissOnAction: true }); return; }
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of Array.from(items)) {
      if (item.type.startsWith("image/") || item.type === "application/pdf") {
        const file = item.getAsFile();
        if (file) {
          e.preventDefault();
          void onFile(file);
          return;
        }
      }
    }
  }

  async function generatePacking() {
    if (!trip) return;
    setPacking(true);
    try {
      const result = await run(() => api(`/api/trips/${trip.id}/packing/generate`, "POST"));
      if (result) toast(t("packingReady"));
    } finally {
      setPacking(false);
    }
  }

  async function deleteExpense() {
    if (!expenseToDelete || expenseChanged || deletingExpense) return;
    const { project_id, id, delete_version } = expenseToDelete;
    await removeExpense(`/api/trips/${project_id}/expenses/${id}`, delete_version);
    setExpenseToDelete(null);
  }

  function startEditItem(item: TripItem) {
    setEditingItem({
      id: item.id, version: item.version,
      kind: item.kind,
      day: item.day || 1,
      date: item.date,
      end_day: item.end_day || 0,
      badge: item.badge || "",
      title: b(item.title), initialTitle: b(item.title).trim(), initialMeta: b(item.meta).trim(),
      start: item.start || "",
      end: item.end || "",
      origin_tz: item.origin_tz || state.timezones.home.tz,
      dest_tz: item.dest_tz || (trip?.timezone ?? "Asia/Tokyo"),
      day_offset: item.day_offset || 0,
      meta: b(item.meta),
      address: item.address || "",
      initialAddress: item.address || "",
      travelers: item.travelers ?? [], membersVersion: trip?.members_version,
    });
  }

  const leg = editingItem?.kind === "transit" ? editingItem : null;
  const editingRail = leg && latestItem?.transport_mode === "rail";
  const { transitError, arrivalOffset } = transitTiming(leg);
  const draftLegs = drafts.map(d => d.kind === "transit" ? {
    date: d.date || "", arrivalDate: d.arrivalDate, day: d.day_index, day_offset: d.day_offset ?? 0,
    origin_tz: d.origin_tz || state.timezones.home.tz, dest_tz: d.dest_tz || trip?.timezone || state.timezones.home.tz,
    start: d.start_time, end: d.end_time,
  } : null);
  const invalidCheckout = (i: number) => drafts[i]?.kind === "stay" && !!drafts[i].end_day && drafts[i].end_day! <= drafts[i].day_index;
  const invalidDraftIndex = draftLegs.findIndex((value, index) => invalidCheckout(index) || value && (
    (!!trip?.start_date && !value.date) || value.arrivalDate === "" || !!transitTiming(value).transitError
  ));

  const invalidDraft = invalidDraftIndex >= 0;
  function locateDraftIssue() {
    const card = document.querySelectorAll<HTMLElement>(".draft-list .draft-box")[invalidDraftIndex];
    const problem = card?.querySelector<HTMLElement>(".trip-transit-feedback[role=alert], input[aria-invalid=true], input:invalid");
    const focus = problem?.querySelector<HTMLElement>("button") ?? problem;
    if (!problem || !focus) return;
    problem.scrollIntoView({ block: "center", inline: "nearest" });
    focus.focus({ preventScroll: true });
  }

  async function saveEditItem() {
    if (itemConflict || rosterChanged || transitError || !editingItem || !editingItem.title.trim()) return;
    setSavingItem(true);
    try {
      const payload: Record<string, unknown> = {
        day_index: Math.max(1, Math.min(60, editingItem.day || 1)),
        date: editingItem.kind === "transit" ? editingItem.date || undefined : undefined,
        end_day: editingItem.kind === "stay" ? Math.max(0, Math.min(60, editingItem.end_day || 0)) : 0,
        badge: editingItem.badge.trim(),
        title: editingItem.title.trim() === editingItem.initialTitle ? undefined : editingItem.title.trim(),
        start_time: editingItem.start.trim(),
        end_time: editingItem.end.trim(),
        meta: editingItem.meta.trim() === editingItem.initialMeta ? undefined : editingItem.meta.trim(),
        members_version: editingItem.membersVersion,
        // Preserve an unconfirmed historical assignment on unrelated edits.
        travelers: JSON.stringify(editingItem.travelers) === JSON.stringify(latestItem?.travelers ?? [])
          ? undefined : editingItem.travelers,
      };
      if (editingItem.kind === "transit") {
        payload.origin_tz = editingItem.origin_tz;
        payload.dest_tz = editingItem.dest_tz;
        payload.day_offset = arrivalOffset;
      }
      const addressChanged = editingItem.address.trim() !== editingItem.initialAddress;
      if (addressChanged) payload.address = editingItem.address.trim();
      const ok = await patch(`/api/trips/items/${editingItem.id}`, payload, editingItem);
      if (ok) {
        setEditingItem(null);
        if (editingItem.kind === "transit") {
          setTransitReceipt({ id: editingItem.id, version: ok.version, calendar: ok.calendar_target });
          if (editingItem.travelers.length && !editingItem.travelers.includes(activeTrack)) setActiveTrack(ALL_TRACKS);
          setSubTab("overview");
          setFocusItemId(editingItem.id);
        } else toast(addressChanged && editingItem.address.trim()
          ? t("mapAddressSaved", { address: editingItem.address.trim() }) : t("bookingUpdated"));
      }
    } finally {
      setSavingItem(false);
    }
  }

  const currentDelete = tripItems.find(row => row.id === itemToDelete?.id);
  const deleteChanged = !canWrite || !currentDelete || itemToDelete?.version !== currentDelete.version;

  async function removeItem(item: TripItem) {
    if (!item.version || !canWrite || item.project_id !== trip?.id) {
      toast(t("tripDeleteChanged"));
      await reload();
      return;
    }
    const result = await run(async () => {
      try {
        return await api<{ trash_id: number }>(`/api/trips/items/${item.id}?base_version=${item.version}`, "DELETE");
      } catch (error) {
        if (error instanceof ApiError && [403, 404, 409].includes(error.status)) return "changed" as const;
        throw error;
      }
    });
    if (result === "changed") toast(t("tripDeleteChanged"));
    else if (result) toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: result.trash_id });
    return result;
  }

  async function confirmDeleteItem() {
    if (!itemToDelete || deletingItem || deleteChanged) return;
    setDeletingItem(true);
    try {
      if (await removeItem(itemToDelete)) setItemToDelete(null);
    } finally {
      setDeletingItem(false);
    }
  }

  async function saveEditTrip() {
    if (tripConflict || !editingTrip || !editingTrip.name.trim()) return;
    setSavingTrip(true);
    try {
      const ok = await patch(`/api/projects/${editingTrip.id}`, {
        name: editingTrip.name.trim(),
        destination: editingTrip.destination.trim(),
        timezone: editingTrip.timezone,
        start_date: editingTrip.start_date,
        end_date: editingTrip.end_date,
      }, editingTrip);
      if (ok) {
        setEditingTrip(null);
        toast(t("tripUpdated"));
      }
    } finally {
      setSavingTrip(false);
    }
  }

  async function deleteCurrentTrip() {
    if (!trip) return;
    setDeletingTrip(true);
    try {
      const ok = await run(() => api<{ ok: boolean; trash_id?: number }>(`/api/projects/${trip.id}`, "DELETE"));
      if (ok) {
        setDeletingTripOpen(false);
        toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: ok.trash_id });
      }
    } finally {
      setDeletingTrip(false);
    }
  }

  const modal = creating && (
    <Modal title={t("newTrip")} closeLabel={t("close")} onClose={closeCreation}>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); void create(e.currentTarget); }}>
        <input name="name" placeholder={t("tripName")} required maxLength={60} autoFocus />
        <input name="destination" placeholder={t("destination")} maxLength={60} />
        <div className="field"><span>{t("destTz")}</span><Select name="timezone" ariaLabel={t("destTz")} defaultValue="Asia/Tokyo" options={state.timezones.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz} · ${c.offset}` }))} /></div>
        <div className="grid-2"><label className="field">{t("start")}<input name="start" type="date" /></label><label className="field">{t("end")}<input name="end" type="date" /></label></div>
        <div className="row-gap end"><button type="button" className="btn" onClick={closeCreation}>{t("cancel")}</button><button className="btn primary" disabled={submittingTrip}>{t(submittingTrip ? "workSaving" : "create")}</button></div>
      </form>
    </Modal>
  );

  const parseReasonText = parseEngine?.reason
    ? t(`chatReason_${parseEngine.reason}`)
    : (parseEngine ? b(parseEngine.label) : "");

  const importModal = trip && canWrite && importing === trip.id && (
    <Modal title={t(retry ? "bookingReviewTitle" : "importBooking")} closeLabel={t("close")} onClose={closeBookingReview}>
      {retry ? (
        <div className="stack">
          <strong className="trip-import-destination">{t("pwaTargetTrip")} · {b(trip.name)}</strong>
          {retry.filename && <div className="trip-import-destination">
            <strong>{retry.filename}</strong>
            <p className="small muted">{t(retry.visibility === "shared" ? "bookingRetryShared" : "bookingRetryPrivate")}</p>
          </div>}
          <p className="notice warn small" role="alert">{t(importError || "tripImportUnconfirmed")}</p>
          <div className="draft-list">
            {retry.batch.items.map((item, idx) => (
              <div className="trip-import-destination" key={idx}>
                <strong>{item.badge} {locale === "en" ? item.title_en : item.title_zh}</strong>
                {item.kind === "stay" ? <div className="small muted tnum">
                  <div>{t("bookingCheckIn")} · {item.date || t("bookingDay", { n: item.day_index })} {item.start_time}</div>
                  <div>{t("bookingCheckOut")} · {item.end_day && item.end_day > item.day_index
                    ? relativeDate(item.date ?? "", item.end_day - item.day_index) || t("bookingDay", { n: item.end_day })
                    : t("bookingNoDate")} {item.end_time}</div>
                </div> : <div className="small muted tnum">
                  {item.date || t("bookingDay", { n: item.day_index })} · {item.start_time}
                  {item.end_time && "–" + item.end_time}{!!item.day_offset && ` (${item.day_offset > 0 ? "+" : ""}${item.day_offset}d)`}
                </div>}
              </div>
            ))}
          </div>
          <div className="row-gap wrap end">
            <button type="button" className="btn" disabled={committing} onClick={closeBookingReview}>{t("tripCheckItinerary")}</button>
            {!["bookingRetryStale", "bookingRemoved", "bookingUnavailable"].includes(importError) &&
            <button type="button" className="btn primary" disabled={committing} onClick={() => void commitDrafts()}>
              {committing ? t("committingBooking") : t("tripRetryCommit")}
            </button>}
          </div>
        </div>
      ) : (
      <fieldset className="stack trip-import-form" disabled={committing}>
        <strong className="trip-import-destination">{t("pwaTargetTrip")} · {b(trip.name)}</strong>
        <p className="muted small">{trip.visibility === "shared" ? [t("tripTargetPeople"), ...trip.members.map(m => tripPeople.label(m.username, m.display_name)), t("tripPrivateFileHint")].join(" · ") : t("tripOnlyPrivate")}</p>
        {!fromCapture && !stageId && <p className="muted small">{t(temporary ? "uploadTemporary" : "tripImportHint")}</p>}
        {!fromCapture && !upload && !parsing && !drafts.length && <div className="chips">
          <button type="button" className="chip pick" onClick={() => {
            const s = "返程预订确认：NH959 大阪关西 KIX 14:10 → 上海浦东 PVG 16:00 经济舱 23A 行李 23kg";
            setRawText(s);
            void runParse(s);
          }}>{t("sampleFlight")}</button>
          <button type="button" className="chip pick" onClick={() => {
            const s = "岚山翠岚温泉旅馆 确认号 #SR-702 入住 15:00 退房 11:00 Day 3";
            setRawText(s);
            void runParse(s);
          }}>{t("sampleStay")}</button>
        </div>}
        <textarea
          className="area"
          rows={3}
          disabled={parsing || committing}
          value={rawText}
          onChange={(e) => { setRawText(e.target.value); setDrafts([]); setImportError(""); }}
          onPaste={onPasteBooking}
          placeholder={t(temporary ? "tripPasteTextOnly" : "pasteOrder")}
        />
        {upload && photo && <ul className="attachment-strip">
          <AttachmentTile file={upload.file} importing
            state={parsing ? (transferring ? retryingPhoto ? "retrying" : "uploading" : "processing")
              : importError === "uploadReviewPaused" ? "paused" : importError && !drafts.length ? "failed" : stageId ? "done" : "ready"}
            progress={uploadProgress ?? 0}
            label={[shotName, parsing ? transferring ? t("tripUploadLabel", { n: uploadProgress ?? 0 }) : t("parsingBooking")
              : importError ? t(importError) : ""].filter(Boolean).join(" · ")}
            action={parsing ? t(transferring ? "uploadPause" : "uploadPauseWait")
              : importError && !drafts.length ? t(importError === "uploadReviewPaused" ? "uploadResume" : "tripRetry") : undefined}
            onAction={parsing ? pausePreview : () => void runParse()} disabled={committing}
            removeLabel={fromCapture ? undefined : t("clearShot")} onRemove={clearImportFile} />
        </ul>}
        {upload && !photo && (
          <div className="import-shot-bar">
            <span className="chat-pdf-ic"><FileText size={18} strokeWidth={1.75} /></span>
            <div className="import-shot-meta">
              <strong>{shotName || t("uploadShot")}</strong>
              <span className="muted small">{Math.max(1, Math.round(upload.file.size / 1024))} KB</span>
            </div>
            {!fromCapture && <button
              type="button"
              className="icon-btn sm"
              onClick={clearImportFile} disabled={parsing || committing}
              aria-label={t("clearShot")}
              title={t("clearShot")}
            >
              <X size={14} strokeWidth={1.7} />
            </button>}
          </div>
        )}
        {upload && (
          <TripVisibilityChoice label={t("tripFileVisibility")} value={bookingVisibility}
            disabled={parsing || committing || !!stageId} onChange={(value) => {
              setImportVisibility(value);
              setUpload(bookingFile(upload.file));
            }} />
        )}
        {!drafts.length && <div className="row-gap wrap trip-upload-actions">
          {!temporary && !fromCapture && !upload && !parsing && <label className="btn sm upload-btn">
            <PaperclipIcon size={14} /> {t("importPdfOrImage")}
            <input type="file" accept={TRIP_FILE_ACCEPT} disabled={parsing || committing} onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = ""; }} />
          </label>}
          {parsing ? photo ? null : <>
            <span className="muted small">{transferring ? t("tripUploadLabel", { n: uploadProgress ?? 0 }) : t("parsingBooking")}</span>
            <button type="button" className="btn sm" onClick={pausePreview}>{t(transferring ? "uploadPause" : "uploadPauseWait")}</button>
          </> : <button type="button" className="btn primary sm" disabled={committing || (!rawText.trim() && !upload)} onClick={() => void runParse()}>
            {importError === "uploadReviewPaused" ? t("uploadResume") : importError ? t("tripRetry") : t(upload && !stageId ? "tripSaveAndParseFile" : "parseBtn")}
          </button>}
        </div>}
        {importError && <p role="alert" className="notice warn small">{t(importError)}</p>}
        {!rawText.trim() && !upload && !fromCapture && !drafts.length && !parsing &&
          <RecentBookingImports tripId={trip.id} onOpen={(itemId, documentId) => {
            resetImportModal();
            if (itemId && openTrip(trip.id, itemId) === null) toast(t("searchRecordMissing"));
            else if (documentId) { selectSection("vault"); locateOriginal(documentId); }
          }} />}
        {stageId && !parsing && <div className="row-gap wrap trip-stage-actions">
          <span className="small muted grow">{t(bookingVisibility === "shared" ? "tripStageShared" : "tripStagePrivate")}</span>
          <button type="button" className="btn sm" disabled={committing} onClick={() => void commitDrafts(true)}>{t("tripFileOnly")}</button>
        </div>}
        {drafts.length > 0 && (
          <div className="stack">
            {parseEngine?.mode === "live_gateway" ? (
              <div className="import-engine-pill" data-mode="live">
                <Sparkles size={14} strokeWidth={1.8} />
                <span>{t("engineLiveParsed", { model: parseEngine.model || parseEngine.provider, n: drafts.length })}</span>
              </div>
            ) : parseEngine ? (
              <div className="import-engine-pill" data-mode="fallback">
                <AlertTriangle size={14} strokeWidth={1.8} />
                <span>
                  {upload
                    ? t("engineFallbackImageWarn")
                    : t("engineFallbackParsed", { reason: parseReasonText })}
                </span>
              </div>
            ) : drafts[0]?.engine === "image-fallback" ? (
              <p className="notice warn small">{t("engineImageHint")}</p>
            ) : null}

            {invalidDraft && <button type="button" className="btn sm trip-draft-warning" onClick={locateDraftIssue}>
              <AlertTriangle size={14} />{t("tripCheckDraftTime", { n: invalidDraftIndex + 1 })}
            </button>}
            <div className="draft-list">
              {drafts.map((item, idx) => (
                <div key={idx} className="draft-box stack">
                  {drafts.length > 1 && (
                    <div className="draft-card-head">
                      <div className="row-gap">
                        <span className="muted small">{t("draftItemIndex", { n: idx + 1 })}</span>
                        {item.badge && <span className="badge tnum">{item.badge}</span>}
                      </div>
                      <button
                        type="button"
                        className="icon-btn sm trip-del-btn"
                        onClick={() => removeDraft(idx)}
                        aria-label={t("removeDraftItem")}
                        title={t("removeDraftItem")}
                      >
                        <Trash2 size={14} strokeWidth={1.65} />
                      </button>
                    </div>
                  )}
                  <div className="grid-2">
                    <div className="field"><span>{t("bookingKind")}</span>
                      <Select ariaLabel={t("bookingKind")} value={item.kind} onChange={(v) => {
                        const nextKind = v as BookingDraft["kind"];
                        updateDraft(idx, {
                          kind: nextKind,
                          travelers: nextKind === "transit" && activeTrack !== ALL_TRACKS ? [activeTrack] : (nextKind === "stay" ? [] : item.travelers),
                        });
                      }} options={[
                        { value: "transit", label: t("kindTransit") },
                        { value: "stay", label: t("kindStay") },
                        { value: "activity", label: t("kindActivity") },
                      ]} />
                    </div>
                    <label className="field">{t(item.kind === "transit" ? "bookingServiceCode" : "bookingRef")}
                      <input value={item.badge} onChange={(e) => updateDraft(idx, { badge: e.target.value })} />
                    </label>
                  </div>
                  <TravelerAssignPicker
                    value={item.travelers ?? []}
                    roster={roster}
                    onChange={(next) => updateDraft(idx, { travelers: next })}
                    label={t("tripTrackAssignLabel")}
                    everyoneLabel={t("tripTrackEveryoneOpt")}
                  />
                  <label className="field">{t("bookingTitle")}
                    <input value={locale === "en" ? item.title_en : item.title_zh} onChange={(e) => updateDraft(idx, { title_zh: e.target.value, title_en: e.target.value })} />
                  </label>
                  {item.kind !== "transit" && <label className="field">{t("mapAddress")}
                    <input value={item.address || ""} maxLength={400} onChange={(e) => updateDraft(idx, { address: e.target.value })} />
                  </label>}
                  {draftLegs[idx] ? <div className="trip-transit-edit stack">
                    <TransitTimes leg={draftLegs[idx]} tripStart={trip.start_date} change={value => updateDraft(idx, {
                      date: value.date, day_index: value.day, arrivalDate: value.arrivalDate, day_offset: value.day_offset,
                      origin_tz: value.origin_tz, dest_tz: value.dest_tz, start_time: value.start, end_time: value.end,
                    })} />
                  </div> : <>
                  <div className="grid-2">
                    <label className="field">{t(item.kind === "stay" ? "bookingCheckIn" : "start")}<input type="time" value={item.start_time} onChange={(e) => updateDraft(idx, { start_time: e.target.value })} /></label>
                    <label className="field">{t(item.kind === "stay" ? "bookingCheckOut" : "end")}<input type="time" value={item.end_time} onChange={(e) => updateDraft(idx, { end_time: e.target.value })} /></label>
                  </div>
                  <div className="grid-2">
                      <label className="field">{t("dayIndexLabel")}<input type="number" min={1} max={60} value={item.day_index} onChange={(e) => {
                        const day = Number(e.target.value) || 1;
                        updateDraft(idx, { day_index: day, date: calendarDay(trip.start_date, day) });
                      }} /></label>
                    {item.kind === "stay" ? (
                      <label className="field">{t("tripStayCheckoutDayLabel")}<input type="number" min={1} max={60} placeholder={t("bookingNoDate")} aria-invalid={invalidCheckout(idx)} value={item.end_day || ""} onChange={(e) => updateDraft(idx, { end_day: Math.max(0, Math.min(60, Number(e.target.value) || 0)) })} /></label>
                    ) : (
                      <label className="field">{t("bookingNotes")}<input value={locale === "en" ? item.meta_en : item.meta_zh} onChange={(e) => updateDraft(idx, { meta_zh: e.target.value, meta_en: e.target.value })} /></label>
                    )}
                  </div>
                  </>}
                  {item.kind === "stay" && (invalidCheckout(idx)
                    ? <p className="notice warn small" role="alert">{t("bookingStayOrder")}</p>
                    : item.date && <div className="small muted tnum">
                      {t("bookingCheckIn")} {item.date} · {t("bookingCheckOut")} {item.end_day
                        ? relativeDate(item.date, item.end_day - item.day_index) : t("bookingNoDate")}
                    </div>)}
                  {(item.kind === "transit" || item.kind === "stay") && (
                    <label className="field">{t("bookingNotes")}<input value={locale === "en" ? item.meta_en : item.meta_zh} onChange={(e) => updateDraft(idx, { meta_zh: e.target.value, meta_en: e.target.value })} /></label>
                  )}
                </div>
              ))}
            </div>

            <div className="row-gap end">
              <button type="button" className="btn" onClick={closeBookingReview}>{t("cancel")}</button>
              <button type="button" className="btn primary" disabled={committing || invalidDraft} onClick={() => void commitDrafts()}>
                {committing
                  ? t("committingBooking")
                  : (drafts.length > 1 ? t("commitBookingsCount", { n: drafts.length }) : t("commitBooking"))}
              </button>
            </div>
          </div>
        )}
      </fieldset>
      )}
    </Modal>
  );

  const picker = <EntityPicker label={t("navTrips")} activeId={trip?.id} onPick={setPid} maxVisible={6}
    beforeMore={<button type="button" className="btn sm" onClick={() => setCreating(true)}><PlusIcon size={14} /> {t("newTrip")}</button>}
    items={trips.map((entry) => ({
      id: entry.id,
      name: b(entry.name),
      date: entry.start_date || (entry.created_at ? new Date(entry.created_at * 1000).toLocaleDateString("sv-SE") : ""),
      dateIsCreated: !entry.start_date && !!entry.created_at,
      detail: b(entry.destination),
      group: [t("tripGroupUpcoming"), t("tripGroupInProgress"), t("tripGroupUndated"), t("tripGroupEnded")][tripGroup(entry)],
      groupCollapsed: !missing && tripGroup(entry) === 3,
    }))} />;

  if (missing) return <MissingScope kind="trips">{picker}{modal}</MissingScope>;
  if (!trip || !journey) return <div className="stack-lg"><Empty>{t("noTrips")}</Empty><div className="row-gap wrap"><button type="button" className="btn primary" onClick={() => setCreating(true)}><PlusIcon size={16} /> {t("newTrip")}</button></div>{modal}</div>;

  const matchesTrack = (it: { travelers?: string[] }, track = activeTrack) =>
    track === ALL_TRACKS || !it.travelers || it.travelers.length === 0 || it.travelers.includes(track);

  const nonChecklistAll = items.filter((i) => i.kind !== "checklist");
  const visibleItems = items.filter((i) => i.kind === "checklist" || matchesTrack(i));
  const transit = visibleItems.filter((i) => i.kind === "transit");
  const stays = visibleItems.filter((i) => i.kind === "stay");
  const checklist = items.filter((i) => i.kind === "checklist");
  const sharedChecklist = checklist.filter((c) => (c.packing_scope ?? (!c.packing_category ? "shared" : "personal")) === "shared");
  const personalChecklist = checklist.filter((c) => (c.packing_scope ?? (!c.packing_category ? "shared" : "personal")) === "personal");

  const daySet = new Set<number>();
  for (const it of visibleItems) {
    if (it.kind !== "checklist" && it.day >= 1) {
      daySet.add(it.day);
      if (it.kind === "stay" && it.end_day && it.end_day > it.day) {
        for (let d = it.day; d <= Math.min(60, it.end_day); d++) daySet.add(d);
      }
    }
  }
  const days = Array.from(daySet).sort((a, c) => a - c);
  const mapDay = daySet.has(preferredMapDay) ? preferredMapDay : 0;
  const dayDate = (n: number) => calendarDay(trip.start_date, n);
  const groupEnded = tripGroup(trip) === 3;
  const tripZone = trip.timezone || state.timezones.home.tz;
  const tripToday = todayAt(tripZone);
  const { past, remainingDays } = tripHistory(visibleItems, tripZone, now, groupEnded);
  // A red-eye can land on an otherwise empty day. Keep that day in the
  // timeline until the last traveler lands, without adding an empty map day.
  const meetings = (radar?.convergences ?? []).filter(cv => cv.day > 0 &&
    (activeTrack === ALL_TRACKS || cv.travelers.includes(activeTrack)));
  const timelineDays = Array.from(new Set([...days, ...meetings.map(cv => cv.day)])).sort((a, b) => a - b);
  for (const cv of meetings) {
    if (!groupEnded && cv.last_arrival_at && cv.last_arrival_at * 1000 > now) remainingDays.add(cv.day);
  }
  const hasHistory = groupEnded || past.size > 0 || timelineDays.some((day) => !remainingDays.has(day));
  const expanded = hasHistory && historyFor === trip.id;
  const inOverview = (item: TripItem) => expanded || !past.has(item.id);
  const shownDays = expanded ? timelineDays : timelineDays.filter((day) => remainingDays.has(day));
  const shownTransit = transit.filter(inOverview);
  const shownStays = stays.filter(inOverview);
  const firstDepartures = new Map<string, string>();
  const flightDocuments = new Set(hub?.documents.filter((doc) => doc.doc_kind === "flight").flatMap(linkedTripItemIds));
  for (const segment of transit) {
    if (segment.transport_mode === "rail" || !segment.date || !segment.travelers?.length) continue;
    const hasFlightNumber = /^(?:[A-Z][A-Z0-9]|[0-9][A-Z])\s*\d{1,4}[A-Z]?$/i.test(segment.badge.trim());
    if (!flightDocuments.has(segment.id) && !hasFlightNumber && !/航班|机票|\bflight\b/i.test(segment.title.zh + " " + segment.title.en)) continue;
    for (const traveler of segment.travelers) {
      const previous = firstDepartures.get(traveler);
      if (!previous || segment.date < previous) firstDepartures.set(traveler, segment.date);
    }
  }
  const home = state.timezones.home.city;
  const cachedCnt = hub?.documents.filter((doc) => offlineVault.urls.has(canonicalFileCacheUrl(doc.file_url))).length ?? 0;
  const nextDoc = journey.next && itemStubs(journey.next)[0];
  const nextItem = journey.next;
  const nextDeparture = nextItem?.kind === "transit" ? legEndpoint(nextItem, false) : null;
  const personalDates = journey.start !== trip.start_date || journey.end !== trip.end_date;
  const ended = journey.phase === "ended";
  const onRoad = journey.traveling;
  const showTracks = (roster.length >= 2 || canWrite) && ["overview", "vault", "map"].includes(subTab);

  function pickTrack(track: string) {
    setHistoryFor(null);
    if (track !== activeTrack) {
      setActiveLegSeq(null);
      if (mapDay && !nonChecklistAll.some(item => item.day === mapDay && matchesTrack(item, track))) setMapDay(0);
    }
    setActiveTrack(track);
  }
  function selectSection(section: typeof subTab) {
    setSubTab(section);
    if (phoneDock || desktopDock) requestAnimationFrame(() => {
      if (tripStage.current?.dataset.subtab !== section) return;
      if (section === "overview") tripStage.current.closest(".main-scroll")?.scrollTo({ top: 0, behavior: "instant" });
      else sectionAnchor.current?.nextElementSibling?.scrollIntoView({ block: "start", behavior: "instant" });
    });
  }
  const inlineNav = !phoneDock && !desktopDock;
  const trackControls = (roster.length >= 2 || canWrite) && (
    <section className="trip-track-bar" aria-label={t("tripTrackBarLabel")}>
      <div className="trip-track-bar-main">
        {roster.length >= 2 ? (
          <div className="trip-track-pills">
            <span className="trip-track-label"><Users size={13} strokeWidth={1.75} /> {t("tripTrackBarLabel")}</span>
            <button
              type="button"
              className="trip-track-tab"
              data-on={activeTrack === ALL_TRACKS}
              aria-pressed={activeTrack === ALL_TRACKS}
              onClick={() => pickTrack(ALL_TRACKS)}
            >
              <span>{t("tripTrackAll")}</span>
              <span className="trip-track-cnt tnum">{nonChecklistAll.length}</span>
            </button>
            {roster.map((tv, idx) => {
              const cnt = nonChecklistAll.filter((it) => matchesTrack(it, tv.username)).length;
              const label = tv.username === myUsername
                ? t("tripTrackOnlyMe", { name: tv.display_name })
                : t("tripTrackOnlyOne", { name: tv.display_name });
              return (
                <button
                  key={tv.username}
                  type="button"
                  className="trip-track-tab"
                  data-track-idx={idx % 4}
                  data-qualified={tripPeople.needsReview(tv.username)}
                  title={label}
                  data-on={activeTrack === tv.username}
                  aria-pressed={activeTrack === tv.username}
                  onClick={() => pickTrack(tv.username)}
                >
                  <i className="trip-track-dot" />
                  <span>{label}</span>
                  <span className="trip-track-cnt tnum">{cnt}</span>
                </button>
              );
            })}
          </div>
        ) : (
          <span className="muted small">{t("tripTrackAddHintSolo")}</span>
        )}
        {canWrite && (
          <button type="button" className="btn sm" onClick={() => setCompanionModalOpen(true)}>
            <UserPlus size={13} strokeWidth={1.75} /> {t("tripTrackAddCompanionBtn")}
          </button>
        )}
      </div>
      {activeTrack !== ALL_TRACKS && (
        <div className="trip-track-note">
          {t("tripTrackFilteringBanner", { name: roster.find((x) => x.username === activeTrack)?.display_name || activeTrack })}
        </div>
      )}
    </section>
  );
  const trackStrip = (
    <div className="trip-phone-tracks" role="group" aria-label={t("tripTrackBarLabel")}>
      <div className="trip-phone-track-scroll" ref={phoneTrackScroll}>
        <span className="trip-desktop-track-label"><Users size={14} aria-hidden="true" /> {t("tripTrackBarLabel")}</span>
        <button type="button" className="trip-phone-track" aria-pressed={activeTrack === ALL_TRACKS}
          onClick={() => pickTrack(ALL_TRACKS)}>
          <Users size={14} aria-hidden="true" /><span>{t("tripTrackAll")}</span><small>{nonChecklistAll.length}</small>
        </button>
        {roster.map((tv) => {
          const label = tv.username === myUsername ? t("tripTrackOnlyMe", { name: tv.display_name }) : t("tripTrackOnlyOne", { name: tv.display_name });
          const cnt = nonChecklistAll.filter((it) => matchesTrack(it, tv.username)).length;
          const ambiguous = tripPeople.needsReview(tv.username);
          const shortName = ambiguous && !tv.is_external ? "@" + tv.username : tv.display_name;
          return <button key={tv.username} type="button" className="trip-phone-track" data-qualified={ambiguous} aria-label={`${label} · ${cnt}`}
            title={label} aria-pressed={activeTrack === tv.username} onClick={() => pickTrack(tv.username)}>
            <span>{tv.username === myUsername ? `${t("tripTrackMeShort")} · ${shortName}` : shortName}</span><small>{cnt}</small>
          </button>;
        })}
      </div>
      {canWrite && <button type="button" className="trip-phone-add" aria-label={t("tripTrackAddCompanionBtn")}
        title={t("tripTrackAddCompanionBtn")} onClick={() => setCompanionModalOpen(true)}><UserPlus size={17} aria-hidden="true" /><span className="trip-desktop-add-label">{t("tripTrackAddCompanionBtn")}</span></button>}
    </div>
  );
  const sectionTabs = (
    <Seg
      value={subTab}
      label={t("navTrips")}
      onChange={selectSection}
      options={[
        { id: "overview", label: t("tripTabOverview"), shortLabel: t("tripTabOverviewShort") },
        { id: "vault", label: t("tripTabVault"), shortLabel: t("tripTabVaultShort") },
        { id: "memo", label: t("tripTabMemo"), shortLabel: t("tripTabMemoShort") },
        { id: "map", label: t("tripTabMap"), shortLabel: t("tripTabMapShort") },
        { id: "ledger", label: t("tripTabLedger"), shortLabel: t("tripTabLedgerShort") },
      ]}
    />
  );
  const dockTabs = <>
    {sectionTabs}
    {showTracks && roster.length < 2 && canWrite && (
      <button type="button" className="trip-phone-add" aria-label={t("tripTrackAddCompanionBtn")}
        title={t("tripTrackAddCompanionBtn")} onClick={() => setCompanionModalOpen(true)}>
        <UserPlus size={17} aria-hidden="true" />
      </button>
    )}
  </>;

  return (
    <div className="stack-lg trips-stage" data-subtab={subTab} ref={tripStage}>
      <section className="toolbar wrap trip-toolbar" data-compact={trips.length <= 2 && trips.every((entry) => entry.id === trip.id || tripGroup(entry) !== 3)}>
        {picker}
      </section>

      <TripUploadSummary visibleTrip={subTab === "vault" ? trip.id : null} />
      {canWrite && draftsFor?.scope === editScope && draftsFor.rows.map(edit => (
        <div key={editKey(edit)} className="notice warn row-gap wrap">
          <span className="grow">{t("tripDraftKept")} · {"kind" in edit ? edit.title : edit.name}</span>
          <button type="button" className="btn sm" onClick={() => "kind" in edit ? setEditingItem(edit) : setEditingTrip(edit)}>{t("tripDraftRestore")}</button>
          <button type="button" className="btn ghost sm" onClick={() => void clearEdit(edit)}>{t("privateInboxRemove")}</button>
        </div>
      ))}
      <section className="card pad trip-head trip-journey" tabIndex={-1} data-phase={journey.phase}>
        <div className="grow">
          <div className="trip-journey-title">
            <h2>{b(trip.name)}</h2>
            <span className="badge">{t(`tripPhase_${journey.phase}`)}</span>
          </div>
          <p className="muted"><MapPinIcon size={14} /> {b(trip.destination)}{(trip.start_date || trip.end_date) && (
            <> · {t(roster.length > 1 ? "tripGroupDates" : "tripDates")} <span className="tnum trip-range">{[trip.start_date, trip.end_date].filter(Boolean).join(" – ")}</span></>
          )}</p>
          {personalDates && <p className="small">{t("tripMyDates")} · {[journey.start, journey.end].filter(Boolean).join(" – ")}</p>}
          <div className="row-gap wrap trip-journey-meta">
            <span className="badge pin">{t("pinned")} {trip.timezone} · {offsetLabel(Date.now(), trip.timezone)}</span>
            {shield?.active && <span className="badge shield"><ShieldIcon size={13} /> {t("shieldOn")}</span>}
            {trip.visibility === "shared" && <span className="badge">{t("sharedLive")}</span>}
            {subTab !== "vault" && !temporary && !!hub?.documents.length && <span className="small muted">{t("offlineTripVaultStatus", { cached: cachedCnt, total: hub.documents.length })}</span>}
          </div>
        </div>
        <div className={inlineNav ? "trip-inline-tools" : "trip-docked-tools"}>
          {inlineNav && showTracks && trackControls}
          <div className="trip-journey-actions">
            {canWrite && <button type="button" className={journey.phase === "planning" ? "btn sm primary" : "btn sm"} aria-label={t("importBooking")}
              onClick={() => setImporting(trip.id)}><PaperclipIcon size={14} /> {t("tripImportShort")}</button>}
            {canShare && <button type="button" className="btn sm" onClick={() => setSharingPanel("choose")}><Users size={14} /> {t("tripShareShort")}</button>}
            <button type="button" className="btn sm" onClick={() => setManageOpen(true)}><Pencil size={14} /> {t("tripManageShort")}</button>
          </div>
        </div>
        {inlineNav && <div className="trip-section-nav" ref={sectionAnchor}>{sectionTabs}</div>}
        {subTab === "overview" && journey.phase !== "planning" && <div className="trip-journey-now">
          {nextItem && <button type="button" className="trip-next-stop" onClick={() => {
            if (!matchesTrack(nextItem)) setActiveTrack(ALL_TRACKS);
            requestAnimationFrame(() => document.querySelector('[data-trip-item-id="' + nextItem.id + '"]')?.scrollIntoView({ block: "center" }));
          }}>
            <span className="small">{t("tripNextStop")} · {nextDeparture
              ? [t("tripDeparture"), nextDeparture.code, nextDeparture.date, nextDeparture.clock,
                nextDeparture.offset || nextDeparture.zone || t("tripZoneUnknown")].filter(Boolean).join(" ")
              : [nextItem.date, nextItem.start, nextItem.origin_tz || nextItem.dest_tz || tripZone].filter(Boolean).join(" ")}</span>
            <strong>{b(nextItem.title)} ↗</strong>
          </button>}
          <div className="trip-journey-actions">
            {!ended && <button type="button" className="btn sm primary" onClick={() => nextDoc ? setPreviewDoc(nextDoc) : selectSection("vault")}>
              <FileText size={14} /> {t(nextDoc ? "tripShowDoc" : "tripTabVaultShort")}
            </button>}
            {onRoad && <button type="button" className="btn sm" onClick={() => {
              setMapScope(nextItem?.kind === "transit" ? "transit" : "local");
              setMapDay(nextItem?.day || 0);
              setActiveLegSeq(null);
              setActiveTrack(ALL_TRACKS);
              selectSection("map");
            }}><MapPinIcon size={14} /> {t("tripTabMapShort")}</button>}
            {journey.phase === "upcoming" && <button type="button" className="btn sm" onClick={() => selectSection("memo")}>{t("tripTabMemo")}</button>}
            {(ended || onRoad) && <button type="button" className={ended ? "btn sm primary" : "btn sm"} onClick={() => selectSection("ledger")}>
              {t(ended || !canWrite ? "tripSettleNow" : "tripQuickLog")}
            </button>}
            {ended && <button type="button" className="btn sm" onClick={() => selectSection("vault")}>{t("tripTabVaultShort")}</button>}
            {groupEnded && currentTrip && <button type="button" className="btn sm" onClick={() => setPid(currentTrip.id)}>
              {t(tripGroup(currentTrip) === 1 ? "tripBackCurrent" : "tripBackNext")}
            </button>}
            {ended && <button type="button" className="btn sm ghost" aria-expanded={showRadar} onClick={() => setRadarOverride(showRadar ? null : trip.id)}>{t(showRadar ? "tripRadarHide" : "tripRadarShow")}</button>}
          </div>
        </div>}
      </section>

      {manageOpen && <Modal title={t("tripManage")} closeLabel={t("close")} onClose={() => setManageOpen(false)}>
        <div className="stack trip-manage">
          <strong>{b(trip.name)}</strong>
          <div className="members">
          {trip.members.map((m) => (
            <span key={m.username} className="member"><Monogram name={m.display_name} size={30} />
              <span className="member-meta"><strong>{tripPeople.label(m.username, m.display_name)}</strong><small className="tnum"><TzDot state={m.timezone.state} /> {tzCity(m.timezone, locale)} {m.timezone.local_time}</small></span></span>
          ))}
          {(trip.companions ?? []).map((c) => (
            <span key={`comp-${c.username}`} className="member">
              <Monogram name={c.display_name} size={30} />
              <span className="member-meta">
                <strong>{tripPeople.label(c.username, c.display_name)}</strong>
                <small className="muted">{t("connBadgeExternal")}</small>
              </span>
            </span>
          ))}
        </div>
          {roster.length > 1 && transit.some(item => item.transport_mode !== "rail") && (
            <div className="trip-departure-summary">
              <span>{t("tripFirstDeparture")}</span>
              {roster.filter((member) => activeTrack === ALL_TRACKS || activeTrack === member.username).map((member) => (
                <span key={member.username}>{member.display_name} · {firstDepartures.has(member.username)
                  ? <time className="tnum" dateTime={firstDepartures.get(member.username)}>{firstDepartures.get(member.username)}</time>
                  : t("tripNoAssignedDeparture")}</span>
              ))}
            </div>
          )}
          {canWrite && <button type="button" className="btn" onClick={() => {
            setManageOpen(false);
            setEditingTrip({ id: trip.id, version: trip.version, name: b(trip.name), destination: b(trip.destination),
              timezone: trip.timezone || "Asia/Tokyo", start_date: trip.start_date || "", end_date: trip.end_date || "" });
          }}><Pencil size={15} /> {t("editTrip")}</button>}
          <div className="stack">
            <a className="btn" href={`/api/trips/${trip.id}/itinerary.ics`} download>
              <Download size={13} strokeWidth={1.65} aria-hidden="true" /> {t("exportTripIcs")}
            </a>
            {!temporary && (() => {
              const hubDocs = hub?.documents ?? [];
              const allReady = hubDocs.length > 0 && cachedCnt === hubDocs.length;
              return (
                <button
                  type="button"
                  className="btn"
                  disabled={cachingTripHead}
                  onClick={async () => {
                    setCachingTripHead(true);
                    try {
                      const res = await cacheTripOfflinePack(trip.id, (p) => api(p));
                      toast(t("offlineTripPackSavedToast", { n: res.cachedDocs }));
                    } catch (error) {
                      toast(t(error instanceof OfflineSaveError ? error.key : "actionFailed"));
                    } finally {
                      setCachingTripHead(false);
                    }
                  }}
                >
                  {allReady ? <Check size={13} strokeWidth={2} /> : <HardDrive size={13} strokeWidth={1.7} />}
                  <span>
                    {cachingTripHead
                      ? t("offlineCachingBtn")
                      : allReady
                        ? t("offlineTripReadyBtn", { n: cachedCnt })
                        : t("offlineSaveTripBtn")}
                  </span>
                </button>
              );
            })()}
          </div>
          {trip.role === "owner" && <button type="button" className="btn trip-danger" onClick={() => { setManageOpen(false); setDeletingTripOpen(true); }}>
            <Trash2 size={15} /> {t("deleteTrip")}
          </button>}
        </div>
      </Modal>}
      {canShare && sharingPanel === "choose" && <Modal title={t("tripShareMenu")} closeLabel={t("close")} onClose={() => setSharingPanel(null)}>
        <div className="stack">
          <strong>{b(trip.name)}</strong>
          <p className="small muted">{t("tripShareReview")}</p>
          <button type="button" className="btn" onClick={() => setSharingPanel("pass")}><Link2 size={15} /> {t("tripCoopReadOnlyPass")}</button>
          <button type="button" className="btn" onClick={() => setSharingPanel("collaboration")}><Users size={15} /> {t("tripShareCoopBtn")}</button>
        </div>
      </Modal>}

      {(() => {
        if (subTab !== "overview" || ended || onRoad) return null;
        const overlaps = (a: typeof trip, c: typeof trip) => {
          if (isClosedTrip(a) || isClosedTrip(c)) return false;
          if (!a.start_date || !c.start_date) return false;
          const aEnd = a.end_date || a.start_date;
          const cEnd = c.end_date || c.start_date;
          return a.start_date <= cEnd && c.start_date <= aEnd;
        };
        const isMergeSource = (p: typeof trip) => p.role === "owner" && p.members.length <= 1;
        const isMergeTarget = (p: typeof trip) => p.role !== "viewer" && p.members.length >= 2;
        const pairs: { src: typeof trip; dst: typeof trip }[] = [];
        if (isMergeTarget(trip)) {
          for (const p of trips) if (p.id !== trip.id && isMergeSource(p) && overlaps(p, trip)) pairs.push({ src: p, dst: trip });
        } else if (isMergeSource(trip)) {
          for (const p of trips) if (p.id !== trip.id && isMergeTarget(p) && overlaps(p, trip)) pairs.push({ src: trip, dst: p });
        }
        if (!pairs.length) return null;
        return pairs.slice(0, 2).map(({ src, dst }) => {
          const srcCount = state.trip_items.filter((i) => i.project_id === src.id && i.kind !== "checklist").length;
          const intoHere = dst.id === trip.id;
          return (
            <section key={`merge-${src.id}-${dst.id}`} className="notice warn trip-merge-banner">
              <div className="grow">
                <strong>{t("tripMergeBannerTitle")}</strong>
                <p className="small">
                  {intoHere
                    ? t("tripMergeBannerIntoHere", { name: b(src.name), n: srcCount })
                    : t("tripMergeBannerFromHere", { name: b(dst.name) })}
                </p>
              </div>
              <button type="button" className="btn sm primary" onClick={() => { setMergeStaysShared(true); setMergePair({ srcId: src.id, dstId: dst.id }); }}>
                <GitMerge size={13} strokeWidth={1.8} /> {t("tripMergeBtn")}
              </button>
            </section>
          );
        });
      })()}

      {desktopDock && createPortal(
        <div className="trip-desktop-nav" data-tracks-visible={showTracks && roster.length >= 2}>
          <div className="trip-track-expand">{showTracks && roster.length >= 2 && trackStrip}</div>
          <div className="trip-desktop-sections">{dockTabs}</div>
        </div>, desktopDock)}

      {!inlineNav && <div ref={sectionAnchor} className="trip-section-nav">
        {phoneDock ? createPortal(
          <div className="trip-phone-nav">
            {showTracks && roster.length >= 2 && trackStrip}
            <div className="trip-phone-sections">{dockTabs}</div>
          </div>, phoneDock) : null}
      </div>}

      {subTab === "vault" && (
        <TripVaultPanel
          key={`${uid}:${trip.id}`}
          loadFailed={hubFailedFor === trip.id}
          trip={trip}
          hub={hub}
          items={items}
          transitTraveler={activeTrack === ALL_TRACKS ? undefined : activeTrack}
          canWrite={canWrite}
          retentionDays={retentionDays}
          t={t}
          b={b}
          toast={toast}
          onRefreshHub={refreshHub}
          onReloadState={reload}
          onPreviewDoc={(doc) => setPreviewDoc(doc)}
        />
      )}

      {subTab === "memo" && <TripEntryHelper key={`entry:${trip.id}`} trip={trip} items={tripItems} travelers={roster} />}

      {subTab === "memo" && (
        <TripTodosMemoPanel key={`todos:${trip.id}`} focusTodo={focusTodo} clearFocus={setFocusTodo}
          tripId={trip.id}
          hub={hub}
          canWrite={canWrite}
          retentionDays={retentionDays}
          t={t}
          toast={toast}
          onRefreshHub={refreshHub}
        />
      )}

      {subTab === "map" && !routeMap && <section className="card pad stack" role="status">
        {routeSnapshot?.key === routeKey ? <><p>{t("mapRefreshFailed")}</p>
          <button type="button" className="btn sm" onClick={() => setRouteAttempt((n) => n + 1)}>{t("weekRetry")}</button></> : t("loading")}
      </section>}
      {subTab === "map" && routeMap && (() => {
        const hasDual = routeMap.mode === "local" && Boolean(routeMap.transit_stops?.length);
        const unlocated = (routeMap.unlocated_stops ?? []).filter((st) => mapDay === 0 || st.day === mapDay);
        const dayHasLocal = mapDay === 0 || unlocated.length > 0 || routeMap.stops.some((st) => st.day === mapDay);
        const dayHasTransit = Boolean(routeMap.transit_stops?.some((st) => mapDay === 0 || st.day === mapDay));
        const useTransit = routeMap.mode === "transit" || (hasDual && (mapScope === "transit" || (!dayHasLocal && dayHasTransit)));
        const activeStops = useTransit && routeMap.transit_stops ? routeMap.transit_stops : routeMap.stops;
        const activeLegs = useTransit && routeMap.transit_legs ? routeMap.transit_legs : routeMap.legs;
        const activeBbox = (useTransit && routeMap.transit_bbox) ? routeMap.transit_bbox : routeMap.bbox;
        const visibleStops = activeStops.filter((st) => mapDay === 0 || st.day === mapDay);
        const visibleLegs = activeLegs.filter((lg) => mapDay === 0 || lg.day === mapDay);
        const activeKm = mapDay ? Math.round(visibleLegs.reduce((km, leg) => km + leg.distance_km, 0) * 10) / 10
          : useTransit && routeMap.transit_km !== undefined ? routeMap.transit_km : routeMap.total_km;
        const listStops: { stop: RouteStop; days: number[] }[] = [];
        if (useTransit && mapDay === 0) {
          const byCode = new Map<string, { stop: RouteStop; days: number[] }>();
          for (const st of visibleStops) {
            const key = st.badge || b(st.title);
            const existing = byCode.get(key);
            if (existing) {
              if (!existing.days.includes(st.day)) existing.days.push(st.day);
            } else {
              const entry = { stop: st, days: [st.day] };
              byCode.set(key, entry);
              listStops.push(entry);
            }
          }
        } else {
          for (const st of visibleStops) listStops.push({ stop: st, days: [st.day] });
        }
        function pickMapStyle(next: MapStyleMode) {
          setMapStyle(next);
          try {
            localStorage.setItem("orbit.map_style", next);
          } catch { /* ignore */ }
        }
        return (
        <section className="card pad stack">
          <div className="row-gap wrap">
            <div className="grow">
              {hasDual ? <div className="chips map-scope" role="group" aria-label={t("tripTabMap")}>
                <button type="button" className="chip pick" aria-pressed={!useTransit} data-on={!useTransit} onClick={() => { setMapScope("local"); setActiveLegSeq(null); }}>{t("mapScopeLocal")}</button>
                <button type="button" className="chip pick" aria-pressed={useTransit} data-on={useTransit} onClick={() => { setMapScope("transit"); setActiveLegSeq(null); }}>{t("mapScopeTransit")}</button>
              </div> : <h3>{t(useTransit ? "mapScopeTransit" : "mapScopeLocal")}</h3>}
              {visibleLegs.length > 0 ? <small className="muted tnum">
                {t("totalDist", { km: activeKm })} · {t("mapLegFocusHint")}
              </small> : listStops.length > 0 && <small className="muted tnum">
                {t("mapLocatedCount", { n: listStops.length })}
              </small>}
            </div>
            <div className="map-filter-groups">
              <div className="chips">
                <button type="button" className="chip pick" aria-pressed={mapStyle === "real"} data-on={mapStyle === "real"} onClick={() => pickMapStyle("real")}>{t("mapStyleReal")}</button>
                <button type="button" className="chip pick" aria-pressed={mapStyle === "amap"} data-on={mapStyle === "amap"} onClick={() => pickMapStyle("amap")}>{t("mapStyleAmap")}</button>
                <button type="button" className="chip pick" aria-pressed={mapStyle === "vector"} data-on={mapStyle === "vector"} onClick={() => pickMapStyle("vector")}>{t("mapStyleVector")}</button>
              </div>
              <div className="chips">
                <button type="button" className="chip pick" aria-pressed={mapDay === 0} data-on={mapDay === 0} onClick={() => { setMapDay(0); setActiveLegSeq(null); }}>{t("allDays")}</button>
                {days.map((d) => <button type="button" key={d} className="chip pick" aria-pressed={mapDay === d} data-on={mapDay === d} onClick={() => { setMapDay(d); setActiveLegSeq(null); }}>{t("dayN", { n: d })}</button>)}
              </div>
            </div>
          </div>
          {!useTransit && routeMap.warnings.filter(w => !mapDay || w.day === mapDay).map((w, idx) => (
            <div key={idx} className="notice warn small"><strong>{b(w.title)}</strong> · {b(w.detail)}</div>
          ))}
          {roster.length >= 2 && useTransit && (
            <div className="map-track-legend">
              <span className="trip-track-pill is-shared">
                <i className="trip-track-dot" /> {t("mapTrackLegendShared")}
              </span>
              {roster.map((tv, idx) => (
                <span key={tv.username} className="trip-track-pill" data-track-idx={idx % 4}>
                  <i className="trip-track-dot" /> {tv.display_name}
                </span>
              ))}
            </div>
          )}
          <RouteMapCanvas
            stops={visibleStops}
            legs={visibleLegs}
            travelers={roster}
            bbox={activeBbox}
            useTransit={useTransit}
            mapDay={mapDay}
            mapStyle={mapStyle}
            activeLegSeq={activeLegSeq}
            onSelectLeg={setActiveLegSeq}
            onSelectStop={setDriverStop}
            locale={locale}
            theme={state.user.theme}
            t={t}
            b={b}
          />
          {useTransit && visibleLegs.length > 0 && (
            <div className="transit-leg-strip">
              {visibleLegs.map((lg, i) => {
                const seq = lg.seq ?? i + 1;
                const focused = activeLegSeq === seq;
                return (
                  <button
                    key={`${seq}-${i}`}
                    type="button"
                    className="transit-leg-chip"
                    data-on={focused}
                    aria-pressed={focused}
                    onClick={() => setActiveLegSeq(focused ? null : seq)}
                  >
                    <span className="leg-seq-pill tnum">{seq}</span>
                    <span className="badge tnum">D{lg.day}{lg.badge ? ` · ${lg.badge}` : ""}</span>
                    <span className="transit-leg-route">{b(lg.from_title)} → {b(lg.to_title)}</span>
                    <span className="transit-leg-meta">{Math.round(lg.distance_km)} km · {fmtDuration(lg.transit_min)}</span>
                  </button>
                );
              })}
            </div>
          )}
          <div className="list">
            {([...listStops, ...unlocated.map((stop) => ({ stop, days: [stop.day] }))]).map(({ stop: st, days: stopDays }, idx) => {
              const located = "lat" in st;
              const address = located ? st.local_address : st.address;
              const ext = located ? buildExternalMapLinks(st) : searchExternalMapLinks(address || b(st.title));
              const item = st.kind !== "transit" ? items.find((i) => i.id === st.id) : null;
              return (
                <div key={`${st.kind}-${st.id}`} className="list-row vault-row" tabIndex={-1} data-route-stop-id={st.id} data-route-item-id={item?.id} data-located={located}>
                  <span className="badge tnum">D{stopDays.join("/")} · {st.kind === "transit" && st.badge ? st.badge : `#${idx + 1}`}</span>
                  <div className="grow">
                    <strong>{b(st.title)}</strong>
                    <div className="small muted">{address}</div>
                    {!located && <small className="badge">{t("mapNotLocated")}</small>}
                  </div>
                  <div className="row-gap wrap trip-map-actions">
                    <a className="btn sm" href={ext.googleUrl} target="_blank" rel="noopener noreferrer">
                      <ExternalIcon size={12} /> {t("openGoogleMaps")}
                    </a>
                    <a className="btn sm" href={ext.amapUrl} target="_blank" rel="noopener noreferrer">
                      <ExternalIcon size={12} /> {t("openAmap")}
                    </a>
                    <button type="button" className="btn sm" onClick={() => setDriverStop(st)}>{t("driverCard")}</button>
                    {item && canWrite && <button type="button" className="btn sm" onClick={() => startEditItem(item)}>{t("mapEditAddress")}</button>}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
        );
      })()}

      {subTab === "ledger" && (() => {
        const expSum = state.trip_expenses[trip.id];
        const linked = state.ledgers?.find((l) => l.project_id === trip.id);
        const byId = new Map(linked?.entries.map(entry => [entry.id, entry]));
        const estimates = linked?.entries.filter(e => e.stage === "estimate" && matchesFilter(e, expenseFilter)) ?? [];
        const actual = (expSum?.items ?? []).filter(ex => matchesFilter(byId.get(ex.entry_id ?? -1), expenseFilter));
        const summary = expSum && <TripExpensePeople summary={expSum} label={expensePeople.label} t={t} />;
        return (
          <div className="stack-lg trip-expense-view">
            <div className="trip-expense-toolbar">
              <strong>{t("tripTabLedger")}</strong>
              {linked && <LedgerReportButton key={linked.id} book={linked} />}
              {canShare && <button type="button" className="btn sm" onClick={() => setExpenseShareOpen(true)}><Link2 size={14} /> {t("reportTripSummary")}</button>}
              {linked && <button type="button" className="btn sm" title={t("ledgerOpenInCabin")} onClick={() => {
                try { sessionStorage.setItem("orbit.focus_ledger_id", String(linked.id)); } catch { /* ignore */ }
                go("ledger");
              }}>{t("tripOpenLedger")} <ExternalIcon size={13} /></button>}
            </div>
            {linked && expenseDetail !== null && <LedgerEntryDetails book={linked} entryId={expenseDetail} onClose={() => setExpenseDetail(null)} />}
            {expenseShareOpen && canShare && <ExpenseShareModal key={trip.id} tripId={trip.id} tripName={b(trip.name)} t={t} onClose={() => setExpenseShareOpen(false)} />}
            {ended && summary}
            {canWrite && <TripExpenseForm key={`${uid}:${trip.id}`} tripId={trip.id}
              linked={linked} roster={rawRoster} onSaved={() => setExpenseFilter("all")} />}
            {!ended && summary}
            <section className="card list">
              <div className="list-row trip-ledger-heading">
                <h3>{t("tripSpendingList")}</h3>
                <a className="btn sm" href={`/api/trips/${trip.id}/expenses.csv`}><Download size={14} strokeWidth={1.65} /> {t("exportExpenseCsv")}</a>
              </div>
              {linked && <EntryFilters book={linked} value={expenseFilter} onChange={setExpenseFilter} />}
              {!actual.length && !estimates.length && <Empty>{t("noExpenses")}</Empty>}
              {estimates.map(entry => (
                <div key={"estimate-" + entry.id} data-trip-entry={entry.id} className="list-row trip-expense-row">
                  <span className="badge">{expensePeople.label(entry.payer_key, entry.payer_name)}</span>
                  <div className="grow"><EntryLink title={b(entry.title)} onOpen={() => setExpenseDetail(entry.id)} />
                    <ExpenseStatus entry={entry} /></div>
                  <span className="tnum small muted">{entry.spent_date}</span>
                  <strong className="tnum">{t("expenseApprox")}{entry.currency} {entry.amount.toFixed(2)}</strong>
                </div>
              ))}
              {actual.map((ex) => (
                <div key={ex.id} data-trip-entry={ex.entry_id} data-trip-expense={ex.id} className="list-row trip-expense-row">
                  <span className="badge">{expensePeople.label(ex.payer)}</span>
                  <div className="grow">{ex.entry_id && linked && linked.id === ex.ledger_id
                    ? <EntryLink title={b(ex.title)} onOpen={() => setExpenseDetail(ex.entry_id)} />
                    : <strong>{b(ex.title)}</strong>}
                    {ex.entry_id && byId.has(ex.entry_id) && <ExpenseStatus entry={byId.get(ex.entry_id)!} />}</div>
                  <span className="tnum small muted">{ex.amount.toLocaleString()} {ex.currency}</span>
                  <strong className="tnum">¥{ex.amount_cny.toFixed(2)}</strong>
                  {canWrite && ex.can_delete && (
                    <button type="button" className="icon-btn" disabled={deletingExpense} onClick={() => setExpenseToDelete(ex)} aria-label={t("deleteExpense")} title={t("deleteExpense")}>
                      <Trash2 size={15} strokeWidth={1.65} />
                    </button>
                  )}
                </div>
              ))}
            </section>
          </div>
        );
      })()}

      {showRadar && ended && !radar && <p className="small muted" role="status">{t(radarFailed ? "actionFailed" : "loading")}</p>}
      {showRadar && radar && (
        <section className="card pad stack radar-card">
          <div className="row-gap wrap">
            <span className="kpi-ic"><RadarIcon size={18} /></span>
            <div className="grow">
              <h3>{t("radarTitle")}</h3>
              <small className="muted">{b(radar.city)} · {radar.weather_source === "open-meteo" ? t("weatherLive") : t("weatherEst")}</small>
            </div>
            <div className="weather-strip">
              {radar.weather.map((w) => (
                <div key={w.date} className="wx-pill">
                  <small className="tnum">{w.date.slice(5)}</small>
                  <strong className="tnum"><CloudIcon size={13} /> {w.min_c}°/{w.max_c}°</strong>
                  <small className="muted">{b(w.label)} · {w.precip_pct}%</small>
                </div>
              ))}
            </div>
          </div>
          {(() => {
            const visibleAlerts = radar.alerts.filter((al) => activeTrack === ALL_TRACKS || !al.travelers?.length || al.travelers.includes(activeTrack));
            if (visibleAlerts.length === 0) return null;
            return (
              <div className="radar-alerts">
                {visibleAlerts.map((al, aIdx) => {
                  const ag = assistantOf(state.agents);
                  return (
                    <div key={`${al.kind}-${aIdx}`} className="radar-alert" data-sev={al.severity}>
                      {ag && <MascotAvatar url={ag.avatar_url} animal={ag.animal_id} name={ag.name} size={28} ring={false} />}
                      <div className="grow">
                        <strong>{b(al.title)}</strong>
                        <p className="small muted">{b(al.detail)}</p>
                      </div>
                      {al.suggested_search && (
                        <button type="button" className="btn sm" onClick={() => setReturnLookup(al.suggested_search ?? null)}>
                          <SearchIcon size={13} /> {t("queryReturnBtn", { o: al.suggested_search.origin, d: al.suggested_search.destination })}
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            );
          })()}
        </section>
      )}

      {subTab === "overview" && <TripWatch key={`watch:${uid}:${trip.id}`} trip={trip} items={tripItems}
        hint={watchHint} onHintConsumed={setWatchHint} />}

      {subTab === "overview" && hasHistory && (
        <button type="button" className="card trip-history" aria-expanded={expanded} aria-controls="trip-overview"
          onClick={() => setHistoryFor(expanded ? null : trip.id)}>
          <History size={16} strokeWidth={1.65} aria-hidden="true" />
          <span>{t(groupEnded ? "tripHistoryWhole" : "tripHistoryEarlier")}
            {past.size > 0 && <small className="muted tnum"> · {t("tripHistoryCount", { n: past.size })}</small>}
          </span>
          <strong>{t(expanded ? "tripHistoryHide" : "tripHistoryShow")}</strong>
          <ChevronDown size={16} strokeWidth={1.65} aria-hidden="true" />
        </button>
      )}
      {subTab === "overview" && (
      <div id="trip-overview" className="grid-2 trip-grid" hidden={groupEnded && !expanded}
        data-current={!groupEnded && hasHistory && shownDays.length > 0}>
        <section className="stack">
          <div className="sec-hd"><h3>{t(transit.some(item => item.transport_mode === "rail") ? "transportStays" : "flightsStays")}</h3></div>
          {shownTransit.map((i) => (
            <Transit
              key={i.id}
              reminder={flightNotice?.item_id === i.id && flightNotice.version === i.version ? flightNotice : undefined}
              onWatch={() => i.version && setWatchHint({ id: i.id, version: i.version, reveal: true })}
              receipt={transitReceipt?.id === i.id && transitReceipt.version === i.version ? { ...transitReceipt, dismiss: () => setTransitReceipt(undefined) } : undefined}
              item={i}
              date={i.date || dayDate(i.day)}
              canWrite={canWrite}
              roster={roster}
              onEdit={() => startEditItem(i)}
              onDelete={() => setItemToDelete(i)}
              onOpenStub={(doc) => setPreviewDoc(doc)}
            />
          ))}
          {shownStays.map((i) => {
            const stop = routeMap?.stops.find((st) => st.kind === i.kind && st.id === i.id)
              ?? routeMap?.unlocated_stops?.find((st) => st.id === i.id);
            const stayEnd = i.end_day && i.end_day > i.day ? i.end_day : 0;
            const stayNights = stayEnd ? stayEnd - i.day : 0;
            const stubs = itemStubs(i);
            const note = b(i.location_note ?? i.meta);
            return (
              <article key={i.id} className="card pad stay" data-trip-item-id={i.id}>
                <span className="kpi-ic"><BedIcon size={18} /></span>
                <div className="stay-info">
                  <div className="row-gap wrap">
                    <strong>{b(i.title)}</strong>
                    {i.badge && <span className="badge tnum">{i.badge}</span>}
                    {stayEnd > 0 && (
                      <span className="badge tnum">{t("tripStaySpanBadge", { from: i.day, to: stayEnd, nights: stayNights })}</span>
                    )}
                    <TravelerTrackChips assigned={i.travelers} roster={roster} sharedLabel={t("tripTrackSharedBadge")} />
                  </div>
                  {note && <p className="muted">{note}</p>}
                  {i.address && <p className="small">{i.address}</p>}
                </div>
                {(stop || stubs.length > 0 || canWrite) && (
                  <footer className="stay-footer">
                    <TripStubButtons docs={stubs} label={t("tripStubBtn")} onOpen={setPreviewDoc} />
                    {stop && <button type="button" className="btn sm" onClick={() => setDriverStop(stop)}>{t("driverCard")}</button>}
                    {canWrite && (
                      <div className="stay-actions">
                        <button type="button" className="icon-btn" onClick={() => startEditItem(i)} aria-label={t("editBooking")} title={t("editBooking")}>
                          <Pencil size={16} strokeWidth={1.65} />
                        </button>
                        <button type="button" className="icon-btn trip-del-btn" onClick={() => setItemToDelete(i)} aria-label={t("deleteBooking")} title={t("deleteBooking")}>
                          <Trash2 size={16} strokeWidth={1.65} />
                        </button>
                      </div>
                    )}
                  </footer>
                )}
              </article>
            );
          })}
          {shownTransit.length + shownStays.length === 0 && <Empty>{t(transit.length + stays.length ? "tripBookingsPast" : "noBookings")}</Empty>}

          <div className="sec-hd trip-packing-heading">
            <h3>{t("checklist")}</h3>
            <span className="muted tnum">{checklist.filter((c) => c.checked).length}/{checklist.length}</span>
            {canWrite && <button type="button" className="btn sm" onClick={() => void generatePacking()} disabled={packing}>
              <PackageCheck size={15} strokeWidth={1.65} /> {t("smartPacking")}
            </button>}
          </div>
          {roster.length >= 2 && (
            <div className="trip-packing-toolbar">
              <div className="chips">
                <button type="button" className="chip pick" data-on={packingFilter === "all"} onClick={() => setPackingFilter("all")}>
                  {t("packingScopeAll")} ({checklist.filter((c) => c.checked).length}/{checklist.length})
                </button>
                <button type="button" className="chip pick" data-on={packingFilter === "shared"} onClick={() => { setPackingFilter("shared"); setNewPackingScope("shared"); }}>
                  {t("packingScopeShared")} ({sharedChecklist.filter((c) => c.checked).length}/{sharedChecklist.length})
                </button>
                <button type="button" className="chip pick" data-on={packingFilter === "personal"} onClick={() => { setPackingFilter("personal"); setNewPackingScope("personal"); }}>
                  {t("packingScopePersonal")} ({personalChecklist.filter((c) => c.checked).length}/{personalChecklist.length})
                </button>
              </div>
            </div>
          )}
          <div className="card list">
            {(packingFilter === "all" || packingFilter === "shared") && sharedChecklist.length > 0 && (
              <div className="trip-packing-group">
                {roster.length >= 2 && (
                  <div className="trip-packing-scope-hdr">
                    <span>{t("packingGroupSharedTitle")}</span>
                    <span className="tnum">{sharedChecklist.filter((c) => c.checked).length}/{sharedChecklist.length}</span>
                  </div>
                )}
                {sharedChecklist.map((c) => (
                  <div key={c.id} className="list-row trip-packing-row" data-trip-item-id={c.id}>
                    <label className="check row-gap grow">
                      <input type="checkbox" checked={c.checked} disabled={!canWrite} onChange={(e) => run(() => api(`/api/trips/items/${c.id}`, "PATCH", { checked: e.target.checked, base_version: c.version }))} />
                      <span className="box"><CheckIcon size={14} /></span>
                      <span className="grow" data-done={c.checked}>{b(c.title)}</span>
                    </label>
                    {c.assignee && <small className="muted">{c.assignee}</small>}
                    {canWrite && (
                      <button
                        type="button"
                        className="icon-btn sm trip-del-btn"
                        onClick={() => void removeItem(c)}
                        aria-label={t("deleteBooking")}
                        title={t("deleteBooking")}
                      >
                        <Trash2 size={13} strokeWidth={1.65} />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
            {(packingFilter === "all" || packingFilter === "personal") && (
              <>
                {roster.length >= 2 && personalChecklist.length > 0 && (
                  <div className="trip-packing-scope-hdr">
                    <span>{t("packingGroupPersonalTitle")}</span>
                    <span className="tnum">{personalChecklist.filter((c) => c.checked).length}/{personalChecklist.length}</span>
                  </div>
                )}
                {roster.length >= 2 && personalChecklist.length === 0 && packingFilter === "personal" && (
                  <div className="list-row muted small">{t("packingPersonalEmptyHint")}</div>
                )}
                {PACKING_CATEGORIES.map((category) => {
                  const group = personalChecklist.filter((c) => (c.packing_category || "") === category.id);
                  if (!group.length) return null;
                  return (
                    <div key={category.id} className="trip-packing-group">
                      {category.label && <h4 className="trip-packing-category">{t(category.label)}</h4>}
                      {group.map((c) => (
                        <div key={c.id} className="list-row trip-packing-row" data-trip-item-id={c.id}>
                          <label className="check row-gap grow">
                            <input type="checkbox" checked={c.checked} disabled={!canWrite} onChange={(e) => run(() => api(`/api/trips/items/${c.id}`, "PATCH", { checked: e.target.checked, base_version: c.version }))} />
                            <span className="box"><CheckIcon size={14} /></span>
                            <span className="grow" data-done={c.checked}>{b(c.title)}</span>
                          </label>
                          {!!c.packing_category && b(c.meta) && <small className="muted tnum">{b(c.meta)}</small>}
                          {canWrite && (
                            <button
                              type="button"
                              className="icon-btn sm trip-del-btn"
                              onClick={() => void removeItem(c)}
                              aria-label={t("deleteBooking")}
                              title={t("deleteBooking")}
                            >
                              <Trash2 size={13} strokeWidth={1.65} />
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  );
                })}
              </>
            )}
            {canWrite && (
              <TripItemForm tripId={trip.id} plan={{ kind: "checklist", scope: packingFilter === "all" ? newPackingScope : packingFilter }}>
                {roster.length >= 2 && packingFilter === "all" && (
                  <span className="trip-packing-scope-toggle" role="group" aria-label={t("checklist")}>
                    <button type="button" data-on={newPackingScope === "shared"} onClick={() => setNewPackingScope("shared")}>{t("packingAddAsShared")}</button>
                    <button type="button" data-on={newPackingScope === "personal"} onClick={() => setNewPackingScope("personal")}>{t("packingAddAsPersonal")}</button>
                  </span>
                )}
              </TripItemForm>
            )}
          </div>
        </section>

        <section className="stack">
          <div className="sec-hd"><h3>{t("itinerary")}</h3><span className="muted">{shownTransit.length
            ? t("tripDayLocalClocks") : t("destLocal", { tz: tripZone.split("/").pop() ?? "" })}</span></div>
          {shownDays.length === 0 && <Empty>{t(days.length ? "tripStopsPast" : "noStops")}</Empty>}
          {shownDays.map((n) => {
            const dayConvergences = meetings.filter(cv => cv.day === n);
            const tonightStays = shownStays.filter((s) => n >= s.day && n < Math.max(s.end_day || 0, s.day + 1));
            const checkoutStays = shownStays.filter((s) => (s.end_day || 0) > s.day && s.end_day === n);
            return (
            <div key={n} className="card day">
              <header>
                <strong>{t("dayN", { n })}{dayDate(n) === tripToday && <span className="trip-day-today">{t("tripDayToday")}</span>}</strong>
                <small className="tnum">{dayDate(n)}</small>
              </header>
              {dayConvergences.map((cv, cIdx) => (
                <div key={cIdx} className="trip-converge-banner" data-kind={cv.kind}>
                  <div className="trip-converge-top">
                    <span className="trip-converge-tag">
                      {cv.kind === "meetup" ? <GitMerge size={12} /> : <GitBranch size={12} />}
                      {t(cv.kind === "meetup" ? "tripConvergeMeetupTag" : "tripConvergeSplitTag")}
                    </span>
                    <strong>{b(cv.title)}</strong>
                  </div>
                  <p>{b(cv.detail)}</p>
                </div>
              ))}
              {tonightStays.map((st) => {
                const totalN = Math.max(1, Math.max(st.end_day || 0, st.day + 1) - st.day);
                const curN = n - st.day + 1;
                return (
                  <div key={`stay-${st.id}-${n}`} className="day-stay-banner">
                    <BedIcon size={13} />
                    <strong>{t("tripStayTonightBanner", { cur: curN, total: totalN, title: b(st.title) })}</strong>
                    <TravelerTrackChips assigned={st.travelers} roster={roster} sharedLabel={t("tripTrackSharedBadge")} />
                  </div>
                );
              })}
              {checkoutStays.map((st) => (
                <div key={`out-${st.id}-${n}`} className="day-stay-banner is-checkout">
                  <BedIcon size={13} />
                  <span>{t("tripStayCheckoutBanner", { time: st.end || "11:00", title: b(st.title) })}</span>
                </div>
              ))}
              <ol>
                {visibleItems.filter((i) => i.day === n && i.kind !== "checklist" && inOverview(i)).map((i) => {
                  const note = i.location_note?.[locale] ?? b(i.meta);
                  return (
                  <li key={i.id} data-trip-item-id={i.id} data-kind={i.kind} data-transport={i.transport_mode}>
                    {i.kind === "transit" ? <DayTransitTime item={i} t={t} /> : <span className="tnum when">{i.start || "—"}</span>}
                    <span className="day-row-main">
                      <span className="day-row-head">
                        {i.transport_mode === "rail" ? <span className="badge tnum"><TrainFront size={13} strokeWidth={1.65} aria-label={t("tripRail")} />{i.badge || t("tripRail")}</span>
                          : i.badge && <span className="badge tnum">{i.badge}</span>}
                        <TravelerTrackChips assigned={i.travelers} roster={roster} sharedLabel={t("tripTrackSharedBadge")} />
                        <strong>{b(i.title)}</strong>
                      </span>
                      {i.address && <small className="day-row-sub">{i.address}</small>}
                      {note && <small className="day-row-sub">{note}</small>}
                    </span>
                    <TripStubButtons docs={itemStubs(i)} label={t("tripStubBtn")} onOpen={setPreviewDoc} />
                    {i.home_hint && <small className="tnum hint">{i.home_hint.time} {tzCity({ city: i.home_hint.city }, locale)}{i.home_hint.day_delta !== 0 && ` ${i.home_hint.day_delta > 0 ? "+" : ""}${i.home_hint.day_delta}d`}</small>}
                    {canWrite && (
                      <span className="day-item-acts">
                        <button type="button" className="icon-btn sm" onClick={() => startEditItem(i)} aria-label={t("editBooking")} title={t("editBooking")}>
                          <Pencil size={13} strokeWidth={1.65} />
                        </button>
                        <button type="button" className="icon-btn sm trip-del-btn" onClick={() => setItemToDelete(i)} aria-label={t("deleteBooking")} title={t("deleteBooking")}>
                          <Trash2 size={13} strokeWidth={1.65} />
                        </button>
                      </span>
                    )}
                  </li>
                  );
                })}
              </ol>
              {canWrite && (
                <TripItemForm tripId={trip.id} plan={{
                  kind: "activity", track: activeTrack, day: n, date: dayDate(n), membersVersion: trip.members_version,
                  label: activeTrack === ALL_TRACKS ? t("tripTrackSharedBadge") : tripPeople.label(activeTrack),
                }} />
              )}
            </div>
            );
          })}
          {visibleItems.some(item => item.home_hint && inOverview(item)) && <p className="muted small">{t("homeHint", { city: home })}</p>}
          {canWrite && days.length === 0 && <button type="button" className="btn" onClick={() => openDock("router")}>{t("askRoam")}</button>}
        </section>
      </div>
      )}
      {driverStop && (() => {
        const located = "lat" in driverStop;
        const label = located ? driverStop.local_name : b(driverStop.title);
        const address = located ? driverStop.local_address : driverStop.address;
        const ext = located ? buildExternalMapLinks(driverStop) : searchExternalMapLinks(address || label);
        return (
          <Modal title={t("driverCardTitle")} closeLabel={t("close")} onClose={() => setDriverStop(null)}>
            <div className="driver-card stack">
              <div className="driver-big">{label}</div>
              <div className="driver-addr">{address}</div>
              <p className="muted small">{located ? driverStop.local_note : t("mapNotLocated")}{driverStop.badge ? ` · ${driverStop.badge}` : ""}</p>
              <div className="row-gap wrap end driver-actions">
                <a className="btn sm" href={ext.googleUrl} target="_blank" rel="noopener noreferrer">
                  <ExternalIcon size={13} /> {t("openGoogleMaps")}
                </a>
                <a className="btn sm" href={ext.amapUrl} target="_blank" rel="noopener noreferrer">
                  <ExternalIcon size={13} /> {t("openAmap")}
                </a>
                <a className="btn sm" href={ext.appleUrl} target="_blank" rel="noopener noreferrer">
                  <ExternalIcon size={13} /> {t("openAppleMaps")}
                </a>
                <button type="button" className="btn primary" onClick={() => { navigator.clipboard?.writeText(`${label}\n${address}`).then(() => toast(t("copied"))).catch(() => toast(t("actionFailed"))); }}>
                  <CopyIcon size={14} /> {t("copyAddress")}
                </button>
              </div>
            </div>
          </Modal>
        );
      })()}
      {returnLookup && <ReturnFlightModal tripId={trip.id} lookup={returnLookup} onClose={() => setReturnLookup(null)} />}
      {canShare && sharingPanel === "pass" && <TripPassShareModal key={trip.id} tripId={trip.id} onClose={() => setSharingPanel(null)} />}
      {canShare && sharingPanel === "collaboration" && (
        <TripCoopShareModal key={trip.id}
          trip={trip}
          coop={hub?.coop ?? null}
          t={t}
          toast={toast}
          onClose={() => setSharingPanel(null)}
          onCoopChange={(next) => setHub((prev) => (prev ? { ...prev, coop: next } : prev))}
          onReloadState={reload}
        />
      )}
      <TripDocPreviewModal doc={previewBelongsToTrip ? previewDoc : null} t={t} onClose={() => setPreviewDoc(null)} />
      {expenseToDelete?.project_id === trip.id && (
        <Modal title={t("deleteExpense")} closeLabel={t("close")} onClose={() => { if (!deletingExpense) setExpenseToDelete(null); }}>
          <p className="trip-expense-confirm">{t("confirmDeleteExpense", { title: b(expenseToDelete.title) })}</p>
          <p className="trip-expense-confirm tnum">{expensePeople.label(expenseToDelete.payer)} · {expenseToDelete.currency} {expenseToDelete.amount.toLocaleString(locale)}</p>
          {expenseChanged && <p className="notice warn" role="alert">{t("expenseDeleteChanged")}</p>}
          <div className="row-gap wrap end">
            <button type="button" className="btn" onClick={() => setExpenseToDelete(null)} disabled={deletingExpense}>{t(expenseChanged ? "close" : "cancel")}</button>
            {!expenseChanged && <button type="button" className="btn trip-danger" disabled={deletingExpense} onClick={() => void deleteExpense()}>
              <Trash2 size={14} strokeWidth={1.65} /> {t("deleteExpense")}
            </button>}
          </div>
        </Modal>
      )}
      {editingItem && (
        <Modal title={t("editBooking")} closeLabel={t("close")} onClose={() => { if (!savingItem) setEditingItem(null); }}>
          <form className={leg ? "stack trip-item-edit trip-transit-edit" : "stack trip-item-edit"} onSubmit={(e) => { e.preventDefault(); void saveEditItem(); }}>
            <div className="stack trip-edit-fields">
              {editingItem.kind === "transit" && <p className="small muted">{t("tripRecheck")}</p>}
              {itemConflict && <div className="notice warn stack" role="alert">
                <strong>{t("tripVersionConflict")}</strong>
                {latestItem && <>
                  <p>{[latestItem.badge, b(latestItem.title), latestItem.date, latestItem.start, latestItem.end, latestItem.origin_tz, latestItem.dest_tz, latestItem.address, b(latestItem.meta), latestItem.travelers?.map(key => travelerName(key, t)).join("、")].filter(Boolean).join(" · ")}</p>
                  <div className="row-gap wrap">
                    <button type="button" className="btn sm" onClick={() => startEditItem(latestItem)}>{t("tripCompareUseNew")}</button>
                    <button type="button" className="btn sm" onClick={() => setEditingItem({ ...editingItem, version: latestItem.version, initialAddress: latestItem.address || "" })}>{t("tripCompareKeepMine")}</button>
                  </div>
                </>}
              </div>}
              <div className={leg ? "trip-route-fields" : "grid-2"}>
                <label className="field">{t(leg ? (editingRail ? "bookingTrainCode" : "bookingCode") : "bookingRef")}
                  <input value={editingItem.badge} maxLength={24} onChange={(e) => setEditingItem({ ...editingItem, badge: e.target.value })} />
                </label>
                {leg ? <label className="field">{t("bookingTitle")}
                  {editingRail ? <textarea className="area trip-rail-route" rows={2} required maxLength={120}
                    value={leg.title} onChange={e => setEditingItem({ ...leg, title: e.target.value.replace(/[\r\n]+/g, " ") })}
                    onKeyDown={e => {
                      if (e.key !== "Enter" || e.nativeEvent.isComposing || e.keyCode === 229) return;
                      e.preventDefault();
                      e.currentTarget.form?.querySelector<HTMLButtonElement>('button[type="submit"]')?.click();
                    }} />
                    : <input value={leg.title} required maxLength={120} onChange={(e) => setEditingItem({ ...leg, title: e.target.value })} />}
                </label> : (
                  <label className="field">{t("dayIndexLabel")}
                    <input type="number" min={1} max={60} value={editingItem.day} onChange={(e) => setEditingItem({ ...editingItem, day: Number(e.target.value) || 1 })} />
                  </label>
                )}
              </div>
              <TravelerAssignPicker
                value={editingItem.travelers}
                reselect={rosterChanged}
                roster={roster}
                onChange={(next) => setEditingItem({ ...editingItem, travelers: next, membersVersion: trip.members_version })}
                label={t("tripTrackAssignLabel")}
                everyoneLabel={t("tripTrackEveryoneOpt")}
              />
              {editingItem.kind === "stay" && (
                <label className="field">{t("tripStayCheckoutDayLabel")}
                  <input type="number" min={0} max={60} value={editingItem.end_day} onChange={(e) => setEditingItem({ ...editingItem, end_day: Math.max(0, Math.min(60, Number(e.target.value) || 0)) })} />
                </label>
              )}
              {!leg && <label className="field">{t("bookingTitle")}
                <input value={editingItem.title} required maxLength={120} onChange={(e) => setEditingItem({ ...editingItem, title: e.target.value })} />
              </label>}
              {(editingItem.kind === "stay" || editingItem.kind === "activity") && <label className="field">{t("mapAddress")}
                <input value={editingItem.address} maxLength={400} onChange={(e) => setEditingItem({ ...editingItem, address: e.target.value })} />
              </label>}
              {leg ? <TransitTimes leg={leg} tripStart={trip.start_date} routeChanged={leg.title.trim() !== leg.initialTitle}
                change={(value) => setEditingItem({ ...leg, ...value })} /> : (
                <div className="grid-2">
                  <label className="field">{t("start")}
                    <input type="time" value={editingItem.start} onChange={(e) => setEditingItem({ ...editingItem, start: e.target.value })} />
                  </label>
                  <label className="field">{t("end")}
                    <input type="time" value={editingItem.end} onChange={(e) => setEditingItem({ ...editingItem, end: e.target.value })} />
                  </label>
                </div>
              )}
              <label className="field">{t(leg ? (editingRail ? "bookingTrainMeta" : "bookingMeta") : "bookingNotes")}
                <input value={editingItem.meta} maxLength={160} onChange={(e) => setEditingItem({ ...editingItem, meta: e.target.value })} />
              </label>
            </div>
            <div className="row-gap wrap end">
              <button type="button" className="btn" onClick={() => setEditingItem(null)} disabled={savingItem}>{t("cancel")}</button>
              <button type="submit" className="btn primary" disabled={itemConflict || rosterChanged || !!transitError || leg?.arrivalDate === "" || savingItem || !editingItem.title.trim()}>{t("saveChanges")}</button>
            </div>
          </form>
        </Modal>
      )}
      {itemToDelete && (
        <Modal title={t("deleteBooking")} closeLabel={t("close")} onClose={() => { if (!deletingItem) setItemToDelete(null); }}>
          {deleteChanged ? <p role="alert" className="notice warn">{t("tripDeleteChanged")}</p> : (
            <p className="trip-expense-confirm">
              {t("confirmDeleteBooking", { title: [itemToDelete.date, itemToDelete.start, itemToDelete.badge, b(itemToDelete.title)].filter(Boolean).join(" · ") })}
            </p>
          )}
          <div className="row-gap wrap end">
            <button type="button" className="btn" onClick={() => setItemToDelete(null)} disabled={deletingItem}>{t("cancel")}</button>
            <button type="button" className="btn trip-danger" disabled={deletingItem || deleteChanged} onClick={() => void confirmDeleteItem()}>
              <Trash2 size={14} strokeWidth={1.65} /> {t("deleteBooking")}
            </button>
          </div>
        </Modal>
      )}
      {editingTrip && (
        <Modal title={t("editTrip")} closeLabel={t("close")} onClose={() => { if (!savingTrip) setEditingTrip(null); }}>
          <form className="stack" onSubmit={(e) => { e.preventDefault(); void saveEditTrip(); }}>
            {tripConflict && <div className="notice warn stack" role="alert">
              <strong>{t("tripVersionConflict")}</strong>
              <p>{[b(trip.name), b(trip.destination), trip.start_date, trip.end_date, trip.timezone].filter(Boolean).join(" · ")}</p>
              <div className="row-gap wrap">
                <button type="button" className="btn sm" onClick={() => setEditingTrip({ id: trip.id, version: trip.version, name: b(trip.name), destination: b(trip.destination), start_date: trip.start_date, end_date: trip.end_date, timezone: trip.timezone })}>{t("tripCompareUseNew")}</button>
                <button type="button" className="btn sm" onClick={() => setEditingTrip({ ...editingTrip, version: trip.version })}>{t("tripCompareKeepMine")}</button>
              </div>
            </div>}
            <label className="field">{t("tripName")}
              <input value={editingTrip.name} required maxLength={60} onChange={(e) => setEditingTrip({ ...editingTrip, name: e.target.value })} />
            </label>
            <label className="field">{t("destination")}
              <input value={editingTrip.destination} maxLength={60} onChange={(e) => setEditingTrip({ ...editingTrip, destination: e.target.value })} />
            </label>
            <div className="field"><span>{t("destTz")}</span>
              <Select ariaLabel={t("destTz")} value={editingTrip.timezone} onChange={(v) => setEditingTrip({ ...editingTrip, timezone: v })} options={state.timezones.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz} · ${c.offset}` }))} />
            </div>
            <div className="grid-2">
              <label className="field">{t("start")}<input type="date" value={editingTrip.start_date} onChange={(e) => setEditingTrip({ ...editingTrip, start_date: e.target.value })} /></label>
              <label className="field">{t("end")}<input type="date" value={editingTrip.end_date} onChange={(e) => setEditingTrip({ ...editingTrip, end_date: e.target.value })} /></label>
            </div>
            <div className="row-gap wrap end">
              <button type="button" className="btn" onClick={() => setEditingTrip(null)} disabled={savingTrip}>{t("cancel")}</button>
              <button type="submit" className="btn primary" disabled={tripConflict || savingTrip || !editingTrip.name.trim()}>{t("saveChanges")}</button>
            </div>
          </form>
        </Modal>
      )}
      {deletingTripOpen && (
        <Modal title={t("deleteTrip")} closeLabel={t("close")} onClose={() => { if (!deletingTrip) setDeletingTripOpen(false); }}>
          <p className="trip-expense-confirm">{t("confirmDeleteTrip", { title: b(trip.name) })}</p>
          <div className="row-gap wrap end">
            <button type="button" className="btn" onClick={() => setDeletingTripOpen(false)} disabled={deletingTrip}>{t("cancel")}</button>
            <button type="button" className="btn trip-danger" disabled={deletingTrip} onClick={() => void deleteCurrentTrip()}>
              <Trash2 size={14} strokeWidth={1.65} /> {t("deleteTrip")}
            </button>
          </div>
        </Modal>
      )}
      {companionModalOpen && canWrite && <AddTraveler key={trip.id} trip={trip}
        close={() => setCompanionModalOpen(false)}
        added={key => { setCompanionModalOpen(false); setActiveTrack(key); }} />}
      {mergePair && (() => {
        const src = trips.find((p) => p.id === mergePair.srcId);
        const dst = trips.find((p) => p.id === mergePair.dstId);
        if (!src || !dst) return null;
        return (
          <Modal title={t("tripMergeModalTitle")} closeLabel={t("close")} onClose={() => { if (!merging) setMergePair(null); }}>
            <div className="stack">
              <p className="muted small">{t("tripMergeModalHint", { src: b(src.name), dst: b(dst.name) })}</p>
              <p className="small">{t("tripMergeFlightsNote")}</p>
              <label className="trip-coop-switch-row">
                <span>{t("tripMergeStaysShared")}</span>
                <Switch checked={mergeStaysShared} onChange={setMergeStaysShared} label={t("tripMergeStaysShared")} />
              </label>
              <div className="row-gap wrap end">
                <button type="button" className="btn" disabled={merging} onClick={() => setMergePair(null)}>{t("cancel")}</button>
                <button
                  type="button"
                  className="btn primary"
                  disabled={merging}
                  onClick={async () => {
                    setMerging(true);
                    try {
                      const res = await run(() => api<{ moved_items: number; moved_documents: number; skipped_duplicates: number }>(
                        `/api/trips/${dst.id}/merge`, "POST",
                        { source_trip_id: src.id, stays_shared: mergeStaysShared, delete_source: true },
                      ));
                      if (res) {
                        setMergePair(null);
                        setPid(dst.id);
                        toast(t("tripMergedToast", { n: res.moved_items, d: res.moved_documents, s: res.skipped_duplicates }));
                      }
                    } finally {
                      setMerging(false);
                    }
                  }}
                >
                  <GitMerge size={14} strokeWidth={1.8} /> {t("tripMergeConfirm")}
                </button>
              </div>
            </div>
          </Modal>
        );
      })()}
      {modal}
      {importModal}
    </div>
  );
}
