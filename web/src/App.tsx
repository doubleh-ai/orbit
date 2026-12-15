import { GuestTripExpenseSummary } from "./components/TripExpenseSummary";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { Briefcase, ChevronLeft, Globe, MoreHorizontal, NotebookText, Sparkles, Trash2 } from "lucide-react";
import { api, ApiError, setCsrf } from "./api";
import { CommandPalette } from "./components/CommandPalette";
import { CompanionPerch } from "./components/CompanionPerch";
import { ConnectionsView } from "./components/ConnectionsView";
import { CopilotDock, LEAD } from "./components/CopilotDock";
import { DailyRitualModal } from "./components/DailyRitualModal";
import { GuestFriendView } from "./components/GuestFriendView";
import { GuestLedgerReport } from "./components/LedgerReport";
import { GuestLedgerView } from "./components/GuestLedgerView";
import { GuestMeetView } from "./components/GuestMeetView";
import { GuestPortalView } from "./components/GuestPortalView";
import { GuestProjectView } from "./components/GuestProjectView";
import { GuestTripCoopView } from "./components/GuestTripCoopView";
import { GuestTripView } from "./components/GuestTripView";
import { ConnectionsIcon, LedgerIcon, LifeIcon, LogoutIcon, MoonIcon, OrbitMark, ScheduleIcon, SearchIcon, SettingsIcon, SunIcon, TriageIcon, TripIcon, WorkIcon } from "./components/Icons";
import { LedgerView } from "./components/LedgerView";
import { LifeView } from "./components/LifeView";
import { LoginView } from "./components/LoginView";
import { Monogram } from "./components/MascotAvatar";
import { OrbitActionBusProvider, OrbitFollowBar, useActionBus } from "./components/OrbitActionBus";
import { registerPwaInstallListener } from "./components/PwaCenterCard";
import { computeFormFactor, detectDeviceProfile, pullDirectNotifications } from "./directPush";
import { QuickIngestModal, type QuickIngestInitial } from "./components/QuickIngestModal";
import { ReleaseNotesModal } from "./components/ReleaseNotesModal";
import { ScheduleView, type CalendarTool } from "./components/ScheduleView";
import { TrashModal } from "./components/TrashModal";
import { TriageView } from "./components/TriageView";
import { TripsView } from "./components/TripsView";
import { WorkView } from "./components/WorkView";
import { AgentsView } from "./components/AgentsView";
import { AppContext, type ActiveAgentPage, type Ctx, type ToastOpts } from "./ctx";
import { makeT } from "./i18n/dictionary";
import { clearEphemeralDrafts } from "./chatDraft";
import { clearPrivateInbox } from "./privateInbox";
import { isTemporaryDevice, syncDevicePrivacy } from "./devicePrivacy";
import { clearAllOfflineCaches, saveApiJsonSnapshot } from "./offlineVault";
import { CURRENT_VERSION, SEEN_RELEASE_KEY } from "./releases";
import { applySkinDom, getDeviceSkinPin, syncThemeChrome, useDeviceSkinPin, useMinimalTone, useSkin, writeDeviceSkinPin } from "./skin";
import { isInsideHorizontalScroller } from "./swipeBack";
import { liveTravelShield, dateIn, liveTzSnap, tzCity, useNowTick } from "./time";
import type { AppState, Bi, BookingDraft, Cabin, Locale, MinimalTone, Skin, Theme, UserInfo } from "./types";
import { Modal } from "./ui";
import { clearPrivateUi, useUiState } from "./uiCache";
import "./styles/today.css";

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
const readCabin = (): Cabin => {
  const h = window.location.hash.replace("#", "");
  return isCabin(h) ? h : "triage";
};
const SPLIT_DOCK_MQ = "(min-width: 700px)";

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
  const [boot, setBoot] = useState<"loading" | "login" | "ready">("loading");
  const [state, setState] = useState<AppState | null>(null);
  const agentPage = useRef<ActiveAgentPage | null>(null);
  const [locale, setLocale] = useState<Locale>(() => (localStorage.getItem("orbit.locale") as Locale) || (navigator.language.startsWith("zh") ? "zh" : "en"));
  const [theme, setTheme] = useState<Theme>(() => (localStorage.getItem("orbit.theme") as Theme) || "light");
  const skin = useSkin();
  const minimalTone = useMinimalTone();
  const deviceSkinPin = useDeviceSkinPin();
  const [cabin, setCabin] = useState<Cabin>(readCabin);
  const [scheduleDate, setScheduleDateState] = useState<string>("");
  const [calendarTool, setCalendarTool] = useState<CalendarTool | null>(null);
  const [focusMessage, setFocusMessage] = useState<number>();
  const [hideSamples, setHideSamples] = useUiState(state?.user.id, "today.hideSamples", false);
  const [dockOpen, setDockOpen] = useState(false);
  const [dockMode, setDockMode] = useUiState<"router" | "direct" | "roundtable">(state?.user.id, "dock.mode", "router");
  const [dockTarget, setDockTarget] = useUiState<string>(state?.user.id, "dock.target", "scout");
  const [ritual, setRitual] = useState<"kickoff" | "shutdown" | null>(null);
  const [quickImportOpen, setQuickImportOpen] = useState(false);
  const [quickImportInit, setQuickImportInit] = useState<QuickIngestInitial | null>(null);
  const [pasteDraft, setPasteDraft] = useState<{ tripId: number; draft: BookingDraft } | null>(null);
  const [syncedAt,setSyncedAt] = useState(0);
  const [offline, setOffline] = useState<boolean>(() => typeof navigator !== "undefined" && navigator.onLine === false);
  const [palette, setPalette] = useState(false);
  const [mobileNav, setMobileNav] = useUiState<Cabin[]>(state?.user.id, "mobile.nav", ["triage", "schedule", "work", "trips"]);
  const [mobileMore, setMobileMore] = useState(false);
  const [navEditing, setNavEditing] = useState(false);
  const [navDraft, setNavDraft] = useState<Cabin[]>([]);
  const [trashOpen, setTrashOpen] = useState(false);
  const [trashCabin, setTrashCabin] = useState<Cabin | "all">("all");
  const [releasesOpen, setReleasesOpen] = useState(false);
  const [seenRelease, setSeenRelease] = useState<string>(() => {
    try { return localStorage.getItem(SEEN_RELEASE_KEY) || ""; } catch { return ""; }
  });
  const [seenMsgId, setSeenMsgId] = useState<number>(() => {
    try {
      const raw = localStorage.getItem("orbit.seen_msg_id");
      return raw !== null ? Number(raw) || 0 : -1;
    } catch { return -1; }
  });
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
  const userId = useRef<number | null>(null);
  const stateRequest = useRef(0);
  const prefMutationSeq = useRef(0);
  const pendingSkinRef = useRef<Skin | null>(null);
  const schedDateRef = useRef("");
  const cabinHistoryRef = useRef<Cabin[]>([]);
  const endedTripRef = useRef<string>("");
  const lastReloadAtRef = useRef<number>(Date.now());
  const midnightReloadRef = useRef<string>("");
  const [edgeDragPx, setEdgeDragPx] = useState(0);
  const [mainScrolled, setMainScrolled] = useState(false);
  const [topMenuOpen, setTopMenuOpen] = useState(false);
  const topMenuRef = useRef<HTMLDivElement>(null);
  const nowMs = useNowTick();

  const t = useMemo(() => makeT(locale), [locale]);
  const b = useCallback((v: Bi) => v[locale], [locale]);

  useEffect(() => {
    document.documentElement.lang = locale === "zh" ? "zh-CN" : "en";
    localStorage.setItem("orbit.locale", locale);
  }, [locale]);
  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    document.documentElement.dataset.skin = skin;
    document.documentElement.dataset.minimalTone = minimalTone;
    document.documentElement.style.backgroundColor = "";
    localStorage.setItem("orbit.theme", theme);
    syncThemeChrome(theme, skin, minimalTone);
  }, [theme, skin, minimalTone]);
  useEffect(() => {
    setTopMenuOpen(false);
    setMainScrolled(false);
  }, [cabin]);
  useEffect(() => {
    if (!topMenuOpen) return;
    const onDown = (e: PointerEvent) => {
      if (!topMenuRef.current?.contains(e.target as Node)) setTopMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setTopMenuOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [topMenuOpen]);
  useEffect(() => {
    registerPwaInstallListener();
    void syncDevicePrivacy();
    localStorage.removeItem("orbit.offline_snapshot");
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

  const hasUnreadRelease = seenRelease !== CURRENT_VERSION;
  const markReleaseSeen = useCallback(() => {
    setSeenRelease(CURRENT_VERSION);
    try { localStorage.setItem(SEEN_RELEASE_KEY, CURRENT_VERSION); } catch { /* ignore */ }
  }, []);
  const openReleases = useCallback(() => {
    setReleasesOpen(true);
    markReleaseSeen();
  }, [markReleaseSeen]);
  const closeReleases = useCallback(() => {
    setReleasesOpen(false);
    markReleaseSeen();
  }, [markReleaseSeen]);

  useEffect(() => {
    if (boot !== "ready" || !state) return;
    if (seenRelease !== CURRENT_VERSION && !navigator.webdriver) {
      setReleasesOpen(true);
    }
  }, [boot, state, seenRelease]);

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
      if (pendingCount > 0 && typeof nav.setAppBadge === "function") {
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
      params.delete("shared");
      const nextUrl = `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ""}${window.location.hash}`;
      window.history.replaceState({}, "", nextUrl);
      fetch("/__orbit_share_inbox__")
        .then((r) => (r.status === 200 ? r.json() : null))
        .then((data: { text?: string; filename?: string; image_data_url?: string } | null) => {
          setQuickImportInit(data ? { text: data.text, filename: data.filename, imageDataUrl: data.image_data_url } : null);
          setQuickImportOpen(true);
        })
        .catch(() => {
          setQuickImportInit(null);
          setQuickImportOpen(true);
        });
    } else if (params.get("quick_import") === "1") {
      params.delete("quick_import");
      const nextUrl = `${window.location.pathname}${params.toString() ? `?${params.toString()}` : ""}${window.location.hash}`;
      window.history.replaceState({}, "", nextUrl);
      setQuickImportInit(null);
      setQuickImportOpen(true);
    }

  }, [boot]);

  // Keep notification targets even before login; a mounted trip view consumes them once.
  useEffect(() => {
    if (!("serviceWorker" in navigator)) return;
    const onSwMsg = (ev: MessageEvent) => {
      const data = ev.data as { type?: string; url?: string } | null;
      if (data?.type !== "ORBIT_NAV" || !data.url) return;
      let target: URL;
      try { target = new URL(data.url, window.location.origin); } catch { return; }
      if (target.origin !== window.location.origin) return;
      const cabin = target.hash.slice(1);
      if (!isCabin(cabin)) return;
      const current = new URL(window.location.href);
      const reminder = target.searchParams.get("trip_reminder");
      if (cabin === "trips" && reminder !== null) current.searchParams.set("trip_reminder", reminder);
      current.hash = cabin;
      window.history.replaceState(window.history.state, "", `${current.pathname}${current.search}${current.hash}`);
      setCabin(cabin);
      if (cabin === "trips" && reminder !== null) window.dispatchEvent(new Event("orbit:trip-reminder"));
    };
    navigator.serviceWorker.addEventListener("message", onSwMsg);
    return () => navigator.serviceWorker.removeEventListener("message", onSwMsg);
  }, []);

  const clearSession = useCallback(() => {
    try {
      for (let i = sessionStorage.length - 1; i >= 0; i--) {
        const k = sessionStorage.key(i);
        if (k && (k.startsWith("orbit.trip_pack.") || k.startsWith("orbit.chat.retry."))) sessionStorage.removeItem(k);
      }
    } catch { /* ignore */ }
    userId.current = null;
    setSyncedAt(0);
    clearPrivateUi();
    clearEphemeralDrafts();
    stateRequest.current++;
    schedDateRef.current = "";
    setCsrf("");
    setScheduleDateState("");
    setDockOpen(false);
    setRitual(null);
    setPasteDraft(null);
    setPalette(false);
    setOffline(false);
    setState(null);
    setBoot("login");
  }, []);

  const reload = useCallback(async (overrideDate?: string) => {
    if (userId.current === null) return;
    const request = ++stateRequest.current;
    const targetDate = overrideDate !== undefined ? overrideDate : schedDateRef.current;
    const qs = targetDate ? `?schedule_date=${encodeURIComponent(targetDate)}` : "";
    try {
      const next = await api<AppState>(`/api/state${qs}`);
      if (request !== stateRequest.current) return;
      if (next.user.id !== userId.current) {
        clearSession();
        return;
      }
      rev.current = next.revision;
      lastReloadAtRef.current = Date.now();
      setState(next);
      if (next.user.skin && !getDeviceSkinPin() && pendingSkinRef.current === null) {
        applySkinDom(next.user.skin, next.user.theme, next.user.minimal_tone);
      } else if (next.user.minimal_tone) {
        applySkinDom(getDeviceSkinPin() || next.user.skin || skin, next.user.theme, next.user.minimal_tone);
      }
    } catch (e) {
      if (request !== stateRequest.current) return;
      if (e instanceof ApiError && e.status === 401) {
        void clearAllOfflineCaches();
        clearSession();
      } else {
        setOffline(true);
      }
    }
  }, [clearSession]);

  const nextTriageWake = (state?.snoozed ?? []).reduce<number | null>((earliest, item) => item.wake_at !== null && (earliest === null || item.wake_at < earliest) ? item.wake_at : earliest, null);
  useEffect(() => {
    if (boot !== "ready" || nextTriageWake === null) return;
    const refreshIfDue = () => { if (Date.now() >= nextTriageWake * 1000) void reload(); };
    const timer = window.setTimeout(() => void reload(), Math.max(1000, Math.min(2147483647, nextTriageWake * 1000 - Date.now() + 500)));
    document.addEventListener("visibilitychange", refreshIfDue);
    return () => { window.clearTimeout(timer); document.removeEventListener("visibilitychange", refreshIfDue); };
  }, [boot, nextTriageWake, reload]);

  const setScheduleDate = useCallback((d: string) => {
    schedDateRef.current = d;
    setScheduleDateState(d);
    void reload(d);
  }, [reload]);

  const run = useCallback(async <T,>(task: () => Promise<T>): Promise<T | undefined> => {
    try {
      const out = await task();
      await reload();
      return out;
    } catch (e) {
      toast(e instanceof ApiError && e.status === 403 ? t("readOnly") : t("actionFailed"));
      return undefined;
    }
  }, [reload, toast, t]);

  const enter = useCallback((user: UserInfo, csrf: string) => {
    setCsrf(csrf);
    userId.current = user.id;
    void saveApiJsonSnapshot("/api/me", { user, csrf });
    setLocale(user.locale);
    setTheme(user.theme);
    if (user.skin && !getDeviceSkinPin()) {
      applySkinDom(user.skin, user.theme, user.minimal_tone);
    } else if (user.minimal_tone) {
      applySkinDom(getDeviceSkinPin() || user.skin || skin, user.theme, user.minimal_tone);
    }
    if (window.location.search.includes("invite=") && !window.location.search.includes("friend=")) {
      const clean = new URL(window.location.href);
      clean.searchParams.delete("invite");
      window.history.replaceState({}, "", `${clean.pathname}${clean.search}${clean.hash}`);
    }
    void reload().then(() => { if (userId.current === user.id) setBoot("ready"); });
  }, [reload]);

  useEffect(() => {
    if (!state) return;
    const maxId = state.messages.reduce((mx, m) => (m.id > mx ? m.id : mx), 0);
    if (seenMsgId < 0 || (dockOpen && maxId > seenMsgId)) {
      setSeenMsgId(maxId);
      try { localStorage.setItem("orbit.seen_msg_id", String(maxId)); } catch { /* ignore */ }
    }
  }, [state, dockOpen, seenMsgId]);

  useEffect(() => {
    if (tripExpensesToken !== null || tripToken !== null || meetToken || portalToken !== null || ledgerToken !== null || projectToken !== null) return;
    api<{ user: UserInfo; csrf: string }>("/api/me")
      .then((me) => enter(me.user, me.csrf))
      .catch(() => setBoot("login"));
  }, [enter, meetToken, tripToken, tripExpensesToken, portalToken, ledgerToken, projectToken]);

  useEffect(() => {
    const onOff = () => setOffline(true);
    const onServedOffline = (event: Event) => {
      const detail = (event as CustomEvent).detail;
      if (detail?.path?.startsWith("/api/state")) setSyncedAt(detail.at || 0);
      setOffline(true);
    };
    const onConfirmedOnline = (event: Event) => {
      if ((event as CustomEvent).detail?.path?.startsWith("/api/state")) setSyncedAt(Date.now());
      if (navigator.onLine !== false) setOffline(false);
    };
    const onBackOnline = () => {
      setOffline(false);
      if (userId.current !== null) void reload();
    };
    window.addEventListener("offline", onOff);
    window.addEventListener("online", onBackOnline);
    window.addEventListener("orbit:offline-served", onServedOffline);
    window.addEventListener("orbit:online-confirmed", onConfirmedOnline);
    return () => {
      window.removeEventListener("offline", onOff);
      window.removeEventListener("online", onBackOnline);
      window.removeEventListener("orbit:offline-served", onServedOffline);
      window.removeEventListener("orbit:online-confirmed", onConfirmedOnline);
    };
  }, [reload]);

  useEffect(() => {
    if (boot !== "ready" || offline) return;
    let seenBundle: number | null = null;
    const es = new EventSource("/api/events/stream");
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data) as { revision?: number; bundle?: number };
        if (typeof msg.bundle === "number" && msg.bundle > 0) {
          if (seenBundle !== null && msg.bundle !== seenBundle) {
            window.location.reload();
            return;
          }
          seenBundle = msg.bundle;
        }
        if (msg.revision !== undefined && msg.revision !== rev.current) {
          void reload();
          void pullDirectNotifications();
        }
      } catch {
        /* ignore malformed frame */
      }
    };
    return () => es.close();
  }, [boot, reload, offline]);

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
      travel_shield: liveTravelShield(state.travel_shield, nowMs),
      timezones: { ...state.timezones, home, secondary, team },
      projects,
      delegation,
      connections,
    };
  }, [state, nowMs]);

  useEffect(() => {
    if (boot !== "ready" || !state) return;
    const end = state.travel_shield?.ends_at;
    if (end && nowMs >= Date.parse(end) && endedTripRef.current !== end) {
      endedTripRef.current = end;
      void reload();
      return;
    }
    const realToday = dateIn(nowMs, state.timezones.home.tz);
    if (realToday !== state.today && midnightReloadRef.current !== realToday) {
      midnightReloadRef.current = realToday;
      void reload();
    }
  }, [boot, state, nowMs, reload]);

  useEffect(() => {
    if (boot !== "ready") return;
    if (navigator.onLine !== false) void pullDirectNotifications();
    const timer = window.setInterval(() => {
      if (navigator.onLine !== false) void pullDirectNotifications();
    }, 18_000);
    const onWake = () => {
      if (navigator.onLine !== false) void pullDirectNotifications();
      if (document.visibilityState === "hidden" || navigator.onLine === false) return;
      if (Date.now() - lastReloadAtRef.current > 45_000) void reload();
    };
    document.addEventListener("visibilitychange", onWake);
    window.addEventListener("pageshow", onWake);
    window.addEventListener("focus", onWake);
    window.addEventListener("online", onWake);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onWake);
      window.removeEventListener("pageshow", onWake);
      window.removeEventListener("focus", onWake);
      window.removeEventListener("online", onWake);
    };
  }, [boot, reload]);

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

  const savePrefs = useCallback((body: Record<string, unknown>) => {
    if (userId.current === null) return Promise.resolve();
    stateRequest.current++;
    const seq = ++prefMutationSeq.current;
    if (typeof body.skin === "string") {
      pendingSkinRef.current = body.skin as Skin;
    }
    return api("/api/me/preferences", "PATCH", body)
      .catch(() => undefined)
      .finally(() => {
        if (seq === prefMutationSeq.current) {
          pendingSkinRef.current = null;
        }
      });
  }, []);
  const toggleLang = useCallback(() => {
    const next: Locale = locale === "zh" ? "en" : "zh";
    setLocale(next);
    void savePrefs({ locale: next });
  }, [locale, savePrefs]);
  const toggleTheme = useCallback(() => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    setTheme(next);
    void savePrefs({ theme: next });
  }, [theme, savePrefs]);
  const setSkin = useCallback((next: Skin) => {
    if (getDeviceSkinPin() !== null) {
      writeDeviceSkinPin(next);
      applySkinDom(next, theme, minimalTone);
      if (userId.current !== null) toast(t("skinSavedDevice"));
    } else {
      applySkinDom(next, theme, minimalTone);
      if (userId.current !== null) {
        void savePrefs({ skin: next });
        toast(t("skinSavedAccount"));
      }
    }
  }, [theme, minimalTone, savePrefs, toast, t]);
  const setMinimalTone = useCallback((next: MinimalTone) => {
    applySkinDom(skin, theme, next);
    if (userId.current !== null) {
      void savePrefs({ minimal_tone: next });
      toast(t("minimalToneSaved"));
    }
  }, [skin, theme, savePrefs, toast, t]);
  const toggleSkin = useCallback(() => {
    setSkin(skin === "minimal" ? "companion" : "minimal");
  }, [skin, setSkin]);
  const setDeviceSkinPin = useCallback((pin: Skin | null) => {
    writeDeviceSkinPin(pin);
    if (pin !== null) {
      applySkinDom(pin, theme, minimalTone);
      toast(t("skinSavedDevice"));
    } else {
      applySkinDom(skin, theme, minimalTone);
      void savePrefs({ skin });
      toast(t("skinSavedAccount"));
    }
  }, [skin, theme, minimalTone, savePrefs, toast, t]);
  const openTrash = useCallback((cab?: Cabin | "all") => {
    setTrashCabin(cab || "all");
    setTrashOpen(true);
  }, []);
  const go = useCallback((c: Cabin) => {
    setCabin((prev) => {
      if (prev !== c) {
        cabinHistoryRef.current = [...cabinHistoryRef.current.slice(-11), prev];
      }
      return c;
    });
    window.history.replaceState(null, "", `#${c}`);
  }, []);
  const openCalendarTool = (tool: CalendarTool) => {
    setCalendarTool(tool);
    go("schedule");
  };
  const openDock = useCallback((mode?: "router" | "direct" | "roundtable", target?: string, messageId?: number) => {
    setFocusMessage(messageId);
    if (mode) setDockMode(mode);
    if (target) setDockTarget(target);
    setDockOpen(true);
  }, []);
  const openQuickImport = useCallback(() => {
    setQuickImportInit(null);
    setQuickImportOpen(true);
  }, []);
  const setSecondary = useCallback((tz: string) => { void api("/api/me/preferences", "PATCH", { secondary_timezone: tz }).then(() => reload()); }, [reload]);
  const setHome = useCallback((tz: string) => { void api("/api/me/preferences", "PATCH", { home_timezone: tz }).then(() => reload()); }, [reload]);
  const logout = async () => {
    await api("/api/auth/logout", "POST").catch(() => undefined);
    const id = userId.current;
    if (id !== null && !isTemporaryDevice()) await clearPrivateInbox(id).catch(() => undefined);
    await clearAllOfflineCaches();
    clearSession();
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey && e.key.toLowerCase() === "l") { e.preventDefault(); toggleLang(); }
      else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette(true); }
      else if (e.key === "Escape") setPalette(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleLang]);

  useEffect(() => {
    const anyOverlay = dockOpen || palette || trashOpen || releasesOpen || Boolean(ritual) || quickImportOpen || Boolean(pasteDraft);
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
  }, [boot, dockOpen, palette, trashOpen, releasesOpen, ritual, quickImportOpen, pasteDraft]);

  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (boot !== "ready" || !state) return;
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
      void api<{ draft: BookingDraft }>(`/api/trips/${trip.id}/ingest/parse`, "POST", { text })
        .then(({ draft }) => {
          if (userId.current !== state.user.id) return;
          const travelers = draft.travelers ?? (draft.kind === "transit" ? [selected?.traveler || state.user.username] : []);
          setPasteDraft({ tripId: trip.id, draft: { ...draft, travelers } });
        })
        .catch(() => undefined);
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
    return <GuestPortalView token={portalToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (tripCoopToken !== null) {
    return <GuestTripCoopView token={tripCoopToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (tripExpensesToken !== null) {
    return <GuestTripExpenseSummary token={tripExpensesToken} locale={locale} t={t} />;
  }
  if (tripToken !== null) {
    return <GuestTripView token={tripToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (meetToken) {
    return <GuestMeetView token={meetToken} t={t} locale={locale} theme={theme} toggleLang={toggleLang} toggleTheme={toggleTheme} />;
  }
  if (friendToken !== null && boot !== "loading") {
    return (
      <GuestFriendView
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

  const ctx: Ctx = { agentPage, locale, t, b, state: liveState, reload, run, go, cabin, scheduleDate: scheduleDate || liveState.schedule_date || liveState.today, setScheduleDate, openDock, openRitual: setRitual, openQuickImport, openTrash, setSecondary, setHome, toast, toggleLang, toggleTheme, skin, setSkin, toggleSkin, minimalTone, setMinimalTone, deviceSkinPin, setDeviceSkinPin, dockMode, offline, hideSamples, setHideSamples };
  const trashTotal = liveState.trash_summary?.total ?? 0;
  const lead = liveState.agents.find((a) => a.slug === LEAD[cabin]) ?? liveState.agents[0];
  const perchAgent = dockMode === "direct" ? (liveState.agents.find((a) => a.slug === dockTarget) ?? lead) : lead;
  const pending = pendingCount;
  const incomingFriends = liveState.connections?.incoming_requests.length ?? 0;
  const unreadChat = dockOpen || seenMsgId < 0
    ? 0
    : liveState.messages.filter((m) => m.sender === "agent" && m.id > seenMsgId).length;
  const group = NAV.find((n) => n.id === cabin)!.group;
  const tz = liveState.timezones;
  const validMobileNav = Array.isArray(mobileNav) && mobileNav.length === 4 && new Set(mobileNav).size === 4 && mobileNav.every(isCabin) ? mobileNav : (["triage", "schedule", "work", "trips"] as Cabin[]);
  const View = cabin === "schedule" ? null : { triage: TriageView, work: WorkView, trips: TripsView, ledger: LedgerView, life: LifeView, connections: ConnectionsView, agents: AgentsView }[cabin];

  return (
    <AppContext.Provider value={ctx}>
      <OrbitActionBusProvider>
        <div className="app" data-dock={dockOpen && desktop ? "split" : "closed"}>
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
                  onClick={() => openTrash(cabin)}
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
                <button type="button" className="icon-btn" onClick={logout} aria-label={t("signOut")} title={t("signOut")}><LogoutIcon size={16} /></button>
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
              {offline && <span className="badge pin">{t("offlineBadge")}</span>}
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
                  onClick={() => setTopMenuOpen((v) => !v)}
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
                      onClick={() => { setTopMenuOpen(false); go("connections"); }}
                    >
                      <ConnectionsIcon size={15} />
                      <span>{t("navConnections")}</span>
                      {incomingFriends > 0 && <em className="topbar-more-tag tnum">{incomingFriends}</em>}
                    </button>
                    <button type="button" role="menuitem" data-action="trash" className="topbar-more-item"
                      onClick={() => { setTopMenuOpen(false); openTrash(cabin); }}>
                      <Trash2 size={15} strokeWidth={1.75} aria-hidden="true" />
                      <span>{t("trashBtn")}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      data-action="agents"
                      className="topbar-more-item"
                      data-current={cabin === "agents" || undefined}
                      onClick={() => { setTopMenuOpen(false); go("agents"); }}
                    >
                      <SettingsIcon size={15} />
                      <span>{t("navAgents")}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      data-action="skin"
                      className="topbar-more-item"
                      onClick={() => { setTopMenuOpen(false); toggleSkin(); }}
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
                      onClick={() => { setTopMenuOpen(false); toggleTheme(); }}
                    >
                      {theme === "dark" ? <SunIcon size={15} /> : <MoonIcon size={15} />}
                      <span>{t(theme === "dark" ? "topThemeToLight" : "topThemeToDark")}</span>
                    </button>
                    <button
                      type="button"
                      role="menuitem"
                      data-action="lang"
                      className="topbar-more-item"
                      onClick={() => { setTopMenuOpen(false); toggleLang(); }}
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
                      onClick={() => { setTopMenuOpen(false); logout(); }}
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
            {isTemporaryDevice() && !offline && <small className="today-sync" title={t("deviceTempHint")}>{t("deviceTemporary")} · {t("deviceTempHint")}</small>}
            <OrbitFollowBar />
            <OrbitMainStage cabin={cabin} onScrolledChange={setMainScrolled}>
              {View ? <View /> : <ScheduleView tool={calendarTool} onToolOpened={() => setCalendarTool(null)} />}
            </OrbitMainStage>
            <div id="trip-desktop-dock-slot" />
          </div>

          <CopilotDock open={dockOpen} focusMessage={focusMessage} onClose={() => setDockOpen(false)} mode={dockMode} setMode={setDockMode} target={dockTarget} setTarget={setDockTarget} />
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
            overlayOpen={palette || trashOpen || releasesOpen || Boolean(ritual) || quickImportOpen || Boolean(pasteDraft)}
            onOpenDock={() => setDockOpen(true)}
            t={t}
          />
        )}

        <div className="orbit-bottom-bars">
          <div id="trip-phone-dock-slot" />
          {mobileMore && <div className="today-mobile-menu" role="dialog" aria-label={t("todayMore")}>
            <div className="today-mobile-menu-head"><strong>{t(navEditing ? "todayCustomizeHint" : "todayMore")}</strong><button type="button" className="btn sm" disabled={navEditing && navDraft.length !== 4} onClick={() => { if (navEditing) { setMobileNav(navDraft); setNavEditing(false); } else { setNavDraft([...validMobileNav]); setNavEditing(true); } }}>{t(navEditing ? "todayDone" : "todayCustomize")}</button></div>
            <div className="today-mobile-menu-grid">{NAV.filter((n) => navEditing || !validMobileNav.includes(n.id)).map((n) => <button key={n.id} type="button" aria-pressed={navEditing ? navDraft.includes(n.id) : undefined} disabled={navEditing && navDraft.length >= 4 && !navDraft.includes(n.id)} onClick={() => { if (navEditing) setNavDraft((all) => all.includes(n.id) ? all.filter((id) => id !== n.id) : [...all, n.id]); else { setMobileMore(false); go(n.id); } }}><n.icon size={18} /><span>{t(n.key)}</span></button>)}</div>
          </div>}
          <nav className="bottom-dock" aria-label={t("navMain")}>
            {validMobileNav.map((id) => { const n = NAV.find((entry) => entry.id === id)!; return (
              <button type="button" key={n.id} data-cabin={n.id} aria-current={cabin === n.id ? "page" : undefined} onClick={() => { setMobileMore(false); go(n.id); }}>
                <n.icon size={22} /><span>{t(n.id === "schedule" ? "todayNavSchedule" : n.id === "work" ? "todayNavWork" : n.id === "trips" ? "todayNavTrips" : n.key)}</span>
                {n.id === "triage" && pending > 0 && <i className="dot tnum">{pending}</i>}
              </button>
            ); })}
            <button type="button" aria-expanded={mobileMore} aria-label={t("todayMore")} onClick={() => { setMobileMore((v) => !v); setNavEditing(false); }}><MoreHorizontal size={22} /><span>{t("todayMore")}</span></button>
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
        <TrashModal open={trashOpen} initialCabin={trashCabin} onClose={() => setTrashOpen(false)} />
        <ReleaseNotesModal
          open={releasesOpen}
          onClose={closeReleases}
          locale={locale}
          t={t}
          buildRev={liveState.version}
          onJumpCabin={go}
        />
        {ritual && <DailyRitualModal initialMode={ritual} onClose={() => setRitual(null)} />}
        {quickImportOpen && (
          <QuickIngestModal
            initial={quickImportInit}
            onClose={() => { setQuickImportOpen(false); setQuickImportInit(null); }}
          />
        )}
        {pasteDraft && (
          <Modal title={t("pasteDetectedTitle")} closeLabel={t("close")} onClose={() => setPasteDraft(null)}>
            <div className="stack">
              <strong>{pasteDraft.draft.badge} · {locale === "en" ? pasteDraft.draft.title_en : pasteDraft.draft.title_zh}</strong>
              <p className="muted small tnum">{pasteDraft.draft.date && `${pasteDraft.draft.date} · `}{pasteDraft.draft.start_time}–{pasteDraft.draft.end_time} · {locale === "en" ? pasteDraft.draft.meta_en : pasteDraft.draft.meta_zh}</p>
              <div className="row-gap end">
                <button type="button" className="btn" onClick={() => setPasteDraft(null)}>{t("cancel")}</button>
                <button type="button" className="btn primary" onClick={async () => {
                  const d = pasteDraft.draft;
                  const ok = await run(() => api(`/api/trips/${pasteDraft.tripId}/ingest/commit`, "POST", {
                    kind: d.kind, day_index: d.day_index, date: d.date || undefined, travelers: d.travelers, badge: d.badge, title_zh: d.title_zh, title_en: d.title_en || d.title_zh,
                    start_time: d.start_time, end_time: d.end_time, origin_tz: d.origin_tz, dest_tz: d.dest_tz, day_offset: d.day_offset,
                    meta_zh: d.meta_zh, meta_en: d.meta_en || d.meta_zh,
                  }));
                  if (ok) { toast(t("bookingAdded")); setPasteDraft(null); go("trips"); }
                }}>{t("commitBooking")}</button>
              </div>
            </div>
          </Modal>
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
          <div className="toast" role="status">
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
                  } catch {
                    toast(t("trashRestoreFailed"));
                  }
                }}
              >
                {t("trashUndo")}
              </button>
            )}
          </div>
        )}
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
            <button type="button" key={n.id} data-cabin={n.id} className="rail-btn" aria-current={cabin === n.id ? "page" : undefined} onClick={() => go(n.id)} title={t(n.key)}>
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
  // Pointer-follow spotlight: feed cursor coordinates to the hovered surface (mouse only, rAF throttled).
  useEffect(() => {
    const root = scrollRef.current;
    if (!root || typeof window.matchMedia !== "function") return;
    if (!window.matchMedia("(hover: hover) and (pointer: fine)").matches) return;
    let raf = 0;
    let last: PointerEvent | null = null;
    const apply = () => {
      raf = 0;
      const ev = last;
      if (!ev) return;
      const host = (ev.target as Element | null)?.closest?.<HTMLElement>(".card, .task, .seat, .pool-item");
      if (!host) return;
      const rect = host.getBoundingClientRect();
      host.style.setProperty("--mx", `${Math.round(ev.clientX - rect.left)}px`);
      host.style.setProperty("--my", `${Math.round(ev.clientY - rect.top)}px`);
    };
    const onMove = (ev: PointerEvent) => {
      if (ev.pointerType !== "mouse") return;
      last = ev;
      if (!raf) raf = requestAnimationFrame(apply);
    };
    root.addEventListener("pointermove", onMove, { passive: true });
    return () => {
      root.removeEventListener("pointermove", onMove);
      if (raf) cancelAnimationFrame(raf);
    };
  }, []);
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
