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
import { isTemporaryDevice, temporaryHeaders } from "./devicePrivacy";
import type { TripHubState } from "./types";

export const OFFLINE_DATA_CACHE = "orbit-offline-data-v1";
export const OFFLINE_FILES_CACHE = "orbit-offline-files-v1";

const VAULT_EVENT = "orbit:offline-vault-changed";
let persistRequested = false;
let snapshotEpoch = 0;
const ACCOUNT_EPOCH = "orbit.offline.account-epoch";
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
    if (!p.startsWith("/api/")) return false;
    if (/^\/api\/trips\/\d+\/watches(?:\/|$)/.test(p)) return false;
    if (p === "/api/events/stream" || p.startsWith("/api/pwa/notifications/pull")) return false;
    return (
      p === "/api/me" ||
      p === "/api/state" ||
      p === "/api/pwa/status" ||
      p.startsWith("/api/trips/") ||
      p.startsWith("/api/schedule/") ||
      p.startsWith("/api/tasks/") ||
      p.startsWith("/api/trash") ||
      p.startsWith("/api/public/")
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

export async function saveApiJsonSnapshot(path: string, payload: unknown): Promise<void> {
  if (!hasCacheApi() || !isCacheableApiGet(path)) return;
  try {
    let cache = await caches.open(OFFLINE_DATA_CACHE);
    const url = new URL(path, window.location.origin);
    if ((url.pathname === "/api/me" || url.pathname === "/api/state") && payload && typeof payload === "object") {
      const currentId = (payload as { user?: { id?: number } }).user?.id;
      const previous = await cache.match(url.origin + "/api/me");
      if (currentId && previous && (await previous.json()).user?.id !== currentId) {
        await clearAllOfflineCaches(false);
        cache = await caches.open(OFFLINE_DATA_CACHE);
      }
    }
    const trip = url.pathname.match(/^(\/api\/trips\/\d+)\/hub$|^(\/api\/public\/trip-coop\/[^/]+)$/);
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
    const body = JSON.stringify(data);
    const headers = {
      "Content-Type": "application/json",
      "X-Orbit-Cached-At": String(Date.now()),
    };
    const keyUrl = canonicalDataCacheUrl(path);
    await cache.put(keyUrl, new Response(body, { status: 200, headers }));

    // Mirror date-qualified `/api/state?schedule_date=...` onto base `/api/state`
    // so an offline cold boot on any URL or date always finds the latest workspace state.
    const parsed = new URL(keyUrl);
    if (parsed.pathname === "/api/state" && parsed.search) {
      const baseStateUrl = `${parsed.origin}/api/state`;
      await cache.put(baseStateUrl, new Response(body, { status: 200, headers }));
    }
  } catch {
    /* ignore storage quota or private-mode errors */
  }
}

export async function readApiJsonSnapshot<T>(path: string): Promise<T | undefined> {
  if (!hasCacheApi() || !isCacheableApiGet(path)) return undefined;
  try {
    const cache = await caches.open(OFFLINE_DATA_CACHE);
    const keyUrl = canonicalDataCacheUrl(path);
    let hit = await cache.match(keyUrl);
    if (!hit) {
      const parsed = new URL(keyUrl);
      if (parsed.pathname === "/api/state" && parsed.search) {
        hit = await cache.match(`${parsed.origin}/api/state`);
      }
    }
    if (!hit) return undefined;
    const data = (await hit.json()) as T;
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

export async function getOfflineVaultStats(): Promise<OfflineVaultStats> {
  const empty: OfflineVaultStats = { urls: new Set(), count: 0, totalBytes: 0, hasWorkspaceSnapshot: false };
  if (!hasCacheApi()) return empty;
  try {
    const [fileCache, dataCache] = await Promise.all([
      caches.open(OFFLINE_FILES_CACHE),
      caches.open(OFFLINE_DATA_CACHE),
    ]);
    const [reqs, stateHit] = await Promise.all([
      fileCache.keys(),
      dataCache.match(canonicalDataCacheUrl("/api/state")),
    ]);
    const urls = new Set<string>();
    let totalBytes = 0;
    for (const req of reqs) {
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
      hasWorkspaceSnapshot: Boolean(stateHit),
    };
  } catch {
    return empty;
  }
}

export async function isFileCachedOffline(fileUrl: string): Promise<boolean> {
  if (!hasCacheApi() || !fileUrl) return false;
  try {
    const cache = await caches.open(OFFLINE_FILES_CACHE);
    const hit = await cache.match(canonicalFileCacheUrl(fileUrl));
    return Boolean(hit);
  } catch {
    return false;
  }
}

export async function cacheBlobDirect(fileUrl: string, blob: Blob, mimeOverride: string, epoch: string): Promise<void> {
  if (!hasCacheApi() || !fileUrl || blob.size === 0 || epoch !== currentOfflineEpoch()) return;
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

async function fetchAuthorizedFile(fileUrl: string): Promise<{ blob: Blob; fromCache: boolean }> {
  requestPersistentStorageOnce();
  const epoch = currentOfflineEpoch();
  const url = new URL(fileUrl, window.location.origin);
  const recoveryPreview = url.pathname.startsWith("/api/chat/attachments/") && url.searchParams.get("recovery") === "1";
  let res: Response;
  try {
    res = await fetch(fileUrl, { headers:temporaryHeaders(), credentials: "same-origin", cache: "no-store" });
  } catch (networkError) {
    if (!recoveryPreview && hasCacheApi() && epoch === currentOfflineEpoch()) {
      const cache = await caches.open(OFFLINE_FILES_CACHE);
      const hit = await cache.match(canonicalFileCacheUrl(fileUrl));
      if (hit) return {blob: await hit.blob(), fromCache: true};
    }
    throw networkError;
  }
  if (!res.ok) {
    if (denied(res.status)) {
      await evictCachedFile(fileUrl);
      await forgetDeniedSnapshot(fileUrl, res.status).catch(() => undefined);
    }
    throw new Error(`HTTP ${res.status}`);
  }
  const mime = (res.headers.get("Content-Type") || "").split(";")[0].trim() || "application/octet-stream";
  const raw = await res.blob();
  const blob = raw.type === mime ? raw : new Blob([raw], { type: mime });
  const fromCache = res.headers.get("X-Orbit-Offline") === "1";
  if (!recoveryPreview && !fromCache) await cacheBlobDirect(fileUrl, blob, mime, epoch);
  return { blob, fromCache };
}

export async function cacheFileUrl(fileUrl: string): Promise<Blob> {
  return (await fetchAuthorizedFile(fileUrl)).blob;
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
  const [hub] = await Promise.all([
    fetchJson<TripHubState>(`/api/trips/${tripId}/hub`),
    fetchJson(`/api/trips/${tripId}/radar`).catch(() => null),
    fetchJson(`/api/trips/${tripId}/route-map?location_schema=2`).catch(() => null),
  ]);
  const docs = hub?.documents ?? [];
  let done = 0;
  let totalBytes = 0;
  onProgress?.(0, docs.length);
  for (const doc of docs) {
    const { blob } = await readOrFetchFileBlob(doc.file_url);
    totalBytes += blob.size;
    done += 1;
    onProgress?.(done, docs.length);
  }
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

export async function clearAllOfflineCaches(notifyWorker = true): Promise<void> {
  snapshotEpoch += 1;
  try { localStorage.setItem(ACCOUNT_EPOCH, crypto.randomUUID()); } catch { /* private-mode storage */ }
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
    const sync = () => {
      void getOfflineVaultStats().then((next) => {
        if (alive) setStats(next);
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
