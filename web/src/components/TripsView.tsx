import { EntryLink, LedgerEntryDetails } from "./LedgerEntryDetails";
import { EntryFilters, ExpenseOptions, ExpenseStatus, matchesFilter, useExpenseOptions, type EntryFilter } from "./ExpenseWorkflow";
import { requestId } from "../ledgerFields";
import { LedgerReportButton } from "./LedgerReport";
import { ExpenseShareModal, TripExpensePeople } from "./TripExpenseSummary";
import { TripEntryHelper } from "./TripEntryHelper";
import { TripWatch } from "./TripWatch";
import { EntityPicker } from "./EntityPicker";
import { useCallback, useEffect, useRef, useState, type ClipboardEvent } from "react";
import { AlertTriangle, Check, ChevronDown, Download, FileText, GitBranch, GitMerge, HardDrive, History, Link2, PackageCheck, Pencil, Sparkles, Trash2, UserPlus, Users, X } from "lucide-react";
import { createPortal } from "react-dom";
import { useTripPhoneDock } from "../useTripPhoneDock";
import { keepEdit, pendingEdits, removeLocalDraft } from "../privateInbox";
import { api, ApiError } from "../api";
import { bookingFile, uploadTripDocument, takeBookingReview, type BookingFile } from "../bookingImport";
import { isTripPdf, TRIP_FILE_ACCEPT, tripVaultFileFailure } from "../tripVaultUpload";
import { uploadFailureReason } from "../uploadUi";
import { useAgentPage, useApp } from "../ctx";
import { cacheTripOfflinePack, canonicalFileCacheUrl, useOfflineVaultStats } from "../offlineVault";
import { dateIn, fmtDuration, offsetLabel, tzCity, zonedInstant, useNowTick } from "../time";
import { itemStubs, linkedTripItemIds, tripDocumentsByItem } from "../tripDocuments";
import { buildExternalMapLinks, searchExternalMapLinks } from "../geo/worldLand";
import { RouteMapCanvas, type MapStyleMode } from "./RouteMapCanvas";
import type { BookingDraft, BookingParseResponse, ChatEngineMeta, DocumentVisibility, FlightSearchResult, RadarAlert, RadarData, RouteMapData, RouteStop, TripDocument, TripExpenseItem, TripHubState, TripItem, TripLinkedDoc, TripTraveler, UnlocatedRouteStop } from "../types";
import { DatePill, Empty, Modal, Seg, Select, Switch, TzDot } from "../ui";
import { useUiState } from "../uiCache";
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
        const idx = Math.max(0, roster.findIndex((tv) => tv.username === u));
        const name = roster.find((tv) => tv.username === u)?.display_name || u;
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
}: {
  value: string[];
  roster: TripTraveler[];
  onChange: (next: string[]) => void;
  label: string;
  everyoneLabel: string;
}) {
  if (roster.length < 2) return null;
  const isEveryone = value.length === 0;
  function toggleOne(uname: string) {
    const exists = value.includes(uname);
    const next = exists ? value.filter((x) => x !== uname) : [...value, uname];
    if (next.length === 0 || next.length >= roster.length) {
      onChange([]);
    } else {
      onChange(next);
    }
  }
  return (
    <div className="field">
      <span>{label}</span>
      <div className="chips">
        <button
          type="button"
          className="chip pick"
          data-on={isEveryone}
          onClick={() => onChange([])}
        >
          <Users size={12} strokeWidth={1.75} /> {everyoneLabel}
        </button>
        {roster.map((tv, idx) => {
          const active = !isEveryone && value.includes(tv.username);
          return (
            <button
              key={tv.username}
              type="button"
              className="chip pick"
              data-on={active}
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
  return new Date(Date.parse(start) + (day - 1) * 86400000).toISOString().slice(0, 10);
}

function dayIndexForDate(start: string | undefined, date: string, fallback: number) {
  if (!start || !date) return fallback;
  return Math.max(1, Math.min(60, 1 + Math.round((Date.parse(date) - Date.parse(start)) / 86400000)));
}

type MapStop = RouteStop | UnlocatedRouteStop;

function consistentLocalStops(map: RouteMapData, items: TripItem[]) {
  const byId = new Map(items.map((item) => [item.id, item]));
  const locals: MapStop[] = [...map.stops.filter((s) => s.kind !== "transit"), ...(map.unlocated_stops ?? [])];
  return locals.length === items.filter((i) => i.kind === "stay" || i.kind === "activity").length && locals.every((stop) => {
    const item = byId.get(stop.id);
    if (!item || stop.day !== item.day || stop.title.zh !== item.title.zh || stop.title.en !== item.title.en) return false;
    if (item.address) return item.address === stop.address;
    return !stop.address || [item.meta.zh, item.meta.en].some((note) => note.includes(stop.address!));
  });
}

function Transit({
  item, date, canWrite, roster, onEdit, onDelete, onOpenStub,
}: {
  item: TripItem; date: string; canWrite: boolean; roster: TripTraveler[]; onEdit: () => void; onDelete: () => void; onOpenStub?: (doc: TripLinkedDoc) => void;
}) {
  const { b, t } = useApp();
  const codes = `${item.title.en} ${item.title.zh}`.match(/\b[A-Z]{3}\b/g) ?? [];
  const originCode = item.origin_code || codes[0] || "—";
  const destCode = item.dest_code || codes[1] || "—";
  const depart = date && item.start && item.origin_tz ? zonedInstant(date, item.start, item.origin_tz) : null;
  const arriveDate = calendarDay(date, 1 + item.day_offset);
  const arrive = arriveDate && item.end && item.dest_tz ? zonedInstant(arriveDate, item.end, item.dest_tz) : null;
  const metaLine = [b(item.meta), t("localTimes")].filter(Boolean).join(" · ");
  return (
    <article className="pass card" data-trip-item-id={item.id} aria-label={b(item.title)}>
      <div className="pass-main">
        <div className="pass-end">
          <small>{t("tripDeparture")}</small>
          <strong className="tnum">{originCode}</strong>
          <span className="tnum big">{item.start || "—"}</span>
          {date && <time className="small tnum" dateTime={date}>{date}</time>}
          <small className="tnum">{depart !== null && offsetLabel(depart, item.origin_tz)}</small>
        </div>
        <div className="pass-mid">
          <span className="badge tnum">{item.badge}</span>
          <div className="route"><i /><TripIcon size={16} /><i /></div>
          <small className="tnum">{item.duration_min !== null ? fmtDuration(item.duration_min) : ""}</small>
        </div>
        <div className="pass-end right">
          <small>{t("tripArrival")}</small>
          <strong className="tnum">{destCode}</strong>
          <span className="tnum big">{item.end || "—"}{item.day_offset > 0 && <sup>+{item.day_offset}d</sup>}</span>
          {arriveDate && <time className="small tnum" dateTime={arriveDate}>{arriveDate}</time>}
          <small className="tnum">{arrive !== null && offsetLabel(arrive, item.dest_tz)}</small>
        </div>
      </div>
      <footer>
        <div className="pass-foot-info">
          <div className="row-gap wrap">
            <strong>{b(item.title)}</strong>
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

export function TripsView() {
  const { state, t, b, locale, run, reload, go, toast } = useApp();
  const uid = state.user.id;
  const now = useNowTick();
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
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
  const [pid, rememberTrip] = useUiState<number | null>(uid, "trips.pid", null);
  const [pickedTrip, setPickedTrip] = useState<number | null>(subTab === "overview" ? null : pid);
  const [historyFor, setHistoryFor] = useState<number | null>(null);
  const setPid = useCallback((id: number | null) => {
    setPickedTrip(id);
    rememberTrip(id);
    setHistoryFor(null);
  }, [rememberTrip]);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState<number | null>(null);
  const importRequest = useRef(0);
  const [upload, setUpload] = useState<BookingFile | null>(null);
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [importError, setImportError] = useState("");
  const inboxId = useRef<string>();
  const incomingId = useRef<string | null>(null);
  const [importVisibility, setImportVisibility] = useState<DocumentVisibility | null>(null);
  const bookingVisibility = importVisibility ?? state.user.trip_document_visibility ?? "private";
  const [rawText, setRawText] = useState("");
  const shotName = upload?.file.name;
  const [shotUrl, setShotUrl] = useState("");
  useEffect(() => {
    if (!upload || isTripPdf(upload.file)) { setShotUrl(""); return; }
    const url = URL.createObjectURL(upload.file);
    setShotUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [upload]);
  const [drafts, setDrafts] = useState<BookingDraft[]>([]);
  const [parsedVaultDocId, setParsedVaultDocId] = useState<string>("");
  const [parseEngine, setParseEngine] = useState<ChatEngineMeta | null>(null);
  const [parsing, setParsing] = useState(false);
  const [committing, setCommitting] = useState(false);

  const [radarData, setRadarData] = useState<{ id: number; data: RadarData } | null>(null);
  const [routeSnapshot, setRouteSnapshot] = useState<{ key: string; map: RouteMapData | null } | null>(null);
  const [routeAttempt, setRouteAttempt] = useState(0);
  const [hubSnapshot, setHub] = useState<TripHubState | null>(null);
  const [hubFailedFor, setHubFailedFor] = useState<number | null>(null);
  const hubRequest = useRef(0);
  const [expenseDetail, setExpenseDetail] = useState<number | null>(null);
  const [expenseShareOpen, setExpenseShareOpen] = useState(false);
  const [manageOpen, setManageOpen] = useState(false);
  const [radarOverride, setRadarOverride] = useState<number | null>(null);
  const [sharingPanel, setSharingPanel] = useState<"choose" | "collaboration" | "pass" | null>(null);
  const [previewDoc, setPreviewDoc] = useState<(TripDocument | TripLinkedDoc) | null>(null);
  const { phone: phoneDock, desktop: desktopDock } = useTripPhoneDock();
  const sectionAnchor = useRef<HTMLDivElement>(null);
  const phoneTrackScroll = useRef<HTMLDivElement>(null);

  const [mapDay, setMapDay] = useUiState<number>(uid, "trips.mapDay", 0);
  const [mapScope, setMapScope] = useUiState<"local" | "transit">(uid, "trips.mapScope", "local");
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
  const [expTitle, setExpTitle] = useState("");
  const [expAmt, setExpAmt] = useState("");
  const [expCur, setExpCur] = useState("JPY");
  const [expCat, setExpCat] = useState("dining");
  const [expPayer, setExpPayer] = useState("");
  const [expBeneficiaries, setExpBeneficiaries] = useState<string[]>([]);
  const [addingExpense, setAddingExpense] = useState(false);
  const [expenseDate, setExpenseDate] = useState(state.today);
  const [expenseFilter, setExpenseFilter] = useState<EntryFilter>("all");
  const pendingExpense = useRef<{ fingerprint: string; id: string } | null>(null);
  const [returnLookup, setReturnLookup] = useState<FlightLookup | null>(null);
  const [packing, setPacking] = useState(false);
  const [expenseToDelete, setExpenseToDelete] = useState<TripExpenseItem | null>(null);
  const [deletingExpense, setDeletingExpense] = useState(false);
  const [editingItem, setEditingItem] = useState<{
    version?: string; id: number; kind: TripItem["kind"]; day: number; date: string; end_day: number; badge: string; title: string;
    start: string; end: string; origin_tz: string; dest_tz: string; day_offset: number; meta: string;
    travelers: string[]; address: string; initialAddress: string;
  } | null>(null);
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
  const [activeTrack, setActiveTrack] = useState<string>("all");
  const [companionModalOpen, setCompanionModalOpen] = useState(false);
  const [companionName, setCompanionName] = useState("");
  const [addingCompanion, setAddingCompanion] = useState(false);
  const [packingFilter, setPackingFilter] = useState<"all" | "shared" | "personal">("all");
  const [mergePair, setMergePair] = useState<{ srcId: number; dstId: number } | null>(null);
  const [mergeStaysShared, setMergeStaysShared] = useState(true);
  const [merging, setMerging] = useState(false);
  const [newPackingScope, setNewPackingScope] = useState<"shared" | "personal">("shared");
  const offlineVault = useOfflineVaultStats();

  // A deliberate visit to an old trip is valid, but don't reopen it on the next visit.
  const currentTrip = trips.find((p) => p.id === state.travel_shield?.project_id && tripGroup(p) === 1)
    ?? trips.find((p) => tripGroup(p) === 1) ?? trips.find((p) => tripGroup(p) !== 3);
  const trip = trips.find((p) => p.id === pid && (p.id === pickedTrip || tripGroup(p) !== 3 || !currentTrip))
    ?? currentTrip ?? trips[0];
  const hub = hubSnapshot?.project_id === trip?.id ? hubSnapshot : null;
  const tripItems = trip ? state.trip_items.filter((i) => i.project_id === trip.id) : [];
  const routeItems = tripItems.filter((i) => !i.packing_category && i.kind !== "checklist" && (activeTrack === "all" || !i.travelers?.length || i.travelers.includes(activeTrack)));
  const routeKey = JSON.stringify([uid, trip?.id, activeTrack, trip?.name, trip?.destination, trip?.timezone, routeItems.map((i) =>
    [i.id, i.kind, i.day, i.end_day, i.title, i.meta, i.address, i.badge, i.start, i.end, i.origin_code, i.dest_code])]);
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
  const itemConflict = !!editingItem && (!latestItem || (!!editingItem.version && editingItem.version !== latestItem.version));
  const tripConflict = !!editingTrip && (!!editingTrip.version && editingTrip.version !== trip?.version);
  async function clearEdit(edit: Unsynced) {
    await keepEdit(uid, editKey(edit), null).catch(() => undefined);
    setEditRevision(n => n + 1);
  }
  async function patch(path: string, body: object, edit: Unsynced) {
    try {
      await api(path, "PATCH", { ...body, base_version: edit.version });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        toast(t("tripVersionConflict"));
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
    return true;
  }
  const canWrite = trip ? trip.role !== "viewer" : false;
  const roster: TripTraveler[] = trip
    ? (trip.travelers && trip.travelers.length > 0
      ? trip.travelers
      : trip.members.map((m) => ({ username: m.username.toLowerCase(), display_name: m.display_name, role: m.role })))
    : [];
  const myUsername = state.user.username.toLowerCase();
  const expenseOptions = useExpenseOptions(roster.length > 1);
  const shield = trip && !isClosedTrip(trip) && state.travel_shield?.project_id === trip.id ? state.travel_shield : null;
  const journey = trip && tripPhase(trip, items, myUsername, state.timezones.home.tz, now, shield);
  const showRadar = subTab === "overview" && (journey?.phase !== "ended" || radarOverride === trip?.id);
  const radar = radarData?.id === trip?.id ? radarData?.data : null;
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
  }, [phoneDock, desktopDock, activeTrack, roster.length]);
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
    setPreviewDoc(null);
    setManageOpen(false);
    setSharingPanel(null);
    setExpenseShareOpen(false);
    setExpenseDetail(null);
    expenseOptions.reset();
    setExpenseDate(state.today);
    setExpenseFilter("all");
    pendingExpense.current = null;
    setRadarOverride(null);
    setExpPayer("");
    setExpBeneficiaries([]);
    setExpTitle("");
    setExpAmt("");
  }, [uid, trip?.id]);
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
    setActiveTrack((track) => !item.travelers?.length || item.travelers.includes(track) ? track : "all");
    setMapDay(item.day);
    setMapScope("local");
    setActiveLegSeq(null);
    setDriverSelection(null);
    setSubTab("map");
    setFocusAddressId(null);
  }, [focusAddressId, state.trip_items, setPid, setMapDay, setMapScope, setSubTab]);
  useEffect(() => {
    if (activeTrack !== "all" && !roster.some((tv) => tv.username === activeTrack)) {
      setActiveTrack("all");
    }
  }, [trip?.id, roster.length, activeTrack]);

  const [focusItemId, setFocusItemId] = useState<number | null>(null);
  useEffect(() => {
    const focusTrip = () => {
      try {
        const id = Number(sessionStorage.getItem("orbit.focus_trip_id"));
        if (!id) return;
        const target = Number(sessionStorage.getItem("orbit.focus_trip_item_id"));
        sessionStorage.removeItem("orbit.focus_trip_id");
        sessionStorage.removeItem("orbit.focus_trip_item_id");
        if (!trips.some((p) => p.id === id)) return;
        setPid(id);
        setSubTab("overview");
        if (state.trip_items.some((item) => item.id === target && item.project_id === id)) {
          setActiveTrack("all");
          setPackingFilter("all");
          setFocusItemId(target);
        }
      } catch { /* storage may be disabled */ }
    };
    focusTrip();
    window.addEventListener("orbit:focus-trip", focusTrip);
    return () => window.removeEventListener("orbit:focus-trip", focusTrip);
  }, [state.projects, state.trip_items, setPid, setSubTab]);
  useEffect(() => {
    if (!focusItemId || !trip || subTab !== "overview") return;
    const target = document.querySelector(`[data-trip-item-id="${focusItemId}"]`);
    if (!target?.getClientRects().length && historyFor !== trip.id) {
      setHistoryFor(trip.id);
      return;
    }
    target?.scrollIntoView({ behavior: "smooth", block: "center" });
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
        setActiveTrack("all");
        setSubTab("overview");
      }
    };
    const initial = window.setTimeout(consumeReminder, 0);
    window.addEventListener("orbit:trip-reminder", consumeReminder);
    return () => { window.clearTimeout(initial); window.removeEventListener("orbit:trip-reminder", consumeReminder); };
  }, [uid, state.projects]);

  const canShare = trip?.role === "owner";
  const agentBy = Object.fromEntries(state.agents.map((a) => [a.slug, a]));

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
    if (!trip) return;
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
    }
  }, [uid, trip?.id]);

  useEffect(() => {
    void refreshHub();
    return () => { hubRequest.current++; };
  }, [refreshHub, state.revision]);

  useEffect(() => {
    const onHubEvt = () => { void refreshHub(); };
    window.addEventListener("orbit:trip-hub-refresh", onHubEvt);
    return () => window.removeEventListener("orbit:trip-hub-refresh", onHubEvt);
  }, [refreshHub]);

  useEffect(() => {
    setRadarData(null);
    setRadarFailed(false);
    if (!trip || !showRadar) return;
    let alive = true;
    api<RadarData>(`/api/trips/${trip.id}/radar`).then((next) => { if (alive) setRadarData({ id: trip.id, data: next }); }).catch(() => { if (alive) setRadarFailed(true); });
    return () => { alive = false; };
  }, [trip?.id, state.today, uid, state.revision, showRadar]);

  useEffect(() => {
    if (!trip) return;
    let alive = true;
    const qs = new URLSearchParams({ location_schema: "2" });
    if (activeTrack !== "all") qs.set("traveler", activeTrack);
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
    if (!body.name) return;
    const made = await run(() => api<{ id: number }>("/api/projects", "POST", body));
    if (made) setPid(made.id);
    setCreating(false);
  }

  function clearImportFile() {
    importRequest.current++;
    setUploadProgress(null);
    setImportError("");
    incomingId.current = null;
    inboxId.current = undefined;
    setUpload(null);
    setParsing(false);
    setImportVisibility(null);
    setDrafts([]);
    setParsedVaultDocId("");
    setParseEngine(null);
  }

  function resetImportModal() {
    clearImportFile();
    setImporting(null);
    setRawText("");
  }

  useEffect(() => {
    const receive = () => {
      const review = takeBookingReview(uid);
      if (!review) return;
      clearImportFile();
      setPid(review.tripId);
      setActiveTrack("all");
      setRawText(review.text);
      setUpload(review.upload);
      setImportVisibility(review.visibility);
      setImporting(review.tripId);
      incomingId.current = review.upload.id;
      inboxId.current = review.draftId;
    };
    receive();
    window.addEventListener("orbit:booking-review", receive);
    return () => { window.removeEventListener("orbit:booking-review", receive); };
  }, [uid]);
  useEffect(() => {
    if (!importing || !trip) return;
    if (trip.id !== importing || !canWrite) {
      if (!incomingId.current || !canWrite) resetImportModal();
      return;
    }
    if (upload && incomingId.current === upload.id) {
      incomingId.current = null;
      void runParse();
    }
  }, [importing, trip?.id, canWrite, upload]);
  useEffect(() => () => { importRequest.current++; }, [uid, trip?.id]);

  function tzOptions(currentTz?: string) {
    const base = state.timezones.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz}` }));
    if (currentTz && !base.some((o) => o.value === currentTz)) {
      base.push({ value: currentTz, label: currentTz });
    }
    return base;
  }

  function updateDraft(idx: number, patch: Partial<BookingDraft>) {
    setDrafts((prev) => prev.map((d, i) => (i === idx ? { ...d, ...patch } : d)));
  }

  function removeDraft(idx: number) {
    setDrafts((prev) => prev.filter((_, i) => i !== idx));
  }

  async function runParse(sampleText?: string) {
    if (!trip || !canWrite || trip.id !== importing || parsing || committing) return;
    const textVal = (sampleText ?? rawText).trim();
    if (!textVal && !upload) return;
    const request = ++importRequest.current;
    setParsing(true);
    setImportError("");
    setDrafts([]);
    setParseEngine(null);
    try {
      let docId = parsedVaultDocId;
      if (upload && !docId) {
        const saved = await uploadTripDocument(upload, uid, trip.id, bookingVisibility, (n) => {
          if (request === importRequest.current) setUploadProgress(n);
        });
        if (request !== importRequest.current) return;
        docId = saved.id;
        setParsedVaultDocId(docId);
        setUploadProgress(null);
        void refreshHub();
      }
      const res = await api<BookingParseResponse>(`/api/trips/${trip.id}/ingest/parse`, "POST", {
        text: textVal, vault_doc_id: docId,
      });
      if (request !== importRequest.current) return;
      const rawList = Array.isArray(res.drafts) && res.drafts.length > 0 ? res.drafts : (res.draft ? [res.draft] : []);
      const list = rawList.map((d) => ({
        ...d,
        date: d.date || calendarDay(trip.start_date, d.day_index),
        end_day: d.kind === "stay" ? (d.end_day || 0) : 0,
        travelers: d.travelers ?? (
          d.kind === "transit"
            ? (activeTrack !== "all" ? [activeTrack] : (roster.length >= 2 ? [myUsername] : []))
            : []
        ),
      }));
      setDrafts(list);
      setParseEngine(res.engine ?? null);
      if (!list.length) setImportError("engineImageHint");
    } catch (error) {
      if (request === importRequest.current) setImportError(uploadFailureReason(error));
    } finally {
      if (request === importRequest.current) {
        setParsing(false);
        setUploadProgress(null);
      }
    }
  }

  async function commitDrafts() {
    if (!trip || drafts.length === 0 || parsing || committing || trip.id !== importing) return;
    setCommitting(true);
    try {
      const count = drafts.length;
      const known = new Set(tripItems.map(i => i.id));
      let reused = 0;
      const ok = await run(async () => {
        for (const d of drafts) {
          const result = await api<{ id: number }>(`/api/trips/${trip.id}/ingest/commit`, "POST", {
            kind: d.kind,
            day_index: Math.max(1, Math.min(60, d.day_index || 1)),
            date: d.date || undefined,
            end_day: d.kind === "stay" ? Math.max(0, Math.min(60, d.end_day || 0)) : 0,
            badge: d.badge,
            title_zh: d.title_zh, title_en: d.title_en || d.title_zh,
            start_time: d.start_time, end_time: d.end_time,
            origin_tz: d.kind === "transit" ? d.origin_tz : "",
            dest_tz: d.dest_tz || trip.timezone,
            day_offset: d.kind === "transit" ? Math.max(0, Math.min(3, d.day_offset || 0)) : 0,
            meta_zh: d.meta_zh, meta_en: d.meta_en || d.meta_zh,
            address: d.kind !== "transit" ? d.address?.trim() || undefined : undefined,
            vault_doc_id: parsedVaultDocId,
            travelers: d.travelers ?? [],
          });
          if (known.has(result.id)) reused++;
          known.add(result.id);
          setDrafts(current => current.slice(1));
        }
        return true;
      });
      if (ok) {
        if (inboxId.current) await removeLocalDraft(uid, inboxId.current).catch(() => undefined);
        toast(reused === count ? t("tripLegReused") : count > 1 ? t("bookingsAddedCount", { n: count - reused }) : t("bookingAdded"));
        resetImportModal();
      }
    } finally {
      setCommitting(false);
    }
  }

  function onFile(file: File | undefined) {
    if (!file || parsing || committing) return;
    const invalid = tripVaultFileFailure(file);
    if (invalid) { toast(t(invalid.reason)); return; }
    clearImportFile();
    setUpload(bookingFile(file));
  }

  function onPasteBooking(e: ClipboardEvent<HTMLTextAreaElement>) {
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
    if (!expenseToDelete) return;
    setDeletingExpense(true);
    try {
      const result = await run(() => api(`/api/trips/${expenseToDelete.project_id}/expenses/${expenseToDelete.id}`, "DELETE"));
      if (result) setExpenseToDelete(null);
    } finally {
      setDeletingExpense(false);
    }
  }

  function startEditItem(item: TripItem) {
    setEditingItem({
      id: item.id, version: item.version,
      kind: item.kind,
      day: item.day || 1,
      date: item.date,
      end_day: item.end_day || 0,
      badge: item.badge || "",
      title: b(item.title),
      start: item.start || "",
      end: item.end || "",
      origin_tz: item.origin_tz || state.timezones.home.tz,
      dest_tz: item.dest_tz || (trip?.timezone ?? "Asia/Tokyo"),
      day_offset: item.day_offset || 0,
      meta: b(item.meta),
      address: item.address || "",
      initialAddress: item.address || "",
      travelers: item.travelers ?? [],
    });
  }

  async function saveEditItem() {
    if (itemConflict || !editingItem || !editingItem.title.trim()) return;
    setSavingItem(true);
    try {
      const payload: Record<string, unknown> = {
        day_index: Math.max(1, Math.min(60, editingItem.day || 1)),
        date: editingItem.kind === "transit" ? editingItem.date || undefined : undefined,
        end_day: editingItem.kind === "stay" ? Math.max(0, Math.min(60, editingItem.end_day || 0)) : 0,
        badge: editingItem.badge.trim(),
        title: editingItem.title.trim(),
        start_time: editingItem.start.trim(),
        end_time: editingItem.end.trim(),
        meta: editingItem.meta.trim(),
        travelers: editingItem.travelers,
      };
      if (editingItem.kind === "transit") {
        payload.origin_tz = editingItem.origin_tz;
        payload.dest_tz = editingItem.dest_tz;
        payload.day_offset = Math.max(0, Math.min(3, editingItem.day_offset || 0));
      }
      const addressChanged = editingItem.address.trim() !== editingItem.initialAddress;
      if (addressChanged) payload.address = editingItem.address.trim();
      const ok = await patch(`/api/trips/items/${editingItem.id}`, payload, editingItem);
      if (ok) {
        setEditingItem(null);
        toast(addressChanged && editingItem.address.trim()
          ? t("mapAddressSaved", { address: editingItem.address.trim() }) : t("bookingUpdated"));
      }
    } finally {
      setSavingItem(false);
    }
  }

  async function addCompanionTrack(nameRaw: string, handleRaw = "", isPlatformFriend = false) {
    if (!trip || !nameRaw.trim() || addingCompanion) return;
    setAddingCompanion(true);
    try {
      if (isPlatformFriend && trip.role === "owner") {
        const uname = handleRaw.replace(/^@/, "").trim().toLowerCase();
        const ok = await run(() => api(`/api/projects/${trip.id}/members`, "POST", { username: uname, role: "editor" }));
        if (ok) {
          setCompanionModalOpen(false);
          setCompanionName("");
          setActiveTrack(uname);
          toast(t("tripCompanionAddedToast", { name: nameRaw.trim() }));
        }
        return;
      }
      const cleaned = nameRaw.trim();
      const res = await run(() => api<{ companion: TripTraveler }>(`/api/trips/${trip.id}/companions`, "POST", {
        display_name: cleaned.replace(/^@/, ""),
        handle: handleRaw || (cleaned.startsWith("@") ? cleaned : ""),
      }));
      if (res?.companion) {
        setCompanionModalOpen(false);
        setCompanionName("");
        setActiveTrack(res.companion.username);
        toast(t("tripCompanionAddedToast", { name: res.companion.display_name }));
      }
    } finally {
      setAddingCompanion(false);
    }
  }

  async function confirmDeleteItem() {
    if (!itemToDelete) return;
    setDeletingItem(true);
    try {
      const ok = await run(() => api(`/api/trips/items/${itemToDelete.id}`, "DELETE"));
      if (ok) {
        setItemToDelete(null);
        toast(t("bookingDeleted"));
      }
    } finally {
      setDeletingItem(false);
    }
  }

  async function deleteChecklistItem(id: number) {
    const ok = await run(() => api(`/api/trips/items/${id}`, "DELETE"));
    if (ok) toast(t("bookingDeleted"));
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
        setPid(null);
        toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: ok.trash_id });
      }
    } finally {
      setDeletingTrip(false);
    }
  }

  const modal = creating && (
    <Modal title={t("newTrip")} closeLabel={t("close")} onClose={() => setCreating(false)}>
      <form className="stack" onSubmit={(e) => { e.preventDefault(); void create(e.currentTarget); }}>
        <input name="name" placeholder={t("tripName")} required maxLength={60} autoFocus />
        <input name="destination" placeholder={t("destination")} maxLength={60} />
        <div className="field"><span>{t("destTz")}</span><Select name="timezone" ariaLabel={t("destTz")} defaultValue="Asia/Tokyo" options={state.timezones.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz} · ${c.offset}` }))} /></div>
        <div className="grid-2"><label className="field">{t("start")}<input name="start" type="date" /></label><label className="field">{t("end")}<input name="end" type="date" /></label></div>
        <div className="row-gap end"><button type="button" className="btn" onClick={() => setCreating(false)}>{t("cancel")}</button><button className="btn primary">{t("create")}</button></div>
      </form>
    </Modal>
  );

  const parseReasonText = parseEngine?.reason
    ? t(`chatReason_${parseEngine.reason}`)
    : (parseEngine ? b(parseEngine.label) : "");

  const importModal = trip && canWrite && importing === trip.id && (
    <Modal title={t("importBooking")} closeLabel={t("close")} onClose={() => { if (!committing) resetImportModal(); }}>
      <div className="stack">
        <strong className="trip-import-destination">{t("pwaTargetTrip")} · {b(trip.name)}</strong>
        <p className="muted small">{trip.visibility === "shared" ? [t("tripTargetPeople"), ...trip.members.map(m => m.display_name || m.username), t("tripPrivateFileHint")].join(" · ") : t("tripOnlyPrivate")}</p>
        <p className="muted small">{t("tripImportHint")}</p>
        {!upload && !parsing && !drafts.length && <div className="chips">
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
          placeholder={t("pasteOrder")}
        />
        {upload && (
          <div className="import-shot-bar">
            {isTripPdf(upload.file) || !shotUrl ? (
              <span className="chat-pdf-ic"><FileText size={18} strokeWidth={1.75} /></span>
            ) : (
              <img src={shotUrl} alt={shotName || t("uploadShot")} className="import-shot-thumb" />
            )}
            <div className="import-shot-meta">
              <strong>{shotName || t("uploadShot")}</strong>
              <span className="muted small">{Math.max(1, Math.round(upload.file.size / 1024))} KB</span>
            </div>
            <button
              type="button"
              className="icon-btn sm"
              onClick={clearImportFile} disabled={parsing || committing}
              aria-label={t("clearShot")}
              title={t("clearShot")}
            >
              <X size={14} strokeWidth={1.7} />
            </button>
          </div>
        )}
        {upload && (
          <TripVisibilityChoice label={t("tripFileVisibility")} value={bookingVisibility}
            disabled={parsing || committing || !!parsedVaultDocId} onChange={(value) => {
              setImportVisibility(value);
              setUpload(bookingFile(upload.file));
            }} />
        )}
        <div className="row-gap wrap">
          <label className="btn sm upload-btn">
            <PaperclipIcon size={14} /> {t("importPdfOrImage")}
            <input type="file" accept={TRIP_FILE_ACCEPT} disabled={parsing || committing} onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
          <div className="grow" />
          <button type="button" className="btn primary sm" disabled={committing || parsing || (!rawText.trim() && !upload)} onClick={() => void runParse()}>
            {parsing ? (uploadProgress !== null && uploadProgress < 100 ? t("tripUploadLabel", { n: uploadProgress }) : t("parsingBooking")) : importError ? t("tripRetry") : t(upload && !parsedVaultDocId ? "tripSaveAndParseFile" : "parseBtn")}
          </button>
        </div>
        {importError && <p role="alert" className="notice warn small">{t(importError)} {parsedVaultDocId && t("tripSavedFile")}</p>}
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
                    ? t("engineFallbackImageWarn", { reason: parseReasonText })
                    : t("engineFallbackParsed", { reason: parseReasonText })}
                </span>
              </div>
            ) : drafts[0]?.engine === "image-fallback" ? (
              <p className="notice warn small">{t("engineImageHint")}</p>
            ) : null}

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
                          travelers: nextKind === "transit" && activeTrack !== "all" ? [activeTrack] : (nextKind === "stay" ? [] : item.travelers),
                        });
                      }} options={[
                        { value: "transit", label: t("kindTransit") },
                        { value: "stay", label: t("kindStay") },
                        { value: "activity", label: t("kindActivity") },
                      ]} />
                    </div>
                    <label className="field">{t("bookingCode")}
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
                  <div className="grid-2">
                    <label className="field">{t("start")}<input type="time" value={item.start_time} onChange={(e) => updateDraft(idx, { start_time: e.target.value })} /></label>
                    <label className="field">{t("end")}<input type="time" value={item.end_time} onChange={(e) => updateDraft(idx, { end_time: e.target.value })} /></label>
                  </div>
                  {item.kind === "transit" && (
                    <div className="grid-2">
                      <div className="field"><span>{t("originTz")}</span>
                        <Select ariaLabel={t("originTz")} value={item.origin_tz || "Asia/Shanghai"} onChange={(v) => updateDraft(idx, { origin_tz: v })} options={tzOptions(item.origin_tz)} />
                      </div>
                      <div className="field"><span>{t("destTz")}</span>
                        <Select ariaLabel={t("destTz")} value={item.dest_tz || trip.timezone} onChange={(v) => updateDraft(idx, { dest_tz: v })} options={tzOptions(item.dest_tz || trip.timezone)} />
                      </div>
                    </div>
                  )}
                  <div className="grid-2">
                    {item.kind === "transit" && (trip.start_date || item.date) ? (
                      <label className="field">{t("tripLocalDepartureDate")}<input type="date" required value={item.date || ""} onChange={(e) => updateDraft(idx, { date: e.target.value, day_index: dayIndexForDate(trip.start_date, e.target.value, item.day_index) })} /></label>
                    ) : (
                      <label className="field">{t("dayIndexLabel")}<input type="number" min={1} max={60} value={item.day_index} onChange={(e) => {
                        const day = Number(e.target.value) || 1;
                        updateDraft(idx, { day_index: day, date: calendarDay(trip.start_date, day) });
                      }} /></label>
                    )}
                    {item.kind === "transit" ? (
                      <label className="field">{t("dayOffsetLabel")}<input type="number" min={0} max={3} value={item.day_offset} onChange={(e) => updateDraft(idx, { day_offset: Math.max(0, Math.min(3, Number(e.target.value) || 0)) })} /></label>
                    ) : item.kind === "stay" ? (
                      <label className="field">{t("tripStayCheckoutDayLabel")}<input type="number" min={0} max={60} value={item.end_day ?? 0} onChange={(e) => updateDraft(idx, { end_day: Math.max(0, Math.min(60, Number(e.target.value) || 0)) })} /></label>
                    ) : (
                      <label className="field">{t("bookingMeta")}<input value={locale === "en" ? item.meta_en : item.meta_zh} onChange={(e) => updateDraft(idx, { meta_zh: e.target.value, meta_en: e.target.value })} /></label>
                    )}
                  </div>
                  {(item.kind === "transit" || item.kind === "stay") && (
                    <label className="field">{t("bookingMeta")}<input value={locale === "en" ? item.meta_en : item.meta_zh} onChange={(e) => updateDraft(idx, { meta_zh: e.target.value, meta_en: e.target.value })} /></label>
                  )}
                </div>
              ))}
            </div>

            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => { setDrafts([]); setParseEngine(null); }}>{t("cancel")}</button>
              <button type="button" className="btn primary" disabled={committing || drafts.some((draft) => draft.kind === "transit" && !!trip.start_date && !draft.date)} onClick={() => void commitDrafts()}>
                {committing
                  ? t("committingBooking")
                  : (drafts.length > 1 ? t("commitBookingsCount", { n: drafts.length }) : t("commitBooking"))}
              </button>
            </div>
          </div>
        )}
      </div>
    </Modal>
  );

  if (!trip) return <div className="stack-lg"><Empty>{t("noTrips")}</Empty><div className="row-gap wrap"><button type="button" className="btn primary" onClick={() => setCreating(true)}><PlusIcon size={16} /> {t("newTrip")}</button></div>{modal}</div>;

  const matchesTrack = (it: { travelers?: string[] }, track = activeTrack) =>
    track === "all" || !it.travelers || it.travelers.length === 0 || it.travelers.includes(track);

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
  const dayDate = (n: number) => calendarDay(trip.start_date, n);
  const groupEnded = tripGroup(trip) === 3;
  const tripZone = trip.timezone || state.timezones.home.tz;
  const tripToday = todayAt(tripZone);
  const { past, remainingDays } = tripHistory(visibleItems, tripZone, now, groupEnded);
  const hasHistory = groupEnded || past.size > 0 || days.some((day) => !remainingDays.has(day));
  const expanded = hasHistory && historyFor === trip.id;
  const inOverview = (item: TripItem) => expanded || !past.has(item.id);
  const shownDays = expanded ? days : days.filter((day) => remainingDays.has(day));
  const shownTransit = transit.filter(inOverview);
  const shownStays = stays.filter(inOverview);
  const firstDepartures = new Map<string, string>();
  const flightDocuments = new Set(hub?.documents.filter((doc) => doc.doc_kind === "flight").flatMap(linkedTripItemIds));
  for (const segment of transit) {
    if (!segment.date || !segment.travelers?.length) continue;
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
  const personalDates = journey.start !== trip.start_date || journey.end !== trip.end_date;
  const ended = journey.phase === "ended";
  const onRoad = journey.traveling;
  const showTracks = (roster.length >= 2 || canWrite) && ["overview", "vault", "map"].includes(subTab);

  async function addItem(form: HTMLFormElement, kind: "activity" | "checklist", day: number) {
    const d = new FormData(form);
    const title = String(d.get("title") ?? "").trim();
    if (!title) return;
    const effectiveScope = packingFilter === "personal" ? "personal" : (packingFilter === "shared" ? "shared" : newPackingScope);
    await run(() => api(`/api/trips/${trip.id}/items`, "POST", {
      kind,
      title,
      day_index: day,
      start_time: String(d.get("time") ?? ""),
      packing_scope: kind === "checklist" ? effectiveScope : "personal",
      travelers: kind === "activity" && activeTrack !== "all" ? [activeTrack] : [],
    }));
    form.reset();
  }

  function pickTrack(track: string) {
    setHistoryFor(null);
    setActiveTrack(track);
  }
  function selectSection(section: typeof subTab) {
    setSubTab(section);
    if (phoneDock || desktopDock) requestAnimationFrame(() => {
      sectionAnchor.current?.nextElementSibling?.scrollIntoView({ block: "start", behavior: "instant" });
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
              data-on={activeTrack === "all"}
              aria-pressed={activeTrack === "all"}
              onClick={() => pickTrack("all")}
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
      {activeTrack !== "all" && (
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
        <button type="button" className="trip-phone-track" aria-pressed={activeTrack === "all"}
          onClick={() => pickTrack("all")}>
          <Users size={14} aria-hidden="true" /><span>{t("tripTrackAll")}</span><small>{nonChecklistAll.length}</small>
        </button>
        {roster.map((tv) => {
          const label = tv.username === myUsername ? t("tripTrackOnlyMe", { name: tv.display_name }) : t("tripTrackOnlyOne", { name: tv.display_name });
          const cnt = nonChecklistAll.filter((it) => matchesTrack(it, tv.username)).length;
          return <button key={tv.username} type="button" className="trip-phone-track" aria-label={`${label} · ${cnt}`}
            title={label} aria-pressed={activeTrack === tv.username} onClick={() => pickTrack(tv.username)}>
            <span>{tv.username === myUsername ? `${t("tripTrackMeShort")} · ${tv.display_name}` : tv.display_name}</span><small>{cnt}</small>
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

  return (
    <div className="stack-lg trips-stage" data-subtab={subTab}>
      <section className="toolbar wrap trip-toolbar" data-compact={trips.length <= 2 && trips.every((entry) => entry.id === trip.id || tripGroup(entry) !== 3)}>
        <EntityPicker label={t("navTrips")} activeId={trip.id} onPick={setPid} maxVisible={6}
          beforeMore={<button type="button" className="btn sm" onClick={() => setCreating(true)}><PlusIcon size={14} /> {t("newTrip")}</button>}
          items={trips.map((entry) => ({
            id: entry.id,
            name: b(entry.name),
            date: entry.start_date || (entry.created_at ? new Date(entry.created_at * 1000).toLocaleDateString("sv-SE") : ""),
            dateIsCreated: !entry.start_date && !!entry.created_at,
            detail: b(entry.destination),
            group: [t("tripGroupUpcoming"), t("tripGroupInProgress"), t("tripGroupUndated"), t("tripGroupEnded")][tripGroup(entry)],
            groupCollapsed: tripGroup(entry) === 3,
          }))} />
      </section>

      <TripUploadSummary visibleTrip={subTab === "vault" ? trip.id : null} />
      {canWrite && draftsFor?.scope === editScope && draftsFor.rows.map(edit => (
        <div key={editKey(edit)} className="notice warn row-gap wrap">
          <span className="grow">{t("tripDraftKept")} · {"kind" in edit ? edit.title : edit.name}</span>
          <button type="button" className="btn sm" onClick={() => "kind" in edit ? setEditingItem(edit) : setEditingTrip(edit)}>{t("tripDraftRestore")}</button>
          <button type="button" className="btn ghost sm" onClick={() => void clearEdit(edit)}>{t("privateInboxRemove")}</button>
        </div>
      ))}
      <section className="card pad trip-head trip-journey" data-phase={journey.phase}>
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
            {!!hub?.documents.length && <span className="small muted">{t("offlineTripVaultStatus", { cached: cachedCnt, total: hub.documents.length })}</span>}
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
            if (!matchesTrack(nextItem)) setActiveTrack("all");
            requestAnimationFrame(() => document.querySelector('[data-trip-item-id="' + nextItem.id + '"]')?.scrollIntoView({ block: "center" }));
          }}>
            <span className="small">{t("tripNextStop")} · {nextItem.date} {nextItem.start} {nextItem.origin_tz || nextItem.dest_tz || trip.timezone}</span>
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
              setActiveTrack("all");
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
              <span className="member-meta"><strong>{m.display_name}</strong><small className="tnum"><TzDot state={m.timezone.state} /> {tzCity(m.timezone, locale)} {m.timezone.local_time}</small></span></span>
          ))}
          {(trip.companions ?? []).map((c) => (
            <span key={`comp-${c.username}`} className="member">
              <Monogram name={c.display_name} size={30} />
              <span className="member-meta">
                <strong>{c.display_name}</strong>
                <small className="muted">{t("connBadgeExternal")}</small>
              </span>
            </span>
          ))}
        </div>
          {roster.length > 1 && (
            <div className="trip-departure-summary">
              <span>{t("tripFirstDeparture")}</span>
              {roster.filter((member) => activeTrack === "all" || activeTrack === member.username).map((member) => (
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
            {(() => {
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
                    } catch {
                      toast(t("actionFailed"));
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
        <div className="trip-desktop-nav" data-tracks-visible={showTracks}>
          <div className="trip-track-expand">{roster.length >= 2 ? trackStrip : canWrite && <button type="button" className="trip-desktop-solo-add" onClick={() => setCompanionModalOpen(true)}>
            <UserPlus size={16} aria-hidden="true" /> {t("tripTrackAddCompanionBtn")}
          </button>}</div>
          <div className="trip-desktop-sections">{sectionTabs}</div>
        </div>, desktopDock)}

      {!inlineNav && <div ref={sectionAnchor} className="trip-section-nav">
        {phoneDock ? createPortal(
          <div className="trip-phone-nav">
            {showTracks && (roster.length >= 2 ? trackStrip : <div className="trip-phone-tracks">
              <button type="button" className="trip-desktop-solo-add" onClick={() => setCompanionModalOpen(true)}>
                <UserPlus size={16} aria-hidden="true" /> {t("tripTrackAddCompanionBtn")}
              </button>
            </div>)}
            <div className="trip-phone-sections">{sectionTabs}</div>
          </div>, phoneDock) : null}
      </div>}

      {subTab === "vault" && (
        <TripVaultPanel
          key={`${uid}:${trip.id}`}
          loadFailed={hubFailedFor === trip.id}
          trip={trip}
          hub={hub}
          items={items}
          transitTraveler={activeTrack === "all" ? undefined : activeTrack}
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
        <TripTodosMemoPanel key={`todos:${trip.id}`}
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
        const activeKm = useTransit && routeMap.transit_km !== undefined ? routeMap.transit_km : routeMap.total_km;
        const activeBbox = (useTransit && routeMap.transit_bbox) ? routeMap.transit_bbox : routeMap.bbox;
        const visibleStops = activeStops.filter((st) => mapDay === 0 || st.day === mapDay);
        const visibleLegs = activeLegs.filter((lg) => mapDay === 0 || lg.day === mapDay);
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
              <h3>{t(useTransit ? "mapScopeTransit" : "mapScopeLocal")}</h3>
              <small className="muted tnum">
                {t("totalDist", { km: activeKm })}
                {visibleLegs.length > 0 ? ` · ${t("mapLegFocusHint")}` : ""}
              </small>
            </div>
            <div className="map-filter-groups">
              <div className="chips">
                <button type="button" className="chip pick" data-on={mapStyle === "real"} onClick={() => pickMapStyle("real")}>{t("mapStyleReal")}</button>
                <button type="button" className="chip pick" data-on={mapStyle === "amap"} onClick={() => pickMapStyle("amap")}>{t("mapStyleAmap")}</button>
                <button type="button" className="chip pick" data-on={mapStyle === "vector"} onClick={() => pickMapStyle("vector")}>{t("mapStyleVector")}</button>
                {hasDual && (
                  <>
                    <button type="button" className="chip pick" data-on={!useTransit} onClick={() => { setMapScope("local"); setActiveLegSeq(null); }}>{t("mapScopeLocal")}</button>
                    <button type="button" className="chip pick" data-on={useTransit} onClick={() => { setMapScope("transit"); setActiveLegSeq(null); }}>{t("mapScopeTransit")}</button>
                  </>
                )}
              </div>
              <div className="chips">
                <button type="button" className="chip pick" data-on={mapDay === 0} onClick={() => { setMapDay(0); setActiveLegSeq(null); }}>{t("allDays")}</button>
                {days.map((d) => <button type="button" key={d} className="chip pick" data-on={mapDay === d} onClick={() => { setMapDay(d); setActiveLegSeq(null); }}>{t("dayN", { n: d })}</button>)}
              </div>
            </div>
          </div>
          {!useTransit && routeMap.warnings.map((w, idx) => (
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
                    onClick={() => setActiveLegSeq(focused ? null : seq)}
                    onMouseEnter={() => setActiveLegSeq(seq)}
                    onMouseLeave={() => setActiveLegSeq((cur) => (cur === seq ? null : cur))}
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
                <div key={`${st.kind}-${st.id}`} className="list-row vault-row" data-route-stop-id={st.id} data-route-item-id={item?.id} data-located={located}>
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
        const payerOptions = roster.length
          ? roster.map((m) => ({ value: m.username, label: m.display_name }))
          : [{ value: state.user.username, label: state.user.display_name }];
        const payer = payerOptions.some((option) => option.value === expPayer) ? expPayer : state.user.username;
        const linked = state.ledgers?.find((l) => l.project_id === trip.id);
        const byId = new Map(linked?.entries.map(entry => [entry.id, entry]));
        const estimates = linked?.entries.filter(e => e.stage === "estimate" && matchesFilter(e, expenseFilter)) ?? [];
        const actual = (expSum?.items ?? []).filter(ex => matchesFilter(byId.get(ex.entry_id ?? -1), expenseFilter));
        const summary = expSum && <TripExpensePeople summary={expSum} roster={roster} t={t} />;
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
            {canWrite && (
              <section className="card pad stack">
                {linked && <ExpenseOptions options={expenseOptions} disabled={addingExpense} />}
                <form className="expense-form" onSubmit={async (e) => {
                  e.preventDefault();
                  const amt = Number(expAmt);
                  const title = expenseOptions.title(expTitle);
                  if (addingExpense || !title || !Number.isFinite(amt) || amt <= 0) return;
                  setAddingExpense(true);
                  try {
                    const body = { amount: amt, currency: expCur, category: expCat, title, beneficiaries:
                      expenseOptions.deferred ? [] : expBeneficiaries.length ? expBeneficiaries : roster.map(m => m.username) };
                    if (linked) {
                      const entry = { ...body, payer_key: payer, spent_date: expenseDate, ...expenseOptions.payload };
                      const fingerprint = JSON.stringify([linked.id, entry]);
                      if (pendingExpense.current?.fingerprint !== fingerprint) pendingExpense.current = { fingerprint, id: requestId() };
                      await api(`/api/ledgers/${linked.id}/entries`, "POST", { ...entry, request_id: pendingExpense.current.id });
                      if (pendingExpense.current?.fingerprint !== fingerprint) return;
                      pendingExpense.current = null;
                    } else {
                      await api(`/api/trips/${trip.id}/expenses`, "POST", { ...body, payer });
                    }
                    setExpTitle(""); setExpAmt(""); setExpBeneficiaries([]);
                    expenseOptions.reset();
                    setExpenseFilter("all");
                    toast(t(expenseOptions.estimate ? "expenseEstimateSaved" : "ledgerSavedToast"), { dismissOnAction: true });
                    await reload().catch(() => toast(t("entryReloadFailed")));
                  } catch (error) {
                    toast(t(error instanceof ApiError && error.status === 422 ? "entryInvalid" : "ledgerEntryUnconfirmed"));
                  } finally {
                    setAddingExpense(false);
                  }
                }}>
                  <input value={expTitle} onChange={(e) => setExpTitle(e.target.value)} placeholder={t("expenseTitlePh")} aria-label={t("expenseTitlePh")} maxLength={100} required={expenseOptions.stage === "posted"} disabled={addingExpense} />
                  <input type="number" inputMode="decimal" step="0.01" min="0.01" max="10000000" value={expAmt} onChange={(e) => setExpAmt(e.target.value)} placeholder="12000" aria-label={t("expenseAmount")} required disabled={addingExpense} />
                  <Select ariaLabel={t("expenseCurrency")} value={expCur} onChange={setExpCur} disabled={addingExpense} options={["JPY", "CNY", "USD", "EUR", "GBP", "HKD", "SGD"].map((c) => ({ value: c, label: c }))} />
                  <Select ariaLabel={t("expenseCategory")} value={expCat} onChange={setExpCat} disabled={addingExpense} options={[
                    { value: "dining", label: t("expCat_dining") },
                    { value: "transit", label: t("expCat_transit") },
                    { value: "stay", label: t("expCat_stay") },
                    { value: "tickets", label: t("expCat_tickets") },
                    { value: "shopping", label: t("expCat_shopping") },
                    { value: "other", label: t("expCat_other") },
                  ]} />
                  <Select ariaLabel={t("expensePayer")} value={payer} onChange={setExpPayer} disabled={addingExpense} options={payerOptions} />
                  <button className="btn primary" disabled={addingExpense || !expenseOptions.title(expTitle) || Number(expAmt) <= 0}>{expenseOptions.action("addExpense")}</button>
                </form>
                {linked && <div className="row-gap">
                  <DatePill value={expenseDate} onChange={setExpenseDate} ariaLabel={t("ledgerSpentDate")} placeholder={t("datePick")} locale={locale} />
                </div>}
                {roster.length > 1 && !expenseOptions.deferred && (
                  <details className="trip-expense-advanced">
                    <summary>{t("tripPayerSplit")} · {expBeneficiaries.length
                      ? roster.filter((m) => expBeneficiaries.includes(m.username)).map((m) => m.display_name).join(", ")
                      : t("expenseSplitAll")}</summary>
                    <div className="chips">
                      {roster.map((m) => {
                        const active = expBeneficiaries.includes(m.username);
                        return (
                          <button
                            key={m.username}
                            type="button"
                            className="chip pick"
                            data-on={active}
                            onClick={() => setExpBeneficiaries((cur) => active ? cur.filter((x) => x !== m.username) : [...cur, m.username])}
                          >
                            {m.display_name}
                          </button>
                        );
                      })}
                      {expBeneficiaries.length > 0 && (
                        <button type="button" className="btn ghost sm" onClick={() => setExpBeneficiaries([])}>{t("expenseSplitAll")}</button>
                      )}
                    </div>
                  </details>
                )}
              </section>
            )}
            {!ended && summary}
            <section className="card list">
              <div className="list-row trip-ledger-heading">
                <h3>{t("tripSpendingList")}</h3>
                <a className="btn sm" href={`/api/trips/${trip.id}/expenses.csv`}><Download size={14} strokeWidth={1.65} /> {t("exportExpenseCsv")}</a>
              </div>
              {linked && <EntryFilters book={linked} value={expenseFilter} onChange={setExpenseFilter} />}
              {!actual.length && !estimates.length && <Empty>{t("noExpenses")}</Empty>}
              {estimates.map(entry => (
                <div key={"estimate-" + entry.id} className="list-row trip-expense-row">
                  <span className="badge">{entry.payer_name}</span>
                  <div className="grow"><EntryLink title={b(entry.title)} onOpen={() => setExpenseDetail(entry.id)} />
                    <ExpenseStatus entry={entry} /></div>
                  <span className="tnum small muted">{entry.spent_date}</span>
                  <strong className="tnum">{t("expenseApprox")}{entry.currency} {entry.amount.toFixed(2)}</strong>
                </div>
              ))}
              {actual.map((ex) => (
                <div key={ex.id} className="list-row trip-expense-row">
                  <span className="badge">{ex.payer}</span>
                  <div className="grow">{ex.entry_id && linked && linked.id === ex.ledger_id
                    ? <EntryLink title={b(ex.title)} onOpen={() => setExpenseDetail(ex.entry_id)} />
                    : <strong>{b(ex.title)}</strong>}
                    {ex.entry_id && byId.has(ex.entry_id) && <ExpenseStatus entry={byId.get(ex.entry_id)!} />}</div>
                  <span className="tnum small muted">{ex.amount.toLocaleString()} {ex.currency}</span>
                  <strong className="tnum">¥{ex.amount_cny.toFixed(2)}</strong>
                  {canWrite && ex.can_delete && (
                    <button type="button" className="icon-btn" onClick={() => setExpenseToDelete(ex)} aria-label={t("deleteExpense")} title={t("deleteExpense")}>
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
            const visibleAlerts = radar.alerts.filter((al) => activeTrack === "all" || !al.travelers?.length || al.travelers.includes(activeTrack));
            if (visibleAlerts.length === 0) return null;
            return (
              <div className="radar-alerts">
                {visibleAlerts.map((al, aIdx) => {
                  const ag = agentBy[al.agent];
                  return (
                    <div key={`${al.kind}-${aIdx}`} className="radar-alert" data-sev={al.severity}>
                      {ag && <MascotAvatar url={ag.avatar_url} name={ag.name} size={28} ring={false} />}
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

      {subTab === "overview" && <TripWatch key={`watch:${uid}:${trip.id}`} trip={trip} items={tripItems} />}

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
          <div className="sec-hd"><h3>{t("flightsStays")}</h3></div>
          {shownTransit.map((i) => (
            <Transit
              key={i.id}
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
                        onClick={() => void deleteChecklistItem(c.id)}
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
                              onClick={() => void deleteChecklistItem(c.id)}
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
              <form className="list-row trip-packing-add-row" onSubmit={(e) => { e.preventDefault(); void addItem(e.currentTarget, "checklist", 0); }}>
                {roster.length >= 2 && packingFilter === "all" && (
                  <span className="trip-packing-scope-toggle" role="group" aria-label={t("checklist")}>
                    <button type="button" data-on={newPackingScope === "shared"} onClick={() => setNewPackingScope("shared")}>{t("packingAddAsShared")}</button>
                    <button type="button" data-on={newPackingScope === "personal"} onClick={() => setNewPackingScope("personal")}>{t("packingAddAsPersonal")}</button>
                  </span>
                )}
                <input name="title" className="plain" placeholder={t("addItem")} maxLength={120} aria-label={t("addItem")} />
                <button className="btn ghost sm"><PlusIcon size={14} /></button>
              </form>
            )}
          </div>
        </section>

        <section className="stack">
          <div className="sec-hd"><h3>{t("itinerary")}</h3><span className="muted">{t("destLocal", { tz: trip.timezone.split("/").pop() ?? "" })}</span></div>
          {shownDays.length === 0 && <Empty>{t(days.length ? "tripStopsPast" : "noStops")}</Empty>}
          {shownDays.map((n) => {
            const dayConvergences = (radar?.convergences ?? []).filter(
              (cv) => cv.day === n && (activeTrack === "all" || cv.travelers.includes(activeTrack)),
            );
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
                  const whenLabel = i.start && i.end && i.kind === "transit" ? `${i.start}–${i.end}` : (i.start || "—");
                  const note = i.location_note?.[locale] ?? b(i.meta);
                  return (
                  <li key={i.id} data-trip-item-id={i.id} data-kind={i.kind}>
                    <span className={`tnum when${whenLabel.includes("–") ? " when-range" : ""}`}>{whenLabel}</span>
                    <span className="day-row-main">
                      <span className="day-row-head">
                        {i.badge && <span className="badge tnum">{i.badge}</span>}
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
                <form className="form-row compact" onSubmit={(e) => { e.preventDefault(); void addItem(e.currentTarget, "activity", n); }}>
                  <input name="time" type="time" aria-label={t("start")} />
                  <input name="title" placeholder={t("addStop")} maxLength={120} aria-label={t("addStop")} />
                  <button className="btn ghost sm"><PlusIcon size={14} /></button>
                </form>
              )}
            </div>
            );
          })}
          <p className="muted small">{t("homeHint", { city: home })}</p>
          {canWrite && days.length === 0 && <button type="button" className="btn" onClick={() => toast(t("askRoamHint"))}>{t("askRoam")}</button>}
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
        <TripCoopShareModal
          trip={trip}
          coop={hub?.coop ?? null}
          t={t}
          locale={locale}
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
          <div className="row-gap wrap end">
            <button type="button" className="btn" onClick={() => setExpenseToDelete(null)} disabled={deletingExpense}>{t("cancel")}</button>
            <button type="button" className="btn trip-danger" disabled={deletingExpense} onClick={() => void deleteExpense()}>
              <Trash2 size={14} strokeWidth={1.65} /> {t("deleteExpense")}
            </button>
          </div>
        </Modal>
      )}
      {editingItem && (
        <Modal title={t("editBooking")} closeLabel={t("close")} onClose={() => { if (!savingItem) setEditingItem(null); }}>
          <form className="stack" onSubmit={(e) => { e.preventDefault(); void saveEditItem(); }}>
            {editingItem.kind === "transit" && <p className="small muted">{t("tripRecheck")}</p>}
            {itemConflict && <div className="notice warn stack" role="alert">
              <strong>{t("tripVersionConflict")}</strong>
              {latestItem && <>
                <p>{[latestItem.badge, b(latestItem.title), latestItem.date, latestItem.start, latestItem.end, latestItem.origin_tz, latestItem.dest_tz, latestItem.address, b(latestItem.meta), latestItem.travelers?.join("、")].filter(Boolean).join(" · ")}</p>
                <div className="row-gap wrap">
                  <button type="button" className="btn sm" onClick={() => startEditItem(latestItem)}>{t("tripCompareUseNew")}</button>
                  <button type="button" className="btn sm" onClick={() => setEditingItem({ ...editingItem, version: latestItem.version, initialAddress: latestItem.address || "" })}>{t("tripCompareKeepMine")}</button>
                </div>
              </>}
            </div>}
            <div className="grid-2">
              <label className="field">{t("bookingCode")}
                <input value={editingItem.badge} maxLength={24} onChange={(e) => setEditingItem({ ...editingItem, badge: e.target.value })} />
              </label>
              {editingItem.kind === "transit" && (trip.start_date || editingItem.date) ? (
                <label className="field">{t("tripLocalDepartureDate")}
                  <input type="date" required value={editingItem.date} onChange={(e) => setEditingItem({ ...editingItem, date: e.target.value, day: dayIndexForDate(trip.start_date, e.target.value, editingItem.day) })} />
                </label>
              ) : (
                <label className="field">{t("dayIndexLabel")}
                  <input type="number" min={1} max={60} value={editingItem.day} onChange={(e) => setEditingItem({ ...editingItem, day: Number(e.target.value) || 1 })} />
                </label>
              )}
            </div>
            <TravelerAssignPicker
              value={editingItem.travelers}
              roster={roster}
              onChange={(next) => setEditingItem({ ...editingItem, travelers: next })}
              label={t("tripTrackAssignLabel")}
              everyoneLabel={t("tripTrackEveryoneOpt")}
            />
            {editingItem.kind === "stay" && (
              <label className="field">{t("tripStayCheckoutDayLabel")}
                <input type="number" min={0} max={60} value={editingItem.end_day} onChange={(e) => setEditingItem({ ...editingItem, end_day: Math.max(0, Math.min(60, Number(e.target.value) || 0)) })} />
              </label>
            )}
            <label className="field">{t("bookingTitle")}
              <input value={editingItem.title} required maxLength={120} onChange={(e) => setEditingItem({ ...editingItem, title: e.target.value })} />
            </label>
            {(editingItem.kind === "stay" || editingItem.kind === "activity") && <label className="field">{t("mapAddress")}
              <input value={editingItem.address} maxLength={400} onChange={(e) => setEditingItem({ ...editingItem, address: e.target.value })} />
            </label>}
            <div className="grid-2">
              <label className="field">{t("start")}
                <input type="time" value={editingItem.start} onChange={(e) => setEditingItem({ ...editingItem, start: e.target.value })} />
              </label>
              <label className="field">{t("end")}
                <input type="time" value={editingItem.end} onChange={(e) => setEditingItem({ ...editingItem, end: e.target.value })} />
              </label>
            </div>
            {editingItem.kind === "transit" && (
              <>
                <div className="grid-2">
                  <div className="field"><span>{t("originTz")}</span>
                    <Select ariaLabel={t("originTz")} value={editingItem.origin_tz} onChange={(v) => setEditingItem({ ...editingItem, origin_tz: v })} options={state.timezones.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz}` }))} />
                  </div>
                  <div className="field"><span>{t("destTz")}</span>
                    <Select ariaLabel={t("destTz")} value={editingItem.dest_tz} onChange={(v) => setEditingItem({ ...editingItem, dest_tz: v })} options={state.timezones.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz}` }))} />
                  </div>
                </div>
                <label className="field">{t("dayOffsetLabel")}
                  <input type="number" min={0} max={3} value={editingItem.day_offset} onChange={(e) => setEditingItem({ ...editingItem, day_offset: Number(e.target.value) || 0 })} />
                </label>
              </>
            )}
            <label className="field">{t("bookingMeta")}
              <input value={editingItem.meta} maxLength={160} onChange={(e) => setEditingItem({ ...editingItem, meta: e.target.value })} />
            </label>
            <div className="row-gap wrap end">
              <button type="button" className="btn" onClick={() => setEditingItem(null)} disabled={savingItem}>{t("cancel")}</button>
              <button type="submit" className="btn primary" disabled={itemConflict || savingItem || !editingItem.title.trim()}>{t("saveChanges")}</button>
            </div>
          </form>
        </Modal>
      )}
      {itemToDelete && (
        <Modal title={t("deleteBooking")} closeLabel={t("close")} onClose={() => { if (!deletingItem) setItemToDelete(null); }}>
          <p className="trip-expense-confirm">
            {t("confirmDeleteBooking", { title: itemToDelete.badge ? `${itemToDelete.badge} · ${b(itemToDelete.title)}` : b(itemToDelete.title) })}
          </p>
          <div className="row-gap wrap end">
            <button type="button" className="btn" onClick={() => setItemToDelete(null)} disabled={deletingItem}>{t("cancel")}</button>
            <button type="button" className="btn trip-danger" disabled={deletingItem} onClick={() => void confirmDeleteItem()}>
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
      {companionModalOpen && (
        <Modal title={t("tripCompanionModalTitle")} closeLabel={t("close")} onClose={() => { if (!addingCompanion) setCompanionModalOpen(false); }}>
          <div className="stack">
            <p className="muted small">{t("tripCompanionModalHint")}</p>
            <form
              className="row-gap wrap"
              onSubmit={(e) => {
                e.preventDefault();
                void addCompanionTrack(companionName);
              }}
            >
              <input
                className="grow"
                value={companionName}
                onChange={(e) => setCompanionName(e.target.value)}
                placeholder={t("tripCompanionNamePh")}
                aria-label={t("tripCompanionNameLabel")}
                maxLength={48}
                autoFocus
                required
              />
              <button type="submit" className="btn primary" disabled={addingCompanion || !companionName.trim()}>
                <UserPlus size={14} strokeWidth={1.75} /> {t("tripCompanionAddSubmit")}
              </button>
            </form>
            {(() => {
              const rosterSet = new Set(roster.map((r) => r.username));
              const availFriends = (state.connections?.friends ?? []).filter((f) => !rosterSet.has(f.username.toLowerCase()));
              const availExt = (state.connections?.external_contacts ?? []).filter(
                (c) => !rosterSet.has((c.handle || c.display_name).replace(/^@/, "").toLowerCase()),
              );
              if (!availFriends.length && !availExt.length) return null;
              return (
                <div className="conn-quick-picker">
                  {availFriends.length > 0 && (
                    <>
                      <span className="conn-quick-picker-lbl">{t("tripCompanionQuickFriends")}</span>
                      <div className="conn-quick-chips">
                        {availFriends.map((f) => (
                          <button
                            key={f.friendship_id}
                            type="button"
                            className="conn-quick-chip"
                            disabled={addingCompanion}
                            onClick={() => void addCompanionTrack(f.alias || f.display_name, `@${f.username}`, trip.role === "owner")}
                          >
                            <PlusIcon size={12} />
                            <span>{f.alias || f.display_name}</span>
                            <small>@{f.username}</small>
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                  {availExt.length > 0 && (
                    <>
                      <span className="conn-quick-picker-lbl">{t("tripCompanionQuickExternal")}</span>
                      <div className="conn-quick-chips">
                        {availExt.map((c) => (
                          <button
                            key={c.id}
                            type="button"
                            className="conn-quick-chip is-external"
                            disabled={addingCompanion}
                            onClick={() => void addCompanionTrack(c.display_name, c.handle || "", false)}
                          >
                            <PlusIcon size={12} />
                            <span>{c.display_name}</span>
                            {c.handle && <small>{c.handle}</small>}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              );
            })()}
          </div>
        </Modal>
      )}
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
