import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import {
  BedDouble, CalendarDays, Check, Copy, Download, Eye, FileText, FolderArchive,
  GitBranch, GitMerge, Image as ImageIcon, Lock, MapPin, Moon, Pencil, Plane, Plus, RefreshCw, Sun, TrainFront, Upload, Users, Wallet,
} from "lucide-react";
import { ApiError, newUploadId, sha256 } from "../api";
import { readOrFetchFileBlob } from "../offlineVault";
import { useGuestRefresh } from "../useGuestRefresh";
import { shortDate } from "../time";
import { ALL_TRACKS, travelerName } from "../tripTracks";
import { ledgerPeople } from "../ledgerPeople";
import { tripDocumentsByItem } from "../tripDocuments";
import { tripVaultFileFailure, tripVaultRequestFailure, type TripVaultUploadFailure } from "../tripVaultUpload";
import type { Bi, Locale, PublicTripCoopData, PublicTripCoopItem, Theme, TripDocKind, TripDocument, TripTodo, TripTodoStage } from "../types";
import { Empty, Seg, Select, Switch } from "../ui";
import { copyTripPassLink } from "./copyTripPassLink";
import { Monogram } from "./MascotAvatar";
import { formatBytes } from "../formatBytes";
import { TripConflict, TripVaultFilters, readFileAsDataUrl, TODO_STAGE_FILTERS, TripDocPreviewModal, TripDocumentSummary, TripMemoMarkdown, TripStubButtons, TripTodoEditModal } from "./TripHubPanels";
import { DayTransitTime } from "./DayTransitTime";
import { OrbitMark } from "./Icons";
import "../styles/trip-hub.css";

async function coopFetch<T>(path: string, code: string, method = "GET", body?: unknown, checkId?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (code) headers["X-Orbit-Trip-Code"] = code;
  if (checkId) headers["X-Orbit-Check-Request"] = checkId;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const resp = await fetch(path, {
    method, headers, cache: "no-store",
    signal: typeof AbortSignal.timeout === "function" ? AbortSignal.timeout(method === "GET" ? 15_000 : 120_000) : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const err = (await resp.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch { /* ignore */ }
    throw new ApiError(resp.status, detail);
  }
  return (await resp.json()) as T;
}

export function GuestTripCoopView({
  token,
  t,
  locale,
  theme,
  toggleLang,
  toggleTheme,
}: {
  token: string;
  t: (k: string, vars?: Record<string, string | number>) => string;
  locale: Locale;
  theme: Theme;
  toggleLang: () => void;
  toggleTheme: () => void;
}) {
  const [passcode, setPasscode] = useState("");
  const { attempt, retry } = useGuestRefresh();
  const [interrupted, setInterrupted] = useState(false);
  useEffect(() => {
    // Old versions kept the passcode in the tab across account changes.
    try { sessionStorage.removeItem(`orbit.trip_coop_code.${token}`); } catch { /* unavailable */ }
  }, [token]);
  const [codeDraft, setCodeDraft] = useState("");
  const [codeErr, setCodeErr] = useState("");
  const [guestName, setGuestName] = useState("");
  const pendingCreates = useRef(new Map<string, string>());
  const [stopError, setStopError] = useState("");
  const [todoError, setTodoError] = useState("");
  const [verified, setVerified] = useState("");
  const [data, setData] = useState<PublicTripCoopData | null>(null);
  const latestRead = useRef(0);
  const [unavailable, setUnavailable] = useState(false);
  const [tab, setTab] = useState<"overview" | "vault" | "memo">("overview");
  const [selection, setSelection] = useState<{ track: string; roster?: string }>();
  const staleTrack = !!selection && selection.roster !== data?.trip?.roster_token;
  // A removed track must not silently keep filtering a refreshed itinerary.
  const activeTrack = staleTrack ? ALL_TRACKS : selection?.track ?? ALL_TRACKS;
  const rosterChanged = staleTrack && !!data?.allow_write;
  const reviewNotice = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    if (rosterChanged && stopError === "tripReviewRoster") reviewNotice.current?.focus();
  }, [rosterChanged, stopError]);
  function selectTrack(track: string) {
    setSelection({ track, roster: data?.trip?.roster_token });
    setStopError("");
  }
  const [copiedMsg, setCopiedMsg] = useState("");
  const [previewDoc, setPreviewDoc] = useState<TripDocument | null>(null);
  const [downloadId, setDownloadId] = useState<string>();
  const [downloadFailed, setDownloadFailed] = useState(false);

  // Itinerary quick add state
  const [stopDay, setStopDay] = useState(1);
  const [stopKind, setStopKind] = useState<"activity" | "transit" | "stay">("activity");
  const [stopTime, setStopTime] = useState("");
  const [stopTitle, setStopTitle] = useState("");
  const [addingStop, setAddingStop] = useState(false);

  // Vault state
  const [docFilter, setDocFilter] = useState<"all" | TripDocKind>("all");
  const [autoExtract, setAutoExtract] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [failedUploads, setFailedUploads] = useState<TripVaultUploadFailure[]>([]);

  // Todos & Memo state
  const [stageFilter, setStageFilter] = useState<"all" | TripTodoStage>("all");
  const [todoTitle, setTodoTitle] = useState("");
  const [todoStage, setTodoStage] = useState<TripTodoStage>("pre_trip");
  const [addingTodo, setAddingTodo] = useState(false);
  const [editingTodo, setEditingTodo] = useState<TripTodo | null>(null);
  const [editingMemo, setEditingMemo] = useState(false);
  const [memoDraft, setMemoDraft] = useState("");
  const [memoBase, setMemoBase] = useState<string>();
  const [updateError, setUpdateError] = useState("");
  const [savingMemo, setSavingMemo] = useState(false);

  const bi = useCallback((val?: Bi) => {
    if (!val) return "";
    return val[locale] || val[locale === "zh" ? "en" : "zh"] || "";
  }, [locale]);

  const effectiveGuest = guestName.trim() || (locale === "zh" ? "同行伙伴" : "Companion");

  const loadCoop = useCallback(async (codeToUse: string, checkId?: string) => {
    if (!token) {
      setUnavailable(true);
      return;
    }
    const request = ++latestRead.current;
    try {
      const payload = await coopFetch<PublicTripCoopData & { confirmed?: { kind: string; request_id: string } }>(
        `/api/public/trip-coop/${encodeURIComponent(token)}`, codeToUse, "GET", undefined, checkId,
      );
      if (request !== latestRead.current) return;
      setData(payload);
      if (payload.trip) setSelection(current => current ?? { track: ALL_TRACKS, roster: payload.trip?.roster_token });
      if ((tab === "memo" && !payload.include_memo) || (tab === "vault" && !payload.include_vault)) setTab("overview");
      if (!payload.allow_write || !payload.include_memo) setEditingTodo(null);
      setPreviewDoc((current) => current && payload.documents?.some((doc) => doc.id === current.id) ? current : null);
      setUnavailable(false);
      setCodeErr("");
      setInterrupted(false);
      if (!payload.locked) setCodeDraft("");
      if (checkId && payload.confirmed?.request_id === checkId) return payload.confirmed.kind;
    } catch (err) {
      if (request !== latestRead.current) return;
      setPreviewDoc(null);
      setData(null);
      setInterrupted(!(err instanceof ApiError && [401, 403, 404, 410].includes(err.status)));
      if (err instanceof ApiError && err.status === 401) {
        setUnavailable(false);
        setCodeErr(t("guestCoopWrongCode"));
        setData({ locked: true });
      } else {
        setUnavailable(true);
      }
    }
  }, [token, t, tab]);

  // Discard the old authorization before the browser can paint a restored tab.
  useLayoutEffect(() => {
    setData(null);
    setVerified("");
    setPreviewDoc(null);
    setUnavailable(false);
    setInterrupted(false);
  }, [attempt, token]);

  useLayoutEffect(() => {
    void loadCoop(passcode);
    return () => { latestRead.current++; };
  }, [loadCoop, passcode, tab, attempt]);

  const vaultOpen = tab === "vault" && !!data?.include_vault && !data?.locked;
  useEffect(() => {
    if (!vaultOpen && !interrupted) return;
    function refreshVisible() {
      if (document.visibilityState === "visible" && navigator.onLine) void loadCoop(passcode);
    }
    const timer = vaultOpen ? window.setInterval(refreshVisible, 45_000) : undefined;
    // The service worker may still be offline when the page receives "online".
    let reconnect: number | undefined;
    const resume = () => {
      window.clearTimeout(reconnect);
      reconnect = window.setTimeout(refreshVisible, 350);
    };
    window.addEventListener("online", resume);
    return () => {
      window.clearInterval(timer);
      window.clearTimeout(reconnect);
      window.removeEventListener("online", resume);
    };
  }, [vaultOpen, loadCoop, passcode, interrupted]);

  async function downloadDocument(doc: TripDocument) {
    if (downloadId) return;
    setDownloadId(doc.id);
    setDownloadFailed(false);
    try {
      const { blob } = await readOrFetchFileBlob(doc.file_url, passcode);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = doc.original_name || doc.title + "." + doc.ext;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(link.href), 30_000);
    } catch {
      setDownloadFailed(true);
      await loadCoop(passcode);
    } finally {
      setDownloadId(undefined);
    }
  }

  // Only unconfirmed submissions in this link's mounted page share an ID.
  // A confirmed submission, even with identical text, starts a new entry next time.
  async function createOnce<T>(kind: "items" | "todos" | "documents", body: object, file?: File) {
    const fileKey = file && (crypto.subtle ? await sha256(await file.arrayBuffer()) : [file.size, file.lastModified]);
    const key = JSON.stringify([kind, body, fileKey], (name, value) => name === "data_url" ? undefined : value);
    const id = pendingCreates.current.get(key) ?? newUploadId();
    pendingCreates.current.set(key, id);
    setVerified("");
    let result: T | undefined;
    try {
      result = await coopFetch<T>(`/api/public/trip-coop/${encodeURIComponent(token)}/${kind}`,
        passcode, "POST", { ...body, request_id: id });
    } catch (err) {
      // Ask about this exact submission. Never guess from a matching filename or title.
      const uncertain = writeError(err) === "guestCoopUnconfirmed";
      const confirmed = await loadCoop(passcode, uncertain ? id : undefined);
      if (confirmed !== kind) throw err;
      setVerified(kind);
    }
    if (result && !file) await loadCoop(passcode);
    pendingCreates.current.delete(key);
    return result;
  }

  function writeError(err: unknown) {
    if (err instanceof ApiError) {
      if (err.status === 429) return "tooMany";
      if (err.status === 409) return err.message === "project members changed" ? "tripReviewRoster" : "guestCoopChanged";
      if (err.status < 500 && err.status !== 408) return "actionFailed";
    }
    return "guestCoopUnconfirmed";
  }

  async function handleAddStop() {
    if (!stopTitle.trim() || addingStop || rosterChanged) return;
    setAddingStop(true);
    setStopError("");
    try {
      await createOnce("items", {
        kind: stopKind,
        members_version: selection?.roster,
        day_index: Math.max(1, Math.min(60, stopDay || 1)),
        start_time: stopTime,
        title: stopTitle.trim(),
        guest_name: effectiveGuest,
        travelers: activeTrack !== ALL_TRACKS && stopKind === "transit" ? [activeTrack] : [],
      });
      setStopTitle("");
      setStopTime("");
    } catch (err) {
      setStopError(writeError(err));
    } finally {
      setAddingStop(false);
    }
  }

  async function handleUploadDocs(files: FileList | null) {
    if (!files || !files.length || uploading || rosterChanged) return;
    setUploading(true);
    setFailedUploads([]);
    const failures: TripVaultUploadFailure[] = [];
    const fail = (failure: TripVaultUploadFailure) => { failures.push(failure); setFailedUploads([...failures]); };
    const batch = Array.from(files);
    try {
      for (const file of batch) {
        const isPdf = file.type === "application/pdf" || /\.pdf$/i.test(file.name);
        try {
          const invalid = tripVaultFileFailure(file);
          if (invalid) { fail(invalid); continue; }
          const dataUrl = await readFileAsDataUrl(file);
          const result = await createOnce<{ document: TripDocument }>(
            "documents", {
              filename: file.name,
              mime_type: isPdf ? "application/pdf" : file.type,
              data_url: dataUrl,
              auto_parse: autoExtract,
              auto_commit: autoExtract,
              guest_name: effectiveGuest,
              members_version: selection?.roster,
              travelers: activeTrack !== ALL_TRACKS ? [activeTrack] : undefined,
            }, file,
          );
          if (docFilter !== "all" && docFilter !== result?.document.doc_kind) setDocFilter("all");
        } catch (error) {
          const failure = tripVaultRequestFailure(file, error);
          if (writeError(error) === "guestCoopUnconfirmed") failure.reason = "guestCoopUnconfirmedFile";
          fail(failure);
          if (error instanceof ApiError && error.status === 409 && error.message === "project members changed") {
            for (const remaining of batch.slice(batch.indexOf(file) + 1)) fail({ name: remaining.name, reason: "tripReviewRoster" });
            break;
          }
          if (error instanceof ApiError && [401, 403, 404, 410].includes(error.status)) break;
        }
      }
      setFailedUploads(failures);
      if (failures.length < batch.length) await loadCoop(passcode);
    } finally {
      setUploading(false);
    }
  }

  async function handleAddTodo() {
    if (!todoTitle.trim() || addingTodo) return;
    setAddingTodo(true);
    setTodoError("");
    try {
      await createOnce("todos", {
        title: todoTitle.trim(),
        stage: todoStage,
        assignee: effectiveGuest,
        guest_name: effectiveGuest,
      });
      setTodoTitle("");
      if (stageFilter !== "all" && stageFilter !== todoStage) setStageFilter("all");
    } catch (err) {
      setTodoError(writeError(err));
    } finally {
      setAddingTodo(false);
    }
  }

  async function handleToggleTodo(td: TripTodo) {
    if (!data?.allow_write) return;
    setUpdateError("");
    try {
      await coopFetch(`/api/public/trip-coop/${encodeURIComponent(token)}/todos/${td.id}`, passcode, "PATCH", {
        done: !td.done, base_version: td.version,
      });
      await loadCoop(passcode);
    } catch (err) {
      await loadCoop(passcode);
      if (err instanceof ApiError && err.status === 409) {
        setUpdateError(t("tripVersionConflict"));
      } else setUpdateError(t("actionFailed"));
    }
  }

  async function handleSaveMemo() {
    setUpdateError("");
    setSavingMemo(true);
    try {
      await coopFetch(`/api/public/trip-coop/${encodeURIComponent(token)}/memo`, passcode, "PUT", {
        body_md: memoDraft, base_version: memoBase,
        guest_name: effectiveGuest,
      });
      setEditingMemo(false);
      await loadCoop(passcode);
    } catch (err) {
      await loadCoop(passcode);
      if (!(err instanceof ApiError && err.status === 409)) setUpdateError(t("tripDraftNotStored"));
    } finally {
      setSavingMemo(false);
    }
  }

  if (unavailable) {
    return (
      <div className="guest-coop-screen">
        <div className="guest-coop-shell">
          <header className="guest-coop-topbar">
            <a href="/" className="guest-coop-brand"><OrbitMark size={20} /> Orbit</a>
            <div className="row-gap">
              <button type="button" className="top-pill" onClick={toggleLang}>{t("tripPassLanguage")}</button>
              <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>
                {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
              </button>
            </div>
          </header>
          <section className="card pad stack" role="alert">
            <Empty>{t(interrupted ? "guestCoopOffline" : "guestCoopUnavailable")}</Empty>
            {interrupted && <button type="button" className="btn" onClick={retry}>{t("workspaceRetry")}</button>}
          </section>
        </div>
      </div>
    );
  }

  if (!data || data.locked) {
    return (
      <div className="guest-coop-screen">
        <div className="guest-coop-shell">
          <header className="guest-coop-topbar">
            <a href="/" className="guest-coop-brand"><OrbitMark size={20} /> Orbit</a>
            <div className="row-gap">
              <button type="button" className="top-pill" onClick={toggleLang}>{t("tripPassLanguage")}</button>
              <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>
                {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
              </button>
            </div>
          </header>
          {!data && <div role="status"><Empty>{t("loading")}</Empty></div>}
          {data?.locked && (
            <section className="card pad stack guest-coop-lock-card" style={{ marginInline: "auto" }}>
              <div className="row-gap">
                <Lock size={18} strokeWidth={1.8} />
                <strong>{bi(data.title) || t("guestCoopBadge")}</strong>
              </div>
              <h3>{t("guestCoopLockedTitle")}</h3>
              <p className="muted small">{t("guestCoopLockedHint")}</p>
              <form
                className="stack"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!codeDraft.trim()) return;
                  if (codeDraft.trim() === passcode) retry();
                  else setPasscode(codeDraft.trim());
                }}
              >
                <input
                  type="password"
                  aria-label={t("guestCoopLockedTitle")}
                  autoComplete="off"
                  value={codeDraft}
                  onChange={(e) => setCodeDraft(e.target.value)}
                  placeholder="••••"
                  autoFocus
                  required
                />
                {codeErr && <p className="chat-error">{codeErr}</p>}
                <button type="submit" className="btn primary">{t("guestCoopUnlockBtn")}</button>
              </form>
            </section>
          )}
        </div>
      </div>
    );
  }

  const trip = data.trip!;
  const canEdit = Boolean(data.allow_write);
  const allItems = data.items ?? [];
  const rawRoster = trip.travelers && trip.travelers.length > 0
    ? trip.travelers
    : trip.members.map((m) => ({ username: m.username, display_name: m.display_name, role: m.role }));
  const tripPeople = ledgerPeople([], t, rawRoster, "tripTrackNameOnly");
  const roster = rawRoster.map(p => ({ ...p, display_name: tripPeople.label(p.username) }));
  const trackIndexByUser = new Map<string, number>(roster.map((tv, idx) => [tv.username, idx]));
  const matchesTrack = (travelers?: string[]) => activeTrack === ALL_TRACKS || !travelers || travelers.length === 0 || travelers.includes(activeTrack);
  const items = allItems.filter((it) => matchesTrack(it.travelers));
  const convergences = (data.convergences ?? []).filter(cv => cv.day > 0 &&
    (activeTrack === ALL_TRACKS || cv.travelers.includes(activeTrack)));
  const docs = data.documents ?? [];
  const todos = data.todos ?? [];
  const memoConflict = !!memoBase && memoBase !== data.memo?.version;
  const memo = data.memo ?? { body_md: "", updated_by: "", updated_at: 0 };
  const docByItem = tripDocumentsByItem(docs);
  const itemById = new Map(allItems.map((item) => [item.id, item]));

  const daySet = new Set(convergences.map(cv => cv.day));
  for (const it of items) {
    const startD = Math.max(1, it.day || 1);
    daySet.add(startD);
    if (it.kind === "stay" && it.end_day && it.end_day > startD) {
      for (let d = startD; d <= Math.min(60, it.end_day); d++) daySet.add(d);
    }
  }
  const days = Array.from(daySet).sort((a, bNum) => a - bNum);
  const dayDate = (n: number) => (trip.start_date ? new Date(Date.parse(trip.start_date) + (n - 1) * 86400000).toISOString().slice(0, 10) : "");

  const navOptions: { id: "overview" | "vault" | "memo"; label: string; shortLabel: string }[] = [
    { id: "overview", label: t("tripTabOverview"), shortLabel: t("tripTabOverviewShort") },
  ];
  if (data.include_vault) {
    navOptions.push({ id: "vault", label: `${t("tripTabVault")} (${docs.length})`, shortLabel: t("tripTabVaultShort") });
  }
  if (data.include_memo) {
    navOptions.push({ id: "memo", label: `${t("tripTabMemo")} (${todos.filter((x) => !x.done).length})`, shortLabel: t("tripTabMemoShort") });
  }

  const visibleDocs = docFilter === "all" ? docs : docs.filter((d) => d.doc_kind === docFilter);
  const visibleTodos = stageFilter === "all" ? todos : todos.filter((td) => td.stage === stageFilter);

  return (
    <div className="guest-coop-screen">
      <div className="guest-coop-shell">
        <header className="guest-coop-topbar">
          <a href="/" className="guest-coop-brand"><OrbitMark size={20} /> Orbit</a>
          <div className="row-gap wrap">
            {canEdit && (
              <label className="guest-coop-nick">
                <Users size={13} strokeWidth={1.75} />
                <span className="muted">{t("guestCoopNicknameLabel")}:</span>
                <input
                  value={guestName}
                  onChange={(e) => setGuestName(e.target.value)}
                  disabled={addingStop || addingTodo || uploading}
                  placeholder={t("guestCoopNicknamePh")}
                  maxLength={32}
                />
              </label>
            )}
            <button type="button" className="top-pill" onClick={toggleLang}>{t("tripPassLanguage")}</button>
            <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>
              {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
            </button>
          </div>
        </header>

        <section className="card pad guest-coop-hero">
          <div className="stack" style={{ gap: 8 }}>
            <div className="row-gap wrap">
              <span className="badge pin"><Users size={12} /> {t("guestCoopBadge")}</span>
              <span className={`badge${canEdit ? " shield" : ""}`}>
                {canEdit ? t("guestCoopEditableBadge") : t("guestCoopReadOnlyBadge")}
              </span>
              <span className="badge tnum">{trip.timezone} · {trip.tz_offset}</span>
            </div>
            <h1>{bi(trip.name)}</h1>
            <div className="row-gap wrap muted small">
              {bi(trip.destination) && <span><MapPin size={14} /> {bi(trip.destination)}</span>}
              {(trip.start_date || trip.end_date) && (
                <span className="tnum"><CalendarDays size={14} /> {shortDate(trip.start_date, locale)} – {shortDate(trip.end_date, locale)}</span>
              )}
            </div>
          </div>
          <div className="row-gap wrap">
            {data.linked_ledger_path && (
              <a className="btn sm" href={data.linked_ledger_path} target="_blank" rel="noopener noreferrer">
                <Wallet size={14} strokeWidth={1.75} /> {t("guestCoopOpenLedger")}
              </a>
            )}
            <button
              type="button"
              className="btn sm"
              onClick={async () => {
                const ok = await copyTripPassLink(window.location.href);
                setCopiedMsg(ok ? t("tripPassCopied") : "");
                window.setTimeout(() => setCopiedMsg(""), 2000);
              }}
            >
              <Copy size={14} strokeWidth={1.75} /> {copiedMsg || t("tripPassCopy")}
            </button>
          </div>
        </section>

        <div className="guest-traveler-strip" data-review={rosterChanged}>
          {rosterChanged && tab !== "memo" && <p className="notice warn small" role="alert" ref={reviewNotice} tabIndex={-1}>{t("tripChooseTrackAgain")}</p>}
          {((tab === "overview" || (canEdit && tab === "vault" && autoExtract)) && roster.length >= 2 ||
              (rosterChanged && tab !== "memo")) ? (
            <section className="trip-track-bar" aria-label={t("tripTrackBarLabel")}>
              <div className="trip-track-bar-main">
                <div className="trip-track-pills">
                  <span className="trip-track-label"><Users size={13} strokeWidth={1.75} /> {t("tripTrackBarLabel")}</span>
                  <button
                    type="button"
                    className="trip-track-tab"
                    data-on={!rosterChanged && activeTrack === ALL_TRACKS}
                    aria-pressed={!rosterChanged && activeTrack === ALL_TRACKS}
                    onClick={() => selectTrack(ALL_TRACKS)}
                  >
                    <span>{t("tripTrackAll")}</span>
                    <span className="trip-track-cnt tnum">{allItems.length}</span>
                  </button>
                  {roster.map((tv, idx) => {
                    const cnt = allItems.filter((it) => !it.travelers || it.travelers.length === 0 || it.travelers.includes(tv.username)).length;
                    return (
                      <button
                        key={tv.username}
                        type="button"
                        className="trip-track-tab"
                        data-track-idx={idx % 4}
                        data-qualified={tripPeople.needsReview(tv.username)}
                        data-on={!rosterChanged && activeTrack === tv.username}
                        aria-pressed={!rosterChanged && activeTrack === tv.username}
                        title={t("tripTrackOnlyOne", { name: tv.display_name })}
                        onClick={() => selectTrack(tv.username)}
                      >
                        <i className="trip-track-dot" />
                        <span>{t("tripTrackOnlyOne", { name: tv.display_name })}</span>
                        <span className="trip-track-cnt tnum">{cnt}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            </section>
          ) : (
            <div className="chips">
              {roster.map((m) => (
                <span key={m.username} className="chip">
                  <Monogram name={m.display_name} size={18} />
                  <span>{m.display_name}</span>
                </span>
              ))}
            </div>
          )}
        </div>

        {navOptions.length > 1 && (
          <div className="guest-coop-nav">
            <Seg value={tab} label={bi(trip.name)} onChange={setTab} options={navOptions} />
          </div>
        )}

        {tab === "overview" && (
          <div className="stack">
            {days.length === 0 && <section className="card pad"><Empty>{t("noStops")}</Empty></section>}
            {days.map((dNum) => {
              const dItems = items.filter((it) => (it.day || 1) === dNum);
              const dayConverge = convergences.filter(c => c.day === dNum);
              const tonightStays = items.filter((it) => it.kind === "stay" && dNum >= (it.day || 1) && dNum < Math.max(it.end_day || 0, (it.day || 1) + 1));
              const checkoutStays = items.filter((it) => it.kind === "stay" && (it.end_day || 0) > (it.day || 1) && it.end_day === dNum);
              return (
                <section key={dNum} className="card day">
                  <header>
                    <strong>{t("dayN", { n: dNum })}</strong>
                    <small className="tnum">{shortDate(dayDate(dNum), locale)}</small>
                  </header>
                  {dayConverge.map((cv, cIdx) => (
                    <div key={cIdx} className="trip-converge-banner" data-kind={cv.kind}>
                      <div className="trip-converge-top">
                        <span className="trip-converge-tag">
                          {cv.kind === "meetup" ? <GitMerge size={12} /> : <GitBranch size={12} />}
                          {t(cv.kind === "meetup" ? "tripConvergeMeetupTag" : "tripConvergeSplitTag")}
                        </span>
                        <strong>{bi(cv.title)}</strong>
                      </div>
                      <p>{bi(cv.detail)}</p>
                    </div>
                  ))}
                  {tonightStays.map((st) => {
                    const totalN = Math.max(1, Math.max(st.end_day || 0, (st.day || 1) + 1) - (st.day || 1));
                    const curN = dNum - (st.day || 1) + 1;
                    return (
                      <div key={`stay-${st.id}-${dNum}`} className="day-stay-banner">
                        <BedDouble size={13} strokeWidth={1.75} />
                        <strong>{t("tripStayTonightBanner", { cur: curN, total: totalN, title: bi(st.title) })}</strong>
                      </div>
                    );
                  })}
                  {checkoutStays.map((st) => (
                    <div key={`out-${st.id}-${dNum}`} className="day-stay-banner is-checkout">
                      <BedDouble size={13} strokeWidth={1.75} />
                      <span>{t("tripStayCheckoutBanner", { time: st.end || "11:00", title: bi(st.title) })}</span>
                    </div>
                  ))}
                  <ol>
                    {dItems.map((it: PublicTripCoopItem) => {
                      const note = it.location_note?.[locale] ?? bi(it.meta);
                      const KindIcon = it.kind === "transit" ? (it.transport_mode === "rail" ? TrainFront : Plane)
                        : (it.kind === "stay" ? BedDouble : MapPin);
                      const assigned = it.travelers ?? [];
                      return (
                        <li key={it.id} data-kind={it.kind} data-transport={it.transport_mode}>
                          {it.kind === "transit" ? <DayTransitTime item={{ ...it, date: dayDate(dNum) }} t={t} />
                            : <span className="tnum when">{it.start || "—"}</span>}
                          <span className="day-row-main">
                            <span className="day-row-head">
                              <KindIcon size={13} strokeWidth={1.75} />
                              {it.badge && <span className="badge tnum">{it.badge}</span>}
                              {(roster.length >= 2 || assigned.length > 0) && (
                                assigned.length === 0 ? (
                                  <span className="trip-track-pill is-shared">{t("tripTrackSharedBadge")}</span>
                                ) : (
                                  assigned.map((u) => {
                                    const tIdx = trackIndexByUser.get(u);
                                    if (tIdx === undefined) return <span key={u} className="trip-track-pill">{travelerName(u, t, t("tripFormerTraveler"))}</span>;
                                    const dName = roster[tIdx].display_name;
                                    return (
                                      <span key={u} className="trip-track-pill" data-track-idx={tIdx % 4}>
                                        <i className="trip-track-dot" /> {dName}
                                      </span>
                                    );
                                  })
                                )
                              )}
                              <strong>{bi(it.title)}</strong>
                            </span>
                            {it.address && <small className="day-row-sub">{it.address}</small>}
                            {note && <small className="day-row-sub">{note}</small>}
                          </span>
                          <TripStubButtons docs={docByItem.get(it.id) ?? []} label={t("tripStubBtn")} onOpen={setPreviewDoc} />
                        </li>
                      );
                    })}
                  </ol>
                </section>
              );
            })}

            {canEdit && (
              <section className="card pad stack">
                <strong>{t("guestCoopAddStopTitle")}</strong>
                {!rosterChanged && roster.length > 1 && <small className="muted" style={{ overflowWrap: "anywhere" }}>
                  {t("tripTrackAssignLabel")} · {stopKind === "transit" && activeTrack !== ALL_TRACKS
                    ? tripPeople.label(activeTrack) : t("tripTrackSharedBadge")}
                </small>}
                <form className="trip-todo-form" onSubmit={(e) => { e.preventDefault(); void handleAddStop(); }}>
                  <input
                    value={stopTitle}
                    disabled={addingStop}
                    onChange={(e) => { setStopTitle(e.target.value); setVerified(""); setStopError(""); }}
                    placeholder={t("addStop")}
                    maxLength={120}
                    required
                  />
                  <Select
                    ariaLabel={t("bookingKind")}
                    value={stopKind}
                    onChange={(v) => setStopKind(v as "activity" | "transit" | "stay")}
                    options={[
                      { value: "activity", label: t("kindActivity") },
                      { value: "transit", label: t("kindTransit") },
                      { value: "stay", label: t("kindStay") },
                    ]}
                  />
                  <div className="row-gap">
                    <input
                      type="number"
                      min={1}
                      max={60}
                      value={stopDay}
                      onChange={(e) => setStopDay(Number(e.target.value) || 1)}
                      aria-label={t("dayIndexLabel")}
                      style={{ width: 64 }}
                    />
                    <input
                      type="time"
                      value={stopTime}
                    disabled={addingStop}
                      onChange={(e) => setStopTime(e.target.value)}
                      aria-label={t("start")}
                    />
                  </div>
                  <button type="submit" className="btn primary sm" disabled={addingStop || rosterChanged || !stopTitle.trim()}>
                    <Plus size={14} /> {t("guestCoopAddStopBtn")}
                  </button>
                </form>
                {verified === "items" && <p className="small" role="status">{t("guestCoopVerified")}</p>}
                {stopError && !rosterChanged && <p role="alert" className="notice warn small">{t(stopError)}</p>}
              </section>
            )}
          </div>
        )}

        {tab === "vault" && data.include_vault && (
          <section className="card pad stack">
            <div className="row-gap wrap">
              <div className="grow">
                <h3 className="guest-coop-sec-title"><FolderArchive size={16} strokeWidth={1.75} /> {t("tripVaultTitle")}</h3>
                <p className="muted small">{t("tripGuestVaultScope")}</p>
              </div>
              {canEdit && (
                <label className="row-gap small">
                  <span>{t("tripVaultAutoExtract")}</span>
                  <Switch checked={autoExtract} onChange={setAutoExtract} label={t("tripVaultAutoExtract")} />
                </label>
              )}
            </div>

            {canEdit && (
              <label className="trip-vault-dropzone">
                <span className="trip-vault-drop-ic"><Upload size={18} /></span>
                <strong>{uploading ? t("tripVaultUploading") : t("tripVaultUploadBtn")}</strong>
                <span className="small">{t("tripGuestUploadShared")}</span>
                <span className="muted small">{t("tripVaultDropHint")}</span>
                <input
                  type="file"
                  accept="application/pdf,.pdf,image/png,image/jpeg,image/webp"
                  multiple
                  disabled={uploading || rosterChanged}
                  onChange={(e) => {
                    void handleUploadDocs(e.currentTarget.files);
                    e.currentTarget.value = "";
                  }}
                />
              </label>
            )}

            {canEdit && verified === "documents" && !failedUploads.length && <p className="small" role="status">{t("guestCoopVerified")}</p>}
            {canEdit && failedUploads.length > 0 && (
              <div role="status" className="notice warn small">
                <strong>{t("guestCoopCheckFiles")}</strong>
                <ul>{failedUploads.map((failure, index) => <li key={index} style={{ overflowWrap: "anywhere" }}><strong>{failure.name}</strong> · {t(failure.reason)}</li>)}</ul>
              </div>
            )}
            <div className="row-gap wrap">
              <TripVaultFilters docs={docs} filter={docFilter} onChange={setDocFilter} t={t} />
              <button type="button" className="btn sm" onClick={() => void loadCoop(passcode)}>
                <RefreshCw size={14} /> {t("tripRefreshDocuments")}
              </button>
            </div>
            {!visibleDocs.length && docs.length > 0 ? (
              <div role="status">
                <Empty>{t("tripVaultFilterEmpty")}</Empty>
                <button type="button" className="btn sm" onClick={() => setDocFilter("all")}>{t("tripVaultShowAll")}</button>
              </div>
            ) : !visibleDocs.length ? (
              <Empty>{t("tripGuestVaultEmpty")}</Empty>
            ) : (
              <div className="trip-doc-grid">
                {downloadFailed && <p role="alert" className="notice warn">{t("guestFileRetry")}</p>}
                {visibleDocs.map((doc) => {
                  const isPdf = doc.ext === "pdf" || doc.mime_type === "application/pdf";
                  return (
                    <article key={doc.id} className="trip-doc-card">
                      <div>
                        <div className="trip-doc-top">
                          <span className="trip-doc-icon" data-ext={isPdf ? "pdf" : "img"}>
                            {isPdf ? <FileText size={18} /> : <ImageIcon size={18} />}
                          </span>
                          <div className="trip-doc-body">
                            <strong>{doc.title}</strong>
                            <div className="trip-doc-sub tnum">
                              {doc.ext.toUpperCase()} · {formatBytes(doc.byte_size)} · {t("tripDocUploadedBy", { who: doc.uploader_name })}
                            </div>
                          </div>
                        </div>
                        <TripDocumentSummary doc={doc} itemById={itemById} b={bi} />
                        <div className="trip-doc-badges">
                          <span className="badge">{t(`tripDocKind_${doc.doc_kind}`)}</span>
                        </div>
                      </div>
                      <footer className="trip-doc-foot">
                        <div className="row-gap wrap">
                          <button type="button" className="btn sm" onClick={() => setPreviewDoc(doc)}>
                            <Eye size={13} /> {t("tripDocPreview")}
                          </button>
                          <button type="button" className="btn sm" disabled={!!downloadId} onClick={() => void downloadDocument(doc)}>
                            <Download size={13} /> {t(downloadId === doc.id ? "loading" : "tripDocDownload")}
                          </button>
                        </div>
                      </footer>
                    </article>
                  );
                })}
              </div>
            )}
          </section>
        )}

        {tab === "memo" && data.include_memo && (
          <div className="trip-todos-memo-grid">
            {updateError && <p className="notice warn" role="alert">{updateError}</p>}
            <section className="card pad stack">
              <div className="row-gap wrap">
                <div className="grow">
                  <h3>{t("tripTodosTitle")}</h3>
                  <p className="muted small">{t("tripTodosSubtitle")}</p>
                </div>
                <span className="badge tnum">{t("tripTodoOpenCount", { open: todos.filter((x) => !x.done).length, total: todos.length })}</span>
              </div>
              <div className="chips">
                {TODO_STAGE_FILTERS.map((st) => (
                  <button key={st.id} type="button" className="chip pick" data-on={stageFilter === st.id} onClick={() => setStageFilter(st.id)}>
                    {t(st.labelKey)}
                  </button>
                ))}
              </div>
              {canEdit && (
                <form className="row-gap wrap" onSubmit={(e) => { e.preventDefault(); void handleAddTodo(); }}>
                  <input
                    className="grow"
                    value={todoTitle}
                    disabled={addingTodo}
                    onChange={(e) => { setTodoTitle(e.target.value); setVerified(""); setTodoError(""); }}
                    placeholder={t("tripTodoAddPh")}
                    maxLength={160}
                    required
                  />
                  <div style={{ width: 132 }}>
                    <Select
                      ariaLabel={t("tripTodosTitle")}
                      value={todoStage}
                      onChange={(v) => setTodoStage(v as TripTodoStage)}
                      options={[
                        { value: "pre_trip", label: t("tripTodoStage_pre_trip") },
                        { value: "booking", label: t("tripTodoStage_booking") },
                        { value: "on_trip", label: t("tripTodoStage_on_trip") },
                        { value: "return", label: t("tripTodoStage_return") },
                      ]}
                    />
                  </div>
                  <button type="submit" className="btn primary sm" disabled={addingTodo || !todoTitle.trim()}>
                    <Plus size={14} /> {t("tripTodoAddBtn")}
                  </button>
                </form>
              )}
              {canEdit && verified === "todos" && <p className="small" role="status">{t("guestCoopVerified")}</p>}
              {canEdit && todoError && <p role="alert" className="notice warn small">{t(todoError)}</p>}
              <div className="card list">
                {visibleTodos.length === 0 ? (
                  <Empty>{t("tripTodoEmpty")}</Empty>
                ) : (
                  visibleTodos.map((td) => (
                    <div key={td.id} className="trip-todo-row">
                      <label className="check">
                        <input type="checkbox" checked={td.done} disabled={!canEdit} onChange={() => void handleToggleTodo(td)} />
                        <span className="box"><Check size={13} strokeWidth={2} /></span>
                      </label>
                      <div className="trip-todo-main">
                        <div className="trip-todo-title" data-done={td.done}>{td.title}</div>
                        <div className="trip-todo-meta">
                          <span className="badge">{t(`tripTodoStage_${td.stage}`)}</span>
                          {td.assignee && <span>@{td.assignee}</span>}
                        </div>
                      </div>
                      {canEdit && <button type="button" className="icon-btn sm" onClick={() => setEditingTodo(td)} aria-label={t("tripTodoEdit")} title={t("tripTodoEdit")}><Pencil size={14} /></button>}
                    </div>
                  ))
                )}
              </div>
              {editingTodo && canEdit && <TripTodoEditModal todo={editingTodo} latest={todos.find(td => td.id === editingTodo.id)} t={t} onClose={() => setEditingTodo(null)} onSave={async (changes) => {
                try { await coopFetch(`/api/public/trip-coop/${encodeURIComponent(token)}/todos/${editingTodo.id}`, passcode, "PATCH", changes); }
                catch (err) { await loadCoop(passcode); throw err; }
                await loadCoop(passcode);
              }} />}
            </section>

            <section className="card pad stack">
              <div className="row-gap wrap">
                <div className="grow">
                  <h3>{t("tripMemoTitle")}</h3>
                  <p className="muted small">
                    {memo.updated_by ? t("tripMemoUpdatedMeta", { who: memo.updated_by }) : t("tripMemoSubtitle")}
                  </p>
                </div>
                {canEdit && !editingMemo && (
                  <button
                    type="button"
                    className="btn sm"
                    onClick={() => {
                      setMemoBase(data.memo?.version);
                      setMemoDraft(memo.body_md);
                      setEditingMemo(true);
                    }}
                  >
                    <Pencil size={13} /> {t("tripMemoEditBtn")}
                  </button>
                )}
              </div>
              {editingMemo ? (
                <div className="stack">
                  {memoConflict && <TripConflict t={t} latest={memo.body_md} retain={() => setMemoBase(data.memo?.version)}
                    adopt={() => { setMemoDraft(memo.body_md); setMemoBase(data.memo?.version); }} />}
                  <textarea
                    className="area trip-memo-area"
                    rows={8}
                    value={memoDraft}
                    onChange={(e) => setMemoDraft(e.target.value)}
                    placeholder={t("tripMemoPlaceholder")}
                  />
                  <div className="row-gap end">
                    <button type="button" className="btn sm" onClick={() => setEditingMemo(false)} disabled={savingMemo}>{t("cancel")}</button>
                    <button type="button" className="btn primary sm" onClick={() => void handleSaveMemo()} disabled={savingMemo || memoConflict}>
                      <Check size={14} /> {t("tripMemoSaveBtn")}
                    </button>
                  </div>
                </div>
              ) : (
                <div className="trip-memo-pad">
                  {memo.body_md.trim() ? <TripMemoMarkdown markdown={memo.body_md} /> : <p className="muted small">{t("tripMemoEmpty")}</p>}
                </div>
              )}
            </section>
          </div>
        )}

        <TripDocPreviewModal doc={docs.find((d) => d.id === previewDoc?.id) ?? null} codeParam={passcode} t={t} onClose={() => setPreviewDoc(null)} />
      </div>
    </div>
  );
}
