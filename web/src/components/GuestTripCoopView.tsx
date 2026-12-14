import { useCallback, useEffect, useRef, useState } from "react";
import {
  BedDouble, CalendarDays, Check, Copy, Download, Eye, FileText, FolderArchive,
  GitBranch, GitMerge, Image as ImageIcon, Lock, MapPin, Moon, Pencil, Plane, Plus, RefreshCw, Sun, Upload, Users, Wallet,
} from "lucide-react";
import { ApiError } from "../api";
import { forgetDeniedSnapshot, readApiJsonSnapshot, saveApiJsonSnapshot } from "../offlineVault";
import { shortDate } from "../time";
import { tripDocumentsByItem } from "../tripDocuments";
import { tripVaultFileFailure, tripVaultRequestFailure, type TripVaultUploadFailure } from "../tripVaultUpload";
import type { Bi, Locale, PublicTripCoopData, PublicTripCoopItem, Theme, TripDocKind, TripDocument, TripTodo, TripTodoStage } from "../types";
import { Empty, Seg, Select, Switch } from "../ui";
import { copyTripPassLink } from "./GuestTripView";
import { Monogram } from "./MascotAvatar";
import { TripConflict, TripVaultFilters, formatBytes, readFileAsDataUrl, TODO_STAGE_FILTERS, TripDocPreviewModal, TripDocumentSummary, TripMemoMarkdown, TripStubButtons, TripTodoEditModal } from "./TripHubPanels";
import { OrbitMark } from "./Icons";
import "../styles/trip-hub.css";

async function coopFetch<T>(path: string, code: string, method = "GET", body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  if (code) headers["X-Orbit-Trip-Code"] = code;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let resp: Response;
  try {
    resp = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    if (method === "GET") {
      const snap = await readApiJsonSnapshot<T>(path);
      if (snap !== undefined) return snap;
    }
    throw err;
  }
  if (!resp.ok) {
    if (method === "GET") await forgetDeniedSnapshot(path, resp.status).catch(() => undefined);
    let detail = resp.statusText;
    try {
      const err = (await resp.json()) as { detail?: string };
      if (err.detail) detail = err.detail;
    } catch { /* ignore */ }
    throw new ApiError(resp.status, detail);
  }
  const data = (await resp.json()) as T;
  if (method === "GET" && resp.headers.get("X-Orbit-Offline") !== "1") {
    void saveApiJsonSnapshot(path, data);
  }
  return data;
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
  const [passcode, setPasscode] = useState<string>(() => {
    try { return sessionStorage.getItem(`orbit.trip_coop_code.${token}`) || ""; } catch { return ""; }
  });
  const [codeDraft, setCodeDraft] = useState("");
  const [codeErr, setCodeErr] = useState("");
  const [guestName, setGuestName] = useState<string>(() => {
    try { return localStorage.getItem("orbit.coop_guest_name") || ""; } catch { return ""; }
  });
  const [data, setData] = useState<PublicTripCoopData | null>(null);
  const latestRead = useRef(0);
  const [unavailable, setUnavailable] = useState(false);
  const [tab, setTab] = useState<"overview" | "vault" | "memo">("overview");
  const [activeTrack, setActiveTrack] = useState<string>("all");
  const [copiedMsg, setCopiedMsg] = useState("");
  const [previewDoc, setPreviewDoc] = useState<TripDocument | null>(null);

  // Itinerary quick add state
  const [stopDay, setStopDay] = useState(1);
  const [stopKind, setStopKind] = useState<"activity" | "transit" | "stay">("activity");
  const [stopTime, setStopTime] = useState("");
  const [stopTitle, setStopTitle] = useState("");
  const [addingStop, setAddingStop] = useState(false);

  // Vault state
  const [docFilter, setDocFilter] = useState<"all" | TripDocKind>("all");
  const [autoExtract, setAutoExtract] = useState(true);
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

  const loadCoop = useCallback(async (codeToUse: string) => {
    if (!token) {
      setUnavailable(true);
      return;
    }
    const request = ++latestRead.current;
    try {
      const payload = await coopFetch<PublicTripCoopData>(`/api/public/trip-coop/${encodeURIComponent(token)}`, codeToUse);
      if (request !== latestRead.current) return;
      setData(payload);
      setPreviewDoc((current) => current && payload.documents?.some((doc) => doc.id === current.id) ? current : null);
      setUnavailable(false);
      setCodeErr("");
      if (!payload.locked && codeToUse) {
        try { sessionStorage.setItem(`orbit.trip_coop_code.${token}`, codeToUse); } catch { /* ignore */ }
      }
    } catch (err) {
      if (request !== latestRead.current) return;
      setPreviewDoc(null);
      if (err instanceof ApiError && err.status === 401) {
        setUnavailable(false);
        setCodeErr(t("guestCoopWrongCode"));
        setData({ locked: true });
      } else {
        setUnavailable(true);
      }
    }
  }, [token, t]);

  useEffect(() => {
    void loadCoop(passcode);
    return () => { latestRead.current++; };
  }, [loadCoop, passcode, tab]);

  const vaultOpen = tab === "vault" && !!data?.include_vault && !data?.locked;
  useEffect(() => {
    if (!vaultOpen) return;
    function refreshVisible() {
      if (document.visibilityState === "visible" && navigator.onLine) void loadCoop(passcode);
    }
    const timer = window.setInterval(refreshVisible, 45_000);
    document.addEventListener("visibilitychange", refreshVisible);
    window.addEventListener("online", refreshVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshVisible);
      window.removeEventListener("online", refreshVisible);
    };
  }, [vaultOpen, loadCoop, passcode]);

  function updateGuestName(val: string) {
    setGuestName(val);
    try { localStorage.setItem("orbit.coop_guest_name", val); } catch { /* ignore */ }
  }

  async function handleAddStop() {
    if (!stopTitle.trim() || addingStop) return;
    setAddingStop(true);
    try {
      await coopFetch(`/api/public/trip-coop/${encodeURIComponent(token)}/items`, passcode, "POST", {
        kind: stopKind,
        day_index: Math.max(1, Math.min(60, stopDay || 1)),
        start_time: stopTime,
        title: stopTitle.trim(),
        guest_name: effectiveGuest,
        travelers: activeTrack !== "all" && stopKind === "transit" ? [activeTrack] : [],
      });
      setStopTitle("");
      setStopTime("");
      await loadCoop(passcode);
    } finally {
      setAddingStop(false);
    }
  }

  async function handleUploadDocs(files: FileList | null) {
    if (!files || !files.length || uploading) return;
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
          const result = await coopFetch<{ document: TripDocument }>(
            `/api/public/trip-coop/${encodeURIComponent(token)}/documents`, passcode, "POST", {
              filename: file.name,
              mime_type: isPdf ? "application/pdf" : file.type,
              data_url: dataUrl,
              auto_parse: autoExtract,
              auto_commit: autoExtract,
              guest_name: effectiveGuest,
              travelers: activeTrack !== "all" ? [activeTrack] : undefined,
            },
          );
          if (docFilter !== "all" && docFilter !== result.document.doc_kind) setDocFilter("all");
        } catch (error) {
          fail(tripVaultRequestFailure(file, error));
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
    try {
      await coopFetch(`/api/public/trip-coop/${encodeURIComponent(token)}/todos`, passcode, "POST", {
        title: todoTitle.trim(),
        stage: todoStage,
        assignee: effectiveGuest,
        guest_name: effectiveGuest,
      });
      setTodoTitle("");
      await loadCoop(passcode);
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
      if (err instanceof ApiError && err.status === 409) {
        await loadCoop(passcode);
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
      if (err instanceof ApiError && err.status === 409) await loadCoop(passcode);
      else setUpdateError(t("tripDraftNotStored"));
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
          <section className="card pad"><Empty>{t("guestCoopUnavailable")}</Empty></section>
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
                  setPasscode(codeDraft.trim());
                }}
              >
                <input
                  type="password"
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
  const roster = trip.travelers && trip.travelers.length > 0
    ? trip.travelers
    : trip.members.map((m) => ({ username: m.username, display_name: m.display_name, role: m.role }));
  const trackIndexByUser = new Map<string, number>(roster.map((tv, idx) => [tv.username, idx]));
  const matchesTrack = (travelers?: string[]) => activeTrack === "all" || !travelers || travelers.length === 0 || travelers.includes(activeTrack);
  const items = allItems.filter((it) => matchesTrack(it.travelers));
  const convergences = data.convergences ?? [];
  const docs = data.documents ?? [];
  const todos = data.todos ?? [];
  const memoConflict = !!memoBase && memoBase !== data.memo?.version;
  const memo = data.memo ?? { body_md: "", updated_by: "", updated_at: 0 };
  const docByItem = tripDocumentsByItem(docs);
  const itemById = new Map(allItems.map((item) => [item.id, item]));

  const daySet = new Set<number>();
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
                  onChange={(e) => updateGuestName(e.target.value)}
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

        <div className="guest-traveler-strip">
          {tab === "overview" && roster.length >= 2 ? (
            <section className="trip-track-bar" aria-label={t("tripTrackBarLabel")}>
              <div className="trip-track-bar-main">
                <div className="trip-track-pills">
                  <span className="trip-track-label"><Users size={13} strokeWidth={1.75} /> {t("tripTrackBarLabel")}</span>
                  <button
                    type="button"
                    className="trip-track-tab"
                    data-on={activeTrack === "all"}
                    aria-pressed={activeTrack === "all"}
                    onClick={() => setActiveTrack("all")}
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
                        data-on={activeTrack === tv.username}
                        aria-pressed={activeTrack === tv.username}
                        title={t("tripTrackOnlyOne", { name: tv.display_name })}
                        onClick={() => setActiveTrack(tv.username)}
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
              const dayConverge = convergences.filter((c) => c.day === dNum && (activeTrack === "all" || c.travelers.includes(activeTrack)));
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
                      const KindIcon = it.kind === "transit" ? Plane : (it.kind === "stay" ? BedDouble : MapPin);
                      const whenLabel = it.start && it.end && it.kind === "transit" ? `${it.start}–${it.end}` : (it.start || "—");
                      const assigned = it.travelers ?? [];
                      return (
                        <li key={it.id} data-kind={it.kind}>
                          <span className={`tnum when${whenLabel.includes("–") ? " when-range" : ""}`}>{whenLabel}</span>
                          <span className="day-row-main">
                            <span className="day-row-head">
                              <KindIcon size={13} strokeWidth={1.75} />
                              {it.badge && <span className="badge tnum">{it.badge}</span>}
                              {roster.length >= 2 && (
                                assigned.length === 0 ? (
                                  <span className="trip-track-pill is-shared">{t("tripTrackSharedBadge")}</span>
                                ) : (
                                  assigned.map((u) => {
                                    const tIdx = trackIndexByUser.get(u) ?? 0;
                                    const dName = roster.find((x) => x.username === u)?.display_name || u;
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
                <form className="trip-todo-form" onSubmit={(e) => { e.preventDefault(); void handleAddStop(); }}>
                  <input
                    value={stopTitle}
                    onChange={(e) => setStopTitle(e.target.value)}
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
                      onChange={(e) => setStopTime(e.target.value)}
                      aria-label={t("start")}
                    />
                  </div>
                  <button type="submit" className="btn primary sm" disabled={addingStop || !stopTitle.trim()}>
                    <Plus size={14} /> {t("guestCoopAddStopBtn")}
                  </button>
                </form>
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
                  disabled={uploading}
                  onChange={(e) => {
                    void handleUploadDocs(e.currentTarget.files);
                    e.currentTarget.value = "";
                  }}
                />
              </label>
            )}

            {failedUploads.length > 0 && (
              <div role="status" className="notice warn small">
                <strong>{t("tripVaultFailedUploads")}</strong>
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
                {visibleDocs.map((doc) => {
                  const isPdf = doc.ext === "pdf" || doc.mime_type === "application/pdf";
                  const dlQs = passcode ? `?code=${encodeURIComponent(passcode)}&download=1` : "?download=1";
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
                          <a className="btn sm" href={`${doc.file_url}${dlQs}`} download={doc.original_name}>
                            <Download size={13} /> {t("tripDocDownload")}
                          </a>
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
                    onChange={(e) => setTodoTitle(e.target.value)}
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
                catch (err) { if (err instanceof ApiError && err.status === 409) await loadCoop(passcode); throw err; }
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
