import { api, ApiError, SESSION_INVALIDATED } from "./api";

type Grant = { kind: string; paused: number; until: number; revision: string };

export async function dayAccess(kind: string, signal: AbortSignal, revision?: string) {
  const status = await api<{ demo: boolean; configured: boolean; grants: Grant[] }>("/api/google/status", "GET", undefined, undefined, signal);
  if (!status.demo && !status.configured) throw new ApiError(503, "google_unconfigured");
  const grant = status.grants.find(item => item.kind === kind);
  if (!grant?.revision || grant.paused || (grant.until && grant.until * 1000 <= Date.now()) ||
      (revision && grant.revision !== revision)) throw new ApiError(403, "google_inactive");
  return { ...grant, demo: status.demo };
}

// No event data crosses windows. These signals can only discard an active read.
export function watchDayAccess(kind: string, clear: () => void, revoked: () => void) {
  const hidden = () => { if (document.hidden) clear(); };
  const changed = (event: Event) => {
    const scope = event instanceof MessageEvent ? event.data : (event as CustomEvent).detail;
    if (scope === kind || scope === "all") revoked();
  };
  let channel: BroadcastChannel | undefined;
  try {
    channel = new BroadcastChannel("orbit:google-access");
    channel.addEventListener("message", changed);
  } catch { /* Recheck the grant on the server regardless of cross-tab support. */ }
  window.addEventListener("orbit:google-access", changed);
  document.addEventListener("visibilitychange", hidden);
  window.addEventListener("pagehide", clear);
  window.addEventListener("offline", clear);
  window.addEventListener(SESSION_INVALIDATED, clear);
  if (document.hidden || !navigator.onLine) clear();
  return () => {
    channel?.close();
    window.removeEventListener("orbit:google-access", changed);
    document.removeEventListener("visibilitychange", hidden);
    window.removeEventListener("pagehide", clear);
    window.removeEventListener("offline", clear);
    window.removeEventListener(SESSION_INVALIDATED, clear);
  };
}

export function dayErrorKey(error: unknown) {
  if (!(error instanceof ApiError)) return "google_unavailable";
  if (error.message === "google_inactive") return "gDayAccess";
  return ["google_reconnect", "google_unconfigured", "google_limited", "google_denied",
    "google_changed", "google_date", "google_large"].includes(error.message) ? error.message : "google_unavailable";
}
