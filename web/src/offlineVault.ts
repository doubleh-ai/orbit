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
import type { TripHubState } from "./types";

export const OFFLINE_DATA_CACHE = "orbit-offline-data-v1";
export const OFFLINE_FILES_CACHE = "orbit-offline-files-v1";

const VAULT_EVENT = "orbit:offline-vault-changed";
let persistRequested = false;

function hasCacheApi(): boolean {
  return typeof window !== "undefined" && "caches" in window;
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

export async function saveApiJsonSnapshot(path: string, payload: unknown): Promise<void> {
  if (!hasCacheApi() || !isCacheableApiGet(path)) return;
  try {
    const cache = await caches.open(OFFLINE_DATA_CACHE);
    const body = JSON.stringify(payload);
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
      window.dispatchEvent(new CustomEvent("orbit:offline-served", { detail: { path } }));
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

export async function cacheBlobDirect(fileUrl: string, blob: Blob, mimeOverride?: string): Promise<void> {
  if (!hasCacheApi() || !fileUrl || blob.size === 0) return;
  requestPersistentStorageOnce();
  try {
    const cache = await caches.open(OFFLINE_FILES_CACHE);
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

export async function cacheFileUrl(fileUrl: string): Promise<Blob> {
  requestPersistentStorageOnce();
  const res = await fetch(fileUrl, { credentials: "same-origin" });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  const mime = (res.headers.get("Content-Type") || "").split(";")[0].trim() || "application/octet-stream";
  const rawBlob = await res.blob();
  const typedBlob = rawBlob.type === mime ? rawBlob : new Blob([rawBlob], { type: mime });
  await cacheBlobDirect(fileUrl, typedBlob, mime);
  return typedBlob;
}

export async function readOrFetchFileBlob(fileUrl: string): Promise<{ blob: Blob; fromCache: boolean }> {
  if (hasCacheApi()) {
    try {
      const cache = await caches.open(OFFLINE_FILES_CACHE);
      const hit = await cache.match(canonicalFileCacheUrl(fileUrl));
      if (hit) {
        const mime = (hit.headers.get("Content-Type") || "").split(";")[0].trim();
        const raw = await hit.blob();
        const blob = mime && raw.type !== mime ? new Blob([raw], { type: mime }) : raw;
        return { blob, fromCache: true };
      }
    } catch {
      /* fall through to network fetch */
    }
  }
  const blob = await cacheFileUrl(fileUrl);
  return { blob, fromCache: false };
}

export async function evictCachedFile(fileUrl: string): Promise<void> {
  if (!hasCacheApi() || !fileUrl) return;
  try {
    const cache = await caches.open(OFFLINE_FILES_CACHE);
    await cache.delete(canonicalFileCacheUrl(fileUrl));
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
    fetchJson(`/api/trips/${tripId}/route-map`).catch(() => null),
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

export async function clearAllOfflineCaches(): Promise<void> {
  if (!hasCacheApi()) return;
  try {
    await Promise.all([
      caches.delete(OFFLINE_FILES_CACHE),
      caches.delete(OFFLINE_DATA_CACHE),
    ]);
    if ("serviceWorker" in navigator && navigator.serviceWorker.controller) {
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
