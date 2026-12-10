import { useCallback, useEffect, useRef, useState, type ClipboardEvent } from "react";
import { AlertTriangle, Check, Download, FileText, GitBranch, GitMerge, HardDrive, PackageCheck, Pencil, Sparkles, Trash2, UserPlus, Users, X } from "lucide-react";
import { createPortal } from "react-dom";
import { useTripPhoneDock } from "../useTripPhoneDock";
import { api } from "../api";
import { useAgentPage, useApp } from "../ctx";
import { cacheFileUrl, cacheTripOfflinePack, canonicalFileCacheUrl, useOfflineVaultStats } from "../offlineVault";
import { fmtDuration, offsetLabel, tzCity, zonedInstant } from "../time";
import { itemStubs, linkedTripItemIds, tripDocumentsByItem } from "../tripDocuments";
import { buildExternalMapLinks, searchExternalMapLinks } from "../geo/worldLand";
import { RouteMapCanvas, type MapStyleMode } from "./RouteMapCanvas";
import type { BookingDraft, BookingParseResponse, ChatEngineMeta, DocumentVisibility, FlightOption, FlightSearchResult, RadarData, RouteMapData, RouteStop, TripDocument, TripExpenseItem, TripHubState, TripItem, TripLinkedDoc, TripTraveler, UnlocatedRouteStop } from "../types";
import { Empty, Modal, Seg, Select, Switch, TzDot } from "../ui";
import { useUiState } from "../uiCache";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { TrashButton } from "./TrashModal";
import { TripVisibilityChoice } from "./TripFileVisibility";
import { readFileAsDataUrl, TripCoopShareModal, TripDocPreviewModal, TripStubButtons, TripTodosMemoPanel, TripVaultPanel } from "./TripHubPanels";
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
          <small>{item.origin_tz.split("/").pop()?.replace("_", " ")}</small>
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
          <small>{item.dest_tz.split("/").pop()?.replace("_", " ")}</small>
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

const ALLOWED_BOOKING_IMAGE_MIMES = new Set(["image/png", "image/jpeg", "image/webp"]);

async function prepareBookingImage(file: File): Promise<string> {
  const rawDataUrl = await new Promise<string>((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => resolve("");
    reader.readAsDataURL(file);
  });
  if (!rawDataUrl) return "";
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("decode"));
      el.src = rawDataUrl;
    });
    const maxSide = 2048;
    const tooLarge = rawDataUrl.length > 1_800_000 || img.naturalWidth > maxSide || img.naturalHeight > maxSide;
    if (!tooLarge) return rawDataUrl;
    const scale = Math.min(1, maxSide / Math.max(img.naturalWidth || 1, img.naturalHeight || 1));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round((img.naturalWidth || 1) * scale));
    canvas.height = Math.max(1, Math.round((img.naturalHeight || 1) * scale));
    const ctx = canvas.getContext("2d");
    if (!ctx) return rawDataUrl;
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const compressed = canvas.toDataURL("image/jpeg", 0.88);
    return compressed.length < rawDataUrl.length ? compressed : rawDataUrl;
  } catch {
    return rawDataUrl;
  }
}

export function TripsView() {
  const { state, t, b, locale, run, reload, go, toast } = useApp();
  const uid = state.user.id;
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const trips = state.projects.filter((p) => p.domain === "trip");
  const [pid, setPid] = useUiState<number | null>(uid, "trips.pid", null);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);
  const importRequest = useRef(0);
  const [readingBooking, setReadingBooking] = useState(false);
  const [importVisibility, setImportVisibility] = useState<DocumentVisibility | null>(null);
  const bookingVisibility = importVisibility ?? state.user.trip_document_visibility ?? "private";
  const [rawText, setRawText] = useState("");
  const [shotName, setShotName] = useState("");
  const [shotData, setShotData] = useState("");
  const [drafts, setDrafts] = useState<BookingDraft[]>([]);
  const [parsedVaultDocId, setParsedVaultDocId] = useState<string>("");
  const [parseEngine, setParseEngine] = useState<ChatEngineMeta | null>(null);
  const [parsing, setParsing] = useState(false);
  const [committing, setCommitting] = useState(false);

  const [radar, setRadar] = useState<RadarData | null>(null);
  const [routeSnapshot, setRouteSnapshot] = useState<{ key: string; map: RouteMapData | null } | null>(null);
  const [routeAttempt, setRouteAttempt] = useState(0);
  const [hubSnapshot, setHub] = useState<TripHubState | null>(null);
  const [hubFailedFor, setHubFailedFor] = useState<number | null>(null);
  const hubRequest = useRef(0);
  const [coopOpen, setCoopOpen] = useState(false);
  const [previewDoc, setPreviewDoc] = useState<(TripDocument | TripLinkedDoc) | null>(null);
  const [subTab, setSubTab] = useUiState<"overview" | "vault" | "memo" | "map" | "ledger">(uid, "trips.subTab", "overview");
  const phoneDock = useTripPhoneDock();
  const [tracksOpen, setTracksOpen] = useState(false);
  const sectionAnchor = useRef<HTMLDivElement>(null);
  useEffect(() => { if (!phoneDock) setTracksOpen(false); }, [phoneDock]);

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
  const [receiptOpen, setReceiptOpen] = useState(false);
  const [receiptText, setReceiptText] = useState("");
  const [receiptParsing, setReceiptParsing] = useState(false);
  const [finderOpen, setFinderOpen] = useState(false);
  const [originQ, setOriginQ] = useState("KIX");
  const [destQ, setDestQ] = useState("PVG");
  const [flightDate, setFlightDate] = useState("");
  const [searching, setSearching] = useState(false);
  const [flightRes, setFlightRes] = useState<FlightSearchResult | null>(null);
  const [share, setShare] = useState<{ tripId: number; path: string } | null>(null);
  const [sharing, setSharing] = useState(false);
  const [packing, setPacking] = useState(false);
  const [expenseToDelete, setExpenseToDelete] = useState<TripExpenseItem | null>(null);
  const [deletingExpense, setDeletingExpense] = useState(false);
  const [editingItem, setEditingItem] = useState<{
    id: number; kind: TripItem["kind"]; day: number; date: string; end_day: number; badge: string; title: string;
    start: string; end: string; origin_tz: string; dest_tz: string; day_offset: number; meta: string;
    travelers: string[]; address: string; initialAddress: string;
  } | null>(null);
  const [savingItem, setSavingItem] = useState(false);
  const [itemToDelete, setItemToDelete] = useState<TripItem | null>(null);
  const [deletingItem, setDeletingItem] = useState(false);
  const [editingTrip, setEditingTrip] = useState<{
    id: number; name: string; destination: string; timezone: string; start_date: string; end_date: string;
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

  const trip = trips.find((p) => p.id === pid) ?? trips[0];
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
  const canWrite = trip ? trip.role !== "viewer" : false;
  const bookingsRef = useRef<HTMLElement>(null);
  useEffect(() => {
    const list = bookingsRef.current;
    const perch = document.querySelector<HTMLElement>(".companion-perch");
    if (!list || !perch || !canWrite || subTab !== "overview") return;
    const actions = list.querySelectorAll<HTMLElement>(".stay-actions");
    if (!actions.length) return;
    const touch = window.matchMedia("(pointer: coarse), (max-width: 767px)");
    let frame = 0;
    const update = () => {
      frame = 0;
      const anchor = perch.getBoundingClientRect();
      let bottom = anchor.bottom;
      if (touch.matches) {
        // The fixed anchor stays put. Only its children lift above an overlapping touch target.
        for (let i = actions.length - 1; i >= 0; i--) {
          const r = actions[i].getBoundingClientRect();
          if (r.right >= anchor.left - 6 && r.left <= anchor.right + 6 &&
              r.top < bottom + 6 && r.bottom > bottom - anchor.height - 6) {
            bottom = r.top - 6;
          }
        }
      }
      perch.style.setProperty("--stay-perch-offset", `${Math.round(bottom - anchor.bottom)}px`);
    };
    const schedule = () => { if (!frame) frame = requestAnimationFrame(update); };
    const resize = new ResizeObserver(schedule);
    resize.observe(list);
    resize.observe(perch);
    document.addEventListener("scroll", schedule, { capture: true, passive: true });
    window.addEventListener("resize", schedule);
    touch.addEventListener("change", schedule);
    update();
    return () => {
      cancelAnimationFrame(frame);
      resize.disconnect();
      document.removeEventListener("scroll", schedule, true);
      window.removeEventListener("resize", schedule);
      touch.removeEventListener("change", schedule);
      perch.style.removeProperty("--stay-perch-offset");
    };
  }, [canWrite, trip?.id, activeTrack, subTab, state.trip_items]);

  const roster: TripTraveler[] = trip
    ? (trip.travelers && trip.travelers.length > 0
      ? trip.travelers
      : trip.members.map((m) => ({ username: m.username.toLowerCase(), display_name: m.display_name, role: m.role })))
    : [];
  const myUsername = state.user.username.toLowerCase();
  const previewBelongsToTrip = previewDoc && (hub
    ? hub.documents.some((doc) => doc.id === previewDoc.id)
    : hubFailedFor !== trip?.id && items.some((item) => itemStubs(item).some((doc) => doc.id === previewDoc.id)));
  useAgentPage({
    project_id: trip?.id,
    tab: subTab,
    traveler: roster.find((member) => member.username === activeTrack)?.username,
    document_id: previewBelongsToTrip ? previewDoc.id : undefined,
  });

  useEffect(() => { setPreviewDoc(null); }, [uid, trip?.id]);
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

  useEffect(() => {
    try {
      const focusId = sessionStorage.getItem("orbit.focus_trip_id");
      if (focusId) {
        const numeric = Number(focusId);
        if (trips.some((p) => p.id === numeric)) setPid(numeric);
        sessionStorage.removeItem("orbit.focus_trip_id");
      }
      const focusItem = sessionStorage.getItem("orbit.focus_trip_item_id");
      if (focusItem) {
        sessionStorage.removeItem("orbit.focus_trip_item_id");
        window.setTimeout(() => {
          const el = document.querySelector(`[data-trip-item-id="${focusItem}"]`);
          el?.scrollIntoView({ behavior: "smooth", block: "center" });
        }, 120);
      }
    } catch { /* ignore */ }
  }, [trips.length]);
  const canShare = trip?.role === "owner";
  const agentBy = Object.fromEntries(state.agents.map((a) => [a.slug, a]));

  useEffect(() => {
    const onBack = (e: Event) => {
      if (finderOpen) {
        e.preventDefault();
        setFinderOpen(false);
      } else if (subTab !== "overview") {
        e.preventDefault();
        setSubTab("overview");
      }
    };
    window.addEventListener("orbit:navigate-back", onBack);
    return () => window.removeEventListener("orbit:navigate-back", onBack);
  }, [finderOpen, subTab]);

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
    if (!trip) return;
    let alive = true;
    setRadar(null);
    setFlightDate(trip.end_date || trip.start_date || state.today);
    api<RadarData>(`/api/trips/${trip.id}/radar`).then((next) => { if (alive) setRadar(next); }).catch(() => {});
    return () => { alive = false; };
  }, [trip?.id, state.today, uid, state.revision]);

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
    setReadingBooking(false);
    setParsing(false);
    setImportVisibility(null);
    setDrafts([]);
    setParsedVaultDocId("");
    setParseEngine(null);
    setShotName("");
    setShotData("");
  }

  function resetImportModal() {
    clearImportFile();
    setImporting(false);
    setRawText("");
  }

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
    if (!trip || readingBooking || parsing) return;
    const textVal = (sampleText ?? rawText).trim();
    if (!textVal && !shotData) return;
    const request = ++importRequest.current;
    setParsing(true);
    try {
      const res = await api<BookingParseResponse>(`/api/trips/${trip.id}/ingest/parse`, "POST", {
        text: textVal, filename: shotName, image_data_url: shotData, visibility: bookingVisibility,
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
      setParsedVaultDocId(res.vault_doc?.id ?? "");
      setParseEngine(res.engine ?? null);
      if (res.vault_doc) {
        if (res.vault_doc.file_url) void cacheFileUrl(res.vault_doc.file_url).catch(() => undefined);
        void refreshHub();
      }
    } catch {
      if (request === importRequest.current) toast(t("actionFailed"));
    } finally {
      if (request === importRequest.current) setParsing(false);
    }
  }

  async function commitDrafts() {
    if (!trip || drafts.length === 0) return;
    setCommitting(true);
    try {
      const count = drafts.length;
      const ok = await run(async () => {
        for (const d of drafts) {
          await api(`/api/trips/${trip.id}/ingest/commit`, "POST", {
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
        }
        return true;
      });
      if (ok) {
        toast(count > 1 ? t("bookingsAddedCount", { n: count }) : t("bookingAdded"));
        resetImportModal();
      }
    } finally {
      setCommitting(false);
    }
  }

  async function onFile(file: File | undefined) {
    if (!file) return;
    const isPdf = file.type === "application/pdf" || /\.pdf$/i.test(file.name);
    if (!isPdf && file.type && !ALLOWED_BOOKING_IMAGE_MIMES.has(file.type)) {
      toast(t("chatFileFormat"));
      return;
    }
    const name = file.name || (isPdf ? "booking-voucher.pdf" : "booking-screenshot.png");
    clearImportFile();
    const request = importRequest.current;
    setReadingBooking(true);
    const dataUrl = await (isPdf ? readFileAsDataUrl(file) : prepareBookingImage(file)).catch(() => "");
    if (request !== importRequest.current) return;
    setReadingBooking(false);
    if (!dataUrl) {
      toast(t("chatImageInvalid"));
      return;
    }
    setShotName(name);
    setShotData(dataUrl);
  }

  function onPasteBooking(e: ClipboardEvent<HTMLTextAreaElement>) {
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of Array.from(items)) {
      if (item.type.startsWith("image/")) {
        const file = item.getAsFile();
        if (file) {
          e.preventDefault();
          void onFile(file);
          return;
        }
      }
    }
  }

  async function runFlightSearch(o?: string, d?: string, dt?: string) {
    if (!trip) return;
    const orig = (o ?? originQ).trim();
    const dest = (d ?? destQ).trim();
    const dateVal = dt ?? flightDate;
    if (!orig || !dest) return;
    setOriginQ(orig);
    setDestQ(dest);
    if (dt !== undefined) setFlightDate(dt);
    setFinderOpen(true);
    setSearching(true);
    try {
      const res = await api<FlightSearchResult>(`/api/trips/${trip.id}/flights/search`, "POST", {
        origin: orig, destination: dest, date: dateVal,
      });
      setFlightRes(res);
    } catch {
      toast(t("actionFailed"));
    } finally {
      setSearching(false);
    }
  }

  async function addFlightOption(f: FlightOption) {
    if (!trip) return;
    const tripDays = trip.start_date && trip.end_date
      ? Math.max(1, Math.round((Date.parse(trip.end_date) - Date.parse(trip.start_date)) / 86400000) + 1)
      : 5;
    let dayIdx = tripDays;
    if (trip.start_date && flightRes?.date) {
      const diff = Math.round((Date.parse(flightRes.date) - Date.parse(trip.start_date)) / 86400000) + 1;
      if (diff >= 1 && diff <= 60) dayIdx = diff;
    }
    const ok = await run(() => api(`/api/trips/${trip.id}/ingest/commit`, "POST", {
      kind: "transit", day_index: dayIdx, date: flightRes?.date || undefined, badge: f.badge,
      title_zh: f.title_zh, title_en: f.title_en,
      start_time: f.start_time, end_time: f.end_time,
      origin_tz: f.origin_tz, dest_tz: f.dest_tz, day_offset: f.day_offset,
      meta_zh: f.meta_zh, meta_en: f.meta_en,
      travelers: activeTrack !== "all" ? [activeTrack] : undefined,
    }));
    if (ok) toast(t("bookingAdded"));
  }

  async function openShare() {
    if (!trip) return;
    setSharing(true);
    try {
      const { share_path } = await api<{ share_path: string }>(`/api/trips/${trip.id}/share`, "POST");
      setShare({ tripId: trip.id, path: share_path });
    } catch {
      toast(t("actionFailed"));
    } finally {
      setSharing(false);
    }
  }

  async function revokeShare() {
    if (!share) return;
    setSharing(true);
    try {
      await api(`/api/trips/${share.tripId}/share`, "DELETE");
      setShare(null);
      toast(t("tripPassRevoked"));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setSharing(false);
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
      id: item.id,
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
    if (!editingItem || !editingItem.title.trim()) return;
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
      const ok = await run(() => api(`/api/trips/items/${editingItem.id}`, "PATCH", payload));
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
    if (!editingTrip || !editingTrip.name.trim()) return;
    setSavingTrip(true);
    try {
      const ok = await run(() => api(`/api/projects/${editingTrip.id}`, "PATCH", {
        name: editingTrip.name.trim(),
        destination: editingTrip.destination.trim(),
        timezone: editingTrip.timezone,
        start_date: editingTrip.start_date,
        end_date: editingTrip.end_date,
      }));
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

  const importModal = importing && trip && (
    <Modal title={t("importBooking")} closeLabel={t("close")} onClose={resetImportModal}>
      <div className="stack">
        <p className="muted small">{t("importHint")}</p>
        <div className="chips">
          <button type="button" className="chip pick" onClick={() => {
            const s = "返程预订确认：NH959 大阪关西 KIX 14:10 → 上海浦东 PVG 16:00 经济舱 23A 行李 23kg";
            setRawText(s);
            if (!shotData) void runParse(s);
          }}>{t("sampleFlight")}</button>
          <button type="button" className="chip pick" onClick={() => {
            const s = "岚山翠岚温泉旅馆 确认号 #SR-702 入住 15:00 退房 11:00 Day 3";
            setRawText(s);
            if (!shotData) void runParse(s);
          }}>{t("sampleStay")}</button>
        </div>
        <textarea
          className="area"
          rows={3}
          value={rawText}
          onChange={(e) => setRawText(e.target.value)}
          onPaste={onPasteBooking}
          placeholder={t("pasteOrder")}
        />
        {shotData && (
          <div className="import-shot-bar">
            {shotData.startsWith("data:application/pdf") ? (
              <span className="chat-pdf-ic"><FileText size={18} strokeWidth={1.75} /></span>
            ) : (
              <img src={shotData} alt={shotName || t("uploadShot")} className="import-shot-thumb" />
            )}
            <div className="import-shot-meta">
              <strong>{shotName || t("uploadShot")}</strong>
              <span className="muted small">{Math.max(1, Math.round((shotData.length * 0.75) / 1024))} KB</span>
            </div>
            <button
              type="button"
              className="icon-btn sm"
              onClick={clearImportFile} disabled={parsing}
              aria-label={t("clearShot")}
              title={t("clearShot")}
            >
              <X size={14} strokeWidth={1.7} />
            </button>
          </div>
        )}
        {shotData && (
          <TripVisibilityChoice label={t("tripFileVisibility")} value={bookingVisibility}
            disabled={parsing || !!parsedVaultDocId} onChange={setImportVisibility} />
        )}
        <div className="row-gap wrap">
          <label className="btn sm upload-btn">
            <PaperclipIcon size={14} /> {shotName || t("importPdfOrImage")}
            <input type="file" accept="image/png,image/jpeg,image/webp,application/pdf,.pdf" disabled={parsing} onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
          <div className="grow" />
          <button type="button" className="btn primary sm" disabled={readingBooking || parsing || (!rawText.trim() && !shotData)} onClick={() => void runParse()}>
            {parsing ? t("parsingBooking") : t(shotData && !parsedVaultDocId ? "tripSaveAndParseFile" : "parseBtn")}
          </button>
        </div>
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
                  {shotData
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

  if (!trip) return <div className="stack-lg"><Empty>{t("noTrips")}</Empty><div className="row-gap wrap"><TrashButton cabin="trips" /><button type="button" className="btn primary" onClick={() => setCreating(true)}><PlusIcon size={16} /> {t("newTrip")}</button></div>{modal}</div>;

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
  const shield = state.travel_shield?.project_id === trip.id ? state.travel_shield : null;
  const home = state.timezones.home.city;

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
    setActiveTrack(track);
    setTracksOpen(false);
  }
  function selectSection(section: typeof subTab) {
    setSubTab(section);
    if (phoneDock) requestAnimationFrame(() => {
      sectionAnchor.current?.nextElementSibling?.scrollIntoView({ block: "start", behavior: "instant" });
    });
  }
  const selectedTraveler = roster.find((member) => member.username === activeTrack)?.display_name;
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
          <button type="button" className="btn sm" onClick={() => { setTracksOpen(false); setCompanionModalOpen(true); }}>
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
      <section className="toolbar wrap">
        <div className="chips">
          {trips.map((p) => <button type="button" key={p.id} data-trip-id={p.id} className="chip pick" data-on={p.id === trip.id} onClick={() => setPid(p.id)}><TripIcon size={14} /> {b(p.name)}</button>)}
        </div>
        <div className="grow" />
        <div className="row-gap wrap">
          <TrashButton cabin="trips" compact />
          <button type="button" className="btn" onClick={() => setFinderOpen(!finderOpen)}><SearchIcon size={15} /> {t("flightFinder")}</button>
          {canShare && <button type="button" className="btn" onClick={() => setCoopOpen(true)} disabled={sharing}><Users size={15} strokeWidth={1.65} /> {t("tripShareCoopBtn")}</button>}
          {canWrite && <button type="button" className="btn primary" onClick={() => setImporting(true)}><PaperclipIcon size={15} /> {t("importBooking")}</button>}
          <button type="button" className="btn" onClick={() => setCreating(true)}><PlusIcon size={15} /> {t("newTrip")}</button>
        </div>
      </section>

      <section className="card pad trip-head">
        <div className="grow">
          <div className="row-gap wrap">
            <h2>{b(trip.name)}</h2>
            {canWrite && (
              <div className="trip-head-acts">
                <button
                  type="button"
                  className="icon-btn sm"
                  onClick={() => setEditingTrip({
                    id: trip.id,
                    name: b(trip.name),
                    destination: b(trip.destination),
                    timezone: trip.timezone || "Asia/Tokyo",
                    start_date: trip.start_date || "",
                    end_date: trip.end_date || "",
                  })}
                  aria-label={t("editTrip")}
                  title={t("editTrip")}
                >
                  <Pencil size={14} strokeWidth={1.65} />
                </button>
                {trip.role === "owner" && (
                  <button
                    type="button"
                    className="icon-btn sm trip-del-btn"
                    onClick={() => setDeletingTripOpen(true)}
                    aria-label={t("deleteTrip")}
                    title={t("deleteTrip")}
                  >
                    <Trash2 size={14} strokeWidth={1.65} />
                  </button>
                )}
              </div>
            )}
          </div>
          <p className="muted"><MapPinIcon size={14} /> {b(trip.destination)}{(trip.start_date || trip.end_date) && (
            <> · {t(roster.length > 1 ? "tripGroupDates" : "tripDates")} <span className="tnum">{[trip.start_date, trip.end_date].filter(Boolean).join(" – ")}</span></>
          )}</p>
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
          <div className="row-gap wrap trip-head-badges">
            <span className="badge pin">{t("pinned")} {trip.timezone} · {offsetLabel(Date.now(), trip.timezone)}</span>
            {shield?.active && <span className="badge shield"><ShieldIcon size={13} /> {t("shieldOn")}</span>}
            {trip.visibility === "shared" && <span className="badge">{t("sharedLive")}</span>}
            <a className="btn sm" href={`/api/trips/${trip.id}/itinerary.ics`} download>
              <Download size={13} strokeWidth={1.65} aria-hidden="true" /> {t("exportTripIcs")}
            </a>
            {(() => {
              const hubDocs = hub?.documents ?? [];
              const cachedCnt = hubDocs.filter((d) => offlineVault.urls.has(canonicalFileCacheUrl(d.file_url))).length;
              const allReady = hubDocs.length > 0 && cachedCnt === hubDocs.length;
              return (
                <button
                  type="button"
                  className="btn sm"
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
        </div>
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
      </section>

      {!phoneDock && trackControls}

      {phoneDock && tracksOpen && trackControls && (
        <Modal title={t("tripTrackBarLabel")} onClose={() => setTracksOpen(false)} closeLabel={t("close")}>
          {trackControls}
        </Modal>
      )}

      {(() => {
        const overlaps = (a: typeof trip, c: typeof trip) => {
          if (!a.start_date || !c.start_date) return true;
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

      <div ref={sectionAnchor} className="trip-section-nav">
        {phoneDock ? createPortal(
          <div className="trip-phone-nav">
            {sectionTabs}
            {trackControls && (
              <button type="button" className="trip-phone-travelers" aria-haspopup="dialog" aria-expanded={tracksOpen}
                data-filtered={activeTrack !== "all"} aria-label={t("tripTrackBarLabel") + " · " + (selectedTraveler || t("tripTrackAll"))}
                onClick={() => setTracksOpen(true)}>
                <Users size={15} aria-hidden="true" /><span>{selectedTraveler || t("tripPhoneTravelers")}</span>
              </button>
            )}
          </div>, phoneDock) : sectionTabs}
      </div>

      {subTab === "vault" && (
        <TripVaultPanel
          key={trip.id}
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

      {subTab === "memo" && (
        <TripTodosMemoPanel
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
                  <div className="row-gap wrap">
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
        return (
          <div className="stack-lg">
            <section className="card metric-strip metric-strip-3 trip-ledger-metrics">
              <div className="metric-cell">
                <div className="metric-lbl"><span>{t("ledgerTotal")}</span></div>
                <div className="metric-val tnum">¥{(expSum?.total_cny ?? 0).toFixed(0)}</div>
              </div>
              <div className="metric-cell">
                <div className="metric-lbl"><span>{t("ledgerPerPerson")}</span></div>
                <div className="metric-val tnum">¥{(expSum?.fair_share_cny ?? 0).toFixed(0)}</div>
              </div>
              <div className="metric-cell">
                <div className="metric-lbl"><span>{t("ledgerSettle")}</span></div>
                <div className="metric-val tnum">
                  {expSum && expSum.settlements.length > 0
                    ? `${expSum.settlements[0].from_user} → ${expSum.settlements[0].to_user} ¥${expSum.settlements[0].amount_cny.toFixed(0)}`
                    : t("ledgerSettled")}
                </div>
              </div>
            </section>
            {canWrite && (
              <section className="card pad stack">
                <div className="row-gap wrap">
                  <strong className="grow">{t("addExpense")}</strong>
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => {
                      const linked = state.ledgers?.find((l) => l.project_id === trip.id);
                      if (linked) {
                        try { sessionStorage.setItem("orbit.focus_ledger_id", String(linked.id)); } catch { /* ignore */ }
                      }
                      go("ledger");
                    }}
                  >
                    {t("ledgerOpenInCabin")}
                  </button>
                  <button type="button" className="btn sm" onClick={() => setReceiptOpen(true)}>
                    <Sparkles size={13} strokeWidth={1.65} aria-hidden="true" /> {t("receiptSmartParse")}
                  </button>
                </div>
                <form className="expense-form" onSubmit={async (e) => {
                  e.preventDefault();
                  const amt = Number(expAmt);
                  if (addingExpense || !expTitle.trim() || !Number.isFinite(amt) || amt <= 0) return;
                  setAddingExpense(true);
                  try {
                    const ok = await run(() => api(`/api/trips/${trip.id}/expenses`, "POST", {
                      payer, amount: amt, currency: expCur, category: expCat, title: expTitle.trim(),
                      beneficiaries: expBeneficiaries,
                    }));
                    if (ok) { setExpTitle(""); setExpAmt(""); setExpBeneficiaries([]); }
                  } finally {
                    setAddingExpense(false);
                  }
                }}>
                  <input value={expTitle} onChange={(e) => setExpTitle(e.target.value)} placeholder={t("expenseTitlePh")} aria-label={t("expenseTitlePh")} maxLength={100} required disabled={addingExpense} />
                  <input type="number" step="any" min="0" max="10000000" value={expAmt} onChange={(e) => setExpAmt(e.target.value)} placeholder="12000" aria-label={t("expenseAmount")} required disabled={addingExpense} />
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
                  <button className="btn primary" disabled={addingExpense || Number(expAmt) <= 0}>{t("addExpense")}</button>
                </form>
                {roster.length > 1 && (
                  <div className="row-gap wrap">
                    <small className="muted">{t("expenseSplitAmong")}</small>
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
                  </div>
                )}
                {receiptOpen && (
                  <Modal title={t("receiptSmartParse")} closeLabel={t("close")} onClose={() => setReceiptOpen(false)}>
                    <div className="stack">
                      <p className="muted small">{t("receiptParseHint")}</p>
                      <textarea className="area" rows={4} value={receiptText} onChange={(e) => setReceiptText(e.target.value)} placeholder={t("receiptParsePh")} />
                      <div className="row-gap end">
                        <button type="button" className="btn" onClick={() => setReceiptOpen(false)}>{t("cancel")}</button>
                        <button type="button" className="btn primary" disabled={receiptParsing || !receiptText.trim()} onClick={async () => {
                          setReceiptParsing(true);
                          try {
                            const res = await api<{ draft?: { title: string; amount: number; currency: string; category: string } }>(`/api/trips/${trip.id}/expenses/parse`, "POST", { text: receiptText.trim() });
                            if (res.draft) {
                              setExpTitle(res.draft.title);
                              setExpAmt(String(res.draft.amount));
                              setExpCur(res.draft.currency || "JPY");
                              setExpCat(res.draft.category || "dining");
                              setReceiptOpen(false);
                              setReceiptText("");
                              toast(t("receiptParseFilled"));
                            } else {
                              toast(t("actionFailed"));
                            }
                          } catch {
                            toast(t("actionFailed"));
                          } finally {
                            setReceiptParsing(false);
                          }
                        }}>{receiptParsing ? t("parsing") : t("receiptParseRun")}</button>
                      </div>
                    </div>
                  </Modal>
                )}
              </section>
            )}
            <section className="card list">
              <div className="list-row trip-ledger-heading">
                <h3>{t("tripTabLedger")}</h3>
                <a className="btn sm" href={`/api/trips/${trip.id}/expenses.csv`}><Download size={14} strokeWidth={1.65} /> {t("exportExpenseCsv")}</a>
              </div>
              {!expSum?.items.length && <Empty>{t("noExpenses")}</Empty>}
              {(expSum?.items ?? []).map((ex) => (
                <div key={ex.id} className="list-row trip-expense-row">
                  <span className="badge">{ex.payer}</span>
                  <div className="grow"><strong>{b(ex.title)}</strong></div>
                  <span className="tnum small muted">{ex.amount.toLocaleString()} {ex.currency}</span>
                  <strong className="tnum">¥{ex.amount_cny.toFixed(0)}</strong>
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

      {subTab === "overview" && radar && (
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
                        <button type="button" className="btn sm primary" onClick={() => void runFlightSearch(al.suggested_search!.origin, al.suggested_search!.destination, al.suggested_search!.date)}>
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

      {finderOpen && (
        <section className="card pad stack">
          <div className="row-gap wrap">
            <h3 className="grow">{t("flightFinder")}</h3>
            {flightRes && (
              <div className="row-gap wrap">
                <a className="btn sm" href={flightRes.links.google_flights} target="_blank" rel="noopener noreferrer"><ExternalIcon size={13} /> {t("googleFlights")}</a>
                <a className="btn sm" href={flightRes.links.trip_com} target="_blank" rel="noopener noreferrer"><ExternalIcon size={13} /> {t("tripCom")}</a>
              </div>
            )}
          </div>
          <form className="flight-form" onSubmit={(e) => { e.preventDefault(); void runFlightSearch(); }}>
            <input value={originQ} onChange={(e) => setOriginQ(e.target.value)} placeholder={t("fromPlace")} aria-label={t("fromPlace")} />
            <input value={destQ} onChange={(e) => setDestQ(e.target.value)} placeholder={t("toPlace")} aria-label={t("toPlace")} />
            <input type="date" value={flightDate} onChange={(e) => setFlightDate(e.target.value)} aria-label={t("start")} />
            <button className="btn primary" disabled={searching}><SearchIcon size={14} /> {t("searchFlights")}</button>
          </form>
          {flightRes && (
            <div className="flight-list">
              {flightRes.flights.map((f) => (
                <div key={f.badge} className="flight-row">
                  <span className="badge tnum">{f.badge}</span>
                  <div className="grow">
                    <strong>{locale === "en" ? f.title_en : f.title_zh}</strong>
                    <div className="small muted tnum">
                      {f.start_time} {f.origin_code} → {f.end_time}{f.day_offset > 0 ? ` +${f.day_offset}d` : ""} {f.dest_code} · {fmtDuration(f.duration_min)} · {b(f.carrier)}
                    </div>
                  </div>
                  <strong className="tnum price">¥{f.price_cny}+</strong>
                  {canWrite && <button type="button" className="btn sm primary" onClick={() => void addFlightOption(f)}><PlusIcon size={13} /> {t("pickFlight")}</button>}
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      {subTab === "overview" && (
      <div className="grid-2 trip-grid">
        <section className="stack" ref={bookingsRef}>
          <div className="sec-hd"><h3>{t("flightsStays")}</h3></div>
          {transit.map((i) => (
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
          {stays.map((i) => {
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
          {transit.length + stays.length === 0 && <Empty>{t("noBookings")}</Empty>}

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
                  <div key={c.id} className="list-row trip-packing-row">
                    <label className="check row-gap grow">
                      <input type="checkbox" checked={c.checked} disabled={!canWrite} onChange={(e) => run(() => api(`/api/trips/items/${c.id}`, "PATCH", { checked: e.target.checked }))} />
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
                        <div key={c.id} className="list-row trip-packing-row">
                          <label className="check row-gap grow">
                            <input type="checkbox" checked={c.checked} disabled={!canWrite} onChange={(e) => run(() => api(`/api/trips/items/${c.id}`, "PATCH", { checked: e.target.checked }))} />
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
          {days.length === 0 && <Empty>{t("noStops")}</Empty>}
          {days.map((n) => {
            const dayConvergences = (radar?.convergences ?? []).filter(
              (cv) => cv.day === n && (activeTrack === "all" || cv.travelers.includes(activeTrack)),
            );
            const tonightStays = stays.filter((s) => n >= s.day && n < Math.max(s.end_day || 0, s.day + 1));
            const checkoutStays = stays.filter((s) => (s.end_day || 0) > s.day && s.end_day === n);
            return (
            <div key={n} className="card day">
              <header><strong>{t("dayN", { n })}</strong><small className="tnum">{dayDate(n)}</small></header>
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
                {visibleItems.filter((i) => i.day === n && i.kind !== "checklist").map((i) => {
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
      {coopOpen && (
        <TripCoopShareModal
          trip={trip}
          coop={hub?.coop ?? null}
          legacySharePath={share?.tripId === trip.id ? share.path : ""}
          t={t}
          locale={locale}
          toast={toast}
          onClose={() => setCoopOpen(false)}
          onCoopChange={(next) => setHub((prev) => (prev ? { ...prev, coop: next } : prev))}
          onReloadState={reload}
          onOpenLegacyPass={openShare}
          onRevokeLegacyPass={revokeShare}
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
              <button type="submit" className="btn primary" disabled={savingItem || !editingItem.title.trim()}>{t("saveChanges")}</button>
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
              <button type="submit" className="btn primary" disabled={savingTrip || !editingTrip.name.trim()}>{t("saveChanges")}</button>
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
