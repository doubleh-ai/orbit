import { isTemporaryDevice, temporaryHeaders } from "./devicePrivacy";
import { markCachedWorkspace, clearAllOfflineCaches, currentOfflineEpoch, forgetDeniedSnapshot, isCacheableApiGet, prepareAccountSnapshot, readApiJsonSnapshot, saveApiJsonSnapshot } from "./offlineVault";
import type { ChatAttachment, ChatStreamDone, ChatStreamPacket, TripDocument } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export const SESSION_INVALIDATED = "orbit:session-invalidated";
let csrf = "";
let accountEpoch = "";
export const setCsrf = (value: string) => {
  csrf = value;
  accountEpoch = value ? currentOfflineEpoch() : "";
};

function rejectSession(session: string, status: number, detail: string) {
  if (!session || session !== csrf || accountEpoch !== currentOfflineEpoch()) return;
  const expired = status === 401;
  if (!expired && !(status === 409 && detail === "session changed") &&
      !(status === 403 && detail === "csrf check failed")) return;
  // Covers cookie replacement outside the app (no login/storage event).
  // Keep unsent drafts scoped to their owner, never restore the old offline
  // shell once the server has rejected this identity.
  const purge = clearAllOfflineCaches(expired);
  if (!expired) {
    try { navigator.serviceWorker?.controller?.postMessage({ type: "ORBIT_HIDE_NOTICES" }); }
    catch { /* No active worker. */ }
  }
  window.dispatchEvent(new CustomEvent(SESSION_INVALIDATED, { detail: { expired } }));
  return purge;
}

const UPLOAD_CHUNK_BYTES = 1024 * 1024;
const UPLOAD_RETRY_LIMIT = 4;
const UPLOAD_MAX_RETRY_DELAY_MS = 15_000;
const UPLOAD_IDLE_TIMEOUT_MS = 30_000;
const UPLOAD_REQUEST_TIMEOUT_MS = 180_000;
const RECEIPT_TIMEOUT_MS = 10_000;
const RECEIPT_PROBE_MS = 2_000;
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

export async function saveStamp(value: string) {
  if (!csrf || isTemporaryDevice() || !globalThis.crypto?.subtle) return "";
  const raw = new TextEncoder().encode("orbit/save/v1/" + csrf + "/" + value);
  return sha256(raw.buffer).catch(() => "");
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

export async function hasPendingUpload(scope: string, documentPath?: string) {
  if (isTemporaryDevice() || !globalThis.crypto?.subtle) return false;
  try {
    const prefix = await scopePrefix(documentPath ? JSON.stringify([scope, documentPath]) : scope);
    const now = Date.now();
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const item = localStorage.key(i);
      // The chat hint is only for chunks. A vault can also have a pending small-file receipt.
      if (item?.startsWith(prefix) && pendingId(item, now) &&
        (documentPath || /^[a-f0-9]{64}$/.test(item.slice(prefix.length)))) return true;
    }
  } catch { /* Private browsing can disable storage. */ }
  return false;
}

function uploadIdentity(path: string, metadata: Record<string, unknown>, size: number, digest: string) {
  return sha256(new TextEncoder().encode(JSON.stringify([path, metadata, size, digest])).buffer);
}

// The first two hashes let the vault recognize the trip and the original
// choices, even after a roster change. Only the full, exact identity at the
// end may resume a transfer. Never store names, travelers or raw file data.
async function vaultChoiceKey(scope: string, path: string, metadata: Record<string, unknown>, size: number, digest: string) {
  const prefix = await scopePrefix(JSON.stringify([scope, path]));
  const choice = [scope, path, metadata.filename, size, digest, metadata.visibility, !!metadata.auto_parse];
  return prefix + await sha256(new TextEncoder().encode(JSON.stringify(choice)).buffer) + ".";
}

async function vaultTransferKey(scope: string, path: string, metadata: Record<string, unknown>, size: number, digest: string) {
  const identity = await uploadIdentity(path, metadata, size, digest);
  const legacy = await scopePrefix(scope) + (size <= UPLOAD_CHUNK_BYTES ? "document." : "") + identity;
  try {
    if (pendingId(legacy, Date.now())) return legacy;
  } catch { /* Private browsing can disable storage. */ }
  return await vaultChoiceKey(scope, path, metadata, size, digest) + identity;
}

export async function matchVaultUpload<T extends Record<string, unknown>>(
  scope: string, path: string, file: File, choices: T[],
) {
  if (isTemporaryDevice() || !globalThis.crypto?.subtle) return;
  const keys = new Set<string>();
  try {
    const prefixes = await Promise.all([scopePrefix(scope), scopePrefix(JSON.stringify([scope, path]))]);
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const key = localStorage.key(i);
      if (key && prefixes.some(prefix => key.startsWith(prefix)) && pendingId(key, Date.now())) keys.add(key);
    }
  } catch { return; }
  if (!keys.size) return;
  const digest = await sha256(await file.arrayBuffer());
  const matches: { choice: T; exact: boolean; conflict?: boolean }[] = [];
  for (const choice of choices) {
    const key = await vaultTransferKey(scope, path, choice, file.size, digest);
    if (keys.has(key)) matches.push({ choice, exact: true });
    else {
      const prefix = await vaultChoiceKey(scope, path, choice, file.size, digest);
      if ([...keys].some(item => item.startsWith(prefix))) matches.push({ choice, exact: false });
    }
  }
  if (matches.length <= 1) return matches[0];
  // File visibility and permission to publish extracted items are independent.
  // Only offer a previous attempt if it respects both stricter choices.
  const visibility = matches.some(m => m.choice.visibility === "private") ? "private" : "shared";
  const parse = matches.every(m => m.choice.auto_parse);
  const safest = matches.find(m => m.choice.visibility === visibility && !!m.choice.auto_parse === parse);
  return safest ?? { choice: matches[0].choice, exact: false, conflict: true };
}

// Removing a draft file also dismisses its resume hint. Do not clear
// another file's session, including an earlier transfer with the same name.
export async function dismissPendingUpload(scope: string, id: string) {
  if (isTemporaryDevice() || !globalThis.crypto?.subtle) return;
  try {
    const prefix = await scopePrefix(scope);
    for (let i = localStorage.length - 1; i >= 0; i--) {
      const key = localStorage.key(i);
      if (key?.startsWith(prefix)) forgetUpload(key, id);
    }
  } catch { /* Storage may be disabled. */ }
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

async function waitForUploadRetry(error: unknown, attempts: number, signal: AbortSignal, onRetry?: () => void): Promise<void> {
  if (signal.aborted) throw signal.reason;
  const retryable = error instanceof TypeError ||
    (error instanceof ApiError && TRANSIENT_UPLOAD_STATUSES.has(error.status));
  const retryAfter = error instanceof UploadResponseError ? error.retryAfterMs : 0;
  if (!retryable || attempts >= UPLOAD_RETRY_LIMIT || retryAfter > UPLOAD_MAX_RETRY_DELAY_MS) throw error;
  onRetry?.();
  const delay = Math.max(retryAfter, 400 * 2 ** attempts + Math.random() * 200);
  await waitForUpload(delay, signal);
}

async function waitForUpload(delay: number, signal: AbortSignal) {
  if (signal.aborted) throw signal.reason;
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, delay);
    function cancel() {
      clearTimeout(timer);
      reject(signal.reason);
    }
    signal.addEventListener("abort", cancel, { once: true });
  });
}

function uploadRequest<T>(
  path: string,
  method: "POST" | "PUT",
  headers: Record<string, string>,
  signal: AbortSignal,
  { body, onBytesSent, receiptTimeout, probe }: {
    body?: Blob;
    onBytesSent?: (bytes: number) => void;
    receiptTimeout?: number;
    probe?: (signal: AbortSignal) => Promise<T | undefined>;
  } = {},
): Promise<T> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(signal.reason);
    const xhr = new XMLHttpRequest();
    xhr.open(method, path);
    xhr.timeout = body ? UPLOAD_REQUEST_TIMEOUT_MS :
      receiptTimeout ?? (path.endsWith("/complete") ? UPLOAD_REQUEST_TIMEOUT_MS : UPLOAD_IDLE_TIMEOUT_MS);
    for (const [name, value] of Object.entries(headers)) xhr.setRequestHeader(name, value);
    let idleTimer: ReturnType<typeof setTimeout> | undefined;
    let check: AbortController | undefined;
    if (body) {
      // XHR counts from send(), not from the last byte. Keep its native
      // fallback while giving slow, advancing uploads a full receipt window.
      const started = performance.now();
      let sent = 0;
      const extendDeadline = () => {
        xhr.timeout = Math.ceil(performance.now() - started) + UPLOAD_REQUEST_TIMEOUT_MS;
      };
      const armIdleTimer = (delay = UPLOAD_IDLE_TIMEOUT_MS) => {
        clearTimeout(idleTimer);
        idleTimer = setTimeout(() => {
          reject(new TypeError("Upload connection stalled"));
          xhr.abort();
        }, delay);
      };
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.upload.onprogress = (event) => {
        if (event.loaded <= sent) return;
        sent = event.loaded;
        extendDeadline();
        armIdleTimer();
        onBytesSent?.(Math.min(body.size, event.loaded));
      };
      xhr.upload.onload = () => {
        extendDeadline();
        if (receiptTimeout && probe) {
          // Keep the primary request alive. A slow server can still respond while
          // the read-only check finds out whether the file already landed.
          clearTimeout(idleTimer);
          idleTimer = setTimeout(() => {
            armIdleTimer(receiptTimeout - RECEIPT_PROBE_MS);
            check = new AbortController();
            void probe(check.signal).then(result => {
              if (result === undefined || signal.aborted || check?.signal.aborted) return;
              resolve(result);
              cleanup();
              xhr.abort();
            }).catch(() => { /* The main request still owns errors and retries. */ });
          }, RECEIPT_PROBE_MS);
        } else if (receiptTimeout) armIdleTimer(receiptTimeout);
        else if (headers["X-Orbit-Upload-Offset"] === undefined) clearTimeout(idleTimer);
        else armIdleTimer();
        onBytesSent?.(body.size);
      };
      armIdleTimer();
    }
    xhr.onerror = () => reject(new TypeError("Upload connection interrupted"));
    xhr.ontimeout = () => reject(new TypeError("Upload request timed out"));
    xhr.onabort = () => reject(new DOMException("Upload cancelled", "AbortError"));
    xhr.onload = () => {
      let data;
      try { data = JSON.parse(xhr.responseText); } catch { /* proxies may return HTML */ }
      if (xhr.status < 200 || xhr.status >= 300) {
        void rejectSession(headers["X-Orbit-CSRF"], xhr.status, data?.detail);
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
    const cancel = () => {
      reject(signal.reason);
      xhr.abort();
    };
    const cleanup = () => {
      clearTimeout(idleTimer);
      check?.abort();
      signal.removeEventListener("abort", cancel);
    };
    xhr.onloadend = cleanup;
    signal.addEventListener("abort", cancel, { once: true });
    try { xhr.send(body); }
    catch (error) { cleanup(); reject(error); }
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
  stop?: AbortSignal,
  onRetry?: () => void,
): Promise<T> {
  // One lifetime covers the entire file, including hashing, retries and the
  // final receipt. Never carry a pending write over to another login.
  const controller = new AbortController();
  const session = csrf;
  const cancel = () => controller.abort();
  const offline = () => controller.abort(new TypeError("Upload offline"));
  const expired = () => controller.abort(new ApiError(401, "Upload session changed"));
  const checkAccount = () => {
    if (isTemporaryDevice()) controller.abort(new ApiError(403, "temporary upload disabled"));
    if (!session || csrf !== session || accountEpoch !== epoch || currentOfflineEpoch() !== epoch) expired();
  };
  stop?.addEventListener("abort", cancel);
  window.addEventListener("offline", offline);
  window.addEventListener("storage", checkAccount);
  window.addEventListener("orbit:offline-vault-changed", checkAccount);
  window.addEventListener(SESSION_INVALIDATED, expired);
  try {
    if (stop?.aborted) cancel();
    return await transferFile<T>(path, file, metadata, retryId, onProgress, resumeScope, controller.signal, checkAccount, onRetry);
  } finally {
    stop?.removeEventListener("abort", cancel);
    window.removeEventListener("offline", offline);
    window.removeEventListener("storage", checkAccount);
    window.removeEventListener("orbit:offline-vault-changed", checkAccount);
    window.removeEventListener(SESSION_INVALIDATED, expired);
  }
}

async function transferFile<T>(
  path: string, file: File, metadata: Record<string, unknown>, retryId: string,
  onProgress: (percent: number) => void, resumeScope: string, signal: AbortSignal, checkAccount: () => void, onRetry?: () => void,
): Promise<T> {
  function ensureSession() {
    checkAccount();
    if (signal.aborted) throw signal.reason ?? new DOMException("Upload cancelled", "AbortError");
    if (navigator.onLine === false) throw new TypeError("Upload offline");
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
    ...temporaryHeaders(),
  };
  function confirmed(result: T): T {
    // A successful HTTP response alone cannot establish which file landed.
    // Verify the receipt before caching bytes or discarding the resume key.
    const data = result as Partial<ChatAttachment> & { stage_id?: string; document?: TripDocument };
    const validId = (id: unknown) => typeof id === "string" && /^[a-f0-9]{32}$/.test(id);
    const doc = data.document;
    const path = target.pathname;
    const valid = path === "/api/chat/attachments"
      ? validId(data.id) && data.byte_size === file.size && data.url === path + "/" + data.id
      : path.endsWith("/ingest/stage")
        ? validId(data.stage_id)
        : doc && validId(doc.id) && doc.byte_size === file.size && path === `/api/trips/${doc.project_id}/documents`
          && doc.file_url === path + "/" + doc.id + "/file";
    if (!valid) throw new ApiError(502, "Invalid upload receipt");
    return result;
  }
  let progress = -1;
  const report = (percent: number) => {
    if (percent === progress) return;
    progress = percent;
    onProgress(percent);
  };
  const chat = target.pathname === "/api/chat/attachments";
  const vault = target.pathname.endsWith("/documents");
  const photoTimeout = chat && String(metadata.mime_type).startsWith("image/") ? RECEIPT_TIMEOUT_MS : undefined;
  report(0);
  if (file.size <= UPLOAD_CHUNK_BYTES || !globalThis.crypto?.subtle) {
    let verify = false;
    let digest: string | undefined;
    // A vault re-selection creates a new job after refresh. Recover only the
    // exact file, destination, audience and extraction options. A draft or
    // unconfirmed review must never adopt another request's temporary file.
    const probe = globalThis.crypto?.subtle && typeof metadata.mime_type === "string" ? lookup : undefined;
    let hint: string | undefined;
    let directId = retryId;
    if (probe) {
      if (vault) {
        digest = await sha256(await file.arrayBuffer());
        hint = await vaultTransferKey(resumeScope, target.pathname, metadata, file.size, digest);
      } else {
        hint = await scopePrefix(resumeScope) + (chat ? "photo." : "review.") + retryId;
      }
      ensureSession();
      try {
        const saved = pendingId(hint, Date.now());
        if (saved && (vault || saved === retryId)) {
          verify = true;
          headers["X-Orbit-Upload-Id"] = directId = saved;
        }
      } catch { /* Storage disabled. */ }
    }
    async function lookup(readSignal: AbortSignal) {
      digest ??= await sha256(await file.arrayBuffer());
      const until = Date.now() + UPLOAD_REQUEST_TIMEOUT_MS;
      for (;;) {
        ensureSession();
        const status = await uploadRequest<{ result: T | null; processing?: boolean }>(target.href + "/receipt", "POST",
          { ...headers, "X-Orbit-Upload-Size": String(file.size), "X-Orbit-Upload-SHA256": digest },
          readSignal, { receiptTimeout: RECEIPT_TIMEOUT_MS }).catch(error => {
            if (error instanceof ApiError && [404, 405].includes(error.status)) return { result: null, processing: false };
            throw error;
          });
        ensureSession();
        if (status.processing === true) {
          if (Date.now() >= until) throw new DOMException("Upload still processing", "TimeoutError");
          await waitForUpload(RECEIPT_PROBE_MS, readSignal);
          continue;
        }
        if (status.result === null) return undefined;
        if (!status.result) throw new ApiError(502, "Invalid upload receipt");
        return confirmed(status.result);
      }
    }
    for (let attempts = 0; ; attempts++) {
      try {
        ensureSession();
        // Lost response after the last byte. Check the exact private receipt before
        // retransmitting. Never open a resumable staging area for a direct upload.
        if (verify) {
          const saved = await lookup(signal);
          if (hint && (saved || !vault)) forgetUpload(hint, directId);
          if (saved) {
            report(100);
            return saved;
          }
          verify = false;
          report(0);
        }
        if (vault && hint) {
          // A reload can precede even the first upload progress event for a
          // small document. Bind the receipt to these choices before sending.
          directId = pendingUpload(hint, directId);
          headers["X-Orbit-Upload-Id"] = directId;
        }
        const result = await uploadRequest<T>(target.href, "PUT", headers, signal, {
          // Recognition and Drive sync can outlast a normal photo receipt.
          body: file, receiptTimeout: probe && vault ? UPLOAD_REQUEST_TIMEOUT_MS : probe ? RECEIPT_TIMEOUT_MS : photoTimeout, probe,
          onBytesSent: bytes => {
            if (!vault && hint && bytes === file.size && progress !== 100 && !signal.aborted) pendingUpload(hint, directId);
            report(file.size ? Math.floor(100 * bytes / file.size) : 100);
          },
        });
        ensureSession();
        const receipt = confirmed(result);
        if (hint) forgetUpload(hint, directId);
        return receipt;
      } catch (error) {
        if (hint && error instanceof UploadResponseError && [409, 410, 412, 413, 415, 422].includes(error.status)) {
          forgetUpload(hint, directId);
        }
        await waitForUploadRetry(error, attempts, signal, onRetry);
        // A failed lookup says nothing about whether the server has the bytes.
        verify = verify || (!!probe && (vault || progress === 100));
        if (!verify) report(0);
      }
    }
  }

  const digest = await sha256(await file.arrayBuffer());
  const key = vault ? await vaultTransferKey(resumeScope, target.pathname, metadata, file.size, digest)
    : await scopePrefix(resumeScope) + await uploadIdentity(target.pathname, metadata, file.size, digest);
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
  let furthest = 0;
  let attempts = 0;
  for (;;) {
    try {
      ensureSession();
      status ??= checkUploadStatus(await uploadRequest<ResumableUploadStatus<T>>(session, "POST", manifest, signal, { receiptTimeout: photoTimeout }), file.size);
      ensureSession();
      // Only new, confirmed bytes earn another retry budget. A stale or
      // reset staging area can otherwise loop through the same chunk forever.
      if (status.offset > furthest) {
        furthest = status.offset;
        attempts = 0;
      }
      acknowledged = status.offset;
      report(Math.floor(100 * acknowledged / file.size));
      if (status.result !== undefined) {
        const receipt = confirmed(status.result);
        forgetUpload(key, uploadId);
        return receipt;
      }
      if (acknowledged === file.size) {
        const done = checkUploadStatus(
          await uploadRequest<ResumableUploadStatus<T>>(`${session}/complete`, "POST", manifest, signal, { receiptTimeout: photoTimeout }), file.size, file.size,
        );
        if (done.result === undefined) throw new ApiError(502, "Missing upload result");
        ensureSession();
        const receipt = confirmed(done.result);
        forgetUpload(key, uploadId);
        return receipt;
      }

      const start = acknowledged;
      const end = Math.min(start + UPLOAD_CHUNK_BYTES, file.size);
      status = checkUploadStatus(await uploadRequest<ResumableUploadStatus<T>>(
        session, "PUT", { ...manifest, "X-Orbit-Upload-Offset": String(start) }, signal,
        { body: file.slice(start, end),
          onBytesSent: bytes => report(Math.min(99, Math.floor(100 * (start + bytes) / file.size))) },
      ), file.size, end);
    } catch (error) {
      // The server may have saved a chunk or finalized before the response was lost.
      status = undefined;
      if (signal.aborted) throw signal.reason;
      report(Math.floor(100 * acknowledged / file.size));
      if (error instanceof ApiError && [409, 410, 412, 413, 415, 422].includes(error.status)) {
        forgetUpload(key, uploadId);
      }
      await waitForUploadRetry(error, attempts++, signal, onRetry);
    }
  }
}

export async function api<T = unknown>(
  path: string,
  method = "GET",
  body?: unknown,
  extraHeaders?: Record<string, string>,
  signal?: AbortSignal,
): Promise<T> {
  const epoch = currentOfflineEpoch();
  const canOfflineCache = method === "GET" && isCacheableApiGet(path);
  const workspaceRead = canOfflineCache && path.split("?")[0] === "/api/state";
  const rangeRead = canOfflineCache && /^\/api\/schedule\/(week|month)(?:\?|$)/.test(path);
  const hubRead = canOfflineCache && /^\/api\/trips\/\d+\/hub$/.test(path);
  const requestedAt = workspaceRead || rangeRead || hubRead ? performance.timeOrigin + performance.now() : undefined;
  const privateCall = path !== "/api/health" && !path.startsWith("/api/public/") && !path.startsWith("/api/auth/");
  const session = csrf;
  const ensureCurrent = () => {
    if (privateCall && ((!session && path !== "/api/me") || epoch !== currentOfflineEpoch() ||
        session !== csrf || (csrf && accountEpoch !== epoch))) {
      throw new ApiError(409, "session changed");
    }
  };
  ensureCurrent();
  // A stalled handshake must not leave the workspace or the sign-out
  // dialog permanently busy. Timed-out mutations are never auto-replayed.
  const parsingBooking = /^\/api\/trips\/\d+\/ingest\/parse$/.test(path);
  const timeoutMs = parsingBooking ? 90_000 : 15_000;
  const bound = /^\/api\/google\/(?:status|begin|manage)$/.test(path) || parsingBooking || /^\/api\/trips\/\d+\/ingest\/(?:commit-batch|recent|stage\/[a-f0-9]{32})$/.test(path)
    || /^\/api\/pwa\/push\/(?:subscribe(?:\/direct)?|verify)$/.test(path)
    || /^\/api\/(?:trash|shared-skills)(?:\/|\?|$)/.test(path)
    || path === "/api/pwa/quick-ingest" || /^\/api\/(?:me(?:\/preferences)?|auth\/logout|state|public\/ledger-report)(?:\?|$)/.test(path)
    || /^\/api\/chat\/messages\/\d+(?:\/meeting-proposal)?$/.test(path)
    || /^\/api\/chat\/requests\/[a-f0-9]{32}(?:\/cancel)?$/.test(path)
    || /^\/api\/(?:delegation\/meetings\/[a-f0-9]{32}\/(?:add|withdraw|options|replace)|triage\/\d+\/(?:decide|meeting-result))(?:\?|$)/.test(path)
    || /^\/api\/followups\/\d+(?:\/expense)?$/.test(path)
    || /^\/api\/schedule\/(?:reflow|blocks\/\d+)(?:\?|$)/.test(path)
    || /^\/api\/schedule\/focus-(?:sessions|timer)(?:\/|\?|$)/.test(path)
    || /^\/api\/(?:notifications\/(?:policy|test-briefing)|channels\/\d+|pwa\/(?:status|push\/test|ingest-token\/rotate)|rituals\/(?:kickoff|shutdown)(?:\/(?:preview|receipt))?)$/.test(path)
    || /^\/api\/(?:habits|journal|life\/vault|connections\/contacts)(?:\/(?:receipt|\d+|[a-f0-9]{32}(?:\/toggle)?))?$/.test(path)
    || /^\/api\/(?:ledgers\/\d+\/report(?:\/(?:preview|share|shares))?|trips\/\d+\/expense-summary-share)(?:\?|$)/.test(path)
    || (method === "POST" && /^\/api\/(?:tasks|schedule\/blocks|trips\/\d+\/expenses|ledgers\/\d+\/entries(?:\/\d+\/refund)?|creation-receipts\/status|ledgers\/fx\/refresh)(?:\/receipt)?$/.test(path))
    || (method === "GET" && (path.startsWith("/api/public/") || /^\/api\/(?:ledgers\/\d+\/entries\/\d+|trips\/\d+\/hub)$/.test(path)));
  // A caller can cancel parsing early without disabling its server-wait limit.
  const deadline = bound && !signal && typeof AbortSignal.timeout === "function" ? AbortSignal.timeout(timeoutMs) : undefined;
  const controller = bound && !deadline ? new AbortController() : null;
  const stop = () => controller?.abort(signal?.reason);
  if (controller && signal) {
    if (signal.aborted) stop();
    else signal.addEventListener("abort", stop, { once: true });
  }
  const timeout = controller ? window.setTimeout(() => controller.abort(new DOMException("Request timed out", "TimeoutError")), timeoutMs) : undefined;
  const release = () => {
    window.clearTimeout(timeout);
    if (controller) signal?.removeEventListener("abort", stop);
  };
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      signal: controller?.signal ?? deadline ?? signal,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Orbit-CSRF": csrf,
        ...(workspaceRead ? {"X-Orbit-Workspace": "page"} : {}), ...(extraHeaders ?? {}), ...temporaryHeaders() },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (networkErr) {
    release();
    if (signal?.aborted) throw networkErr;
    if (canOfflineCache && currentOfflineEpoch() === epoch) {
      const cached = await readApiJsonSnapshot<T>(path);
      ensureCurrent();
      if (cached !== undefined) return cached;
    }
    throw networkErr;
  }
  // Keep the fallback deadline through the response body. A server may
  // return headers and then stop sending the JSON acknowledgement.
  try { ensureCurrent(); }
  catch (error) { release(); throw error; }
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const data = await response.json();
      detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      /* keep status text */
    } finally {
      release();
    }
    ensureCurrent();
    const purge = (privateCall || path === "/api/auth/logout") && rejectSession(session, response.status, detail);
    if (purge) {
      await purge;
    } else if (canOfflineCache && epoch === currentOfflineEpoch()) {
      await forgetDeniedSnapshot(path, response.status).catch(() => undefined);
    }
    throw new ApiError(response.status, detail);
  }
  const data = await response.json().finally(release) as T;
  ensureCurrent();
  if (method === "POST" && /^\/api\/auth\/(login|register|demo)$/.test(path)) {
    await clearAllOfflineCaches(false);
  }
  if (canOfflineCache && epoch === currentOfflineEpoch()) {
    if (response.headers.get("X-Orbit-Offline") === "1") {
      // Also protect tabs controlled by an older worker which preferred the
      // entire dated snapshot, including permissions no longer held.
      if (rangeRead || workspaceRead || hubRead) {
        const cached = await readApiJsonSnapshot<T>(path);
        ensureCurrent();
        if (cached === undefined) throw new ApiError(503, "workspace unavailable offline");
        return cached;
      }
      markCachedWorkspace(path, data, Number(response.headers.get("X-Orbit-Cached-At")));
      if (typeof window !== "undefined") {
        window.dispatchEvent(new CustomEvent("orbit:offline-served", { detail: { path, at: Number(response.headers.get("X-Orbit-Cached-At")) } }));
      }
    } else {
      if (path === "/api/me" && !session) {
        // App.enter stores the authenticated snapshot after this handoff.
        if (!await prepareAccountSnapshot(data, response.headers.get("X-Orbit-Session-Changed") === "1")) {
          throw new ApiError(409, "session changed");
        }
      } else void saveApiJsonSnapshot(path, data, requestedAt);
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
  // The server sends a keepalive every 12s. Bound silence (including the
  // handshake), not total generation time. Reconcile via the original ID.
  const stream = new AbortController();
  const cancel = () => stream.abort(signal?.reason);
  if (signal?.aborted) cancel();
  else signal?.addEventListener("abort", cancel, { once: true });
  let timer: ReturnType<typeof setTimeout> | undefined;
  const heartbeat = () => {
    clearTimeout(timer);
    timer = setTimeout(() => stream.abort(new DOMException("Chat stream stalled", "TimeoutError")), 36_000);
  };
  heartbeat();
  try {
    return await readChatStream(path, body, onPacket, stream.signal, heartbeat);
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", cancel);
  }
}

async function readChatStream(
  path: string,
  body: unknown,
  onPacket: (packet: ChatStreamPacket) => void,
  signal: AbortSignal,
  heartbeat: () => void,
): Promise<ChatStreamDone> {
  const session = csrf;
  function ensureSession() {
    if (!session || csrf !== session || accountEpoch !== currentOfflineEpoch()) {
      throw new ApiError(409, "session changed");
    }
  }
  ensureSession();
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "Accept": "text/event-stream", "X-Orbit-CSRF": session },
    body: JSON.stringify(body),
    signal,
  });
  ensureSession();
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    await rejectSession(session, response.status, data?.detail);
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
      heartbeat();
      ensureSession();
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
          if (packet.type === "error") {
            await rejectSession(session, packet.status, packet.detail);
            throw new ApiError(packet.status, packet.detail);
          }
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
