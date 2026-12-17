import { pullDirectNotifications } from "./directPush";

interface Workspace {
  current: () => boolean;
  revision: () => number;
  lastRead: () => number;
  updateReady: () => void;
  reload: () => Promise<void>;
}

/** One observer per signed-in workspace. User writes still get their own authoritative reload. */
export function watchWorkspace(workspace: Workspace) {
  let closed = false;
  let paused = document.hidden || navigator.onLine === false;
  let stale = false;
  let source: EventSource | undefined;
  let seenBundle: number | undefined;
  let watchdog: number | undefined;
  let retry: number | undefined;
  let delay = 3000;
  let reading: Promise<void> | undefined;
  let wanted: number | undefined;
  let lastPull = -Infinity;
  let lastResume = -Infinity;
  const active = () => !closed && workspace.current() && navigator.onLine !== false;
  const foreground = () => active() && !paused && !document.hidden;

  // Direct is the only notification path on some devices. Keep its normal
  // cadence while the page can run, and catch up once after a frozen tab wakes.
  function pull() {
    if (!active() || Date.now() - lastPull < 1000) return;
    lastPull = Date.now();
    void pullDirectNotifications();
  }

  function refresh(revision?: number): Promise<void> {
    if (!foreground()) return Promise.resolve();
    if (reading) {
      if (revision !== undefined) wanted = revision;
      return reading;
    }
    reading = workspace.reload().finally(() => {
      reading = undefined;
      const pending = wanted;
      wanted = undefined;
      if (stale) scheduleRetry();
      else if (pending !== undefined && pending !== workspace.revision()) void refresh();
    });
    return reading;
  }

  function disconnect() {
    window.clearTimeout(watchdog);
    source?.close();
    source = undefined;
  }

  // A failed EventSource can be permanently CLOSED (e.g. HTTP 503). Retry
  // independently of browser online events and poll state while it is down.
  function scheduleRetry() {
    if (!foreground() || retry !== undefined) return;
    retry = window.setTimeout(() => {
      retry = undefined;
      if (!foreground()) return;
      void refresh();
      connect();
    }, delay);
    delay = Math.min(delay * 2, 45_000);
  }

  function connect() {
    if (!foreground() || stale || source || retry !== undefined) return;
    if (typeof EventSource === "undefined") { scheduleRetry(); return; }
    const es = new EventSource("/api/events/stream");
    source = es;
    function lost() {
      if (es !== source) return;
      disconnect();
      scheduleRetry();
    }
    es.onerror = lost;
    watchdog = window.setTimeout(lost, 45_000);
    es.onmessage = (event) => {
      if (source !== es || !foreground()) return;
      let msg: { revision?: number; bundle?: number; heartbeat?: boolean };
      try { msg = JSON.parse(event.data); } catch { return; }
      if (typeof msg?.revision !== "number") return;
      delay = 3000;
      window.clearTimeout(watchdog);
      // Older servers only send comments when idle, invisible to EventSource.
      if (msg.heartbeat) watchdog = window.setTimeout(lost, 45_000);
      if (typeof msg.bundle === "number" && msg.bundle > 0) {
        // Let the user finish a draft or approval. A dismissed version
        // should not be offered again on every heartbeat or reconnect.
        if (seenBundle !== undefined && msg.bundle !== seenBundle) workspace.updateReady();
        seenBundle = msg.bundle;
      }
      if (msg.revision !== workspace.revision()) {
        void refresh(msg.revision);
        pull();
      }
    };
  }

  function pause() {
    paused = true;
    disconnect();
    window.clearTimeout(retry);
    retry = undefined;
  }

  function resume(event: Event) {
    if (document.hidden || !active()) return;
    // A sleeping tab can miss 'offline' and wake with only 'online'.
    // Revalidate its session even when the last snapshot looks recent.
    const reconnected = event.type === "online" || (event as PageTransitionEvent).persisted;
    const restored = paused || (reconnected && Date.now() - lastResume > 1000);
    paused = false;
    if (restored || Date.now() - workspace.lastRead() > 45_000 || stale) {
      lastResume = Date.now();
      void refresh();
    }
    connect();
    pull();
  }
  function visibility(event: Event) { if (document.hidden) pause(); else resume(event); }

  function offline(value: boolean) {
    stale = value;
    if (stale) {
      disconnect();
      scheduleRetry();
    } else if (!source) {
      window.clearTimeout(retry);
      retry = undefined;
      connect();
    }
  }

  document.addEventListener("visibilitychange", visibility);
  window.addEventListener("pagehide", pause);
  window.addEventListener("offline", pause);
  window.addEventListener("online", resume);
  window.addEventListener("pageshow", resume);
  window.addEventListener("focus", resume);
  const direct = window.setInterval(pull, 18_000);
  pull();
  return {
    offline, refresh,
    close() {
      closed = true;
      pause();
      window.clearInterval(direct);
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pagehide", pause);
      window.removeEventListener("offline", pause);
      window.removeEventListener("online", resume);
      window.removeEventListener("pageshow", resume);
      window.removeEventListener("focus", resume);
    },
  };
}
