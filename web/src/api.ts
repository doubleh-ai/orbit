import { isTemporaryDevice, temporaryHeaders } from "./devicePrivacy";
import { clearAllOfflineCaches, currentOfflineEpoch, forgetDeniedSnapshot, isCacheableApiGet, readApiJsonSnapshot, saveApiJsonSnapshot } from "./offlineVault";
import type { ChatStreamDone, ChatStreamPacket } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let csrf = "";
export const setCsrf = (value: string) => {
  csrf = value;
};

const UPLOAD_CHUNK_BYTES = 1024 * 1024;
const UPLOAD_RETRY_LIMIT = 4;
const UPLOAD_MAX_RETRY_DELAY_MS = 15_000;
const UPLOAD_IDLE_TIMEOUT_MS = 30_000;
const TRANSIENT_UPLOAD_STATUSES = new Set([408, 425, 429, 500, 502, 503, 504]);
const RESUME_PREFIX = "orbit.upload.pending.";
const RESUME_TTL_MS = 24 * 60 * 60 * 1000;

function hex(bytes: Uint8Array) {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export function newUploadId() {
  // UUID accepts 32 hex digits. getRandomValues also works on local HTTP previews.
  return hex(crypto.getRandomValues(new Uint8Array(16)));
}

export async function sha256(data: ArrayBuffer) {
  return hex(new Uint8Array(await crypto.subtle.digest("SHA-256", data)));
}

async function scopePrefix(scope: string) {
  return RESUME_PREFIX + await sha256(new TextEncoder().encode(scope).buffer) + ".";
}

function pendingId(key: string, now: number) {
  const [until, id] = (localStorage.getItem(key) || "").split(":");
  if (Number(until) > now && /^[a-f0-9]{32}$/.test(id)) return id;
  localStorage.removeItem(key);
  return "";
}

export async function hasPendingUpload(scope: string) {
  if (isTemporaryDevice() || !globalThis.crypto?.subtle) return false;
  try {
    const prefix = await scopePrefix(scope);
    const now = Date.now();
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const item = localStorage.key(i);
      if (item?.startsWith(prefix) && pendingId(item, now)) return true;
    }
  } catch { /* Private browsing can disable storage. */ }
  return false;
}

// Re-selecting an interrupted file after a reload should reopen the original
// server session. Keep only opaque identifiers, never the file or its name.
function pendingUpload(key: string, retryId: string) {
  const now = Date.now();
  if (isTemporaryDevice()) return retryId;
  let id = retryId;
  try {
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const item = localStorage.key(i);
      if (!item?.startsWith(RESUME_PREFIX)) continue;
      const saved = pendingId(item, now);
      if (saved && item === key) id = saved;
    }
    localStorage.setItem(key, `${now + RESUME_TTL_MS}:${id}`);
  } catch { /* Storage disabled: the current page can still retry. */ }
  return id;
}

function forgetUpload(key: string, id: string) {
  try {
    if (localStorage.getItem(key)?.endsWith(":" + id)) localStorage.removeItem(key);
  } catch { /* Server receipts still protect this upload against duplicate writes. */ }
}

class UploadResponseError extends ApiError {
  constructor(status: number, message: string, readonly retryAfterMs: number) {
    super(status, message);
  }
}

function uploadRetryAfterMs(header: string | null): number {
  if (!header) return 0;
  if (/^\d+$/.test(header)) return Number(header) * 1000;
  return Math.max(0, Date.parse(header) - Date.now()) || 0;
}

async function waitForUploadRetry(error: unknown, attempts: number): Promise<void> {
  const retryable = error instanceof TypeError ||
    (error instanceof ApiError && TRANSIENT_UPLOAD_STATUSES.has(error.status));
  const retryAfter = error instanceof UploadResponseError ? error.retryAfterMs : 0;
  if (!retryable || attempts >= UPLOAD_RETRY_LIMIT || retryAfter > UPLOAD_MAX_RETRY_DELAY_MS) throw error;
  const delay = Math.max(retryAfter, 400 * 2 ** attempts + Math.random() * 200);
  await new Promise<void>((resolve) => setTimeout(resolve, delay));
}

function uploadRequest<T>(
  path: string,
  method: "POST" | "PUT",
  headers: Record<string, string>,
  body?: Blob,
  onBytesSent?: (bytes: number) => void,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(method, path);
    xhr.timeout = body || path.endsWith("/complete") ? 180_000 : UPLOAD_IDLE_TIMEOUT_MS;
    for (const [name, value] of Object.entries(headers)) xhr.setRequestHeader(name, value);
    if (body) {
      let idleTimer: ReturnType<typeof setTimeout>;
      const armIdleTimer = () => {
        clearTimeout(idleTimer);
        idleTimer = setTimeout(() => {
          reject(new TypeError("Upload connection stalled"));
          xhr.abort();
        }, UPLOAD_IDLE_TIMEOUT_MS);
      };
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (event) => {
        armIdleTimer();
        onBytesSent?.(Math.min(body.size, event.loaded));
      };
      xhr.upload.onload = () => {
        if (headers["X-Orbit-Upload-Offset"] === undefined) clearTimeout(idleTimer);
        else armIdleTimer();
        onBytesSent?.(body.size);
      };
      xhr.onloadend = () => clearTimeout(idleTimer);
      armIdleTimer();
    }
    xhr.onerror = () => reject(new TypeError("Upload connection interrupted"));
    xhr.ontimeout = () => reject(new TypeError("Upload request timed out"));
    xhr.onabort = () => reject(new DOMException("Upload cancelled", "AbortError"));
    xhr.onload = () => {
      let data;
      try { data = JSON.parse(xhr.responseText); } catch { /* proxies may return HTML */ }
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new UploadResponseError(
          xhr.status, typeof data?.detail === "string" ? data.detail : xhr.statusText,
          uploadRetryAfterMs(xhr.getResponseHeader("Retry-After")),
        ));
      } else if (data == null) {
        reject(new ApiError(502, "Invalid upload response"));
      } else {
        resolve(data as T);
      }
    };
    xhr.send(body);
  });
}

type ResumableUploadStatus<T> = { offset: number; result?: T };

function checkUploadStatus<T>(status: ResumableUploadStatus<T>, size: number, minOffset = 0): ResumableUploadStatus<T> {
  if (!Number.isSafeInteger(status.offset) || status.offset < minOffset || status.offset > size ||
      (status.offset !== size && (status.offset % UPLOAD_CHUNK_BYTES !== 0 || status.result !== undefined)) ||
      status.result === null) {
    throw new ApiError(502, "Invalid upload offset");
  }
  return status;
}

/** Send original bytes. A progress value of 100 marks the server processing phase. */
export async function uploadFile<T>(
  path: string,
  file: File,
  metadata: Record<string, unknown>,
  retryId: string,
  onProgress: (percent: number) => void,
  resumeScope: string,
  epoch: string,
): Promise<T> {
  function ensureSession() {
    if (epoch !== currentOfflineEpoch()) throw new ApiError(401, "Upload session changed");
  }
  ensureSession();
  const target = new URL(path, window.location.origin);
  if (target.origin !== window.location.origin || target.username || target.password || target.search || target.hash) {
    throw new ApiError(400, "Expected a same-origin upload endpoint");
  }
  const headers = {
    "X-Orbit-CSRF": csrf,
    "X-Orbit-Upload-Id": retryId,
    "X-Orbit-Upload-Meta": encodeURIComponent(JSON.stringify(metadata)),
  };
  let progress = -1;
  const report = (percent: number) => {
    if (percent === progress) return;
    progress = percent;
    onProgress(percent);
  };
  report(0);
  if (file.size <= UPLOAD_CHUNK_BYTES || !globalThis.crypto?.subtle) {
    for (let attempts = 0; ; attempts++) {
      try {
        ensureSession();
        const result = await uploadRequest<T>(target.href, "PUT", headers, file, (bytes) => {
          report(file.size ? Math.floor(100 * bytes / file.size) : 100);
        });
        ensureSession();
        return result;
      } catch (error) {
        await waitForUploadRetry(error, attempts);
        report(0);
      }
    }
  }

  const digest = await sha256(await file.arrayBuffer());
  const identity = JSON.stringify([target.pathname, metadata, file.size, digest]);
  const key = await scopePrefix(resumeScope) + await sha256(new TextEncoder().encode(identity).buffer);
  ensureSession();
  const uploadId = pendingUpload(key, retryId);
  const manifest = {
    ...headers,
    "X-Orbit-Upload-Id": uploadId,
    "X-Orbit-Upload-Size": String(file.size),
    "X-Orbit-Upload-SHA256": digest,
  };
  const session = `${target.href}/resumable`;
  let status: ResumableUploadStatus<T> | undefined;
  let acknowledged = 0;
  let attempts = 0;
  for (;;) {
    try {
      ensureSession();
      status ??= checkUploadStatus(await uploadRequest<ResumableUploadStatus<T>>(session, "POST", manifest), file.size);
      ensureSession();
      if (status.offset > acknowledged) attempts = 0;
      acknowledged = status.offset;
      report(Math.floor(100 * acknowledged / file.size));
      if (status.result !== undefined) {
        forgetUpload(key, uploadId);
        return status.result;
      }
      if (acknowledged === file.size) {
        const done = checkUploadStatus(
          await uploadRequest<ResumableUploadStatus<T>>(`${session}/complete`, "POST", manifest), file.size, file.size,
        );
        if (done.result === undefined) throw new ApiError(502, "Missing upload result");
        ensureSession();
        forgetUpload(key, uploadId);
        return done.result;
      }

      const start = acknowledged;
      const end = Math.min(start + UPLOAD_CHUNK_BYTES, file.size);
      status = checkUploadStatus(await uploadRequest<ResumableUploadStatus<T>>(
        session, "PUT", { ...manifest, "X-Orbit-Upload-Offset": String(start) },
        file.slice(start, end),
        (bytes) => report(Math.min(99, Math.floor(100 * (start + bytes) / file.size))),
      ), file.size, end);
    } catch (error) {
      // The server may have saved a chunk or finalized before the response was lost.
      status = undefined;
      report(Math.floor(100 * acknowledged / file.size));
      if (error instanceof ApiError && [409, 410, 413, 415, 422].includes(error.status)) {
        forgetUpload(key, uploadId);
      }
      await waitForUploadRetry(error, attempts++);
    }
  }
}

export async function api<T = unknown>(
  path: string,
  method = "GET",
  body?: unknown,
  extraHeaders?: Record<string, string>,
): Promise<T> {
  const epoch = currentOfflineEpoch();
  const canOfflineCache = method === "GET" && isCacheableApiGet(path);
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Orbit-CSRF": csrf, ...(extraHeaders ?? {}), ...temporaryHeaders() },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (networkErr) {
    if (canOfflineCache && currentOfflineEpoch() === epoch) {
      const cached = await readApiJsonSnapshot<T>(path);
      if (cached !== undefined) return cached;
    }
    throw networkErr;
  }
  if (!response.ok) {
    if (canOfflineCache && epoch === currentOfflineEpoch()) await forgetDeniedSnapshot(path, response.status).catch(() => undefined);
    let detail = response.statusText;
    try {
      const data = await response.json();
      detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      /* keep status text */
    }
    throw new ApiError(response.status, detail);
  }
  const data = (await response.json()) as T;
  if (method === "POST" && /^\/api\/auth\/(login|register|demo)$/.test(path)) {
    await clearAllOfflineCaches(false);
  }
  if (canOfflineCache && epoch === currentOfflineEpoch()) {
    if (response.headers.get("X-Orbit-Offline") === "1") {
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("orbit:offline-served", { detail: { path, at: Number(response.headers.get("X-Orbit-Cached-At")) } }));
      }
    } else {
      void saveApiJsonSnapshot(path, data);
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("orbit:online-confirmed", { detail: { path } }));
      }
    }
  }
  return data;
}

export async function apiStream(
  path: string,
  body: unknown,
  onPacket: (packet: ChatStreamPacket) => void,
  signal?: AbortSignal,
): Promise<ChatStreamDone> {
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "Accept": "text/event-stream", "X-Orbit-CSRF": csrf },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ApiError(response.status, typeof data?.detail === "string" ? data.detail : response.statusText);
  }
  if (!response.body || !response.headers.get("Content-Type")?.includes("text/event-stream")) {
    throw new ApiError(502, "The chat response is not an event stream.");
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const part = await reader.read();
      buffer += decoder.decode(part.value, { stream: !part.done });
      let boundary = /\r?\n\r?\n/.exec(buffer);
      while (boundary) {
        const data = buffer.slice(0, boundary.index).split(/\r?\n/)
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).replace(/^ /, "")).join("\n");
        buffer = buffer.slice(boundary.index + boundary[0].length);
        if (data) {
          let packet: ChatStreamPacket;
          try {
            packet = JSON.parse(data) as ChatStreamPacket;
          } catch {
            throw new ApiError(502, "The chat stream returned an invalid event.");
          }
          if (packet.type === "error") throw new ApiError(packet.status, packet.detail);
          onPacket(packet);
          if (packet.type === "done") return packet;
        }
        boundary = /\r?\n\r?\n/.exec(buffer);
      }
      if (part.done) throw new ApiError(502, "The chat stream ended before completion.");
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}
