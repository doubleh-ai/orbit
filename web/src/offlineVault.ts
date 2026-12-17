/**
 * PWA Offline Vault & Workspace Snapshot Engine
 *
 * Manages two persistent Cache Storage buckets that survive app version upgrades:
 *   - orbit-offline-data-v1: Read-only GET JSON API snapshots (/api/me, /api/state, /api/trips/{id}/hub, etc.)
 *   - orbit-offline-files-v1: Downloaded or previewed PDFs, photos, and chat attachments
 *
 * Both buckets are automatically wiped on explicit user sign-out (clearAllOfflineCaches)
 * so private vouchers never linger on a shared device.
 */

import { useEffect, useState } from "react";
import { clearSaveReferences, isTemporaryDevice, temporaryHeaders } from "./devicePrivacy";
import type { AppState, Block, MonthDay, TripHubState } from "./types";

export const OFFLINE_DATA_CACHE = "orbit-offline-data-v1";
export const OFFLINE_FILES_CACHE = "orbit-offline-files-v1";

const VAULT_EVENT = "orbit:offline-vault-changed";
let persistRequested = false;
let snapshotEpoch = 0;
export const ACCOUNT_EPOCH = "orbit.offline.account-epoch";
export function currentOfflineEpoch(): string {
  try { return `${snapshotEpoch}/${localStorage.getItem(ACCOUNT_EPOCH) ?? ""}`; }
  catch { return String(snapshotEpoch); }
}

function hasCacheApi(): boolean {
  return !isTemporaryDevice() && typeof window !== "undefined" && "caches" in window;
}

function requestPersistentStorageOnce(): void {
  if (persistRequested || typeof navigator === "undefined") return;
  persistRequested = true;
  try {
    if (navigator.storage && typeof navigator.storage.persist === "function") {
      void navigator.storage.persist().catch(() => undefined);
    }
  } catch {
    /* optional browser capability */
  }
}

export function emitOfflineVaultChanged(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(VAULT_EVENT));
  }
}

/**
 * Strip `?download=1` so inline preview (`/file`) and file download (`/file?download=1`)
 * resolve to the exact same cached binary entry.
 */
export function canonicalFileCacheUrl(rawUrl: string): string {
  try {
    const base = typeof window !== "undefined" ? window.location.origin : "http://localhost";
    const u = new URL(rawUrl, base);
    u.searchParams.delete("download");
    u.hash = "";
    return u.toString();
  } catch {
    return rawUrl;
  }
}

export function canonicalDataCacheUrl(rawUrl: string): string {
  try {
    const base = typeof window !== "undefined" ? window.location.origin : "http://localhost";
    const u = new URL(rawUrl, base);
    u.hash = "";
    return u.toString();
  } catch {
    return rawUrl;
  }
}

export function isCacheableApiGet(path: string): boolean {
  try {
    const base = typeof window !== "undefined" ? window.location.origin : "http://localhost";
    const u = new URL(path, base);
    const p = u.pathname;
    if (u.origin !== base || !p.startsWith("/api/")) return false;
    // A forwarded link is never evidence of continuing access.
    if (p.startsWith("/api/public/") || /^\/api\/trips\/\d+\/expense-summary-share$/.test(p)) return false;
    if (/^\/api\/trips\/\d+\/(?:watches|ingest)(?:\/|$)/.test(p)) return false;
    if (p === "/api/schedule/focus-timer") return false;
    if (p === "/api/events/stream" || p.startsWith("/api/pwa/notifications/pull")) return false;
    return (
      p === "/api/me" ||
      p === "/api/state" ||
      p.startsWith("/api/trips/") ||
      p.startsWith("/api/schedule/") ||
      // Trash includes revocable history and time-sensitive deletion previews.
      p.startsWith("/api/tasks/")
    );
  } catch {
    return false;
  }
}

const denied = (status: number) => [401, 403, 404].includes(status);

async function purgeTripFiles(prefix: string, allowed?: Set<string>): Promise<void> {
  const cache = await caches.open(OFFLINE_FILES_CACHE);
  const keys = await cache.keys();
  const stale = keys.filter((key) => {
    const path = new URL(key.url).pathname;
    return path.startsWith(prefix + "/documents/") && !allowed?.has(path);
  });
  await Promise.all(stale.map((key) => cache.delete(key)));
  if (stale.length) emitOfflineVaultChanged();
}

export async function forgetDeniedSnapshot(path: string, status: number): Promise<void> {
  if (!hasCacheApi() || !denied(status)) return;
  const url = new URL(path, window.location.origin);
  if (status === 401 && !url.pathname.startsWith("/api/public/")) {
    await clearAllOfflineCaches();
    return;
  }
  const prefix = url.pathname.match(/^(\/api\/trips\/\d+|\/api\/public\/trip-coop\/[^/]+)(?:\/|$)/)?.[1];
  const data = await caches.open(OFFLINE_DATA_CACHE);
  if (!prefix) {
    await data.delete(url.toString());
    return;
  }
  if (/\/documents\/[^/]+\/file$/.test(url.pathname)) {
    await evictCachedFile(path);
    await data.delete(url.origin + prefix + (prefix.startsWith("/api/trips/") ? "/hub" : ""));
    return;
  }
  await purgeTripFiles(prefix);
  for (const key of await data.keys()) {
    const pathname = new URL(key.url).pathname;
    if (pathname === prefix || pathname.startsWith(prefix + "/") || (pathname === "/api/state" && prefix.startsWith("/api/trips/"))) {
      await data.delete(key);
    }
  }
}

// Older caches contain only the merged result. Keep a conflict there only
// when a second visible human block proves it. New copies keep local rules too.
export function offlineSchedule(blocks: Block[]): Block[] {
  return blocks.map(block => {
    if (block.kind !== "focus" || block.track !== "human") return block;
    const conflict = block.local_conflict ?? (block.conflict && blocks.some(other =>
      other !== block && other.track === "human" && other.start < block.end && block.start < other.end));
    return { ...block, conflict, local_conflict: conflict };
  });
}

const rangePath = /^\/api\/schedule\/(week|month)$/;
const projected = "X-Orbit-Local-Calendar";

// Keep subscription secrets out of the offline workspace, without mutating
// the live settings used to edit a channel. Mirror in the service worker.
function withoutDeliveryLinks(pathname: string, payload: unknown): unknown {
  if (!payload || typeof payload !== "object") return payload;
  if (rangePath.test(pathname) && "days" in payload && Array.isArray(payload.days)) {
    return { ...payload, days: payload.days.map((day: MonthDay) => {
      if (!Array.isArray(day.blocks)) return day;
      const blocks = offlineSchedule(day.blocks);
      return { ...day, blocks, ...("conflict_count" in day ?
        { conflict_count: blocks.filter(b => b.track === "human" && b.conflict).length } : {}) };
    }) };
  }
  if (pathname !== "/api/me" && pathname !== "/api/state") return payload;
  const snapshot = { ...payload } as Partial<AppState> & { free_slots_unchecked?: boolean };
  if (Array.isArray(snapshot.schedule)) snapshot.schedule = offlineSchedule(snapshot.schedule);
  if (Array.isArray(snapshot.today_schedule)) snapshot.today_schedule = offlineSchedule(snapshot.today_schedule);
  if (Array.isArray(snapshot.free_slots)) {
    snapshot.free_slots = [];
    snapshot.free_slots_unchecked = true;
  }
  if (snapshot.user) snapshot.user = { ...snapshot.user, ics_path: "" };
  if (Array.isArray(snapshot.channels)) {
    snapshot.channels = snapshot.channels.map(channel => ({ ...channel, webhook_url: "" }));
  }
  return snapshot;
}

let linksChecked = false;

// The worker migrates on activation. Some browsers allow Cache Storage but
// block workers, so also check dormant dated snapshots once on those devices.
async function upgradeDeliveryLinks(cache: Cache, epoch: string, userId: number) {
  if (linksChecked || navigator.serviceWorker?.controller) return;
  linksChecked = true;
  for (const request of await cache.keys()) {
    if (epoch !== currentOfflineEpoch()) return;
    const url = new URL(request.url);
    const range = rangePath.test(url.pathname);
    if (!range && url.pathname !== "/api/me" && url.pathname !== "/api/state") continue;
    const previous = await cache.match(request);
    if (!previous || previous.headers.has(projected)) continue;
    const data = await previous.json().catch(() => null);
    if (!data || (!range && data.user?.id !== userId)) continue;
    const headers = new Headers(previous.headers);
    headers.set("X-Orbit-Links-Stripped", "1");
    headers.set(projected, "1");
    const fresh = await cache.match(request);
    if (!fresh || fresh.headers.has(projected) || epoch !== currentOfflineEpoch()) continue;
    const clean = withoutDeliveryLinks(url.pathname, data);
    await cache.put(request, new Response(JSON.stringify(clean), { headers }));
  }
}

// Finish a cookie handoff before binding CSRF and starting /state. A worker
// may already have switched the shared cache, but other tabs still need the
// epoch change. Never let a late /state response switch accounts on its own.
export async function prepareAccountSnapshot(payload: unknown, changedByWorker: boolean): Promise<boolean> {
  const epoch = currentOfflineEpoch();
  if (changedByWorker) {
    advanceAccountEpoch(false);
    return true;
  }
  if (!hasCacheApi()) return true;
  const user = (payload as { user?: { id?: number } } | null)?.user?.id;
  let previousId: number | undefined;
  try {
    const previous = await (await caches.open(OFFLINE_DATA_CACHE)).match("/api/me");
    previousId = previous && (await previous.json()).user?.id;
  } catch { /* A browser may deny storage access. */ }
  if (epoch !== currentOfflineEpoch()) return false;
  if (user && previousId && user !== previousId) {
    const purge = clearAllOfflineCaches(false);
    const switched = currentOfflineEpoch();
    await purge;
    return switched === currentOfflineEpoch();
  }
  return true;
}

// /state contains an entire account, even when the query asks for one day.
// The server's revision counter restarts with the process, so compare actual
// calendar inputs as well. Never include ticking team clocks in the key.
async function calendarKey(state: AppState) {
  const {user, revision, today, projects, trip_items, tasks, ics_subscriptions} = state;
  if (!user?.id || !Number.isFinite(revision) || !Array.isArray(projects) || !Array.isArray(trip_items)) return "";
  const source = JSON.stringify([
    user.id, user.username, user.home_timezone, user.secondary_timezone, user.daily_capacity_hours,
    revision, today, projects.map(p => [p.id, p.domain, p.version, p.members_version, p.role,
      p.members.map(m => [m.username, m.role, m.timezone.tz])]),
    trip_items, tasks, ics_subscriptions,
  ]);
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(source));
  return btoa(String.fromCharCode(...new Uint8Array(hash)));
}

function dayFields(state: AppState) {
  const {schedule_date, schedule, capacity, tz_jump, timezones} = state;
  return {schedule_date, schedule: offlineSchedule(schedule), capacity, tz_jump,
    free_slots: [], free_slots_unchecked: true,
    timezones: {overlap_team: timezones.overlap_team, overlap_secondary: timezones.overlap_secondary}};
}

async function readDay(cache: Cache, latest: AppState, date: string) {
  if (!date || latest.schedule_date === date) return latest;
  const hit = await cache.match("/api/state?schedule_date=" + encodeURIComponent(date));
  if (!hit) return latest;
  try {
    const day = await hit.json();
    if (day.schedule_date !== date || day.user?.id !== latest.user.id ||
        day.revision !== latest.revision || !Array.isArray(day.schedule)) return latest;
    // Pre-upgrade entries have no digest, but carry their original inputs.
    const key = hit.headers.get("X-Orbit-Calendar") || await calendarKey(day);
    if (!key || key !== await calendarKey(latest)) return latest;
    const fields = dayFields(day);
    return {...latest, ...fields, timezones: {...latest.timezones, ...fields.timezones}};
  } catch {
    return latest;
  }
}

async function dropRevokedTrips(cache: Cache, previous: AppState | undefined, state: AppState, epoch: string) {
  const visible = new Set(state.projects.filter(p => p.domain === "trip").map(p => p.id));
  // A prior failed write may already have discarded the workspace while
  // the device still holds vouchers. Reconcile those against the live list.
  if (previous?.projects && !previous.projects.some(p => p.domain === "trip" && !visible.has(p.id))) return;
  const files = await caches.open(OFFLINE_FILES_CACHE);
  for (const bucket of [cache, files]) {
    const stale = (await bucket.keys()).filter(req => {
      const url = new URL(req.url);
      const id = url.pathname.match(/^\/api\/trips\/(\d+)\//)?.[1];
      if (id) return !visible.has(Number(id));
      // First sync can still have valid dated copies from an older client.
      // Their inputs are checked on read. Purge the calendar on an actual
      // membership change, not merely because the base key was absent.
      return !!previous && ((url.pathname === "/api/state" && url.search)
        || /^\/api\/schedule\/(week|month)$/.test(url.pathname));
    });
    if (epoch !== currentOfflineEpoch()) return;
    await Promise.all(stale.map(req => bucket.delete(req)));
  }
  emitOfflineVaultChanged();
}

let pendingWorkspace = Promise.resolve();
let lastWorkspaceStart = 0;

// A file download or hub read can finish *after* its project was removed.
// Deletion alone cannot grant or deny access. Mirror this check in the worker.
async function canReadTrip(pathname: string) {
  const id = pathname.match(/^\/api\/trips\/(\d+)\//)?.[1];
  if (!id) return true;
  const state = await cachedWorkspace();
  return !!state?.projects.some(p => p.domain === "trip" && p.id === Number(id));
}

export function saveApiJsonSnapshot(path: string, payload: unknown, requestedAt?: number): Promise<void> {
  const epoch = currentOfflineEpoch();
  const write = () => storeSnapshot(path, payload, epoch, requestedAt);
  const hub = /^\/api\/trips\/\d+\/hub$/.test(path);
  if ((requestedAt === undefined && !hub) || !hasCacheApi()) return write();
  // Order writes across tabs and let an immediate offline read catch up with
  // the last acknowledged response, without blocking the online UI.
  pendingWorkspace = pendingWorkspace.then(async () => {
    if (navigator.locks) await navigator.locks.request(OFFLINE_DATA_CACHE, write);
    else await write();
  }).catch(() => undefined);
  return pendingWorkspace;
}

async function storeSnapshot(path: string, payload: unknown, epoch: string, requestedAt?: number): Promise<void> {
  if (epoch !== currentOfflineEpoch() || !hasCacheApi() || !isCacheableApiGet(path)) return;
  try {
    const cache = await caches.open(OFFLINE_DATA_CACHE);
    const url = new URL(path, window.location.origin);
    if ((url.pathname === "/api/me" || url.pathname === "/api/state") && payload && typeof payload === "object") {
      const currentId = (payload as { user?: { id?: number } }).user?.id;
      const previous = await cache.match(url.origin + "/api/me");
      const previousId = previous && (await previous.json()).user?.id;
      if (epoch !== currentOfflineEpoch()) return;
      if (currentId && previousId && previousId !== currentId) return;
      if (currentId && url.pathname === "/api/me") {
        void upgradeDeliveryLinks(cache, epoch, currentId).catch(() => undefined);
      }
    }
    const trip = url.pathname.match(/^(\/api\/trips\/\d+)\/hub$|^(\/api\/public\/trip-coop\/[^/]+)$/);
    if (trip?.[1] && requestedAt !== undefined) {
      // A response started before the last permission refresh cannot restore
      // a withdrawn file or prune a newer photo from the offline pack.
      const previous = await cache.match(canonicalDataCacheUrl(path));
      if (Number(previous?.headers.get("X-Orbit-Requested-At")) > requestedAt ||
          epoch !== currentOfflineEpoch()) return;
    }
    if (trip && payload && typeof payload === "object") {
      const hub = payload as { documents?: {file_url: string}[]; locked?: boolean };
      if (Array.isArray(hub.documents) || hub.locked) {
        const visible = new Set((hub.documents || []).map((doc) => new URL(doc.file_url, url.origin).pathname));
        await purgeTripFiles(trip[1] || trip[2], visible);
      }
    }
    // Recovery candidates belong to the viewer's chat and are only offered online.
    const data = payload && typeof payload === "object" && "recoverable_attachments" in payload
      ? { ...payload, recoverable_attachments: [] } : payload;
    const body = JSON.stringify(withoutDeliveryLinks(url.pathname, data));
    const headers = {
      "Content-Type": "application/json",
      "X-Orbit-Cached-At": String(Date.now()),
      "X-Orbit-Links-Stripped": "1", [projected]: "1",
      ...(trip?.[1] && requestedAt !== undefined ? {"X-Orbit-Requested-At": String(requestedAt)} : {}),
    };
    if (epoch !== currentOfflineEpoch()) return;
    if (url.pathname === "/api/state") {
      if (url.searchParams.has("project_id")) return;
      const state = payload as AppState;
      const previous = await cache.match("/api/state");
      const started = requestedAt ?? performance.timeOrigin + performance.now();
      if (lastWorkspaceStart > started || Number(previous?.headers.get("X-Orbit-Requested-At")) > started
          || epoch !== currentOfflineEpoch()) return;
      lastWorkspaceStart = started;
      const key = await calendarKey(state).catch(() => "");
      if (epoch !== currentOfflineEpoch()) return;
      const stamp = {...headers, "X-Orbit-Requested-At": String(started), "X-Orbit-Calendar": key};
      let stored = false;
      try {
        await cache.put("/api/state", new Response(body, {headers: stamp}));
        stored = true;
      } catch {
        // The old snapshot can grant access the server just withdrew. Never
        // leave it as a fallback on quota errors. Reclaim only regenerable
        // calendar snapshots, then give the current workspace one more try.
        if (epoch !== currentOfflineEpoch()) return;
        await cache.delete("/api/state", { ignoreSearch: true });
        if (epoch !== currentOfflineEpoch()) return;
        try {
          await cache.put("/api/state", new Response(body, {headers: stamp}));
          stored = true;
        } catch { /* No trustworthy workspace remains on this device. */ }
      }
      await dropRevokedTrips(cache, await previous?.json(), state, epoch);
      if (epoch !== currentOfflineEpoch()) return;
      if (!previous || !stored) emitOfflineVaultChanged();
      if (!stored) return;
      if (!key || epoch !== currentOfflineEpoch()) return;
      const day = {...dayFields(state), user: {id: state.user.id}, revision: state.revision};
      await cache.put("/api/state?schedule_date=" + state.schedule_date, new Response(JSON.stringify(day), {headers: stamp}));
    } else if (/^\/api\/schedule\/(week|month)$/.test(url.pathname)) {
      const base = await cache.match("/api/state");
      const key = base?.headers.get("X-Orbit-Calendar");
      // Never certify a late range against a more recent workspace request.
      if (!base || !key || !requestedAt || Number(base.headers.get("X-Orbit-Requested-At")) > requestedAt) return;
      if ((await base.json()).revision !== (payload as {revision: number}).revision || epoch !== currentOfflineEpoch()) return;
      await cache.put(url.href, new Response(body, {headers: {...headers, "X-Orbit-Calendar": key}}));
    } else {
      try {
        await cache.put(canonicalDataCacheUrl(path), new Response(body, { status: 200, headers }));
      } catch {
        if (trip && epoch === currentOfflineEpoch()) {
          await cache.delete(canonicalDataCacheUrl(path));
          emitOfflineVaultChanged();
        }
      }
    }
  } catch {
    /* ignore storage quota or private-mode errors */
  }
}

// Cache provenance belongs to the response, not to the last request that
// finished. Keep it out of serialized state and release it with the response.
const snapshotTimes = new WeakMap<object, number>();
export function workspaceSnapshotTime(state: AppState) {
  return snapshotTimes.get(state);
}

export function markCachedWorkspace(path: string, payload: unknown, at: number) {
  if (path.split("?")[0] !== "/api/state" || !payload || typeof payload !== "object") return;
  snapshotTimes.set(payload, Number.isFinite(at) ? at : 0);
  // Don't restart a cached countdown from the moment it is reopened offline.
  const timer = (payload as AppState).focus_timer;
  if (timer?.active) timer.received_ms = at || timer.active.as_of_ms;
}

export async function readApiJsonSnapshot<T>(path: string): Promise<T | undefined> {
  if (!hasCacheApi() || !isCacheableApiGet(path)) return undefined;
  try {
    const url = new URL(canonicalDataCacheUrl(path));
    const workspace = url.pathname === "/api/state";
    const range = /^\/api\/schedule\/(week|month)$/.test(url.pathname);
    if (workspace || range || /^\/api\/trips\/\d+\/hub$/.test(url.pathname)) await pendingWorkspace;
    const cache = await caches.open(OFFLINE_DATA_CACHE);
    const hit = await cache.match(workspace ? "/api/state" : url.href);
    if (!hit || !await canReadTrip(url.pathname)) return undefined;
    let data = withoutDeliveryLinks(url.pathname, await hit.json()) as T;
    if (workspace || range) {
      const me = await cache.match("/api/me");
      const latest: AppState = workspace ? data : await (await cache.match("/api/state"))?.json();
      if (!me || !latest?.user?.id || (await me.json()).user?.id !== latest.user.id) return undefined;
      if (range) {
        const key = hit.headers.get("X-Orbit-Calendar");
        if (!key || key !== await calendarKey(latest)) return undefined;
      } else {
        data = await readDay(cache, latest, url.searchParams.get("schedule_date") ?? "") as T;
      }
    }
    markCachedWorkspace(path, data, Number(hit.headers.get("X-Orbit-Cached-At")));
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("orbit:offline-served", { detail: { path, at: Number(hit.headers.get("X-Orbit-Cached-At")) } }));
    }
    return data;
  } catch {
    return undefined;
  }
}

export interface OfflineVaultStats {
  urls: Set<string>;
  count: number;
  totalBytes: number;
  hasWorkspaceSnapshot: boolean;
}

export async function cachedWorkspace(): Promise<AppState | undefined> {
  if (!hasCacheApi()) return;
  await pendingWorkspace;
  const cache = await caches.open(OFFLINE_DATA_CACHE);
  const [account, saved] = await Promise.all([cache.match("/api/me"), cache.match("/api/state")]);
  const state = withoutDeliveryLinks("/api/state", await saved?.json()) as AppState | undefined;
  if (state?.user?.id && state.user.id === (await account?.json())?.user?.id) return state;
}

export async function getOfflineVaultStats(): Promise<OfflineVaultStats> {
  const empty: OfflineVaultStats = { urls: new Set(), count: 0, totalBytes: 0, hasWorkspaceSnapshot: false };
  if (!hasCacheApi()) return empty;
  try {
    const [fileCache, state] = await Promise.all([caches.open(OFFLINE_FILES_CACHE), cachedWorkspace()]);
    const reqs = await fileCache.keys();
    const visible = new Set(state?.projects?.filter(p => p.domain === "trip").map(p => p.id));
    const urls = new Set<string>();
    let totalBytes = 0;
    for (const req of reqs) {
      const trip = new URL(req.url).pathname.match(/^\/api\/trips\/(\d+)\//)?.[1];
      if (trip && !visible.has(Number(trip))) continue;
      urls.add(req.url);
      const res = await fileCache.match(req);
      if (res) {
        const hdr = Number(res.headers.get("X-Orbit-Bytes") || res.headers.get("Content-Length") || 0);
        if (hdr > 0) {
          totalBytes += hdr;
        } else {
          const b = await res.clone().blob();
          totalBytes += b.size;
        }
      }
    }
    return {
      urls,
      count: urls.size,
      totalBytes,
      hasWorkspaceSnapshot: !!state,
    };
  } catch {
    return empty;
  }
}

async function listedInVault(fileUrl: string): Promise<boolean> {
  const path = new URL(fileUrl, window.location.origin).pathname;
  const trip = path.match(/^\/api\/trips\/\d+/)?.[0];
  if (!trip) return true;
  await pendingWorkspace;
  if (!await canReadTrip(path)) return false;
  const data = await caches.open(OFFLINE_DATA_CACHE);
  const hub: TripHubState | undefined = await (await data.match(trip + "/hub"))?.json();
  return !!hub?.documents.some(doc => canonicalFileCacheUrl(doc.file_url) === canonicalFileCacheUrl(fileUrl));
}

export async function isFileCachedOffline(fileUrl: string): Promise<boolean> {
  if (!hasCacheApi() || !fileUrl) return false;
  try {
    const cache = await caches.open(OFFLINE_FILES_CACHE);
    const hit = await cache.match(canonicalFileCacheUrl(fileUrl));
    return !!hit && await listedInVault(fileUrl);
  } catch {
    return false;
  }
}

export async function cacheBlobDirect(fileUrl: string, blob: Blob, mimeOverride: string, epoch: string): Promise<void> {
  if (!hasCacheApi() || !fileUrl || blob.size === 0 || epoch !== currentOfflineEpoch()) return;
  const url = new URL(fileUrl, window.location.origin);
  if (url.origin !== window.location.origin || url.pathname.startsWith("/api/public/")) return;
  requestPersistentStorageOnce();
  try {
    const cache = await caches.open(OFFLINE_FILES_CACHE);
    if (epoch !== currentOfflineEpoch()) return;
    const mime = mimeOverride || blob.type || "application/octet-stream";
    const res = new Response(blob, {
      status: 200,
      headers: {
        "Content-Type": mime,
        "Content-Length": String(blob.size),
        "X-Orbit-Bytes": String(blob.size),
        "X-Orbit-Cached-At": String(Date.now()),
      },
    });
    await cache.put(canonicalFileCacheUrl(fileUrl), res);
    emitOfflineVaultChanged();
  } catch {
    /* ignore storage quota errors */
  }
}

async function fetchAuthorizedFile(fileUrl: string, tripCode = ""): Promise<{ blob: Blob; fromCache: boolean }> {
  requestPersistentStorageOnce();
  const epoch = currentOfflineEpoch();
  const url = new URL(fileUrl, window.location.origin);
  const onlineOnly = url.origin !== window.location.origin || url.pathname.startsWith("/api/public/") ||
    (url.pathname.startsWith("/api/chat/attachments/") && url.searchParams.get("recovery") === "1");
  let res: Response;
  try {
    const headers = temporaryHeaders();
    if (tripCode && url.origin === window.location.origin && url.pathname.startsWith("/api/public/trip-coop/")) {
      headers["X-Orbit-Trip-Code"] = tripCode;
    }
    res = await fetch(fileUrl, { headers, credentials: "same-origin", cache: "no-store" });
  } catch (networkError) {
    if (!onlineOnly && hasCacheApi() && epoch === currentOfflineEpoch()) {
      const cache = await caches.open(OFFLINE_FILES_CACHE);
      const hit = await cache.match(canonicalFileCacheUrl(fileUrl));
      if (hit && await listedInVault(fileUrl)) {
        const blob = await hit.blob();
        if (epoch === currentOfflineEpoch()) return {blob, fromCache: true};
      }
    }
    throw networkError;
  }
  if (!res.ok) {
    if (epoch === currentOfflineEpoch() && denied(res.status)) {
      await evictCachedFile(fileUrl);
      await forgetDeniedSnapshot(fileUrl, res.status).catch(() => undefined);
    }
    throw new Error(`HTTP ${res.status}`);
  }
  const mime = (res.headers.get("Content-Type") || "").split(";")[0].trim() || "application/octet-stream";
  const raw = await res.blob();
  if (epoch !== currentOfflineEpoch()) throw new Error("Session changed");
  const blob = raw.type === mime ? raw : new Blob([raw], { type: mime });
  const fromCache = res.headers.get("X-Orbit-Offline") === "1";
  if (!onlineOnly && !fromCache && hasCacheApi()) {
    // New uploads seed the local copy before the hub refresh. Downloads,
    // however, must still be listed when the response reaches this tab.
    if (await listedInVault(fileUrl).catch(() => false)) {
      await cacheBlobDirect(fileUrl, blob, mime, epoch);
      if (epoch === currentOfflineEpoch() && !await listedInVault(fileUrl).catch(() => false)) {
        await evictCachedFile(fileUrl);
      }
    }
  }
  return { blob, fromCache };
}

// Ordinary previews may succeed without persistence. Only explicit saves
// promise offline access, so verify the actual local entry before reporting it.
export class OfflineSaveError extends Error {
  readonly key = isTemporaryDevice() ? "offlineSaveTemporary" : "offlineSaveFailed";
}

export async function cacheFileUrl(fileUrl: string): Promise<Blob> {
  const epoch = currentOfflineEpoch();
  if (!hasCacheApi()) throw new OfflineSaveError();
  const { blob } = await fetchAuthorizedFile(fileUrl);
  if (!await isFileCachedOffline(fileUrl) || epoch !== currentOfflineEpoch()) throw new OfflineSaveError();
  return blob;
}

export const readOrFetchFileBlob = fetchAuthorizedFile;

export async function evictCachedFile(fileUrl: string): Promise<void> {
  if (!hasCacheApi() || !fileUrl) return;
  try {
    const cache = await caches.open(OFFLINE_FILES_CACHE);
    await cache.delete(canonicalFileCacheUrl(fileUrl), {ignoreSearch: true});
    emitOfflineVaultChanged();
  } catch {
    /* ignore */
  }
}

export async function cacheTripOfflinePack(
  tripId: number,
  fetchJson: <T>(path: string) => Promise<T>,
  onProgress?: (done: number, total: number) => void,
): Promise<{ cachedDocs: number; totalBytes: number }> {
  requestPersistentStorageOnce();
  const epoch = currentOfflineEpoch();
  if (!hasCacheApi()) throw new OfflineSaveError();
  const path = `/api/trips/${tripId}/hub`;
  const [hub] = await Promise.all([
    fetchJson<TripHubState>(path),
    fetchJson(`/api/trips/${tripId}/radar`).catch(() => null),
    fetchJson(`/api/trips/${tripId}/route-map?location_schema=2`).catch(() => null),
  ]);
  if (!await canReadTrip(path)) throw new OfflineSaveError();
  const data = await caches.open(OFFLINE_DATA_CACHE);
  const saved = await (await data.match(path))?.json() as TripHubState | undefined;
  if (!saved || epoch !== currentOfflineEpoch() || saved.project_id !== hub.project_id ||
      JSON.stringify([saved.documents, saved.memo, saved.todos]) !== JSON.stringify([hub.documents, hub.memo, hub.todos])) {
    throw new OfflineSaveError();
  }
  const docs = hub.documents;
  const files = await caches.open(OFFLINE_FILES_CACHE);
  let done = 0;
  let totalBytes = 0;
  onProgress?.(0, docs.length);
  for (const doc of docs) {
    if (epoch !== currentOfflineEpoch()) throw new OfflineSaveError();
    const { blob } = await readOrFetchFileBlob(doc.file_url);
    if (!await files.match(canonicalFileCacheUrl(doc.file_url))) throw new OfflineSaveError();
    totalBytes += blob.size;
    done += 1;
    onProgress?.(done, docs.length);
  }
  if (!await canReadTrip(path) || epoch !== currentOfflineEpoch()) throw new OfflineSaveError();
  emitOfflineVaultChanged();
  return { cachedDocs: docs.length, totalBytes };
}

export async function clearOfflineFilesOnly(): Promise<void> {
  if (!hasCacheApi()) return;
  try {
    await caches.delete(OFFLINE_FILES_CACHE);
    emitOfflineVaultChanged();
  } catch {
    /* ignore */
  }
}

function advanceAccountEpoch(signedOut: boolean) {
  snapshotEpoch += 1;
  clearSaveReferences();
  try {
    const nonce = crypto.getRandomValues(new Uint32Array(3)).join(".");
    localStorage.setItem(ACCOUNT_EPOCH, (signedOut ? "out." : "in.") + nonce);
  } catch { /* private-mode storage */ }
}

export async function clearAllOfflineCaches(notifyWorker = true): Promise<void> {
  advanceAccountEpoch(notifyWorker);
  if (typeof window === "undefined" || !("caches" in window)) return;
  try {
    await Promise.all([
      caches.delete(OFFLINE_FILES_CACHE),
      caches.delete(OFFLINE_DATA_CACHE),
    ]);
    if (notifyWorker && "serviceWorker" in navigator && navigator.serviceWorker.controller) {
      navigator.serviceWorker.controller.postMessage({ type: "ORBIT_CLEAR_OFFLINE" });
    }
    emitOfflineVaultChanged();
  } catch {
    /* ignore */
  }
}

export function useOfflineVaultStats(): OfflineVaultStats {
  const [stats, setStats] = useState<OfflineVaultStats>(() => ({
    urls: new Set(),
    count: 0,
    totalBytes: 0,
    hasWorkspaceSnapshot: false,
  }));

  useEffect(() => {
    let alive = true;
    let request = 0;
    const sync = () => {
      const current = ++request;
      void getOfflineVaultStats().then((next) => {
        if (alive && current === request) setStats(next);
      });
    };
    sync();
    window.addEventListener(VAULT_EVENT, sync);
    return () => {
      alive = false;
      window.removeEventListener(VAULT_EVENT, sync);
    };
  }, []);

  return stats;
}
