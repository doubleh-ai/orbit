import { useEffect, useState, type ClipboardEvent } from "react";
import { AlertTriangle, Copy, Download, ExternalLink, Link2, PackageCheck, Pencil, Sparkles, Trash2, Unlink, X } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import { clockIn, fmtDuration, offsetLabel, shortDate, tzCity, zonedInstant } from "../time";
import { computeScaleBar, graticuleSteps, LAND_POLYGONS, polygonPath, projectGeo, SEA_LABELS } from "../geo/worldLand";
import type { BookingDraft, BookingParseResponse, ChatEngineMeta, FlightOption, FlightSearchResult, RadarData, RouteMapData, RouteStop, TripExpenseItem, TripItem } from "../types";
import { Empty, Modal, Seg, Select, TzDot } from "../ui";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { copyTripPassLink } from "./GuestTripView";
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

function Transit({
  item, date, canWrite, onEdit, onDelete,
}: {
  item: TripItem; date: string; canWrite: boolean; onEdit: () => void; onDelete: () => void;
}) {
  const { b, t, locale } = useApp();
  const codes = `${item.title.en} ${item.title.zh}`.match(/\b[A-Z]{3}\b/g) ?? [];
  const originCode = item.origin_code || codes[0] || "—";
  const destCode = item.dest_code || codes[1] || "—";
  const depart = zonedInstant(date, item.start, item.origin_tz);
  const arriveDate = item.day_offset ? new Date(Date.parse(date) + item.day_offset * 86400000).toISOString().slice(0, 10) : date;
  const arrive = zonedInstant(arriveDate, item.end, item.dest_tz);
  const metaLine = [b(item.meta), shortDate(date, locale), t("localTimes")].filter(Boolean).join(" · ");
  return (
    <article className="pass card" data-trip-item-id={item.id} aria-label={b(item.title)}>
      <div className="pass-main">
        <div className="pass-end">
          <small>{item.origin_tz.split("/").pop()?.replace("_", " ")}</small>
          <strong className="tnum">{originCode}</strong>
          <span className="tnum big">{clockIn(depart, item.origin_tz)}</span>
          <small className="tnum">{offsetLabel(depart, item.origin_tz)}</small>
        </div>
        <div className="pass-mid">
          <span className="badge tnum">{item.badge}</span>
          <div className="route"><i /><TripIcon size={16} /><i /></div>
          <small className="tnum">{item.duration_min !== null ? fmtDuration(item.duration_min) : ""}</small>
        </div>
        <div className="pass-end right">
          <small>{item.dest_tz.split("/").pop()?.replace("_", " ")}</small>
          <strong className="tnum">{destCode}</strong>
          <span className="tnum big">{clockIn(arrive, item.dest_tz)}{item.day_offset > 0 && <sup>+{item.day_offset}d</sup>}</span>
          <small className="tnum">{offsetLabel(arrive, item.dest_tz)}</small>
        </div>
      </div>
      <footer>
        <div className="pass-foot-info">
          <strong>{b(item.title)}</strong>
          <span className="muted">{metaLine}</span>
        </div>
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
  const { state, t, b, locale, run, toast } = useApp();
  const trips = state.projects.filter((p) => p.domain === "trip");
  const [pid, setPid] = useState<number | null>(null);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);
  const [rawText, setRawText] = useState("");
  const [shotName, setShotName] = useState("");
  const [shotData, setShotData] = useState("");
  const [drafts, setDrafts] = useState<BookingDraft[]>([]);
  const [parseEngine, setParseEngine] = useState<ChatEngineMeta | null>(null);
  const [parsing, setParsing] = useState(false);
  const [committing, setCommitting] = useState(false);

  const [radar, setRadar] = useState<RadarData | null>(null);
  const [routeMap, setRouteMap] = useState<RouteMapData | null>(null);
  const [subTab, setSubTab] = useState<"overview" | "map" | "ledger">("overview");
  const [mapDay, setMapDay] = useState<number>(0);
  const [mapScope, setMapScope] = useState<"local" | "transit">("local");
  const [driverStop, setDriverStop] = useState<RouteStop | null>(null);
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
    id: number; kind: TripItem["kind"]; day: number; badge: string; title: string;
    start: string; end: string; origin_tz: string; dest_tz: string; day_offset: number; meta: string;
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

  const trip = trips.find((p) => p.id === pid) ?? trips[0];
  const items = trip ? state.trip_items.filter((i) => i.project_id === trip.id) : [];
  const canWrite = trip ? trip.role !== "viewer" : false;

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
    if (!trip) return;
    let alive = true;
    const cacheKey = `orbit.trip_pack.${state.user.id}.${trip.id}`;
    setFlightDate(trip.end_date || trip.start_date || state.today);
    Promise.allSettled([
      api<RadarData>(`/api/trips/${trip.id}/radar`),
      api<RouteMapData>(`/api/trips/${trip.id}/route-map`),
    ]).then(([rRes, mRes]) => {
      if (!alive) return;
      const nextRadar = rRes.status === "fulfilled" ? rRes.value : null;
      const nextMap = mRes.status === "fulfilled" ? mRes.value : null;
      if (nextRadar || nextMap) {
        if (nextRadar) setRadar(nextRadar);
        if (nextMap) setRouteMap(nextMap);
        try {
          sessionStorage.setItem(cacheKey, JSON.stringify({ radar: nextRadar, routeMap: nextMap }));
        } catch { /* ignore */ }
      } else {
        try {
          const cached = sessionStorage.getItem(cacheKey);
          if (cached) {
            const parsed = JSON.parse(cached) as { radar?: RadarData | null; routeMap?: RouteMapData | null };
            setRadar(parsed.radar ?? null);
            setRouteMap(parsed.routeMap ?? null);
            return;
          }
        } catch { /* ignore */ }
        setRadar(null);
        setRouteMap(null);
      }
    });
    return () => { alive = false; };
  }, [trip?.id, items.length, state.today, state.user.id]);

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

  function resetImportModal() {
    setImporting(false);
    setDrafts([]);
    setParseEngine(null);
    setRawText("");
    setShotName("");
    setShotData("");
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

  async function runParse(overrideText?: string, overrideName?: string, overrideData?: string) {
    if (!trip) return;
    const textVal = (overrideText ?? rawText).trim();
    const imgVal = overrideData ?? shotData;
    const fileVal = overrideName ?? shotName;
    if (!textVal && !imgVal) return;
    setParsing(true);
    try {
      const res = await api<BookingParseResponse>(`/api/trips/${trip.id}/ingest/parse`, "POST", {
        text: textVal, filename: fileVal, image_data_url: imgVal,
      });
      const list = Array.isArray(res.drafts) && res.drafts.length > 0 ? res.drafts : (res.draft ? [res.draft] : []);
      setDrafts(list);
      setParseEngine(res.engine ?? null);
    } catch {
      toast(t("actionFailed"));
    } finally {
      setParsing(false);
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
            kind: d.kind, day_index: Math.max(1, Math.min(60, d.day_index || 1)), badge: d.badge,
            title_zh: d.title_zh, title_en: d.title_en || d.title_zh,
            start_time: d.start_time, end_time: d.end_time,
            origin_tz: d.kind === "transit" ? d.origin_tz : "",
            dest_tz: d.dest_tz || trip.timezone,
            day_offset: d.kind === "transit" ? Math.max(0, Math.min(3, d.day_offset || 0)) : 0,
            meta_zh: d.meta_zh, meta_en: d.meta_en || d.meta_zh,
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
    if (file.type && !ALLOWED_BOOKING_IMAGE_MIMES.has(file.type)) {
      toast(t("chatImageFormat"));
      return;
    }
    const name = file.name || "booking-screenshot.png";
    setShotName(name);
    const dataUrl = await prepareBookingImage(file);
    if (!dataUrl) {
      toast(t("chatImageInvalid"));
      return;
    }
    setShotData(dataUrl);
    void runParse(rawText, name, dataUrl);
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
      kind: "transit", day_index: dayIdx, badge: f.badge,
      title_zh: f.title_zh, title_en: f.title_en,
      start_time: f.start_time, end_time: f.end_time,
      origin_tz: f.origin_tz, dest_tz: f.dest_tz, day_offset: f.day_offset,
      meta_zh: f.meta_zh, meta_en: f.meta_en,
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
      badge: item.badge || "",
      title: b(item.title),
      start: item.start || "",
      end: item.end || "",
      origin_tz: item.origin_tz || state.timezones.home.tz,
      dest_tz: item.dest_tz || (trip?.timezone ?? "Asia/Tokyo"),
      day_offset: item.day_offset || 0,
      meta: b(item.meta),
    });
  }

  async function saveEditItem() {
    if (!editingItem || !editingItem.title.trim()) return;
    setSavingItem(true);
    try {
      const payload: Record<string, unknown> = {
        day_index: Math.max(1, Math.min(60, editingItem.day || 1)),
        badge: editingItem.badge.trim(),
        title: editingItem.title.trim(),
        start_time: editingItem.start.trim(),
        end_time: editingItem.end.trim(),
        meta: editingItem.meta.trim(),
      };
      if (editingItem.kind === "transit") {
        payload.origin_tz = editingItem.origin_tz;
        payload.dest_tz = editingItem.dest_tz;
        payload.day_offset = Math.max(0, Math.min(3, editingItem.day_offset || 0));
      }
      const ok = await run(() => api(`/api/trips/items/${editingItem.id}`, "PATCH", payload));
      if (ok) {
        setEditingItem(null);
        toast(t("bookingUpdated"));
      }
    } finally {
      setSavingItem(false);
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
      const ok = await run(() => api(`/api/projects/${trip.id}`, "DELETE"));
      if (ok) {
        setDeletingTripOpen(false);
        setPid(null);
        toast(t("tripDeleted"));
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
            void runParse(s);
          }}>{t("sampleFlight")}</button>
          <button type="button" className="chip pick" onClick={() => {
            const s = "岚山翠岚温泉旅馆 确认号 #SR-702 入住 15:00 退房 11:00 Day 3";
            setRawText(s);
            void runParse(s);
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
            <img src={shotData} alt={shotName || t("uploadShot")} className="import-shot-thumb" />
            <div className="import-shot-meta">
              <strong>{shotName || t("uploadShot")}</strong>
              <span className="muted small">{Math.max(1, Math.round((shotData.length * 0.75) / 1024))} KB</span>
            </div>
            <button
              type="button"
              className="icon-btn sm"
              onClick={() => { setShotName(""); setShotData(""); }}
              aria-label={t("clearShot")}
              title={t("clearShot")}
            >
              <X size={14} strokeWidth={1.7} />
            </button>
          </div>
        )}
        <div className="row-gap wrap">
          <label className="btn sm upload-btn">
            <PaperclipIcon size={14} /> {shotName || t("uploadShot")}
            <input type="file" accept="image/png,image/jpeg,image/webp" onChange={(e) => { void onFile(e.target.files?.[0]); e.target.value = ""; }} />
          </label>
          <div className="grow" />
          <button type="button" className="btn primary sm" disabled={parsing || (!rawText.trim() && !shotData)} onClick={() => void runParse()}>
            {parsing ? t("parsingBooking") : t("parseBtn")}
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
                      <Select ariaLabel={t("bookingKind")} value={item.kind} onChange={(v) => updateDraft(idx, { kind: v as BookingDraft["kind"] })} options={[
                        { value: "transit", label: t("kindTransit") },
                        { value: "stay", label: t("kindStay") },
                        { value: "activity", label: t("kindActivity") },
                      ]} />
                    </div>
                    <label className="field">{t("bookingCode")}
                      <input value={item.badge} onChange={(e) => updateDraft(idx, { badge: e.target.value })} />
                    </label>
                  </div>
                  <label className="field">{t("bookingTitle")}
                    <input value={locale === "en" ? item.title_en : item.title_zh} onChange={(e) => updateDraft(idx, { title_zh: e.target.value, title_en: e.target.value })} />
                  </label>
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
                    <label className="field">{t("dayIndexLabel")}<input type="number" min={1} max={60} value={item.day_index} onChange={(e) => updateDraft(idx, { day_index: Number(e.target.value) || 1 })} /></label>
                    {item.kind === "transit" ? (
                      <label className="field">{t("dayOffsetLabel")}<input type="number" min={0} max={3} value={item.day_offset} onChange={(e) => updateDraft(idx, { day_offset: Math.max(0, Math.min(3, Number(e.target.value) || 0)) })} /></label>
                    ) : (
                      <label className="field">{t("bookingMeta")}<input value={locale === "en" ? item.meta_en : item.meta_zh} onChange={(e) => updateDraft(idx, { meta_zh: e.target.value, meta_en: e.target.value })} /></label>
                    )}
                  </div>
                  {item.kind === "transit" && (
                    <label className="field">{t("bookingMeta")}<input value={locale === "en" ? item.meta_en : item.meta_zh} onChange={(e) => updateDraft(idx, { meta_zh: e.target.value, meta_en: e.target.value })} /></label>
                  )}
                </div>
              ))}
            </div>

            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => { setDrafts([]); setParseEngine(null); }}>{t("cancel")}</button>
              <button type="button" className="btn primary" disabled={committing} onClick={() => void commitDrafts()}>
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
          {trips.map((p) => <button type="button" key={p.id} data-trip-id={p.id} className="chip pick" data-on={p.id === trip.id} onClick={() => setPid(p.id)}><TripIcon size={14} /> {b(p.name)}</button>)}
        </div>
        <div className="grow" />
        <div className="row-gap wrap">
          <button type="button" className="btn" onClick={() => setFinderOpen(!finderOpen)}><SearchIcon size={15} /> {t("flightFinder")}</button>
          {canShare && <button type="button" className="btn" onClick={() => void openShare()} disabled={sharing}><Link2 size={15} strokeWidth={1.65} /> {t("shareTripPass")}</button>}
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
          <p className="muted"><MapPinIcon size={14} /> {b(trip.destination)} · <span className="tnum">{shortDate(trip.start_date, locale)} – {shortDate(trip.end_date, locale)}</span></p>
          <div className="row-gap wrap">
            <span className="badge pin">{t("pinned")} {trip.timezone} · {offsetLabel(Date.now(), trip.timezone)}</span>
            {shield && <span className="badge shield"><ShieldIcon size={13} /> {t("shieldOn")}</span>}
            {trip.visibility === "shared" && <span className="badge">{t("sharedLive")}</span>}
            <a className="btn sm" href={`/api/trips/${trip.id}/itinerary.ics`} download>
              <Download size={13} strokeWidth={1.65} aria-hidden="true" /> {t("exportTripIcs")}
            </a>
          </div>
        </div>
        <div className="members">
          {trip.members.map((m) => (
            <span key={m.username} className="member"><Monogram name={m.display_name} size={30} />
              <span className="member-meta"><strong>{m.display_name}</strong><small className="tnum"><TzDot state={m.timezone.state} /> {tzCity(m.timezone, locale)} {m.timezone.local_time}</small></span></span>
          ))}
        </div>
      </section>

      <Seg
        value={subTab}
        label={t("navTrips")}
        onChange={setSubTab}
        options={[
          { id: "overview", label: t("tripTabOverview") },
          { id: "map", label: t("tripTabMap") },
          { id: "ledger", label: t("tripTabLedger") },
        ]}
      />

      {subTab === "map" && routeMap && (() => {
        const hasDual = routeMap.mode === "local" && Boolean(routeMap.transit_stops?.length);
        const dayHasLocal = mapDay === 0 || routeMap.stops.some((st) => st.day === mapDay);
        const dayHasTransit = Boolean(routeMap.transit_stops?.some((st) => mapDay === 0 || st.day === mapDay));
        const useTransit = routeMap.mode === "transit" || (hasDual && (mapScope === "transit" || (!dayHasLocal && dayHasTransit)));
        const activeStops = useTransit && routeMap.transit_stops ? routeMap.transit_stops : routeMap.stops;
        const activeLegs = useTransit && routeMap.transit_legs ? routeMap.transit_legs : routeMap.legs;
        const activeKm = useTransit && routeMap.transit_km !== undefined ? routeMap.transit_km : routeMap.total_km;
        const activeBbox = (useTransit && routeMap.transit_bbox) ? routeMap.transit_bbox : routeMap.bbox;
        const visibleStops = activeStops.filter((st) => mapDay === 0 || st.day === mapDay);
        const visibleLegs = activeLegs.filter((lg) => mapDay === 0 || lg.day === mapDay);
        const landPaths = activeBbox
          ? LAND_POLYGONS.map((p) => ({ id: p.id, d: polygonPath(p.ring, activeBbox) })).filter((p) => p.d)
          : [];
        const scaleBar = activeBbox ? computeScaleBar(activeBbox) : null;
        const latLines: { deg: number; y: number }[] = [];
        const lonLines: { deg: number; x: number }[] = [];
        if (activeBbox) {
          const latStep = graticuleSteps(activeBbox.max_lat - activeBbox.min_lat);
          const lonStep = graticuleSteps(activeBbox.max_lon - activeBbox.min_lon);
          const latStart = Math.ceil(activeBbox.min_lat / latStep) * latStep;
          for (let d = latStart; d <= activeBbox.max_lat + 1e-6; d += latStep) {
            const [, y] = projectGeo(activeBbox.min_lon, d, activeBbox);
            if (y > 18 && y < 502) latLines.push({ deg: d, y });
          }
          const lonStart = Math.ceil(activeBbox.min_lon / lonStep) * lonStep;
          for (let d = lonStart; d <= activeBbox.max_lon + 1e-6; d += lonStep) {
            const [x] = projectGeo(d, activeBbox.min_lat, activeBbox);
            if (x > 38 && x < 972) lonLines.push({ deg: d, x });
          }
        }
        const svgPins: RouteStop[] = [];
        const seenCoords = new Set<string>();
        for (const st of visibleStops) {
          const key = `${Math.round(st.x)}:${Math.round(st.y)}`;
          if (mapDay === 0 && seenCoords.has(key)) continue;
          seenCoords.add(key);
          svgPins.push(st);
        }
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
        const placedBadges: { x: number; y: number }[] = [];
        return (
        <section className="card pad stack">
          <div className="row-gap wrap">
            <div className="grow">
              <h3>{b(routeMap.city)} · {useTransit ? t("mapScopeTransit") : t("tripTabMap")}</h3>
              <small className="muted tnum">{t("totalDist", { km: activeKm })}</small>
            </div>
            <div className="chips">
              {hasDual && (
                <>
                  <button type="button" className="chip pick" data-on={!useTransit} onClick={() => setMapScope("local")}>{t("mapScopeLocal")}</button>
                  <button type="button" className="chip pick" data-on={useTransit} onClick={() => setMapScope("transit")}>{t("mapScopeTransit")}</button>
                </>
              )}
              <button type="button" className="chip pick" data-on={mapDay === 0} onClick={() => setMapDay(0)}>{t("allDays")}</button>
              {days.map((d) => <button type="button" key={d} className="chip pick" data-on={mapDay === d} onClick={() => setMapDay(d)}>{t("dayN", { n: d })}</button>)}
            </div>
          </div>
          {!useTransit && routeMap.warnings.map((w, idx) => (
            <div key={idx} className="notice warn small"><strong>{b(w.title)}</strong> · {b(w.detail)}</div>
          ))}
          <div className="route-canvas">
            {visibleStops.length === 0 ? (
              <div className="empty" style={{ border: 0, minHeight: 220 }}>{t("routeMapEmpty")}</div>
            ) : (
            <svg viewBox="0 0 1000 520" role="img" aria-label={t("tripTabMap")}>
              <defs>
                <clipPath id="orbitMapClip"><rect width="1000" height="520" rx="8" /></clipPath>
                <pattern id="orbitGrid" width="60" height="60" patternUnits="userSpaceOnUse">
                  <path d="M 60 0 L 0 0 0 60" fill="none" stroke="currentColor" strokeOpacity="0.05" strokeWidth="1" />
                </pattern>
              </defs>
              <g clipPath="url(#orbitMapClip)">
                <rect width="1000" height="520" className="map-ocean" />
                {!activeBbox && <rect width="1000" height="520" fill="url(#orbitGrid)" />}
                {activeBbox && (
                  <>
                    {latLines.map((ln) => (
                      <g key={`lat-${ln.deg}`}>
                        <line x1="0" y1={ln.y} x2="1000" y2={ln.y} className="map-grat" />
                        <text x="10" y={ln.y - 4} className="map-grat-txt">
                          {Math.abs(ln.deg) < 1 || (activeBbox.max_lat - activeBbox.min_lat) < 2 ? ln.deg.toFixed(2) : Math.round(ln.deg)}°{ln.deg >= 0 ? "N" : "S"}
                        </text>
                      </g>
                    ))}
                    {lonLines.map((ln) => (
                      <g key={`lon-${ln.deg}`}>
                        <line x1={ln.x} y1="0" x2={ln.x} y2="520" className="map-grat" />
                        <text x={ln.x + 4} y="16" className="map-grat-txt">
                          {Math.abs(ln.deg) < 1 || (activeBbox.max_lon - activeBbox.min_lon) < 2 ? ln.deg.toFixed(2) : Math.round(ln.deg)}°{ln.deg >= 0 ? "E" : "W"}
                        </text>
                      </g>
                    ))}
                    {landPaths.map((lp) => (
                      <path key={lp.id} d={lp.d} className="map-land" />
                    ))}
                    {SEA_LABELS.map((sl) => {
                      if (activeBbox.max_lat - activeBbox.min_lat < sl.minSpan) return null;
                      const [sx, sy] = projectGeo(sl.lon, sl.lat, activeBbox);
                      if (sx < 70 || sx > 930 || sy < 40 || sy > 480) return null;
                      return (
                        <text key={sl.en} x={sx} y={sy} textAnchor="middle" className="map-sea-lbl">
                          {locale === "zh" ? sl.zh : sl.en}
                        </text>
                      );
                    })}
                  </>
                )}
              </g>
              {scaleBar && (
                <g className="map-hud" transform="translate(18, 488)">
                  <rect x="-6" y="-14" width={scaleBar.px + 60} height="24" rx="6" className="map-hud-bg" />
                  <path d={`M 0 0 L 0 4 L ${scaleBar.px} 4 L ${scaleBar.px} 0`} fill="none" stroke="currentColor" strokeWidth="1.5" />
                  <text x={scaleBar.px + 8} y="4" className="map-grat-txt">{scaleBar.label}</text>
                </g>
              )}
              <g className="map-hud" transform="translate(966, 30)">
                <circle cx="0" cy="0" r="14" className="map-hud-bg" />
                <polygon points="0,-9 3.5,2 0,0 -3.5,2" fill="var(--accent)" />
                <text x="0" y="10" textAnchor="middle" className="map-grat-txt" fontWeight="700">N</text>
              </g>
              {visibleLegs.map((lg, i) => {
                const isFlight = useTransit || lg.kind === "transit";
                const dx = lg.x2 - lg.x1;
                const dy = lg.y2 - lg.y1;
                const dist = Math.hypot(dx, dy) || 1;
                const curve = isFlight ? Math.min(76, Math.max(28, dist * 0.16)) : 0;
                const cx = (lg.x1 + lg.x2) / 2 - (dy / dist) * curve;
                const cy = (lg.y1 + lg.y2) / 2 + (dx / dist) * curve;
                const lx = isFlight ? 0.25 * lg.x1 + 0.5 * cx + 0.25 * lg.x2 : (lg.x1 + lg.x2) / 2;
                let ly = isFlight ? 0.25 * lg.y1 + 0.5 * cy + 0.25 * lg.y2 : (lg.y1 + lg.y2) / 2 - 8;
                if (isFlight) {
                  for (const prev of placedBadges) {
                    if (Math.hypot(prev.x - lx, prev.y - ly) < 34) ly += 24;
                  }
                  placedBadges.push({ x: lx, y: ly });
                }
                const shortBadge = lg.badge || `${Math.round(lg.distance_km)}km`;
                const pillW = Math.max(54, shortBadge.length * 8.6 + 18);
                return (
                  <g key={i}>
                    {isFlight ? (
                      <>
                        <path
                          d={`M ${lg.x1} ${lg.y1} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${lg.x2} ${lg.y2}`}
                          fill="none"
                          stroke="var(--accent)"
                          strokeWidth="2.6"
                          strokeDasharray="7 5"
                          strokeOpacity="0.76"
                        />
                        <rect
                          x={lx - pillW / 2}
                          y={ly - 11}
                          width={pillW}
                          height={22}
                          rx={7}
                          fill="var(--surface)"
                          stroke="var(--border2)"
                          strokeWidth="1.2"
                        />
                        <text x={lx} y={ly + 4.5} textAnchor="middle" fill="var(--accent)" fontSize="13" fontWeight="700" fontFamily="var(--mono)">
                          {shortBadge}
                        </text>
                      </>
                    ) : (
                      <>
                        <line x1={lg.x1} y1={lg.y1} x2={lg.x2} y2={lg.y2} stroke="var(--accent)" strokeWidth="2.5" strokeDasharray="6 5" strokeOpacity="0.65" />
                        <text x={lx} y={ly} textAnchor="middle" fill="var(--text2)" fontSize="12" fontWeight="500" fontFamily="var(--mono)">
                          {`${lg.distance_km}km · ${lg.transit_min}m`}
                        </text>
                      </>
                    )}
                  </g>
                );
              })}
              {svgPins.map((st, idx) => {
                const anchor = st.x < 190 ? "start" : st.x > 810 ? "end" : "middle";
                const tx = st.x < 190 ? Math.max(16, st.x - 18) : st.x > 810 ? Math.min(984, st.x + 18) : st.x;
                const pinText = st.kind === "transit" && st.badge ? st.badge : String(idx + 1);
                const radius = st.kind === "transit" ? 21 : 15;
                const hasPinBelow = svgPins.some(
                  (other) => other.id !== st.id && other.y > st.y && other.y - st.y < 88 && Math.abs(other.x - st.x) < 150,
                );
                const labelY = hasPinBelow ? st.y - radius - 10 : st.y + radius + 19;
                const shortLabel = st.kind === "transit" ? b(st.title).replace(/\s*\([A-Z]{3}\)\s*$/, "") : b(st.title);
                return (
                  <g key={st.id} className="map-pin" onClick={() => setDriverStop(st)} style={{ cursor: "pointer" }}>
                    {st.gx !== undefined && st.gy !== undefined && Math.hypot(st.gx - st.x, st.gy - st.y) > 6 && (
                      <>
                        <line x1={st.gx} y1={st.gy} x2={st.x} y2={st.y} stroke="var(--accent)" strokeWidth="1.3" strokeOpacity="0.6" strokeDasharray="3 2" />
                        <circle cx={st.gx} cy={st.gy} r="3.5" fill="var(--accent)" stroke="var(--surface)" strokeWidth="1.2" />
                      </>
                    )}
                    <circle cx={st.x} cy={st.y} r={radius} fill={st.kind === "stay" ? "var(--amber)" : "var(--accent)"} stroke="var(--surface)" strokeWidth="2.5" />
                    <text x={st.x} y={st.y + 4.5} textAnchor="middle" fill="var(--accent-ink)" fontSize={st.kind === "transit" ? "12" : "12"} fontWeight="700" fontFamily="var(--mono)">{pinText}</text>
                    <text
                      x={tx}
                      y={labelY}
                      textAnchor={anchor}
                      fill="var(--text)"
                      fontSize="14.5"
                      fontWeight="650"
                      paintOrder="stroke"
                      stroke="var(--bg2)"
                      strokeWidth="5"
                      strokeLinejoin="round"
                    >
                      {shortLabel}
                    </text>
                  </g>
                );
              })}
            </svg>
            )}
          </div>
          {useTransit && visibleLegs.length > 0 && (
            <div className="transit-leg-strip">
              {visibleLegs.map((lg, i) => (
                <div key={i} className="transit-leg-chip">
                  <span className="badge tnum">D{lg.day}{lg.badge ? ` · ${lg.badge}` : ""}</span>
                  <span className="transit-leg-route">{b(lg.from_title)} → {b(lg.to_title)}</span>
                  <span className="transit-leg-meta">{Math.round(lg.distance_km)} km · {fmtDuration(lg.transit_min)}</span>
                </div>
              ))}
            </div>
          )}
          <div className="list">
            {listStops.map(({ stop: st, days: stopDays }, idx) => (
              <div key={st.id} className="list-row vault-row">
                <span className="badge tnum">D{stopDays.join("/")} · {st.kind === "transit" && st.badge ? st.badge : `#${idx + 1}`}</span>
                <div className="grow">
                  <strong>{b(st.title)}</strong>
                  <div className="small muted">{st.local_address}</div>
                </div>
                <button type="button" className="btn sm" onClick={() => setDriverStop(st)}>{t("driverCard")}</button>
              </div>
            ))}
          </div>
        </section>
        );
      })()}

      {subTab === "ledger" && (() => {
        const expSum = state.trip_expenses[trip.id];
        const payerOptions = trip.members.length
          ? trip.members.map((m) => ({ value: m.username, label: m.display_name }))
          : [{ value: state.user.username, label: state.user.display_name }];
        const payer = payerOptions.some((option) => option.value === expPayer) ? expPayer : state.user.username;
        return (
          <div className="stack-lg">
            <section className="card metric-strip metric-strip-3">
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
                {trip.members.length > 1 && (
                  <div className="row-gap wrap">
                    <small className="muted">{t("expenseSplitAmong")}</small>
                    <div className="chips">
                      {trip.members.map((m) => {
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
          {radar.alerts.length > 0 && (
            <div className="radar-alerts">
              {radar.alerts.map((al) => {
                const ag = agentBy[al.agent];
                return (
                  <div key={al.kind} className="radar-alert" data-sev={al.severity}>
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
          )}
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
        <section className="stack">
          <div className="sec-hd"><h3>{t("flightsStays")}</h3></div>
          {transit.map((i) => (
            <Transit
              key={i.id}
              item={i}
              date={dayDate(i.day)}
              canWrite={canWrite}
              onEdit={() => startEditItem(i)}
              onDelete={() => setItemToDelete(i)}
            />
          ))}
          {stays.map((i) => {
            const stop = routeMap?.stops.find((st) => st.id === i.id);
            return (
              <article key={i.id} className="card pad stay" data-trip-item-id={i.id}>
                <span className="kpi-ic"><BedIcon size={18} /></span>
                <div className="grow"><strong>{b(i.title)}</strong><p className="muted">{b(i.meta)}</p></div>
                {i.badge && <span className="badge tnum">{i.badge}</span>}
                {stop && <button type="button" className="btn sm" onClick={() => setDriverStop(stop)}>{t("driverCard")}</button>}
                {canWrite && (
                  <div className="pass-actions">
                    <button type="button" className="icon-btn sm" onClick={() => startEditItem(i)} aria-label={t("editBooking")} title={t("editBooking")}>
                      <Pencil size={14} strokeWidth={1.65} />
                    </button>
                    <button type="button" className="icon-btn sm trip-del-btn" onClick={() => setItemToDelete(i)} aria-label={t("deleteBooking")} title={t("deleteBooking")}>
                      <Trash2 size={14} strokeWidth={1.65} />
                    </button>
                  </div>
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
          <div className="card list">
            {PACKING_CATEGORIES.map((category) => {
              const group = checklist.filter((c) => (c.packing_category || "") === category.id);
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
              );
            })}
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
                  <li key={i.id} data-trip-item-id={i.id} data-kind={i.kind}>
                    <span className="tnum when">{i.start || "—"}</span>
                    <span className="grow"><strong>{b(i.title)}</strong>{(i.meta.zh || i.meta.en) && <small className="muted"> · {b(i.meta)}</small>}</span>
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
      )}
      {driverStop && (
        <Modal title={t("driverCardTitle")} closeLabel={t("close")} onClose={() => setDriverStop(null)}>
          <div className="driver-card stack">
            <div className="driver-big">{driverStop.local_name}</div>
            <div className="driver-addr">{driverStop.local_address}</div>
            <p className="muted small">{driverStop.local_note}{driverStop.badge ? ` · ${driverStop.badge}` : ""}</p>
            <div className="row-gap end">
              <button type="button" className="btn primary" onClick={() => { navigator.clipboard?.writeText(`${driverStop.local_name}\n${driverStop.local_address}`).catch(() => undefined); toast(t("copied")); }}>
                <CopyIcon size={14} /> {t("copyAddress")}
              </button>
            </div>
          </div>
        </Modal>
      )}
      {share?.tripId === trip.id && (
        <Modal title={t("shareTripPass")} closeLabel={t("close")} onClose={() => setShare(null)}>
          <p className="muted">{t("tripPassReadOnly")}</p>
          <input
            type="url" readOnly aria-label={t("tripShareUrl")}
            value={window.location.origin + share.path} onFocus={(e) => e.currentTarget.select()}
          />
          <div className="row-gap wrap">
            <button type="button" className="btn primary" onClick={async () => {
              const copied = await copyTripPassLink(window.location.origin + share.path);
              toast(t(copied ? "tripPassCopied" : "actionFailed"));
            }}><Copy size={14} strokeWidth={1.65} /> {t("tripPassCopy")}</button>
            <a className="btn" href={share.path} target="_blank" rel="noopener noreferrer">
              <ExternalLink size={14} strokeWidth={1.65} /> {t("previewTripPass")}
            </a>
            <button type="button" className="btn trip-danger" disabled={sharing} onClick={() => void revokeShare()}>
              <Unlink size={14} strokeWidth={1.65} /> {t("revokeTripPass")}
            </button>
          </div>
        </Modal>
      )}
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
              <label className="field">{t("dayIndexLabel")}
                <input type="number" min={1} max={60} value={editingItem.day} onChange={(e) => setEditingItem({ ...editingItem, day: Number(e.target.value) || 1 })} />
              </label>
            </div>
            <label className="field">{t("bookingTitle")}
              <input value={editingItem.title} required maxLength={120} onChange={(e) => setEditingItem({ ...editingItem, title: e.target.value })} />
            </label>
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
      {modal}
      {importModal}
    </div>
  );
}
