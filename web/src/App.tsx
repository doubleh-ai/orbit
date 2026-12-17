import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties } from "react";
import { Briefcase, ChevronLeft, Globe, MoreHorizontal, NotebookText, Sparkles, Trash2 } from "lucide-react";
import { api, ApiError, SESSION_INVALIDATED, setCsrf } from "./api";
import { ActiveFocus, mergeClock } from "./components/FocusTimerModal";
import { canWriteLedger } from "./ledgerFields";
import { SaveRecovery } from "./components/SaveRecovery";
import { CreationAttempts, CreationError } from "./creation";
import { deferredView } from "./deferredView";
import { ReleaseNotesModal } from "./components/DeferredReleases";
import { CommandPalette } from "./components/CommandPalette";
import { CompanionPerch } from "./components/CompanionPerch";
import { useChatJobs } from "./components/ChatJobs";
import { CopilotDock } from "./components/DeferredDock";
import { ChatDecisionProvider } from "./components/useChatDecision";
import { ASSISTANT_SLUG, assistantOf } from "./assistant";
import { DailyRitualModal } from "./components/DailyRitualModal";
import { ConnectionsIcon, LedgerIcon, LifeIcon, LogoutIcon, MoonIcon, OrbitMark, ScheduleIcon, SearchIcon, SettingsIcon, SunIcon, TriageIcon, TripIcon, WorkIcon } from "./components/Icons";
import { LoginView } from "./components/LoginView";
import { Monogram } from "./components/MascotAvatar";
import { OrbitActionBusProvider, OrbitFollowBar, useActionBus } from "./components/OrbitActionBus";
import { type FlightNotice, computeFormFactor, detectDeviceProfile, forgetPushDevice, pushLogoutHeaders, recheckNotices, setPushOwner } from "./directPush";
import { watchWorkspace } from "./workspaceSync";
import { QuickIngestModal, type QuickIngestInitial } from "./components/QuickIngestModal";
import { cancelDictation } from "./components/VoiceMicButton";
import type { CalendarTool } from "./components/ScheduleView";
import { TrashModal, restoreErrorKey } from "./components/TrashModal";
import { TriageView } from "./components/TriageView";
import { AppContext, useApp, type ActiveAgentPage, type Ctx, type PendingRecord, type RecordTarget, type WorkspaceDrafts, type ToastOpts } from "./ctx";
import { makeT } from "./i18n/dictionary";
import { forgetDraftMemory } from "./chatDraft";
import { PreferenceSync } from "./preferenceSync";
import { clearPrivateInbox, hasPrivateDrafts } from "./privateInbox";
import { hasLedgerTab } from "./ledgerTab";
import { clearLedgerTabs, isTemporaryDevice, subscribeDevicePrivacy, syncDevicePrivacy } from "./devicePrivacy";
import { ACCOUNT_EPOCH, clearAllOfflineCaches, currentOfflineEpoch, offlineSchedule, saveApiJsonSnapshot, workspaceSnapshotTime } from "./offlineVault";
import { CURRENT_VERSION, SEEN_RELEASE_KEY } from "./releaseVersion";
import { applySkinDom, getDeviceSkinPin, syncThemeChrome, useDeviceSkinPin, useMinimalTone, useSkin, writeDeviceSkinPin } from "./skin";
import { isInsideHorizontalScroller } from "./swipeBack";
import { liveTravelShield, dateIn, liveTzSnap, tzCity, useNowTick } from "./time";
import type { AppState, Bi, Cabin, Locale, MinimalTone, Skin, Theme, UserInfo } from "./types";
import { prepareBookingReview } from "./bookingImport";
import { clearPrivateUi, useUiState } from "./uiCache";
import { Modal } from "./ui";
import "./styles/today.css";
import "./styles/session.css";

const ConnectionsView = deferredView(() => import("./components/ConnectionsView").then(m => m.ConnectionsView));
const GuestFriendView = deferredView(() => import("./components/GuestFriendView").then(m => m.GuestFriendView));
const GuestLedgerReport = deferredView(() => import("./components/LedgerReport").then(m => m.GuestLedgerReport));
const GuestLedgerView = deferredView(() => import("./components/GuestLedgerView").then(m => m.GuestLedgerView));
const GuestMeetView = deferredView(() => import("./components/GuestMeetView").then(m => m.GuestMeetView));
const GuestPortalView = deferredView(() => import("./components/GuestPortalView").then(m => m.GuestPortalView));
const GuestProjectView = deferredView(() => import("./components/GuestProjectView").then(m => m.GuestProjectView));
const GuestTripCoopView = deferredView(() => import("./components/GuestTripCoopView").then(m => m.GuestTripCoopView));
const GuestTripView = deferredView(() => import("./components/GuestTripView").then(m => m.GuestTripView));
const GuestTripExpenseSummary = deferredView(() => import("./components/TripExpenseSummary").then(m => m.GuestTripExpenseSummary));
const LedgerView = deferredView(() => import("./components/LedgerView").then(m => m.LedgerView));
const LifeView = deferredView(() => import("./components/LifeView").then(m => m.LifeView));
const ScheduleView = deferredView(() => import("./components/ScheduleView").then(m => m.ScheduleView));
const TripsView = deferredView(() => import("./components/TripsView").then(m => m.TripsView));
const WorkView = deferredView(() => import("./components/WorkView").then(m => m.WorkView));
const AgentsView = deferredView(() => import("./components/AgentsView").then(m => m.AgentsView));

const CABINS = { schedule: ScheduleView, work: WorkView, trips: TripsView, ledger: LedgerView, life: LifeView, connections: ConnectionsView, agents: AgentsView };
function warmCabin(cabin: Cabin) {
  if (cabin !== "triage") CABINS[cabin].preload();
}

const NAV: { id: Cabin; icon: (p: { size?: number }) => JSX.Element; key: string; group: "global" | "areas" | "crew" }[] = [
  { id: "triage", icon: TriageIcon, key: "navTriage", group: "global" },
  { id: "schedule", icon: ScheduleIcon, key: "navSchedule", group: "global" },
  { id: "work", icon: WorkIcon, key: "navWork", group: "areas" },
  { id: "trips", icon: TripIcon, key: "navTrips", group: "areas" },
  { id: "ledger", icon: LedgerIcon, key: "navLedger", group: "areas" },
  { id: "life", icon: LifeIcon, key: "navLife", group: "areas" },
  { id: "connections", icon: ConnectionsIcon, key: "navConnections", group: "areas" },
  { id: "agents", icon: SettingsIcon, key: "navAgents", group: "crew" },
];
const isCabin = (v: string): v is Cabin => NAV.some((n) => n.id === v);
const flightHash = /^#trips\?notice=(wp\.[\w-]{32}|dp\.[1-9]\d{0,17})$/;
const readCabin = (): Cabin => {
  if (flightHash.test(window.location.hash)) return "trips";
  const h = window.location.hash.replace("#", "");
  if (h.startsWith("agents?google=")) return "agents";
  return isCabin(h) ? h : "triage";
};
const SPLIT_DOCK_MQ = "(min-width: 700px)";
const DEFAULT_MOBILE_NAV: Cabin[] = ["triage", "schedule", "work", "trips"];

// Closing the menu unmounts its draft. Only Done persists a navigation choice.
function MobileNavMenu({ selected, onSave, onClose }: {
  selected: Cabin[];
  onSave: (next: Cabin[]) => void;
  onClose: () => void;
}) {
  const { t, cabin, go } = useApp();
  const [draft, setDraft] = useState<Cabin[] | null>(null);
  const full = draft?.length === DEFAULT_MOBILE_NAV.length;
  const toggle = (id: Cabin) => {
    if (!draft) {
      onClose();
      go(id);
    } else if (draft.includes(id)) {
      setDraft(draft.filter((item) => item !== id));
    } else if (!full) {
      setDraft([...draft, id]);
    }
  };
  return (
    <div id="mobile-nav-menu" className="today-mobile-menu" role="dialog" aria-label={t("todayMore")} tabIndex={-1}>
      <div className="today-mobile-menu-head">
        <strong>{t(draft ? "todayCustomizeHint" : "todayMore")}</strong>
        <button type="button" className="btn sm" disabled={!!draft && !full}
          onClick={() => {
            if (!draft) setDraft(selected);
            else if (full) { onSave(draft); setDraft(null); }
          }}>
          {t(draft ? "todayDone" : "todayCustomize")}
        </button>
      </div>
      <div className="today-mobile-menu-grid">
        {NAV.filter((n) => draft || !selected.includes(n.id)).map((n) => (
          <button key={n.id} type="button" aria-current={!draft && cabin === n.id ? "page" : undefined}
            aria-pressed={draft?.includes(n.id)} disabled={full && !draft?.includes(n.id)} onClick={() => toggle(n.id)}>
            <n.icon size={18} /><span>{t(n.key)}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

// A report link must never boot the account, its offline state, or its live stream.
const reportToken = () => new URLSearchParams(window.location.hash.slice(1)).get("ledger_report");

export default function App() {
  const [token, setToken] = useState(reportToken);
  useEffect(() => {
    const onHash = () => setToken(reportToken());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  return token === null ? <OrbitApp /> : <GuestLedgerReport key={token} token={token} />;
}

function OrbitApp() {
  const temporaryDevice = useSyncExternalStore(subscribeDevicePrivacy, isTemporaryDevice);
  const query = useMemo(() => new URLSearchParams(window.location.search), []);
  const meetToken = query.get("meet");
  const tripToken = query.get("trip");
  const tripExpensesToken = query.get("trip_expenses");
  const tripCoopToken = query.get("trip_coop");
  const portalToken = query.get("portal");
  const ledgerToken = query.get("ledger");
  const projectToken = query.get("project");
  const [friendToken, setFriendToken] = useState<string | null>(() => query.get("friend"));
  const friendBindToken = query.get("bind") || "";
  const friendInviteCode = query.get("invite") || "";
  const [boot, setBoot] = useState<"loading" | "login" | "ready" | "unavailable" | "changed">("loading");
  const [signOutStep, setSignOutStep] = useState<"drafts" | "failed" | "busy" | null>(null);
  const signOutPending = useRef(false);
  const sessionEpoch = useRef(currentOfflineEpoch());
  const [state, setState] = useState<AppState | null>(null);
  const agentPage = useRef<ActiveAgentPage | null>(null);
  const committedState = useRef<AppState | null>(null);
  useLayoutEffect(() => {
    committedState.current = state;
    return () => { committedState.current = null; };
  }, [state]);
  const drafts = useMemo<WorkspaceDrafts>(() => ({
    peerProposals: new Map(),
    ledger: new Map(), debt: new Map(), trip: new Map(), itinerary: new Map(), task: new Map(), taskDetails: new Map(), taskWrites: new Map(), creations: new CreationAttempts(state?.user.id),
  }), [state?.user.id]);
  useLayoutEffect(() => {
    if (!state) return;
    // Discard revoked scopes even if their form is not mounted.
    for (const [name, slot] of drafts.peerProposals) {
      const grant = state.delegation?.shared_with_me.find(p => p.username === name);
      if (!grant?.allow_propose || !grant.version || grant.version !== slot.version ||
          grant.timezone.tz !== slot.hostZone || state.timezones.home.tz !== slot.viewerZone) {
        drafts.peerProposals.delete(name);
      }
    }
    const editable = new Set(state.ledgers?.filter(b => b.kind !== "debt" && canWriteLedger(b, state)).map(b => b.id));
    clearLedgerTabs(isTemporaryDevice() ? undefined : editable);
    for (const [id, slot] of drafts.ledger) {
      if (editable.has(id)) continue;
      drafts.ledger.delete(id);
      const scan = slot.value.recognition;
      if (scan?.state === "reading") scan.controller.abort();
    }
    for (const id of drafts.debt.keys()) {
      const book = state.ledgers?.find(b => b.id === id && b.kind === "debt");
      if (!book?.is_owner && !book?.participants.some(p => p.user_id === state.user.id && p.role === "editor")) drafts.debt.delete(id);
    }
    for (const id of drafts.trip.keys()) {
      if (!state.projects.some(p => p.id === id && p.role !== "viewer")) drafts.trip.delete(id);
    }
    for (const [key, entry] of drafts.itinerary) {
      if (!state.projects.some(p => p.id === entry.tripId && p.domain === "trip" && p.role !== "viewer")) {
        drafts.itinerary.delete(key);
      }
    }
    for (const [id, entry] of drafts.taskDetails) {
      if (!state.tasks.some(task => task.id === id && task.project_id === entry.projectId) ||
          (entry.projectId !== null && !state.projects.some(p => p.id === entry.projectId && p.role !== "viewer"))) {
        drafts.taskDetails.delete(id);
      }
    }
    for (const [key, entry] of drafts.task) {
      const project = state.projects.find(p => p.id === entry.projectId);
      if (!project || project.role === "viewer" ||
          (entry.milestoneId != null && !project.milestones?.some(m => m.id === entry.milestoneId))) drafts.task.delete(key);
    }
  }, [drafts, state]);
  const [locale, setLocale] = useState<Locale>(() => {
    try {
      const saved = localStorage.getItem("orbit.locale");
      if (saved === "zh" || saved === "en") return saved;
    } catch { /* Browser storage is optional. */ }
    return navigator.language.startsWith("zh") ? "zh" : "en";
  });
  const [theme, setTheme] = useState<Theme>(() => {
    try { return localStorage.getItem("orbit.theme") === "dark" ? "dark" : "light"; }
    catch { return "light"; }
  });
  const skin = useSkin();
  const minimalTone = useMinimalTone();
  const deviceSkinPin = useDeviceSkinPin();
  const [cabin, setCabin] = useState<Cabin>(readCabin);
  const [scheduleDate, setScheduleDateState] = useState<string>("");
  const [calendarTool, setCalendarTool] = useState<CalendarTool | null>(null);
  const [pendingRecord, setPendingRecord] = useState<PendingRecord>();
  const [flightClick, setFlightClick] = useState<{ notice: string; refreshed?: boolean } | undefined>(() => {
    const notice = flightHash.exec(window.location.hash)?.[1];
    return notice ? { notice } : undefined;
  });
  useLayoutEffect(() => {
    if (flightHash.test(window.location.hash)) window.history.replaceState(null, "", "#trips");
  }, []);
  const consumeRecord = useCallback((target: PendingRecord) => {
    setPendingRecord(current => current === target ? undefined : current);
  }, []);
  useEffect(() => {
    if (pendingRecord && pendingRecord.cabin !== cabin) consumeRecord(pendingRecord);
    if (cabin !== "schedule") setCalendarTool(null);
  }, [cabin, pendingRecord, consumeRecord]);
  const [focusMessage, setFocusMessage] = useState<{ id: number }>();
  const [hideSamples, setHideSamples] = useUiState(state?.user.id, "today.hideSamples", false);
  const [dockOpen, setDockOpen] = useState(false);
  const [dockReady, setDockReady] = useState(false);
  const closeDock = useCallback(() => setDockOpen(false), []);
  const [dockMode, setDockMode] = useState<"router" | "direct" | "roundtable">("router");
  const [dockTarget, setDockTarget] = useState<string>(ASSISTANT_SLUG);
  const [ritual, setRitual] = useState<"kickoff" | "shutdown" | null>(null);
  const [quickImportOpen, setQuickImportOpen] = useState(false);
  const [quickImportInit, setQuickImportInit] = useState<QuickIngestInitial | null>(null);
  // On desktop the dock remains mounted behind Quick Import. Invalidate
  // any old take before the overlay can edit or submit that same draft.
  useLayoutEffect(() => {
    if (quickImportOpen) cancelDictation();
  }, [quickImportOpen, quickImportInit]);
  const [syncedAt,setSyncedAt] = useState(0);
  const [updateReady, setUpdateReady] = useState(false);
  const [offline, setOffline] = useState<boolean>(() => typeof navigator !== "undefined" && navigator.onLine === false);
  const [palette, setPalette] = useState(false);
  const [mobileNav, setMobileNav] = useUiState<Cabin[]>(state?.user.id, "mobile.nav", DEFAULT_MOBILE_NAV);
  const [phoneMenu, setPhoneMenu] = useState<"top" | "bottom" | null>(null);
  const topMenuOpen = phoneMenu === "top";
  const mobileMore = phoneMenu === "bottom";
  const bottomBarsRef = useRef<HTMLDivElement>(null);
  const [trashOpen, setTrashOpen] = useState(false);
  const [trashCabin, setTrashCabin] = useState<Cabin | "all">("all");
  const [releasesOpen, setReleasesOpen] = useState(false);
  const [seenRelease, setSeenRelease] = useState<string>(() => {
    try { return localStorage.getItem(SEEN_RELEASE_KEY) || ""; } catch { return ""; }
  });
  const [seenMsgId, setSeenMsgId] = useState(-1);
  const [toastState, setToastState] = useState<({ msg: string } & ToastOpts) | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const [desktop, setDesktop] = useState(() => window.matchMedia(SPLIT_DOCK_MQ).matches);
  const [compactPerch, setCompactPerch] = useState(() => window.matchMedia("(max-width: 767px)").matches);
  useEffect(() => {
    const query = window.matchMedia("(max-width: 767px)");
    const update = () => setCompactPerch(query.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  const suspended = useRef(false);
  const rev = useRef(-1);
  const workspace = useRef<ReturnType<typeof watchWorkspace>>();
  const userId = useRef<number | null>(null);
  const stateRequest = useRef(0);
  const preferences = useRef<PreferenceSync>();
  const prefRevision = useRef(0);
  const syncAppearance = useCallback((user: UserInfo) => {
    setLocale(user.locale);
    setTheme(user.theme);
    const pinned = getDeviceSkinPin();
    applySkinDom(pinned ?? user.skin ?? "companion", user.theme, pinned ? undefined : user.minimal_tone);
  }, []);
  const schedDateRef = useRef("");
  const cabinHistoryRef = useRef<Cabin[]>([]);
  const endedTripRef = useRef<string>("");
  const lastReloadAtRef = useRef<number>(Date.now());
  const midnightReloadRef = useRef<string>("");
  const [edgeDragPx, setEdgeDragPx] = useState(0);
  const [mainScrolled, setMainScrolled] = useState(false);
  const topMenuRef = useRef<HTMLDivElement>(null);
  const nowMs = useNowTick();

  const t = useMemo(() => makeT(locale), [locale]);
  const b = useCallback((v: Bi) => v[locale], [locale]);

  useEffect(() => {
    document.documentElement.lang = locale === "zh" ? "zh-CN" : "en";
    try { localStorage.setItem("orbit.locale", locale); } catch { /* session only */ }
  }, [locale]);
  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    document.documentElement.dataset.skin = skin;
    document.documentElement.dataset.minimalTone = minimalTone;
    document.documentElement.style.backgroundColor = "";
    try { localStorage.setItem("orbit.theme", theme); } catch { /* session only */ }
    syncThemeChrome(theme, skin, minimalTone);
  }, [theme, skin, minimalTone]);
  useEffect(() => {
    setPhoneMenu(null);
    setMainScrolled(false);
  }, [cabin]);
  useEffect(() => {
    if (!phoneMenu) return;
    const container = phoneMenu === "top" ? topMenuRef.current : bottomBarsRef.current;
    const mobile = window.matchMedia("(max-width: 639px)");
    const close = () => setPhoneMenu(null);
    const onDown = (e: PointerEvent) => {
      if (!container?.contains(e.target as Node)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      close();
      container?.querySelector<HTMLButtonElement>(phoneMenu === "top" ? ".topbar-more-btn" : ".bottom-dock button[aria-expanded]")?.focus();
    };
    if (phoneMenu === "bottom") container?.querySelector<HTMLElement>("#mobile-nav-menu")?.focus({ preventScroll: true });
    mobile.addEventListener("change", close);
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      mobile.removeEventListener("change", close);
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [phoneMenu]);
  useEffect(() => {
    void syncDevicePrivacy();
    try {
      localStorage.removeItem("orbit.offline_snapshot");
      localStorage.removeItem("orbit.seen_msg_id");
    } catch { /* device storage unavailable */ }
    const prof = detectDeviceProfile();
    document.documentElement.dataset.platform = prof.platform;
    const syncForm = () => {
      document.documentElement.dataset.form = computeFormFactor(window.innerWidth || 1280);
    };
    syncForm();
    window.addEventListener("resize", syncForm, { passive: true });
    return () => window.removeEventListener("resize", syncForm);
  }, []);

  const toast = useCallback((m: string, opts?: ToastOpts) => {
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    setToastState({ msg: m, ...opts });
    toastTimerRef.current = window.setTimeout(() => {
      setToastState(null);
      toastTimerRef.current = null;
    }, opts?.undoTrashId ? 5000 : 2400);
  }, []);

  useEffect(() => {
    if (!toastState?.dismissOnAction || toastState.undoTrashId) return;
    const dismiss = () => setToastState(current => current === toastState ? null : current);
    window.addEventListener("pointerdown", dismiss, true);
    window.addEventListener("keydown", dismiss, true);
    return () => {
      window.removeEventListener("pointerdown", dismiss, true);
      window.removeEventListener("keydown", dismiss, true);
    };
  }, [toastState]);

  // A growing draft and the on-screen keyboard both move the top of the
  // composer. Keep the toast clear of the send modes and stop button.
  const toastRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const notice = toastRef.current;
    if (!toastState || !notice || desktop || !dockOpen || quickImportOpen) return;
    const composer = document.querySelector('.copilot-shell[data-state="open"] .dock-composer');
    if (!composer) return;
    const vv = window.visualViewport;
    const place = () => {
      const top = composer.getBoundingClientRect().top - notice.offsetHeight - 10;
      notice.style.top = Math.max((vv?.offsetTop || 0) + 4, top) + "px";
      notice.style.bottom = "auto";
    };
    place();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(place);
    observer?.observe(composer);
    observer?.observe(notice);
    vv?.addEventListener("resize", place);
    vv?.addEventListener("scroll", place);
    return () => {
      observer?.disconnect();
      vv?.removeEventListener("resize", place);
      vv?.removeEventListener("scroll", place);
      notice.style.removeProperty("top");
      notice.style.removeProperty("bottom");
    };
  }, [toastState, desktop, dockOpen, quickImportOpen]);

  // Keep changes discoverable without interrupting a deep link.
  const hasUnreadRelease = seenRelease !== CURRENT_VERSION;
  const markReleaseSeen = useCallback(() => {
    setSeenRelease(CURRENT_VERSION);
    try { localStorage.setItem(SEEN_RELEASE_KEY, CURRENT_VERSION); } catch { /* ignore */ }
  }, []);
  const openReleases = useCallback(() => {
    setReleasesOpen(true);
  }, []);
  const closeReleases = useCallback(() => {
    setReleasesOpen(false);
  }, []);

  // Sync home-screen PWA icon badge count (iOS 16.4+, Android, Desktop)
  useEffect(() => { if (!dockOpen) setFocusMessage(undefined); }, [dockOpen]);
  const pendingCount = state ? state.triage.filter((i) => i.tier === "action" && (!hideSamples || !i.is_sample)).length : 0;
  useEffect(() => {
    if (boot !== "ready") return;
    const nav = navigator as Navigator & {
      setAppBadge?: (n?: number) => Promise<void>;
      clearAppBadge?: () => Promise<void>;
    };
    try {
      if (isTemporaryDevice()) {
        void nav.clearAppBadge?.().catch(() => undefined);
      } else if (pendingCount > 0 && typeof nav.setAppBadge === "function") {
        void nav.setAppBadge(pendingCount).catch(() => undefined);
      } else if (pendingCount === 0 && typeof nav.clearAppBadge === "function") {
        void nav.clearAppBadge().catch(() => undefined);
      }
    } catch {
      /* badge API optional */
    }
  }, [boot, pendingCount]);

  // Handle Android Web Share Target (?shared=1), App Shortcuts (?quick_import=1), and Push click navigation
  useEffect(() => {
    if (boot !== "ready") return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("shared") === "1") {
      const delivery = params.get("delivery");
      const error = params.get("share_error");
      params.delete("share_error");
      params.delete("delivery");
      params.delete("shared");
      const nextUrl = `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ""}${window.location.hash}`;
      window.history.replaceState({}, "", nextUrl);
      if (error) {
        const errors = new Map<string, Parameters<typeof t>[0]>([
          ["multiple", "shareOneAttachment"], ["temporary", "inputTemporaryNoUpload"], ["format", "chatFileFormat"],
          ["empty", "tripVaultErrorEmpty"], ["image", "tripVaultErrorImageSize"], ["pdf", "tripVaultErrorPdfSize"],
        ]);
        toast(t(errors.get(error) ?? "shareInboxMissing"));
        return;
      }
      const recipient = userId.current;
      const epoch = currentOfflineEpoch();
      fetch("/__orbit_share_inbox__?delivery=" + encodeURIComponent(delivery ?? ""), { headers: { "X-Orbit-Share-Owner": String(recipient) } })
        .then((r) => (r.status === 200 ? r.json() : null))
        .catch(() => null)
        .then((data: { text?: string; filename?: string; image_data_url?: string } | null) => {
          if (userId.current !== recipient || currentOfflineEpoch() !== epoch) return;
          if (!data) {
            toast(t("shareInboxMissing"));
            return;
          }
          setQuickImportInit({ text: data.text, filename: data.filename, imageDataUrl: data.image_data_url });
          setQuickImportOpen(true);
        });
    } else if (params.get("quick_import") === "1") {
      params.delete("quick_import");
      const nextUrl = `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ""}${window.location.hash}`;
      window.history.replaceState({}, "", nextUrl);
      setQuickImportInit(null);
      setQuickImportOpen(true);
    }

  }, [boot, toast, t]);

  // A click from a worker must still belong to this tab's authenticated account.
  useEffect(() => {
    const onSwMsg = (event: Event) => {
      const ev = event as MessageEvent;
      const data = ev.data as { type?: string; url?: string; owner?: number; notice?: string } | null;
      if (data?.type !== "ORBIT_NAV" && data?.type !== "ORBIT_NAV_PROBE") return;
      const ready = boot === "ready" && !!userId.current && !signOutPending.current && !isTemporaryDevice()
        && sessionEpoch.current === currentOfflineEpoch() && reportToken() === null
        && !meetToken && !tripToken && !tripExpensesToken && !tripCoopToken && !portalToken
        && !ledgerToken && !projectToken && !friendToken;
      if (data.type === "ORBIT_NAV_PROBE") {
        // Reply only to the probing worker over its one-use private port.
        ev.ports[0]?.postMessage(ready ? userId.current : null);
        return;
      }
      if (!ready || !data.url || !data.owner || data.owner !== userId.current) return;
      let target: URL;
      try { target = new URL(data.url, window.location.origin); } catch { return; }
      if (target.origin !== window.location.origin) return;
      const cabin = target.hash.slice(1);
      if (!isCabin(cabin)) return;
      const current = new URL(window.location.href);
      const reminder = target.searchParams.get("trip_reminder");
      current.searchParams.delete("trip_reminder");
      if (cabin === "trips" && reminder !== null) current.searchParams.set("trip_reminder", reminder);
      current.hash = cabin;
      window.history.replaceState(window.history.state, "", `${current.pathname}${current.search}${current.hash}`);
      setFlightClick(cabin === "trips" && data.notice && flightHash.test("#trips?notice=" + data.notice)
        ? { notice: data.notice } : undefined);
      if (!window.matchMedia(SPLIT_DOCK_MQ).matches) setDockOpen(false);
      setCabin(cabin);
      if (cabin === "trips" && reminder !== null) window.dispatchEvent(new Event("orbit:trip-reminder"));
    };
    navigator.serviceWorker?.addEventListener("message", onSwMsg);
    window.addEventListener("orbit:direct-click", onSwMsg);
    return () => {
      navigator.serviceWorker?.removeEventListener("message", onSwMsg);
      window.removeEventListener("orbit:direct-click", onSwMsg);
    };
  }, [boot, meetToken, tripToken, tripExpensesToken, tripCoopToken, portalToken, ledgerToken, projectToken, friendToken]);

  const clearSession = useCallback((next: "login" | "changed" = "login") => {
    try {
      for (let i = sessionStorage.length - 1; i >= 0; i--) {
        const k = sessionStorage.key(i);
        if (k && /^orbit\.(trip_pack\.|chat\.retry\.|focus_|open_trip_share|trip_coop_code\.)/.test(k)) sessionStorage.removeItem(k);
      }
    } catch { /* ignore */ }
    userId.current = null;
    setPushOwner(0);
    preferences.current?.cancel();
    preferences.current = undefined;
    setSyncedAt(0);
    clearPrivateUi();
    forgetDraftMemory();
    setSeenMsgId(-1);
    setSignOutStep(null);
    signOutPending.current = false;
    setDockMode("router");
    setDockTarget(ASSISTANT_SLUG);
    setFocusMessage(undefined);
    agentPage.current = null;
    void navigator.clearAppBadge?.().catch(() => undefined);
    stateRequest.current++;
    schedDateRef.current = "";
    setCsrf("");
    setScheduleDateState("");
    setPhoneMenu(null);
    setPendingRecord(undefined);
    setCalendarTool(null);
    setQuickImportInit(null);
    setQuickImportOpen(false);
    setTrashOpen(false);
    setReleasesOpen(false);
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = null;
    setToastState(null);
    cabinHistoryRef.current = [];
    endedTripRef.current = "";
    midnightReloadRef.current = "";
    suspended.current = false;
    setDockOpen(false);
    setRitual(null);
    setPalette(false);
    setOffline(false);
    setFlightClick(undefined);
    setState(null);
    setBoot(next);
  }, []);

  // A cookie is shared across tabs. An older page must not mix pre-switch UI
  // (including an open draft) with the new account's replies or workspace.
  useEffect(() => {
    const checkSession = () => {
      if (sessionEpoch.current === currentOfflineEpoch()) return;
      sessionEpoch.current = currentOfflineEpoch();
      let signedIn = false;
      try { signedIn = !!localStorage.getItem(ACCOUNT_EPOCH)?.startsWith("in."); } catch { /* unavailable */ }
      clearLedgerTabs();
      if (userId.current !== null || signedIn) clearSession(signedIn ? "changed" : "login");
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key === ACCOUNT_EPOCH || event.key === null) checkSession();
      if (event.key === "orbit.device.no-cache" && isTemporaryDevice()) clearLedgerTabs();
    };
    const invalidated = (event: Event) => {
      sessionEpoch.current = currentOfflineEpoch();
      clearSession((event as CustomEvent).detail.expired ? "login" : "changed");
    };
    window.addEventListener(SESSION_INVALIDATED, invalidated);
    window.addEventListener("storage", onStorage);
    window.addEventListener("pageshow", checkSession);
    document.addEventListener("visibilitychange", checkSession);
    return () => {
      window.removeEventListener(SESSION_INVALIDATED, invalidated);
      window.removeEventListener("storage", onStorage);
      window.removeEventListener("pageshow", checkSession);
      document.removeEventListener("visibilitychange", checkSession);
    };
  }, [clearSession]);

  const reload = useCallback(async (overrideDate?: string) => {
    if (userId.current === null) return;
    const request = ++stateRequest.current;
    const version = prefRevision.current;
    const targetDate = overrideDate !== undefined ? overrideDate : schedDateRef.current;
    const qs = targetDate ? `?schedule_date=${encodeURIComponent(targetDate)}` : "";
    try {
      const next = await api<AppState>(`/api/state${qs}`);
      if (request !== stateRequest.current) return;
      if (next.user.id !== userId.current) {
        void clearAllOfflineCaches(false);
        clearSession("changed");
        return;
      }
      // A background read or a late response for a different day cannot
      // clear the retry state for this one. Only the accepted workspace can.
      const received = Date.now();
      const cachedAt = workspaceSnapshotTime(next);
      if (cachedAt === undefined) recheckNotices();
      setSyncedAt(cachedAt ?? received);
      setOffline(cachedAt !== undefined || navigator.onLine === false);
      rev.current = next.revision;
      lastReloadAtRef.current = received;
      setState(previous => ({
        ...next, focus_timer: mergeClock(previous?.user.id === next.user.id ? previous.focus_timer : undefined, next.focus_timer, received),
      }));
      setBoot("ready");
      // An older workspace response can arrive after a settings receipt.
      if (version === prefRevision.current && preferences.current) {
        preferences.current.refresh(next.user);
        syncAppearance(preferences.current.current);
      }
    } catch (e) {
      if (request !== stateRequest.current) return;
      if (e instanceof ApiError && e.status === 401) {
        clearSession();
      } else {
        setBoot(status => status === "loading" ? "unavailable" : status);
        setOffline(true);
      }
    }
  }, [clearSession, syncAppearance]);

  // Resolve again in the receiving tab, including after a cold launch. Only
  // focus a matching revision, never a rebooked flight with a recycled ID.
  useEffect(() => {
    if (!flightClick || boot === "loading") return;
    if (boot !== "ready" || cabin !== "trips" || !state || isTemporaryDevice()) {
      setFlightClick(undefined);
      return;
    }
    const owner = state.user.id;
    let live = true;
    const current = () => live && owner === userId.current && !signOutPending.current &&
      sessionEpoch.current === currentOfflineEpoch() && !isTemporaryDevice();
    const unavailable = () => {
      if (!current()) return;
      setFlightClick(undefined);
      toast(t("flightNoticeUnavailable"));
    };
    void api<{ owner: number; flight?: FlightNotice }>("/api/pwa/push/resolve", "GET", undefined,
      { "X-Orbit-Notice": flightClick.notice }, AbortSignal.timeout?.(12000))
      .then(async result => {
        if (!current()) return;
        const f = result.flight;
        if (result.owner !== owner || !f || !f.version) return unavailable();
        if (!state.trip_items.some(it => it.project_id === f.project_id && it.id === f.item_id && it.version === f.version)) {
          if (flightClick.refreshed) return unavailable();
          await reload();
          setFlightClick(previous => previous === flightClick ? { ...previous, refreshed: true } : previous);
          return;
        }
        setFlightClick(undefined);
        setPendingRecord({ cabin: "trips", id: f.project_id, itemId: f.item_id, flight: f, userId: owner });
      }).catch(unavailable);
    return () => { live = false; };
  }, [flightClick, boot, cabin, state, toast, t, reload]);

  const nextTriageWake = (state?.snoozed ?? []).reduce<number | null>((earliest, item) => item.wake_at !== null && (earliest === null || item.wake_at < earliest) ? item.wake_at : earliest, null);
  useEffect(() => {
    if (boot !== "ready" || nextTriageWake === null) return;
    const timer = window.setTimeout(() => void workspace.current?.refresh(),
      Math.max(1000, Math.min(2147483647, nextTriageWake * 1000 - Date.now() + 500)));
    return () => window.clearTimeout(timer);
  }, [boot, nextTriageWake]);

  const setScheduleDate = useCallback((d: string) => {
    schedDateRef.current = d;
    setScheduleDateState(d);
    void reload(d);
  }, [reload]);

  const run = useCallback(async <T,>(task: () => Promise<T>): Promise<T | undefined> => {
    const epoch = currentOfflineEpoch();
    try {
      const out = await task();
      if (epoch !== currentOfflineEpoch()) return undefined;
      await reload();
      return epoch === currentOfflineEpoch() ? out : undefined;
    } catch (e) {
      if (epoch === currentOfflineEpoch() && userId.current !== null) {
        if (e instanceof ApiError && e.status === 412 && e.message === "setting changed") {
          toast(t("settingsConflict"));
          await reload();
        } else if (e instanceof ApiError && e.status === 409 && e.message === "project members changed") {
          toast(t("tripReviewRoster"));
          await reload();
        } else if (e instanceof CreationError) toast(t(e.key), { dismissOnAction: true });
        else toast(t(e instanceof ApiError && e.status === 403 ? "readOnly" : "actionFailed"));
      }
      return undefined;
    }
  }, [reload, toast, t]);

  const enter = useCallback((user: UserInfo, csrf: string) => {
    setBoot("loading");
    setCsrf(csrf);
    sessionEpoch.current = currentOfflineEpoch();
    userId.current = user.id;
    setPushOwner(user.id);
    try {
      const seen = isTemporaryDevice() ? null : localStorage.getItem("orbit.seen_msg_id." + user.id);
      setSeenMsgId(seen === null ? -1 : Number(seen) || 0);
    } catch { setSeenMsgId(-1); }
    void saveApiJsonSnapshot("/api/me", { user, csrf });
    preferences.current?.cancel();
    preferences.current = new PreferenceSync(user);
    syncAppearance(user);
    warmCabin(readCabin());
    if (window.location.search.includes("invite=") && !window.location.search.includes("friend=")) {
      const clean = new URL(window.location.href);
      clean.searchParams.delete("invite");
      window.history.replaceState({}, "", `${clean.pathname}${clean.search}${clean.hash}`);
    }
    void reload();
    CopilotDock.preload();
  }, [reload, syncAppearance]);

  useEffect(() => {
    if (!state) return;
    const maxId = state.messages.reduce((mx, m) => (m.id > mx ? m.id : mx), 0);
    if (seenMsgId < 0 || (dockOpen && dockReady && maxId > seenMsgId)) {
      setSeenMsgId(maxId);
      try { if (!isTemporaryDevice()) localStorage.setItem("orbit.seen_msg_id." + state.user.id, String(maxId)); } catch { /* ignore */ }
    }
  }, [state, dockOpen, dockReady, seenMsgId]);

  useEffect(() => {
    if (tripExpensesToken !== null || tripCoopToken !== null || tripToken !== null || meetToken || portalToken !== null || ledgerToken !== null || projectToken !== null) return;
    let live = true;
    const request = stateRequest.current;
    api<{ user: UserInfo; csrf: string }>("/api/me")
      .then(me => {
        if (live && request === stateRequest.current) enter(me.user, me.csrf);
      })
      .catch(error => {
        if (!live || request !== stateRequest.current) return;
        setBoot(error instanceof ApiError && error.status === 401 ? "login" : "unavailable");
      });
    return () => { live = false; };
  }, [enter, meetToken, tripToken, tripCoopToken, tripExpensesToken, portalToken, ledgerToken, projectToken]);

  useEffect(() => {
    const onOff = () => setOffline(true);
    const onServedOffline = (event: Event) => {
      const path = (event as CustomEvent).detail?.path;
      if (path?.split("?")[0] !== "/api/state") setOffline(true);
    };
    window.addEventListener("offline", onOff);
    window.addEventListener("orbit:offline-served", onServedOffline);
    return () => {
      window.removeEventListener("offline", onOff);
      window.removeEventListener("orbit:offline-served", onServedOffline);
    };
  }, []);

  useEffect(() => {
    if (boot !== "ready") return;
    const id = userId.current;
    const epoch = sessionEpoch.current;
    const observer = watchWorkspace({
      current: () => id !== null && userId.current === id && currentOfflineEpoch() === epoch,
      revision: () => rev.current,
      lastRead: () => lastReloadAtRef.current,
      updateReady: () => setUpdateReady(true),
      reload,
    });
    workspace.current = observer;
    return () => {
      observer.close();
      workspace.current = undefined;
    };
  }, [boot, reload]);
  useEffect(() => { workspace.current?.offline(offline); }, [boot, offline]);

  const liveState = useMemo<AppState | null>(() => {
    if (!state) return null;
    const home = liveTzSnap(state.timezones.home, nowMs);
    const secondary = liveTzSnap(state.timezones.secondary, nowMs);
    const team = state.timezones.team.map((m) => ({ ...m, timezone: liveTzSnap(m.timezone, nowMs) }));
    const projects = state.projects.map((p) => ({
      ...p,
      members: p.members.map((m) => ({ ...m, timezone: liveTzSnap(m.timezone, nowMs) })),
    }));
    const delegation = state.delegation
      ? {
          ...state.delegation,
          shared_with_me: state.delegation.shared_with_me.map((p) => ({
            ...p,
            timezone: liveTzSnap(p.timezone, nowMs),
          })),
        }
      : state.delegation;
    const connections = state.connections
      ? {
          ...state.connections,
          friends: state.connections.friends.map((f) => ({ ...f, timezone: liveTzSnap(f.timezone, nowMs) })),
          external_contacts: state.connections.external_contacts.map((c) => ({ ...c, timezone: liveTzSnap(c.timezone, nowMs) })),
          incoming_requests: state.connections.incoming_requests.map((r) => ({ ...r, timezone: liveTzSnap(r.timezone, nowMs) })),
          outgoing_requests: state.connections.outgoing_requests.map((r) => ({ ...r, timezone: liveTzSnap(r.timezone, nowMs) })),
        }
      : state.connections;
    return {
      ...state,
      ...(offline ? {
        schedule: offlineSchedule(state.schedule),
        today_schedule: state.today_schedule && offlineSchedule(state.today_schedule),
        free_slots: [], free_slots_unchecked: true,
      } : {}),
      travel_shield: liveTravelShield(state.travel_shield, nowMs),
      timezones: { ...state.timezones, home, secondary, team },
      projects,
      delegation,
      connections,
    };
  }, [state, nowMs, offline]);

  useEffect(() => {
    if (boot !== "ready" || !state || offline || document.hidden) return;
    const end = state.travel_shield?.ends_at;
    const realToday = dateIn(nowMs, state.timezones.home.tz);
    const tripEnded = !!end && nowMs >= Date.parse(end) && endedTripRef.current !== end;
    const newDay = realToday !== state.today && midnightReloadRef.current !== realToday;
    if (tripEnded) endedTripRef.current = end;
    if (newDay) midnightReloadRef.current = realToday;
    if (tripEnded || newDay) void workspace.current?.refresh();
  }, [boot, state, nowMs, offline]);

  useEffect(() => {
    const onHash = () => setCabin(readCabin());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Desktop & unfolded-foldable split dock suspends on narrow phone/outer-cover viewports and restores on unfold.
  useEffect(() => {
    const mq = window.matchMedia(SPLIT_DOCK_MQ);
    const onChange = () => {
      setDesktop(mq.matches);
      if (!mq.matches) {
        // Resizing must not unmount an open foreground call and lose its unsent draft.
        if (document.querySelector("dialog.orbit-call[open]")) {
          suspended.current = false;
          return;
        }
        setDockOpen((open) => {
          if (open) suspended.current = true;
          return false;
        });
      } else if (suspended.current) {
        suspended.current = false;
        setDockOpen(true);
      }
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  // Android system edge-back gesture closes mobile CopilotDock overlay instead of exiting the PWA.
  useEffect(() => {
    if (document.documentElement.dataset.platform !== "android" || desktop) return;
    if (dockOpen) {
      if (!window.history.state?.orbitOverlay) {
        window.history.pushState({ orbitOverlay: "dock" }, "", window.location.hash || `#${cabin}`);
      }
      const onPop = () => setDockOpen(false);
      window.addEventListener("popstate", onPop);
      return () => window.removeEventListener("popstate", onPop);
    }
    if (window.history.state?.orbitOverlay === "dock") {
      window.history.replaceState(null, "", window.location.hash || `#${cabin}`);
    }
    return undefined;
  }, [dockOpen, desktop, cabin]);

  const savePref = useCallback((key: Parameters<PreferenceSync["save"]>[0], value: string, success?: string) => {
    const session = preferences.current;
    if (!session) return;
    const zone = key === "home_timezone" || key === "secondary_timezone";
    session.save(key, value, (saved, conflict, refreshed) => {
      if (preferences.current !== session) return;
      prefRevision.current++;
      const current = session.current;
      syncAppearance(current);
      const message = makeT(current.locale);
      if (conflict) toast(message("settingsConflict"));
      else if (!saved) toast(message(zone ? "accountPrefUnknown" : "accountPrefFailed"));
      else if (success && !getDeviceSkinPin() && current[key] === value) toast(message(success));
      if (zone || !saved || refreshed) void reload();
    });
  }, [reload, syncAppearance, toast]);

  const toggleLang = useCallback(() => {
    const next: Locale = locale === "zh" ? "en" : "zh";
    setLocale(next);
    savePref("locale", next);
  }, [locale, savePref]);
  const toggleTheme = useCallback(() => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    setTheme(next);
    savePref("theme", next);
  }, [theme, savePref]);
  const setDeviceSkinPin = useCallback((pin: Skin | null) => {
    writeDeviceSkinPin(pin);
    if (getDeviceSkinPin() !== pin) {
      toast(t("devicePrefFailed"));
      return;
    }
    if (pin !== null) {
      applySkinDom(pin, theme, minimalTone);
      if (userId.current !== null) toast(t("skinSavedDevice"));
    } else if (preferences.current) {
      // Following the account restores its existing look; do not upload a
      // device-only choice and overwrite the settings of every other device.
      syncAppearance(preferences.current.current);
      toast(t("skinFollowingAccount"));
    }
  }, [theme, minimalTone, syncAppearance, toast, t]);
  const setSkin = useCallback((next: Skin) => {
    if (getDeviceSkinPin() !== null) return setDeviceSkinPin(next);
    applySkinDom(next, theme, minimalTone);
    savePref("skin", next, "skinSavedAccount");
  }, [theme, minimalTone, savePref, setDeviceSkinPin]);
  const setMinimalTone = useCallback((next: MinimalTone) => {
    applySkinDom(skin, theme, next);
    if (getDeviceSkinPin()) {
      try {
        toast(t(localStorage.getItem("orbit.minimal_tone") === next ? "skinSavedDevice" : "devicePrefFailed"));
      } catch { toast(t("devicePrefFailed")); }
    } else savePref("minimal_tone", next, "minimalToneSaved");
  }, [skin, theme, savePref, toast, t]);
  const toggleSkin = useCallback(() => {
    setSkin(skin === "minimal" ? "companion" : "minimal");
  }, [skin, setSkin]);
  const openTrash = useCallback((cab?: Cabin | "all") => {
    setTrashCabin(cab || "all");
    setTrashOpen(true);
  }, []);
  const go = useCallback((c: Cabin) => {
    setFlightClick(undefined);
    // A full-screen phone conversation would cover the result. Keep a split dock open.
    if (!window.matchMedia(SPLIT_DOCK_MQ).matches) setDockOpen(false);
    setPendingRecord(undefined);
    setCabin((prev) => {
      if (prev !== c) {
        cabinHistoryRef.current = [...cabinHistoryRef.current.slice(-11), prev];
      }
      return c;
    });
    window.history.replaceState(null, "", `#${c}`);
  }, []);
  const openRecord = useCallback((target: RecordTarget) => {
    if (userId.current === null) return;
    go(target.cabin);
    setPendingRecord({ ...target, userId: userId.current });
  }, [go]);
  const openCalendarTool = (tool: CalendarTool) => {
    setCalendarTool(tool);
    go("schedule");
  };
  const openScheduleDay = (date: string, blockId?: number, meetingLinkId?: number) => {
    setScheduleDate(date);
    openCalendarTool({ date, blockId, meetingLinkId });
  };
  const chatJobs = useChatJobs(boot === "ready" && !offline ? state?.user.id : undefined, done => {
    if (done.some(job => !state?.messages.some(message => message.id === job.message_id))) {
      void workspace.current?.refresh();
    }
  });
  const openDock = useCallback((mode?: "router" | "direct" | "roundtable", target?: string, messageId?: number) => {
    // Reopening the same request after scrolling is a new focus command.
    setFocusMessage(messageId ? { id: messageId } : undefined);
    setDockMode(mode ?? "router");
    setDockTarget(mode === "direct" && target ? target : ASSISTANT_SLUG);
    setDockOpen(true);
  }, []);
  const openMailDraft = useCallback((mailId: string) => {
    setQuickImportInit({mailId});
    setQuickImportOpen(true);
  }, []);
  const openFileDraft = useCallback((fileDraftId: string) => {
    setQuickImportInit({fileDraftId});
    setQuickImportOpen(true);
  }, []);
  const openQuickImport = useCallback(() => {
    setQuickImportInit(null);
    setQuickImportOpen(true);
  }, []);
  const setSecondary = useCallback((tz: string) => savePref("secondary_timezone", tz), [savePref]);
  const setHome = useCallback((tz: string) => savePref("home_timezone", tz), [savePref]);
  const logout = async (confirmed = false) => {
    const id = userId.current;
    const epoch = currentOfflineEpoch();
    if (id === null || signOutPending.current) return;
    signOutPending.current = true;
    try {
      if (!confirmed && (drafts.peerProposals.size || drafts.taskWrites.size || drafts.taskDetails.size || drafts.task.size || drafts.trip.size || drafts.itinerary.size || drafts.ledger.size || drafts.debt.size ||
          state?.ledgers?.some(book => hasLedgerTab(book.id)) || await hasPrivateDrafts(id).catch(() => true))) {
        if (epoch === currentOfflineEpoch()) setSignOutStep("drafts");
        return;
      }
      if (epoch !== currentOfflineEpoch()) return;
      setSignOutStep("busy");
      await api("/api/auth/logout", "POST", undefined, pushLogoutHeaders());
      if (epoch !== currentOfflineEpoch()) return;
      void forgetPushDevice();
      clearSession();
      await Promise.all([
        clearAllOfflineCaches(),
        !isTemporaryDevice() && clearPrivateInbox(id).catch(() => undefined),
      ]);
    } catch {
      // An interrupted request may not have reached the server. Keep drafts
      // intact and avoid implying the cookie is gone until confirmed.
      if (userId.current === id && epoch === currentOfflineEpoch()) setSignOutStep("failed");
    } finally {
      signOutPending.current = false;
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
      if (e.altKey && e.key.toLowerCase() === "l") { e.preventDefault(); toggleLang(); }
      else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        if (document.querySelector('dialog[open]')) { e.preventDefault(); return; }
        if (document.querySelector('.scrim:not(.top), .modal[aria-modal="true"]')) return;
        e.preventDefault();
        setPhoneMenu(null);
        setPalette(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleLang]);

  useEffect(() => {
    const anyOverlay = dockOpen || palette || trashOpen || releasesOpen || Boolean(ritual) || quickImportOpen;
    if (boot !== "ready" || anyOverlay) {
      setEdgeDragPx(0);
      return;
    }
    let tracking = false;
    let locked = false;
    let startX = 0;
    let startY = 0;
    let lastDx = 0;

    const onStart = (e: TouchEvent) => {
      if (e.touches.length !== 1) return;
      const touch = e.touches[0];
      if (touch.clientX > 42) return;
      const target = e.target as HTMLElement | null;
      if (target?.closest(".scrim, .copilot-shell, .drawer")) return;
      if (isInsideHorizontalScroller(e.target)) return;
      tracking = true;
      locked = false;
      startX = touch.clientX;
      startY = touch.clientY;
      lastDx = 0;
    };

    const onMove = (e: TouchEvent) => {
      if (!tracking || e.touches.length !== 1) return;
      const touch = e.touches[0];
      const dx = touch.clientX - startX;
      const dy = touch.clientY - startY;
      if (!locked) {
        if (Math.abs(dx) < 10 && Math.abs(dy) < 10) return;
        if (dx > 0 && Math.abs(dy) <= dx * 0.85) {
          locked = true;
        } else {
          tracking = false;
          return;
        }
      }
      if (dx <= 0) {
        lastDx = 0;
        setEdgeDragPx(0);
        return;
      }
      lastDx = dx;
      setEdgeDragPx(Math.min(120, dx));
    };

    const onEnd = () => {
      if (!tracking) return;
      const shouldGoBack = locked && lastDx >= 66;
      tracking = false;
      locked = false;
      lastDx = 0;
      setEdgeDragPx(0);
      if (!shouldGoBack) return;
      const ev = new CustomEvent("orbit:navigate-back", { cancelable: true });
      window.dispatchEvent(ev);
      if (!ev.defaultPrevented) {
        const prev = cabinHistoryRef.current.pop();
        if (prev) {
          window.history.replaceState(null, "", `#${prev}`);
          setCabin(prev);
        }
      }
    };

    window.addEventListener("touchstart", onStart, { passive: true });
    window.addEventListener("touchmove", onMove, { passive: true });
    window.addEventListener("touchend", onEnd, { passive: true });
    window.addEventListener("touchcancel", onEnd, { passive: true });
    return () => {
      window.removeEventListener("touchstart", onStart);
      window.removeEventListener("touchmove", onMove);
      window.removeEventListener("touchend", onEnd);
      window.removeEventListener("touchcancel", onEnd);
    };
  }, [boot, dockOpen, palette, trashOpen, releasesOpen, ritual, quickImportOpen]);

  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (boot !== "ready" || !state || e.defaultPrevented || document.querySelector('[role="dialog"], .scrim')) return;
      const el = document.activeElement as HTMLElement | null;
      if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable)) return;
      const text = e.clipboardData?.getData("text")?.trim() || "";
      if (!text || text.length < 10) return;
      const looksBooking = /\b([A-Z]{2}\d{2,4}|[GD]\d{2,4})\b/.test(text.toUpperCase()) && /(→|->|\d{1,2}:\d{2}|确认|booking)/i.test(text);
      if (!looksBooking) return;
      const writableTrips = state.projects.filter((p) => p.domain === "trip" && p.role !== "viewer");
      const page = agentPage.current;
      const selected = page?.userId === state.user.id && page.cabin === "trips" ? page.selection : undefined;
      const trip = selected?.project_id ? writableTrips.find((p) => p.id === selected.project_id) : undefined;
      if (!trip || offline) {
        setQuickImportInit({text});
        setQuickImportOpen(true);
        return;
      }
      prepareBookingReview({ uid: state.user.id, tripId: trip.id, text, upload: null, visibility: null });
    };
    window.addEventListener("paste", onPaste);
    return () => window.removeEventListener("paste", onPaste);
  }, [boot, state, offline]);

  if (projectToken !== null) {
    return <GuestProjectView token={projectToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (ledgerToken !== null) {
    return <GuestLedgerView token={ledgerToken} locale={locale} t={t} />;
  }
  if (portalToken !== null) {
    return <GuestPortalView key={portalToken} token={portalToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (tripCoopToken !== null) {
    return <GuestTripCoopView key={tripCoopToken} token={tripCoopToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (tripExpensesToken !== null) {
    return <GuestTripExpenseSummary key={tripExpensesToken} token={tripExpensesToken} locale={locale} t={t} />;
  }
  if (tripToken !== null) {
    return <GuestTripView token={tripToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (meetToken) {
    return <GuestMeetView token={meetToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (boot === "unavailable" || boot === "changed") {
    return <main className="boot">
      <section className="session-recovery" role="alert">
        <OrbitMark size={34} />
        <h1>{t(boot === "changed" ? "sessionChanged" : "workspaceUnavailable")}</h1>
        <p>{t(boot === "changed" ? "sessionChangedHelp" : "workspaceRetryHelp")}</p>
        <button type="button" className="btn primary" onClick={() => window.location.reload()}>{t("workspaceRetry")}</button>
      </section>
    </main>;
  }
  if (friendToken !== null && boot !== "loading") {
    return (
      <GuestFriendView
        key={state?.user.id ?? "visitor"}
        token={friendToken}
        bindToken={friendBindToken}
        inviteCode={friendInviteCode}
        viewer={boot === "ready" && state ? state.user : null}
        locale={locale}
        theme={theme}
        t={t}
        toggleLang={toggleLang}
        toggleTheme={toggleTheme}
        onExitToConnections={(authed, connectedToast) => {
          const clean = new URL(window.location.href);
          clean.searchParams.delete("friend");
          clean.searchParams.delete("bind");
          clean.searchParams.delete("invite");
          window.history.replaceState({}, "", `${clean.pathname}${clean.search}#connections`);
          setFriendToken(null);
          setCabin("connections");
          if (authed) {
            enter(authed.user, authed.csrf);
          } else {
            void reload();
          }
          if (connectedToast) toast(t("connAcceptedToast"));
        }}
      />
    );
  }
  if (boot === "loading") return <div className="boot"><OrbitMark size={34} /></div>;
  if (boot === "login" || !liveState) {
    return <LoginView t={t} locale={locale} theme={theme} skin={skin} toggleLang={toggleLang} toggleTheme={toggleTheme} toggleSkin={toggleSkin} onAuthed={enter} />;
  }

  // A drawer's passive cleanup runs after the new workspace has committed.
  // Check the new snapshot before flushing an old editor on navigation.
  const canStillEditTask: Ctx["canStillEditTask"] = (id, projectId) => {
    const latest = committedState.current;
    if (latest?.user.id !== liveState.user.id ||
        !latest.tasks.some(task => task.id === id && task.project_id === projectId)) return false;
    return projectId == null || latest.projects.some(p => p.id === projectId && p.role !== "viewer");
  };
  const ctx: Ctx = { drafts, canStillEditTask, openRecord, pendingRecord, consumeRecord, chatJobs, agentPage, locale, t, b, state: liveState,
    acceptTimer: timer => {
      const received = Date.now();
      setState(prev => !prev || prev.user.id !== liveState.user.id ? prev : {
        ...prev, focus_timer: mergeClock(prev.focus_timer, timer, received),
      });
    },
    reload, run, go, cabin, scheduleDate: scheduleDate || liveState.schedule_date || liveState.today, setScheduleDate, openScheduleDay, openPeerSchedule: peer => openCalendarTool({ peer }), dockOpen, openDock, openRitual: setRitual, openQuickImport, openMailDraft, openFileDraft, openTrash, setSecondary, setHome, toast, toggleLang, toggleTheme, skin, setSkin, toggleSkin, minimalTone, setMinimalTone, deviceSkinPin, setDeviceSkinPin, dockMode, offline, hideSamples, setHideSamples };
  const trashTotal = liveState.trash_summary?.total ?? 0;
  const perchAgent = assistantOf(liveState.agents);
  const pending = pendingCount;
  const incomingFriends = liveState.connections?.incoming_requests.length ?? 0;
  const unreadChat = dockOpen || seenMsgId < 0
    ? 0
    : liveState.messages.filter((m) => m.mode === "router" && m.sender === "agent" && m.id > seenMsgId).length;
  const group = NAV.find((n) => n.id === cabin)!.group;
  const tz = liveState.timezones;
  const validMobileNav = Array.isArray(mobileNav) && mobileNav.length === DEFAULT_MOBILE_NAV.length && new Set(mobileNav).size === mobileNav.length && mobileNav.every(isCabin) ? mobileNav : DEFAULT_MOBILE_NAV;
  const View = cabin === "schedule" ? null : cabin === "triage" ? TriageView : CABINS[cabin];

  return (
    <AppContext.Provider value={ctx}>
      <OrbitActionBusProvider>
        <ChatDecisionProvider key={liveState.user.id} onClose={closeDock}>
        <div className="app" data-dock={dockOpen && desktop ? "split" : "closed"}
          data-perch-space={perchAgent && cabin !== "trips" && cabin !== "schedule" ? "" : undefined}>
          <div className="ios-status-cap" aria-hidden="true" />
          <nav className="rail" aria-label={t("navMain")}>
            <button type="button" className="rail-brand" onClick={() => go("triage")} aria-label="Orbit">
              <span className="rail-logo"><OrbitMark size={20} /></span>
              <span className="rail-word"><strong>Orbit</strong><small>DOUBLEH · OS</small></span>
            </button>
            <RailNav cabin={cabin} go={go} t={t} pending={pending} incomingFriends={incomingFriends} />
            <div className="rail-footer">
              <div className="rail-utilities">
                <button
                  type="button"
                  className="rail-utility rail-utility-release"
                  onClick={openReleases}
                  title={t("whatsNewOpen", { v: CURRENT_VERSION })}
                  aria-label={t("whatsNewOpen", { v: CURRENT_VERSION })}
                >
                  <NotebookText size={15} strokeWidth={1.75} aria-hidden="true" />
                  <span className="rail-release-label">{t("whatsNewBtn")}</span>
                  <span className="rail-release-number tnum">{CURRENT_VERSION}</span>
                  {hasUnreadRelease && <i className="rail-release-dot" aria-hidden="true" />}
                </button>
                <button
                  type="button"
                  className="rail-utility rail-utility-trash"
                  onClick={() => openTrash()}
                  title={t("trashTitle")}
                  aria-label={t("trashTitle")}
                >
                  <Trash2 size={15} strokeWidth={1.75} aria-hidden="true" />
                  {trashTotal > 0 && <span className="rail-trash-count tnum">{Math.min(trashTotal, 99)}{trashTotal > 99 && "+"}</span>}
                </button>
              </div>
              <div className="rail-foot">
                <Monogram name={liveState.user.display_name} size={28} />
                <div className="rail-user">
                  <strong>{liveState.user.display_name}</strong>
                  <small className="tnum">{tzCity(tz.home, locale)} · {tz.home.offset}</small>
                </div>
                <button type="button" className="icon-btn" onClick={() => void logout()} aria-label={t("signOut")} title={t("signOut")}><LogoutIcon size={16} /></button>
              </div>
            </div>
          </nav>

          <div className="col-main" data-scrolled={mainScrolled ? "true" : undefined}>
            <header className="topbar">
              <div className="page-title">
                <span>{t(`group_${group}`)}</span>
                <h1>{t(NAV.find((n) => n.id === cabin)!.key)}</h1>
                <button
                  type="button"
                  className="top-version-pill"
                  onClick={openReleases}
                  title={t("whatsNewOpen", { v: CURRENT_VERSION })}
                  aria-label={t("whatsNewOpen", { v: CURRENT_VERSION })}
                >
                  {hasUnreadRelease && <i className="top-version-dot" aria-hidden="true" />}
                  <span className="tnum">{CURRENT_VERSION}</span>
                </button>
              </div>
              <span className="topbar-sep" aria-hidden="true" />
              <button type="button" className="top-pill today-timezone-link" onClick={() => openCalendarTool("timezones")} aria-label={t("todayTimezones")} title={t("todayTimezones")}><Globe size={14} /><span>{t("todayTimezones")}</span></button>
              <ActiveFocus />
              {offline && <span className="badge pin" title={t("offlineBadge")}>{t("offlineShort")}</span>}
              <div className="grow" />
              <button type="button" className="top-pill cmd-btn" onClick={() => setPalette(true)} aria-label={t("cmdk")}><SearchIcon size={14} /><span>{t("cmdkShort")}</span></button>
              <button
                type="button"
                className="top-pill skin-btn topbar-desk-ctl"
                data-minimal={skin === "minimal" || undefined}
                onClick={toggleSkin}
                title={t(skin === "minimal" ? "skinSwitchToCompanion" : "skinSwitchToMinimal")}
                aria-label={t(skin === "minimal" ? "skinSwitchToCompanion" : "skinSwitchToMinimal")}
              >
                {skin === "minimal" ? <Briefcase size={14} strokeWidth={1.75} /> : <Sparkles size={14} strokeWidth={1.75} />}
                <span>{t(skin === "minimal" ? "skinShortMinimal" : "skinShortCompanion")}</span>
              </button>
              <button type="button" className="top-pill lang topbar-desk-ctl" onClick={toggleLang} title="Alt+L" aria-label={t("language")}>
                <span data-on={locale === "zh"}>中</span><i>/</i><span data-on={locale === "en"}>EN</span>
              </button>
              <button type="button" className="icon-btn topbar-desk-ctl" onClick={toggleTheme} aria-label={t("theme")}><span key={theme} className="theme-ic">{theme === "dark" ? <SunIcon size={16} /> : <MoonIcon size={16} />}</span></button>
              <div ref={topMenuRef} className="topbar-more">
                <button
                  type="button"
                  className="icon-btn topbar-more-btn"
                  data-active={(topMenuOpen || cabin === "agents" || cabin === "connections") || undefined}
                  aria-haspopup="menu"
                  aria-expanded={topMenuOpen}
                  aria-label={t("topMoreMenu")}
                  title={t("topMoreMenu")}
                  onClick={() => setPhoneMenu(topMenuOpen ? null : "top")}
                >
                  <MoreHorizontal size={17} />
                </button>
                {topMenuOpen && (
                  <div className="topbar-more-menu" role="menu">
                    <button
                      type="button"
                      role="menuitem"
                      data-action="connections"
                      className="topbar-more-item"
                      data-current={cabin === "connections" || undefined}
                      onClick={() => { setPhoneMenu(null); go("connections"); }}
                    >
                      <ConnectionsIcon size={15} />
                      <span>{t("navConnections")}</span>
                      {incomingFriends > 0 && <em className="topbar-more-tag tnum">{incomingFriends}</em>}
                    </button>
                    <button type="button" role="menuitem" data-action="trash" className="topbar-more-item"
                      onClick={() => { setPhoneMenu(null); openTrash(); }}>
                      <Trash2 size={15} strokeWidth={1.75} aria-hidden="true" />
                      <span>{t("trashBtn")}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      data-action="agents"
                      className="topbar-more-item"
                      data-current={cabin === "agents" || undefined}
                      onClick={() => { setPhoneMenu(null); go("agents"); }}
                    >
                      <SettingsIcon size={15} />
                      <span>{t("navAgents")}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      data-action="skin"
                      className="topbar-more-item"
                      onClick={() => { setPhoneMenu(null); toggleSkin(); }}
                    >
                      {skin === "minimal" ? <Sparkles size={15} strokeWidth={1.75} /> : <Briefcase size={15} strokeWidth={1.75} />}
                      <span>{t(skin === "minimal" ? "skinSwitchToCompanion" : "skinSwitchToMinimal")}</span>
                      <em className="topbar-more-tag">{t(skin === "minimal" ? "skinShortMinimal" : "skinShortCompanion")}</em>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      data-action="theme"
                      className="topbar-more-item"
                      onClick={() => { setPhoneMenu(null); toggleTheme(); }}
                    >
                      {theme === "dark" ? <SunIcon size={15} /> : <MoonIcon size={15} />}
                      <span>{t(theme === "dark" ? "topThemeToLight" : "topThemeToDark")}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      data-action="lang"
                      className="topbar-more-item"
                      onClick={() => { setPhoneMenu(null); toggleLang(); }}
                    >
                      <Globe size={15} strokeWidth={1.75} />
                      <span>{t("language")}</span>
                      <em className="topbar-more-tag">{locale === "zh" ? "中文 / EN" : "EN / 中文"}</em>
                    </button>
                    <hr className="topbar-more-sep" />
                    <button
                      type="button"
                      role="menuitem"
                      data-action="signout"
                      className="topbar-more-item is-danger"
                      onClick={() => { setPhoneMenu(null); logout(); }}
                    >
                      <LogoutIcon size={15} />
                      <span>{t("signOut")}</span>
                      <em className="topbar-more-tag">{liveState.user.display_name}</em>
                    </button>
                  </div>
                )}
              </div>
            </header>
            {offline && <div className="today-sync" role="status">
              <span>{t("offlineBadge")} · {syncedAt ? t("todaySyncAt",{time:new Date(syncedAt).toLocaleString(locale,{dateStyle:"short",timeStyle:"short"})}) : t("todaySyncNone")}</span>
              <button type="button" className="today-text-link" onClick={() => void reload()}>{t("todayTrySync")}</button>
            </div>}
            {updateReady && !offline && <div className="today-sync workspace-update" role="status">
              <span>{t("workspaceUpdateReady")}</span>
              <span className="row-gap">
                <button type="button" className="today-text-link" onClick={() => setUpdateReady(false)}>{t("lifeLater")}</button>
                <button type="button" className="today-text-link" onClick={() => window.location.reload()}>{t("workspaceUpdateNow")}</button>
              </span>
            </div>}
            {temporaryDevice && !offline && <small className="today-sync" title={t("deviceTempHint")}>{t("deviceTemporary")} · {t("deviceTempHint")}</small>}
            <SaveRecovery key={liveState.user.id} />
            <div id="navi-talk-slot" />
            <OrbitFollowBar />
            <OrbitMainStage cabin={cabin} onScrolledChange={setMainScrolled}>
              {View ? <View /> : <ScheduleView tool={calendarTool} onToolOpened={() => setCalendarTool(null)} />}
            </OrbitMainStage>
            <div id="trip-desktop-dock-slot" />
          </div>

          <CopilotDock open={dockOpen} onReady={setDockReady} focusMessage={focusMessage} onClose={closeDock} mode={dockMode} setMode={setDockMode} target={dockTarget} setTarget={setDockTarget} />
        </div>

        {perchAgent && (
          <CompanionPerch
            agent={perchAgent}
            compact={compactPerch}
            cabin={cabin}
            pending={pending}
            unreadChat={unreadChat}
            isQuiet={tz.home.state === "quiet"}
            dockOpen={dockOpen}
            overlayOpen={palette || trashOpen || releasesOpen || Boolean(ritual) || quickImportOpen}
            onOpenDock={() => openDock()}
            t={t}
          />
        )}

        <div ref={bottomBarsRef} className="orbit-bottom-bars">
          <div id="trip-phone-dock-slot" />
          {mobileMore && <MobileNavMenu selected={validMobileNav} onSave={setMobileNav} onClose={() => setPhoneMenu(null)} />}
          <nav className="bottom-dock" aria-label={t("navMain")}>
            {validMobileNav.map((id) => { const n = NAV.find((entry) => entry.id === id)!; return (
              <button type="button" key={n.id} data-cabin={n.id} onPointerDown={() => warmCabin(n.id)} aria-current={cabin === n.id ? "page" : undefined} onClick={() => { setPhoneMenu(null); go(n.id); }}>
                <n.icon size={22} /><span>{t(n.id === "schedule" ? "todayNavSchedule" : n.id === "work" ? "todayNavWork" : n.id === "trips" ? "todayNavTrips" : n.key)}</span>
                {n.id === "triage" && pending > 0 && <i className="dot tnum">{pending}</i>}
              </button>
            ); })}
            <button type="button" aria-expanded={mobileMore} aria-haspopup="dialog" aria-controls={mobileMore ? "mobile-nav-menu" : undefined} aria-current={!validMobileNav.includes(cabin) ? "page" : undefined} aria-label={t("todayMore")} onClick={() => setPhoneMenu(mobileMore ? null : "bottom")}><MoreHorizontal size={22} /><span>{t("todayMore")}</span></button>
          </nav>
        </div>
        {palette && (
          <CommandPalette
            onClose={() => setPalette(false)}
            onReflow={() => openCalendarTool("reflow")}
            onTimezones={() => openCalendarTool("timezones")}
            onOpenReleases={openReleases}
          />
        )}
        {trashOpen && <TrashModal initialCabin={trashCabin} onClose={() => setTrashOpen(false)} />}
        {releasesOpen && <ReleaseNotesModal
          onViewed={markReleaseSeen}
          onClose={closeReleases}
          locale={locale}
          t={t}
          buildRev={liveState.version}
          onJumpCabin={go}
        />}
        {signOutStep && <Modal title={t("signOut")} closeLabel={t("close")}
          onClose={() => { if (!signOutPending.current) setSignOutStep(null); }}>
          <div className="stack">
            <p className="session-detail" role={signOutStep === "failed" ? "alert" : "status"}>
              {t(signOutStep === "failed" ? "signOutFailed" : signOutStep === "busy" ? "signingOut" : "signOutDrafts")}
            </p>
            {signOutStep !== "busy" && <div className="session-actions">
              <button type="button" className="btn" onClick={() => setSignOutStep(null)}>{t("cancel")}</button>
              <button type="button" className={signOutStep === "drafts" ? "btn danger" : "btn primary"}
                onClick={() => void logout(signOutStep === "drafts")}>
                {t(signOutStep === "drafts" ? "signOutDiscard" : "signOutRetry")}
              </button>
            </div>}
          </div>
        </Modal>}
        {ritual && <DailyRitualModal initialMode={ritual} onClose={() => setRitual(null)} />}
        {quickImportOpen && (
          <QuickIngestModal
            initial={quickImportInit}
            onClose={() => { setQuickImportOpen(false); setQuickImportInit(null); }}
          />
        )}
        {edgeDragPx > 14 && (
          <div
            className="edge-back-pill"
            style={{
              transform: `translate3d(${Math.min(44, edgeDragPx * 0.55) - 10}px, -50%, 0)`,
              opacity: Math.min(1, edgeDragPx / 66),
            }}
            aria-hidden="true"
          >
            <ChevronLeft size={16} strokeWidth={2.2} />
            <span>{t("backShort")}</span>
          </div>
        )}
        {toastState && (
          <div ref={toastRef} className="toast" role="status">
            <span>{toastState.msg}</span>
            {toastState.undoTrashId && (
              <button
                type="button"
                className="toast-undo"
                onClick={async () => {
                  const id = toastState.undoTrashId;
                  setToastState(null);
                  if (!id) return;
                  try {
                    await api(`/api/trash/${id}/restore`, "POST");
                    await reload();
                    toast(t("trashRestored"));
                  } catch (error) {
                    toast(t(restoreErrorKey(error)));
                    if (error instanceof ApiError && error.status === 409) void reload();
                  }
                }}
              >
                {t("trashUndo")}
              </button>
            )}
          </div>
        )}
        </ChatDecisionProvider>
      </OrbitActionBusProvider>
    </AppContext.Provider>
  );
}

/** Rail navigation with a single sliding active indicator. */
function RailNav({ cabin, go, t, pending, incomingFriends }: { cabin: Cabin; go: (c: Cabin) => void; t: (key: string, vars?: Record<string, string | number>) => string; pending: number; incomingFriends: number }) {
  const navRef = useRef<HTMLDivElement>(null);
  const [ind, setInd] = useState<{ y: number; h: number } | null>(null);
  const [ready, setReady] = useState(false);
  useLayoutEffect(() => {
    const nav = navRef.current;
    if (!nav) return;
    const measure = () => {
      const on = nav.querySelector<HTMLElement>('.rail-btn[aria-current="page"]');
      if (!on || on.offsetHeight === 0) { setInd(null); return; }
      const next = { y: on.offsetTop, h: on.offsetHeight };
      setInd((prev) => (prev && prev.y === next.y && prev.h === next.h ? prev : next));
    };
    measure();
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    ro?.observe(nav);
    nav.querySelectorAll<HTMLElement>(".rail-btn, .rail-group, .rail-label").forEach((item) => ro?.observe(item));
    return () => ro?.disconnect();
  }, [cabin]);
  useEffect(() => {
    if (!ind || ready) return;
    const id = requestAnimationFrame(() => setReady(true));
    return () => cancelAnimationFrame(id);
  }, [ind, ready]);
  const style = ind ? ({ "--ri-y": `${ind.y}px`, "--ri-h": `${ind.h}px` } as CSSProperties) : undefined;
  return (
    <div ref={navRef} className="rail-nav" data-ind={ind ? "" : undefined} data-ready={ready || undefined} style={style}>
      {ind && <i className="rail-ind" aria-hidden="true" />}
      {(["global", "areas", "crew"] as const).map((g) => (
        <div key={g} className="rail-group" data-group={g}>
          {g !== "crew" && <span className="rail-label">{t(`group_${g}`)}</span>}
          {NAV.filter((n) => n.group === g).map((n) => (
            <button type="button" key={n.id} data-cabin={n.id} className="rail-btn" onPointerEnter={() => warmCabin(n.id)} onFocus={() => warmCabin(n.id)} aria-current={cabin === n.id ? "page" : undefined} onClick={() => go(n.id)} title={t(n.key)}>
              <n.icon size={17} />
              <span className="rail-text">{t(n.key)}</span>
              {n.id === "triage" && pending > 0 && <i className="rail-count tnum">{pending}</i>}
              {n.id === "connections" && incomingFriends > 0 && <i className="rail-count tnum">{incomingFriends}</i>}
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

function OrbitMainStage({ cabin, children, onScrolledChange }: { cabin: Cabin; children: JSX.Element; onScrolledChange: (fn: (prev: boolean) => boolean) => void }) {
  const { isControlling } = useActionBus();
  const scrollRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = scrollRef.current;
    el?.scrollTo({ top: 0, behavior: "instant" as ScrollBehavior });
    const col = el?.closest<HTMLElement>(".col-main");
    if (col) delete col.dataset.scrolled;
    onScrolledChange(() => false);
  }, [cabin, onScrolledChange]);
  return (
    <div
      ref={scrollRef}
      className="main-scroll"
      onScroll={(e) => {
        const next = e.currentTarget.scrollTop > 6;
        const col = e.currentTarget.closest<HTMLElement>(".col-main");
        if (col) {
          if (next) col.dataset.scrolled = "true";
          else delete col.dataset.scrolled;
        }
        onScrolledChange((prev) => (prev === next ? prev : next));
      }}
    >
      <main className={`main${isControlling ? " is-agent-controlling" : ""}`} id="main">
        <div key={cabin} className="cabin-stage">{children}</div>
      </main>
    </div>
  );
}
