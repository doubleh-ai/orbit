import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useApp, type ActiveAgentPage } from "../ctx";
import type { OrbitUiIntent } from "../types";
import "../styles/agent-cursor.css";

export type ExecMode = "guided" | "fast";

interface ActionBusCtx {
  execMode: ExecMode;
  setExecMode: (mode: ExecMode) => void;
  followEnabled: boolean;
  setFollowEnabled: (enabled: boolean) => void;
  isControlling: boolean;
  cancelScheduleFollow: (blockId: string | number) => void;
  enqueue: (intents: OrbitUiIntent[], opts?: { speaker?: string; force?: boolean; mode?: ExecMode; onBeforeMobileJump?: () => void }) => void;
}

interface BannerState {
  status: string;
  controlling: boolean;
  paused: boolean;
  fading: boolean;
}

interface RippleItem {
  id: number;
  x: number;
  y: number;
}

interface ActiveRun {
  stopped: boolean;
  controlling: boolean;
  fast: boolean;
  wake: (() => void) | null;
  badgeFrame: number | null;
  highlight: HTMLElement | null;
  intent: OrbitUiIntent;
  speaker: string;
}

const EXEC_MODE_KEY = "orbit.exec_mode";
const FOLLOW_KEY = "orbit.follow_enabled";
const MANUAL_GRACE_MS = 2200;
const GUIDED_TIMINGS = { enterMs: 220, moveMs: 740, clickMs: 260, dwellMs: 560, finishHoldMs: 820 };

const ActionBusContext = createContext<ActionBusCtx | null>(null);
const BannerContext = createContext<{
  banner: BannerState | null;
  jumpNow: () => void;
  toggleMode: () => void;
  toggleFollow: () => void;
} | null>(null);

export const useActionBus = (): ActionBusCtx => {
  const ctx = useContext(ActionBusContext);
  if (!ctx) throw new Error("OrbitActionBusProvider missing");
  return ctx;
};

function rectFor(el: Element | null): DOMRect | null {
  if (!el || (el as HTMLElement).hidden) return null;
  const r = el.getBoundingClientRect();
  return r.width > 0.5 && r.height > 0.5 ? r : null;
}

function cursorBounds() {
  const width = window.innerWidth || 1200;
  const height = window.innerHeight || 800;
  const shell = document.querySelector<HTMLElement>(".copilot-shell");
  const drawer = shell?.dataset.state === "open" ? rectFor(shell) : null;
  const right = drawer ? Math.min(width - drawer.width, drawer.left) : width;
  return { height, right: Math.max(240, right), enterX: drawer ? Math.max(120, right - 28) : width * 0.68 };
}

function fitBadge(cursor: HTMLElement | null, x: number, y: number, bounds: { height: number; right: number }) {
  if (!cursor) return;
  const left = x - 32;
  const right = bounds.right - x - 32;
  const flipped = (x > bounds.right - 220 && left >= 32) || (right < 32 && left > right);
  cursor.classList.toggle("is-flipped-x", flipped);
  cursor.style.setProperty("--cursor-badge-max-width", `${Math.max(0, Math.min(260, flipped ? left : right))}px`);
  cursor.style.setProperty("--cursor-badge-y", `${Math.min(10, bounds.height - y - 32)}px`);
}

function moveCursorEl(cursor: HTMLElement | null, x: number, y: number, bounds: { height: number; right: number }) {
  const point = {
    x: Math.max(16, Math.min(bounds.right - 24, x)),
    y: Math.max(16, Math.min(bounds.height - 24, y)),
  };
  cursor?.style.setProperty("--cursor-x", `${point.x}px`);
  cursor?.style.setProperty("--cursor-y", `${point.y}px`);
  fitBadge(cursor, point.x, point.y, bounds);
  return point;
}

function pulseElement(el: HTMLElement | null) {
  if (!el) return;
  el.classList.remove("agent-focus-pulse");
  void el.offsetWidth;
  el.classList.add("agent-focus-pulse");
  window.setTimeout(() => el.classList.remove("agent-focus-pulse"), 1450);
}

function needsRecord(intent: OrbitUiIntent) {
  return intent.target_id != null && ["block", "task", "contact", "vault", "trip", "trip_item", "memory"].includes(intent.target_kind ?? "");
}

function findTargetElement(intent: OrbitUiIntent, page: ActiveAgentPage | null): HTMLElement | null {
  const id = intent.target_id !== undefined && intent.target_id !== null ? String(intent.target_id) : "";
  if (intent.action_id === "trips.focus_address") return document.querySelector<HTMLElement>(`[data-route-item-id="${CSS.escape(id)}"]`);
  if (intent.target_kind === "memory") return document.querySelector<HTMLElement>(`[data-memory-id="${CSS.escape(id)}"]`);
  const selectors: string[] = [];
  if (intent.target_kind === "ritual" && id) selectors.push(`[data-ritual="${CSS.escape(id)}"]`);
  if (intent.target_kind === "trip" && id && page?.selection.project_id === Number(id)) selectors.push(".trip-head");
  if (intent.target_kind === "task" && id) selectors.push(`[data-task-id="${CSS.escape(id)}"]`);
  if (intent.target_kind === "block" && id) selectors.push(`[data-block-id="${CSS.escape(id)}"]`);
  if (intent.target_kind === "trip_item" && id) selectors.push(`[data-trip-item-id="${CSS.escape(id)}"]`);
  if (intent.target_kind === "vault" && id) selectors.push(`[data-vault-id="${CSS.escape(id)}"]`);
  if (intent.target_kind === "contact" && id) selectors.push(`[data-contact-id="${CSS.escape(id)}"]`);
  // Never claim success or pulse an unrelated card when opening a specific record.
  if (!needsRecord(intent)) selectors.push(".cabin-stage .card", ".cabin-stage section", ".cabin-stage");
  for (const sel of selectors) {
    const el = document.querySelector<HTMLElement>(sel);
    if (el && rectFor(el)) return el;
  }
  return null;
}

function waitForTarget(run: ActiveRun, find: () => HTMLElement | null, timeout: number) {
  const initial = find();
  if (initial) return initial;
  return new Promise<HTMLElement | null>((resolve) => {
    const check = () => {
      const el = find();
      if (el || document.querySelector(".cabin-stage .page-load-error")) finish(el);
    };
    const observer = new MutationObserver(check);
    function finish(el: HTMLElement | null) {
      observer.disconnect();
      window.removeEventListener("orbit:selection", check);
      window.clearTimeout(timer);
      run.wake = null;
      resolve(el);
    }
    const timer = window.setTimeout(() => finish(null), timeout);
    run.wake = () => finish(null);
    window.addEventListener("orbit:selection", check);
    observer.observe(document.body, { childList: true, subtree: true });
    check();
  });
}

function nextFrames(count = 2): Promise<void> {
  return new Promise((resolve) => {
    let n = count;
    const step = () => {
      if (--n <= 0) resolve();
      else window.requestAnimationFrame(step);
    };
    window.requestAnimationFrame(step);
  });
}

export function OrbitActionBusProvider({ children }: { children: ReactNode }) {
  const { go, cabin, agentPage, setScheduleDate, openScheduleDay, openRitual, t, b, skin, state, toast } = useApp();
  const [execMode, setExecModeState] = useState<ExecMode>(() => {
    try { return localStorage.getItem(EXEC_MODE_KEY) === "guided" ? "guided" : "fast"; } catch { return "fast"; }
  });
  const [followEnabled, setFollowEnabledState] = useState<boolean>(() => {
    try { return sessionStorage.getItem(FOLLOW_KEY) !== "0"; } catch { return true; }
  });
  const [isControlling, setIsControlling] = useState(false);
  const [cursorVisible, setCursorVisible] = useState(false);
  const [cursorLabel, setCursorLabel] = useState("");
  const [ripples, setRipples] = useState<RippleItem[]>([]);
  const [banner, setBanner] = useState<BannerState | null>(null);

  const cursorRef = useRef<HTMLDivElement | null>(null);
  const activeRef = useRef<ActiveRun | null>(null);
  const batchRef = useRef<OrbitUiIntent[]>([]);
  const waitingRef = useRef<{ intent: OrbitUiIntent; speaker: string; reason: "manual" | "pause" } | null>(null);
  const lastManualAt = useRef<number>(-Infinity);
  const execModeRef = useRef<ExecMode>(execMode);
  const followRef = useRef<boolean>(followEnabled);
  const cabinRef = useRef(cabin);
  const skinRef = useRef(skin);
  const bannerTimer = useRef<number>(0);
  const bannerFadeTimer = useRef<number>(0);
  const rippleSeq = useRef(0);

  execModeRef.current = execMode;
  followRef.current = followEnabled;
  cabinRef.current = cabin;
  skinRef.current = skin;

  const isCompact = () => window.innerWidth < 600;

  const clearBannerTimers = () => {
    window.clearTimeout(bannerTimer.current);
    window.clearTimeout(bannerFadeTimer.current);
  };

  const showBanner = useCallback((status: string, opts: { controlling?: boolean; paused?: boolean } = {}) => {
    if (isCompact()) return;
    clearBannerTimers();
    const controlling = Boolean(opts.controlling);
    const paused = Boolean(opts.paused);
    setBanner({ status, controlling, paused, fading: false });
    if (!controlling && !paused) {
      bannerTimer.current = window.setTimeout(() => {
        setBanner((cur) => (cur ? { ...cur, fading: true } : null));
        bannerFadeTimer.current = window.setTimeout(() => setBanner(null), 200);
      }, 5200);
    }
  }, []);

  const hideControl = useCallback((run: ActiveRun) => {
    if (!run.controlling) return;
    run.controlling = false;
    run.wake?.();
    if (run.badgeFrame !== null) window.cancelAnimationFrame(run.badgeFrame);
    run.badgeFrame = null;
    run.highlight?.classList.remove("agent-step-target");
    run.highlight = null;
    cursorRef.current?.classList.remove("is-clicking", "is-entering");
    setCursorVisible(false);
    setIsControlling(false);
  }, []);

  const stopActive = useCallback((reason: "manual" | "pause" | "superseded") => {
    const run = activeRef.current;
    if (!run || run.stopped) return;
    run.stopped = true;
    if (reason === "manual") batchRef.current = [];
    if (!run.controlling) { run.wake?.(); return; }
    hideControl(run);
    if (reason === "manual" || reason === "pause") {
      waitingRef.current = { intent: run.intent, speaker: run.speaker, reason };
      const lbl = b(run.intent.label);
      showBanner(
        reason === "manual" ? t("followManualPause", { label: lbl }) : t("followPaused", { label: lbl }),
        { paused: true },
      );
    }
  }, [b, hideControl, showBanner, t]);

  const spawnRipple = useCallback((x: number, y: number) => {
    const id = ++rippleSeq.current;
    setRipples((prev) => [...prev, { id, x, y }]);
    window.setTimeout(() => {
      setRipples((prev) => prev.filter((item) => item.id !== id));
    }, 580);
  }, []);

  const waitStep = (run: ActiveRun, ms: number) => {
    if (!run.controlling || ms <= 0) return Promise.resolve();
    return new Promise<void>((resolve) => {
      const timer = window.setTimeout(finish, ms);
      function finish() {
        window.clearTimeout(timer);
        run.wake = null;
        resolve();
      }
      run.wake = finish;
    });
  };

  const trackBadge = (run: ActiveRun) => {
    const sync = () => {
      if (!run.controlling || !cursorRef.current) return;
      const rect = cursorRef.current.getBoundingClientRect();
      fitBadge(cursorRef.current, rect.left, rect.top, cursorBounds());
      run.badgeFrame = window.requestAnimationFrame(sync);
    };
    sync();
  };

  const performIntent = useCallback(async (
    intent: OrbitUiIntent,
    speaker: string,
    force: boolean,
    overrideMode?: ExecMode,
  ) => {
    const compact = isCompact();
    if (!force && (!followRef.current || compact)) {
      waitingRef.current = { intent, speaker, reason: "pause" };
      showBanner(t("followPaused", { label: b(intent.label) }), { paused: true });
      return;
    }
    if (!force && Date.now() - lastManualAt.current < MANUAL_GRACE_MS) {
      waitingRef.current = { intent, speaker, reason: "manual" };
      showBanner(t("followManualPause", { label: b(intent.label) }), { paused: true });
      return;
    }

    const guidedAddress = overrideMode === "guided" && intent.action_id === "trips.focus_address";
    const mode = compact && !guidedAddress ? "fast" : (overrideMode ?? (skinRef.current === "minimal" ? "fast" : execModeRef.current));
    const run: ActiveRun = {
      stopped: false, controlling: false, fast: mode === "fast",
      wake: null, badgeFrame: null, highlight: null, intent, speaker,
    };
    activeRef.current = run;
    waitingRef.current = null;

    const needsCabinSwitch = cabinRef.current !== intent.cabin || Boolean(intent.date);
    const totalSteps = needsCabinSwitch ? 2 : 1;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const timing = reduced ? { ...GUIDED_TIMINGS, moveMs: 160, dwellMs: 280, finishHoldMs: 520 } : GUIDED_TIMINGS;

    const executeNav = () => {
      if (intent.target_kind === "block" && intent.date) {
        // Switch out of week/month mode before looking for the exact time block.
        openScheduleDay(intent.date);
        return;
      }
      if (intent.date) setScheduleDate(intent.date);
      go(intent.cabin);
    };

    const preciseTarget = needsRecord(intent);
    const targetMissing = () => {
      const message = t(intent.target_kind === "memory" ? "memoryTargetMissing"
        : intent.action_id === "trips.focus_address" ? "mapTargetMissing" : "planTargetMissing");
      if (compact) toast(message);
      else showBanner(message);
    };

    const executeTarget = () => {
      if (intent.target_kind === "ritual" && (intent.target_id === "kickoff" || intent.target_id === "shutdown")) {
        openRitual(intent.target_id);
      }
    };

    const prepareTarget = async () => {
      const mounted = () => intent.cabin === "triage" || (agentPage.current?.cabin === intent.cabin
        && agentPage.current.userId === state.user.id);
      // A lazy cabin can take much longer than the cursor animation. Its layout
      // effect publishes the selection before its focus listeners are attached.
      if (!mounted()) {
        const stage = await waitForTarget(run, () => mounted() ? document.querySelector<HTMLElement>(".cabin-stage") : null, 15000);
        if (!stage || run.stopped) return null;
        await nextFrames(2);
      }
      if (run.stopped || !mounted() || cabinRef.current !== intent.cabin) return null;
      if (intent.target_kind === "memory") window.dispatchEvent(new Event("orbit:focus-memory"));
      else if (intent.action_id === "trips.focus_address") {
        window.dispatchEvent(new CustomEvent("orbit:focus-trip-address", { detail: Number(intent.target_id) }));
      } else if (intent.target_kind === "trip" && intent.target_id != null) {
        // The picker may hide older trips. Use the same direct selection as Search.
        try {
          sessionStorage.removeItem("orbit.focus_trip_item_id");
          sessionStorage.removeItem("orbit.open_trip_share");
          sessionStorage.setItem("orbit.focus_trip_id", String(intent.target_id));
          window.dispatchEvent(new Event("orbit:focus-trip"));
        } catch { /* The selected id is still checked below. */ }
      }
      await nextFrames(2);
      if (run.stopped) return null;
      // A streamed receipt may arrive just before the workspace refresh.
      return waitForTarget(run, () => mounted() ? findTargetElement(intent, agentPage.current) : null,
        intent.action_id === "trips.focus_address" ? 12000 : 2000);
    };

    if (run.fast) {
      executeNav();
      await nextFrames(3);
      if (run.stopped) return;
      executeTarget();
      const target = await prepareTarget();
      if (run.stopped) return;
      if (!target) {
        if (preciseTarget) targetMissing();
        activeRef.current = null;
        return;
      }
      if (preciseTarget) target?.scrollIntoView({ block: "center", behavior: "instant" });
      pulseElement(target);
      showBanner(t("followCompleted", { label: b(intent.label) }));
      activeRef.current = null;
      return;
    }

    try {
      run.controlling = true;
      setIsControlling(true);
      setCursorVisible(true);
      await nextFrames(1);
      if (run.stopped) return;
      const cursor = cursorRef.current;
      const bounds = cursorBounds();
      cursor?.classList.add("is-entering");
      cursor?.style.setProperty("--cursor-move-ms", `${timing.moveMs}ms`);
      cursor?.style.setProperty("--cursor-enter-ms", `${timing.enterMs}ms`);
      moveCursorEl(cursor, bounds.enterX, 180, bounds);

      let stepIdx = 0;
      const animateClick = async (el: HTMLElement | null, labelText: string, shouldClick: boolean) => {
        stepIdx += 1;
        setCursorLabel(`${speaker} · ${labelText}`);
        showBanner(t("followControlling", { name: speaker, step: stepIdx, total: totalSteps, label: labelText }), { controlling: true });
        if (stepIdx === 1) {
          await waitStep(run, timing.enterMs);
          cursor?.classList.remove("is-entering");
        }
        if (run.stopped || !run.controlling) return;
        el?.scrollIntoView?.({ block: "nearest", inline: "nearest", behavior: "instant" });
        const rect = rectFor(el);
        const curBounds = cursorBounds();
        const pt = moveCursorEl(
          cursor,
          rect ? rect.left + rect.width / 2 : curBounds.right * 0.55,
          rect ? rect.top + rect.height / 2 : curBounds.height * 0.4,
          curBounds,
        );
        trackBadge(run);
        run.highlight?.classList.remove("agent-step-target");
        run.highlight = null;
        await waitStep(run, timing.moveMs);
        if (run.badgeFrame !== null) window.cancelAnimationFrame(run.badgeFrame);
        run.badgeFrame = null;
        if (run.stopped || !run.controlling) return;
        fitBadge(cursor, pt.x, pt.y, curBounds);
        if (shouldClick) {
          run.highlight = el;
          el?.classList.add("agent-step-target");
          cursor?.classList.add("is-clicking");
          spawnRipple(pt.x, pt.y);
          await waitStep(run, timing.clickMs);
          cursor?.classList.remove("is-clicking");
        }
      };

      if (needsCabinSwitch) {
        const railBtn = document.querySelector<HTMLElement>(`.rail-btn[data-cabin="${intent.cabin}"]`);
        const navBtn = rectFor(railBtn) ? railBtn : document.querySelector<HTMLElement>(`.bottom-dock button[data-cabin="${intent.cabin}"]`);
        await animateClick(navBtn, b(intent.label), true);
        if (run.stopped) return;
        executeNav();
        await nextFrames(3);
        if (run.controlling) await waitStep(run, timing.dwellMs);
      }
      if (run.stopped) return;

      const targetEl = await prepareTarget();
      if (run.stopped) return;
      if (!targetEl) {
        run.stopped = true;
        if (preciseTarget) targetMissing();
        return;
      }
      const isInteractiveTarget = intent.target_kind === "ritual" || intent.target_kind === "trip" || intent.change_kind === "write";
      await animateClick(targetEl, b(intent.label), isInteractiveTarget);
      if (run.stopped) return;
      executeTarget();
      pulseElement(targetEl);
      if (run.controlling) {
        const doneLabel = t("followCompleted", { label: b(intent.label) });
        setCursorLabel(`${speaker} · ${doneLabel}`);
        showBanner(doneLabel, { controlling: true });
        await waitStep(run, timing.finishHoldMs);
      }
    } finally {
      if (run.controlling) {
        hideControl(run);
        if (!run.stopped) showBanner(t("followCompleted", { label: b(intent.label) }));
      }
      if (activeRef.current === run) activeRef.current = null;
    }
  }, [agentPage, b, go, hideControl, openRitual, openScheduleDay, setScheduleDate, showBanner, spawnRipple, state.user.id, t, toast]);

  const enqueue = useCallback((
    intents: OrbitUiIntent[],
    opts?: { speaker?: string; force?: boolean; mode?: ExecMode; onBeforeMobileJump?: () => void },
  ) => {
    const valid = intents.filter((item) => {
      if (!item || item.protocol !== "orbit.ui_intent.v1" || !item.cabin) return false;
      if (item.target_kind !== "memory") return true;
      // Skip stale receipts before closing the phone drawer or leaving the current tab.
      if (item.cabin !== "agents" || !item.target_id || (opts?.force && !state.memories?.some(m => m.id === item.target_id))) {
        toast(t("memoryTargetMissing"));
        return false;
      }
      return true;
    });
    if (!valid.length) return;
    batchRef.current = valid;
    stopActive("superseded");
    if (isCompact() && opts?.force && opts.onBeforeMobileJump) opts.onBeforeMobileJump();
    const speaker = opts?.speaker || "Navi";
    void (async () => {
      for (const intent of valid) {
        if (batchRef.current !== valid) break;
        await performIntent(intent, speaker, Boolean(opts?.force), opts?.mode);
      }
    })();
  }, [performIntent, state.memories, stopActive, t, toast]);

  // Editing a block takes over its own replay, including the preceding create-task step.
  // Keep the user's follow preference and manual grace period intact.
  const cancelScheduleFollow = useCallback((blockId: string | number) => {
    if (!batchRef.current.some(i => i.target_kind === "block" && i.target_id === blockId)) return;
    batchRef.current = [];
    stopActive("superseded");
    activeRef.current = null;
    waitingRef.current = null;
    clearBannerTimers();
    setBanner(null);
  }, [stopActive]);

  const setExecMode = useCallback((mode: ExecMode) => {
    setExecModeState(mode);
    try { localStorage.setItem(EXEC_MODE_KEY, mode); } catch { /* ignore */ }
    if (mode === "fast" && activeRef.current?.controlling) {
      activeRef.current.fast = true;
      hideControl(activeRef.current);
      showBanner(t("followCompleted", { label: b(activeRef.current.intent.label) }));
    }
  }, [b, hideControl, showBanner, t]);

  const setFollowEnabled = useCallback((enabled: boolean) => {
    setFollowEnabledState(enabled);
    try { sessionStorage.setItem(FOLLOW_KEY, enabled ? "1" : "0"); } catch { /* ignore */ }
    if (!enabled) {
      stopActive("pause");
    } else if (waitingRef.current?.reason === "pause") {
      const { intent, speaker } = waitingRef.current;
      waitingRef.current = null;
      void performIntent(intent, speaker, true);
    }
  }, [performIntent, stopActive]);

  const jumpNow = useCallback(() => {
    const waiting = waitingRef.current;
    if (!waiting) return;
    waitingRef.current = null;
    void performIntent(waiting.intent, waiting.speaker, true, "fast");
  }, [performIntent]);

  const toggleMode = useCallback(() => {
    setExecMode(activeRef.current?.controlling || execModeRef.current === "guided" ? "fast" : "guided");
  }, [setExecMode]);

  const toggleFollow = useCallback(() => {
    setFollowEnabled(!activeRef.current?.controlling && !followRef.current);
  }, [setFollowEnabled]);

  useEffect(() => {
    // A hash, keyboard or navigation change also cancels outstanding batch steps.
    if (activeRef.current && activeRef.current.intent.cabin !== cabin) stopActive("manual");
  }, [cabin, stopActive]);

  useEffect(() => {
    const onManual = (event: Event) => {
      if (event.type === "pointermove") {
        const pe = event as PointerEvent;
        if (!activeRef.current?.controlling || Math.hypot(pe.movementX || 0, pe.movementY || 0) < 6) return;
      }
      const target = event.target as HTMLElement | null;
      if (target?.closest(".main, .rail, .bottom-dock") && !target.closest(".copilot-shell, .copilot-follow-bar")) {
        lastManualAt.current = Date.now();
        stopActive("manual");
      }
    };
    window.addEventListener("wheel", onManual, { passive: true, capture: true });
    window.addEventListener("pointerdown", onManual, { passive: true, capture: true });
    window.addEventListener("pointermove", onManual, { passive: true, capture: true });
    return () => {
      batchRef.current = [];
      stopActive("superseded");
      window.removeEventListener("wheel", onManual, true);
      window.removeEventListener("pointerdown", onManual, true);
      window.removeEventListener("pointermove", onManual, true);
      clearBannerTimers();
    };
  }, [stopActive, state.user.id]);

  return (
    <ActionBusContext.Provider value={{ execMode, setExecMode, followEnabled, setFollowEnabled, isControlling, enqueue, cancelScheduleFollow }}>
      <BannerContext.Provider value={{ banner, jumpNow, toggleMode, toggleFollow }}>
        {children}
        <div className="agent-cursor-stage" data-address={activeRef.current?.intent.action_id === "trips.focus_address"} aria-hidden="true" hidden={!cursorVisible}>
          <div ref={cursorRef} className="agent-virtual-cursor">
            <svg className="agent-virtual-cursor__arrow" width="22" height="22" viewBox="0 0 24 24" fill="none">
              <path d="M4.2 3.2L19.6 10.6L12.1 13.1L9.4 20.4L4.2 3.2Z" fill="currentColor" stroke="#ffffff" strokeWidth="1.8" strokeLinejoin="round" />
            </svg>
            <span className="agent-virtual-cursor__badge">
              <i className="agent-virtual-cursor__dot" />
              <span>{cursorLabel}</span>
            </span>
          </div>
          {ripples.map((rp) => (
            <div key={rp.id} className="agent-click-ripple" style={{ left: rp.x, top: rp.y }} />
          ))}
        </div>
      </BannerContext.Provider>
    </ActionBusContext.Provider>
  );
}

export function OrbitFollowBar() {
  const { t } = useApp();
  const bus = useActionBus();
  const state = useContext(BannerContext);
  if (!state?.banner) return null;
  const { banner, jumpNow, toggleMode, toggleFollow } = state;
  return (
    <aside className={`copilot-follow-bar${banner.controlling ? " is-controlling" : ""}${banner.fading ? " is-fading" : ""}`} aria-label={t("receiptHeading")}>
      <span className="copilot-follow-dot" aria-hidden="true" />
      <span className="copilot-follow-status" role="status">{banner.status}</span>
      <button type="button" onClick={toggleMode}>
        {banner.controlling || bus.execMode === "guided" ? t("followSwitchFast") : t("followSwitchGuided")}
      </button>
      {banner.paused && (
        <button type="button" onClick={jumpNow}>{t("followJumpNow")}</button>
      )}
      <button type="button" onClick={toggleFollow}>
        {banner.controlling || bus.followEnabled ? t("followPause") : t("followResume")}
      </button>
    </aside>
  );
}
