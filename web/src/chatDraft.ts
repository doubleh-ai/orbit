import { isTemporaryDevice } from "./devicePrivacy";
import { useEffect, useSyncExternalStore } from "react";
import type { ChatAttachment, DocumentVisibility } from "./types";

type ExpenseRef = { id: number; version: number };
type DraftRecord = { text: string; version: string; expenseRef?: ExpenseRef; replyToId?: number };
type DraftSnapshot = DraftRecord & { key: string };
export type DraftFile = { id: string; file: File; uploaded?: ChatAttachment };
export type IngestTarget = "auto" | "booking" | "expense" | "vault" | "task";
export type DraftRoute = { target: IngestTarget; tripId: string; visibility: DocumentVisibility; inboxId?: string };
type DraftDetails = { version: string; files: DraftFile[]; route?: DraftRoute; replyToId?: number };
type DraftState = DraftSnapshot & { details: DraftDetails };
const emptyDetails: DraftDetails = { version: "", files: [] };
const listeners = new Set<() => void>();
const memory = new Map<string, DraftRecord>();
const details = new Map<string, DraftDetails>();
const hydration = new Map<string, Promise<void>>();
const ready = new Set<string>();
const locked = new Map<string, { sentVersion?: string }>();
// Absence means the current value is on disk. Keep failures separate for
// text (localStorage fallback) and files/routing (IndexedDB only).
const writes = new Map<string, "pending" | "failed">();
let revision = 0;
let reset = 0;
let volatileGeneration = 0;
let review: { uid: number; key: string } | undefined;
const writer = Math.random().toString(36).slice(2);
let lastTick = 0;
let database: Promise<IDBDatabase | null> | undefined;

function nextVersion(previous: string) {
  const previousTick = Number(previous.split("-")[0]) || 0;
  lastTick = Math.max(Date.now() * 1000, lastTick + 1, previousTick + 1);
  return `${String(lastTick).padStart(16, "0")}-${writer}`;
}
function notify() { revision++; for (const listener of listeners) listener(); }
function parse(raw: string | null): DraftRecord {
  if (!raw) return { text: "", version: "" };
  try {
    const value: unknown = JSON.parse(raw);
    if (value && typeof value === "object" && "text" in value && "version" in value &&
        typeof value.text === "string" && typeof value.version === "string") {
      const ref = (value as DraftRecord).expenseRef;
      const replyToId = (value as DraftRecord).replyToId;
      return { text: value.text, version: value.version,
        ...(replyToId && Number.isSafeInteger(replyToId) && replyToId > 0 ? { replyToId } : {}),
        ...(ref && Number.isSafeInteger(ref.id) && Number.isSafeInteger(ref.version)
          ? { expenseRef: { id: ref.id, version: ref.version } } : {}) };
    }
  } catch { /* legacy plain text */ }
  return { text: raw, version: "" };
}
function localRead(key: string): DraftRecord {
  try { return parse(localStorage.getItem(key)); } catch { return { text: "", version: "" }; }
}
function localWrite(key: string, record: DraftRecord) {
  try { localStorage.setItem(key, JSON.stringify(record)); return true; } catch { return false; }
}
function openDatabase(): Promise<IDBDatabase | null> {
  if (database) return database;
  database = new Promise((resolve) => {
    try {
      const request = indexedDB.open("orbit-chat-drafts", 1);
      request.onupgradeneeded = () => { if (!request.result.objectStoreNames.contains("drafts")) request.result.createObjectStore("drafts"); };
      request.onsuccess = () => {
        request.result.onversionchange = () => { request.result.close(); database = undefined; };
        resolve(request.result);
      };
      request.onerror = () => resolve(null);
      request.onblocked = () => resolve(null);
    } catch { resolve(null); }
  });
  return database;
}
function transaction(db: IDBDatabase, mode: IDBTransactionMode): IDBTransaction {
  if (mode === "readwrite") {
    try { return db.transaction("drafts", mode, { durability: "strict" }); } catch { /* older WebKit */ }
  }
  return db.transaction("drafts", mode);
}
async function persist(key: string, record: { version: string }, fallback = false, expectedVersion?: string) {
  const generation = reset;
  const meta = key.endsWith("~input");
  const scope = meta ? key.slice(0, -"~input".length) : key;
  if (fallback) writes.delete(key);
  else writes.set(key, "pending");
  let stored = false;
  try {
    const db = await openDatabase();
    if (!db || generation !== reset) return;
    stored = await new Promise<boolean>((resolve) => {
      const tx = transaction(db, "readwrite");
      const store = tx.objectStore("drafts");
      const get = store.get(key);
      let saved = false;
      get.onsuccess = () => {
        const previous = get.result as DraftRecord | DraftDetails | undefined;
        // A late upload or send receipt must not restore attachments
        // another tab removed, even if its storage event never arrived.
        if (expectedVersion !== undefined && previous && previous.version > expectedVersion &&
            "files" in previous && Array.isArray(previous.files)) {
          if (generation === reset && readDetails(scope).version === record.version) {
            details.set(scope, previous);
            writes.delete(key);
            notify();
          }
          return;
        }
        if (!previous || typeof previous.version !== "string" || previous.version < record.version) {
          store.put(record, key);
          saved = true;
        } else {
          saved = previous.version === record.version;
        }
      };
      tx.oncomplete = () => resolve(saved);
      tx.onabort = () => resolve(false);
    });
  } catch { /* Browser policy or quota. Report memory-only drafts below. */ }
  finally {
    if (generation === reset && !fallback && (meta ? details : memory).get(scope)?.version === record.version) {
      if (stored) writes.delete(key);
      else writes.set(key, "failed");
      if (stored && meta) {
        try { localStorage.setItem(key, record.version); } catch { /* IndexedDB remains authoritative */ }
      }
      notify();
    }
  }
}
// Remember only which local draft led to the current booking review. A
// cancellation should return to that draft, without moving it into Today chat.
let reviewingCapture: string | undefined;
export function rememberCapture(key?: string) { reviewingCapture = key; }
export function captureToResume(base: string) {
  const key = reviewingCapture;
  if (!key || !(key.startsWith(base + ".share.") || key.startsWith(base + ".capture."))) return;
  if (read(key).text.trim() || readDetails(key).files.length) return key;
}

export function clearEphemeralDrafts() {
  reviewingCapture = undefined;
  volatileGeneration++;
  for (const key of memory.keys()) if (key.startsWith("volatile.")) memory.delete(key);
  for (const key of details.keys()) if (key.startsWith("volatile.")) details.delete(key);
  locked.clear();
  review = undefined;
  notify();
}
function read(key: string): DraftRecord {
  if (!memory.has(key)) memory.set(key, key.startsWith("volatile.") ? {text:"",version:""} : localRead(key));
  return memory.get(key)!;
}
function hydrate(key: string): Promise<void> {
  if (key.startsWith("volatile.")) return Promise.resolve();
  const existing = hydration.get(key);
  if (existing) return existing;
  const generation = reset;
  const loading = openDatabase().then((db) => {
    if (!db || generation !== reset) return;
    return new Promise<void>((resolve) => {
      const tx = transaction(db, "readonly");
      tx.oncomplete = () => resolve();
      tx.onabort = () => resolve();
      const store = tx.objectStore("drafts");
      const textRequest = store.get(key);
      textRequest.onsuccess = () => {
        if (generation !== reset) return;
        const saved = textRequest.result as DraftRecord | undefined;
        const current = read(key);
        if (saved && typeof saved.text === "string" && typeof saved.version === "string" && saved.version > current.version) {
          memory.set(key, saved);
          localWrite(key, saved);
        } else if (current.version && (!saved || current.version > saved.version)) void persist(key, current, localRead(key).version === current.version);
      };
      const detailRequest = store.get(key + "~input");
      detailRequest.onsuccess = () => {
        const saved = detailRequest.result as DraftDetails | undefined;
        if (generation === reset && saved && Array.isArray(saved.files) && typeof saved.version === "string"
            && saved.version > readDetails(key).version) details.set(key, saved);
      };
    });
  }).catch(() => undefined).then(() => {
    if (generation !== reset) return;
    ready.add(key);
    notify();
  });
  hydration.set(key, loading);
  return loading;
}
function subscribe(listener: () => void) {
  if (!listeners.size) window.addEventListener("storage", receiveDraftUpdate);
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (!listeners.size) window.removeEventListener("storage", receiveDraftUpdate);
  };
}
function receiveDraftUpdate(event: StorageEvent) {
  const key = event.key;
  if (!key?.startsWith("orbit.chat.draft.") || isTemporaryDevice()) return;
  if (event.newValue === null) {
    const scope = key.replace(/~input$/, "");
    memory.delete(scope);
    details.delete(scope);
    writes.delete(scope);
    writes.delete(scope + "~input");
    notify();
    return;
  }
  if (key.endsWith("~input")) {
    const scope = key.slice(0, -"~input".length);
    if (!hydration.has(scope)) return;
    const generation = reset;
    void openDatabase().then((db) => {
      if (!db) return;
      const request = transaction(db, "readonly").objectStore("drafts").get(key);
      request.onsuccess = () => {
        const saved = request.result as DraftDetails | undefined;
        if (generation === reset && saved && Array.isArray(saved.files) && saved.version > readDetails(scope).version) {
          details.set(scope, saved);
          writes.delete(key);
          notify();
        }
      };
    }).catch(() => undefined);
    return;
  }
  const incoming = parse(event.newValue);
  if (incoming.version > (memory.get(key)?.version ?? "")) {
    memory.set(key, incoming);
    writes.delete(key);
    notify();
  }
}
function write(key: string, text: string, expenseRef?: ExpenseRef, replyToId?: number) {
  const record = { text, version: nextVersion(read(key).version), ...(expenseRef ? { expenseRef } : {}), ...(replyToId ? { replyToId } : {}) };
  memory.set(key, record);
  if (key.startsWith("volatile.")) {notify();return;}
  void persist(key, record, localWrite(key, record)); // immediate fallback; retain tombstones
  notify();
}
export function chatDraftKey(userId: number, mode = "router", target = "", destination = "", temporary = false) {
  return (temporary || isTemporaryDevice() ? "volatile." : "") +
    `orbit.chat.draft.${userId}.${mode}${mode === "direct" ? "." + target : ""}` + destination;
}

function readDetails(key: string) { return details.get(key) ?? emptyDetails; }

function writeDetails(key: string, next: Omit<DraftDetails, "version">) {
  const current = readDetails(key);
  if (current.files === next.files && current.route === next.route) return;
  const value = { ...next, version: nextVersion(current.version) };
  details.set(key, value);
  // Appends and routing changes can resurrect a withdrawn photo just as
  // easily as a late receipt can. Compare inside the write transaction too.
  if (!key.startsWith("volatile.")) void persist(key + "~input", value, false, current.version);
  notify();
}

const draftPrefix = (uid?: number) => "orbit.chat.draft." + (uid === undefined ? "" : uid + ".");
const rangeFor = (prefix: string) => IDBKeyRange.bound(prefix, prefix + "\uffff");
function localKeys(prefix: string) {
  const keys: string[] = [];
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index);
      if (key?.startsWith(prefix)) keys.push(key);
    }
  } catch { /* IndexedDB may still be available. */ }
  return keys;
}

// Only inspect draft keys for the account that is about to leave. Empty
// records are tombstones and must not trigger a warning on every sign-out.
export async function hasInputDrafts(uid: number) {
  const prefix = draftPrefix(uid);
  const keys = new Set([...memory.keys(), ...details.keys()]);
  if (!isTemporaryDevice()) {
    const db = await openDatabase();
    if (db) {
      const saved = await new Promise<IDBValidKey[]>((resolve, reject) => {
        const request = transaction(db, "readonly").objectStore("drafts").getAllKeys(rangeFor(prefix));
        request.onsuccess = () => resolve(request.result);
        request.onerror = () => reject(request.error);
      });
      for (const key of saved) if (typeof key === "string") keys.add(key.replace(/~input$/, ""));
    }
    for (const key of localKeys(prefix)) keys.add(key.replace(/~input$/, ""));
  }
  for (const key of keys) {
    if (!key.startsWith("volatile." + prefix) && (isTemporaryDevice() || !key.startsWith(prefix))) continue;
    await hydrate(key);
    if (read(key).text || readDetails(key).files.length) return true;
  }
  return false;
}

// Another window ended the session. Drop memory without deleting disk drafts:
// an expired session can be resumed by signing back into the same account.
export function forgetDraftMemory(uid?: number) {
  const prefix = draftPrefix(uid);
  reset++;
  clearEphemeralDrafts();
  for (const collection of [memory, details, writes, hydration, ready]) {
    for (const key of collection.keys()) if (key.startsWith(prefix)) collection.delete(key);
  }
  notify();
}

export async function clearInputDrafts(uid?: number) {
  const prefix = draftPrefix(uid);
  forgetDraftMemory(uid);
  for (const key of localKeys(prefix)) {
    try { localStorage.removeItem(key); } catch { /* Continue with IndexedDB. */ }
  }
  const db = await openDatabase();
  if (!db) return;
  await new Promise<void>((resolve, reject) => {
    const tx = transaction(db, "readwrite");
    tx.objectStore("drafts").delete(rangeFor(prefix));
    tx.oncomplete = () => resolve();
    tx.onabort = () => reject(tx.error);
  });
}

export function useHasSharedDraft(base: string) {
  const pending = () => {
    const prefix = base + ".share.";
    for (const [key, record] of memory) if (key.startsWith(prefix) && record.text.trim()) return true;
    for (const [key, info] of details) if (key.startsWith(prefix) && info.files.length) return true;
    return false;
  };
  return useSyncExternalStore(subscribe, pending, () => false);
}

// Discover each capture by its own key. Clearing a conversation must not hide
// incoming shares, even if the browser delivered them in different windows.
export function useInboxDrafts(uid: number, enabled: boolean) {
  const temporary = isTemporaryDevice();
  const prefix = (temporary ? "volatile." : "") + draftPrefix(uid);
  const available = enabled && !temporary;
  useSyncExternalStore(subscribe, () => enabled ? revision : 0, () => 0);
  useEffect(() => {
    if (!available) return;
    const generation = reset;
    let live = true;
    const discover = (keys: IDBValidKey[]) => {
      if (!live || generation !== reset || isTemporaryDevice()) return;
      for (const key of keys) {
        if (typeof key !== "string" || !key.startsWith(prefix)) continue;
        const scope = key.replace(/~input$/, "");
        // A localStorage-only draft must be visible even if IndexedDB is denied.
        read(scope);
        void hydrate(scope);
      }
    };
    const onStorage = (event: StorageEvent) => {
      if (event.key?.startsWith(prefix) && event.newValue !== null) discover([event.key]);
    };
    window.addEventListener("storage", onStorage);
    discover(localKeys(prefix));
    void openDatabase().then((db) => {
      if (!db || !live) return;
      const request = transaction(db, "readonly").objectStore("drafts").getAllKeys(rangeFor(prefix));
      request.onsuccess = () => discover(request.result);
    }).catch(() => undefined);
    return () => { live = false; window.removeEventListener("storage", onStorage); };
  }, [prefix, available]);
  if (!enabled) return [];
  return Array.from(new Set([...memory.keys(), ...details.keys()])).flatMap((key) => {
    if (!key.startsWith(prefix) || locked.has(key) || (temporary ? !key.includes(".share.") : !ready.has(key))) return [];
    const info = readDetails(key);
    const record = read(key);
    const label = info.files[0]?.file.name || record.text.trim().slice(0, 60);
    if (!label) return [];
    const version = record.version > info.version ? record.version : info.version;
    return [{ key, label, inboxId: info.route?.inboxId, created: Math.floor(Number(version.split("-")[0]) / 1000) }];
  }).sort((a, b) => b.created - a.created);
}

export function discardInputDraft(uid: number, key: string) {
  if (isTemporaryDevice() || !key.startsWith(draftPrefix(uid)) || locked.has(key) || !ready.has(key)) return;
  const info = readDetails(key);
  if (read(key).text) write(key, "");
  if (info.files.length || info.route) writeDetails(key, { files: [] });
}

export function requestDraftReview(uid: number, key: string) { review = { uid, key }; }
export function requestedDraftReview(uid: number) { return review?.uid === uid ? review.key : undefined; }
export function clearDraftReview(uid: number) { if (review?.uid === uid) review = undefined; }

// A storage event is only a hint. The other tab may have saved to IndexedDB
// after localStorage filled up. Read caption and attachments in one snapshot.
async function refreshStoredInput(key: string, live: () => boolean) {
  if (!live() || key.startsWith("volatile.")) return "unavailable";
  const generation = reset;
  const db = await openDatabase();
  if (!live() || generation !== reset) return "unavailable";
  let saved: DraftRecord | undefined;
  let meta: DraftDetails | undefined;
  if (db) {
    try {
      const tx = transaction(db, "readonly");
      const store = tx.objectStore("drafts");
      const caption = store.get(key);
      const attachments = store.get(key + "~input");
      await new Promise<void>((resolve, reject) => {
        tx.oncomplete = () => resolve();
        tx.onabort = () => reject(tx.error);
      });
      saved = caption.result;
      meta = attachments.result;
    } catch { return "unavailable"; }
  }
  if (!live() || generation !== reset) return "unavailable";
  const local = localRead(key);
  const latest = saved && saved.version > local.version ? saved : local;
  let changed = false;
  if (latest.version > read(key).version) {
    memory.set(key, latest);
    writes.delete(key);
    changed = true;
  }
  if (meta && Array.isArray(meta.files) && meta.version > readDetails(key).version) {
    details.set(key, meta);
    writes.delete(key + "~input");
    changed = true;
  }
  if (changed) notify();
  return changed ? "changed" : "current";
}

// A delayed booking receipt acknowledges one version of a source, never a
// replacement attachment or another window's later text.
export type SubmittedInput = { key: string; version: string; detailsVersion: string; fileIds: string[] };

export async function acknowledgeInput(uid: number, input: SubmittedInput, retainedNote?: string) {
  const { key, version, detailsVersion, fileIds } = input;
  if (!key.startsWith(draftPrefix(uid)) || isTemporaryDevice()) return;
  const generation = reset;
  await hydrate(key);
  const live = () => generation === reset && !isTemporaryDevice();
  if (await refreshStoredInput(key, live) === "unavailable" || !live()) return;
  const local = localRead(key);
  const unchanged = read(key).version === version && local.version <= version;
  // A file-only confirmation never consumes unsent text, even if the
  // review field was blanked while choosing the attachment.
  const next = retainedNote === undefined ? "" : retainedNote.trim() ? retainedNote : read(key).text;
  if (unchanged && read(key).text !== next) write(key, next);
  const info = readDetails(key);
  const files = info.files.filter(file => !fileIds.includes(file.id));
  const clearRoute = info.version === detailsVersion && !files.length && unchanged;
  if (files.length !== info.files.length || (clearRoute && info.route)) {
    writeDetails(key, { ...info, files, route: clearRoute ? undefined : info.route,
      replyToId: files.length ? info.replyToId : undefined });
  }
}

export function useInputDraft(key: string, pendingExpense?: ExpenseRef, visibleReplyId?: number) {
  const volatile = key.startsWith("volatile.");
  const generation = volatileGeneration;
  // Keep the submitted version recoverable until receipt. An edit while waiting
  // gets its own version, even when the user pastes the same sentence again.
  function editorText() {
    const record = read(key);
    return locked.get(key)?.sentVersion === record.version ? "" : record.text;
  }
  const text = useSyncExternalStore(subscribe, editorText, () => "");
  const info = useSyncExternalStore(subscribe, () => readDetails(key), () => emptyDetails);
  const restored = useSyncExternalStore(subscribe, () => volatile || ready.has(key), () => false);
  const busy = useSyncExternalStore(subscribe, () => locked.has(key), () => false);
  const saveLabel = useSyncExternalStore(subscribe, () => {
    if (volatile) return "inputMemoryOnly";
    const statuses = [writes.get(key), writes.get(key + "~input")];
    if (statuses.includes("failed")) return "inputSaveFailed";
    return statuses.includes("pending") || !ready.has(key) ? "inputSaving" : "inputAutosaved";
  }, () => "inputSaving");
  useEffect(() => { void hydrate(key); }, [key]);
  function live() { return generation === volatileGeneration && (volatile || !isTemporaryDevice()); }
  function reserve(sent?: DraftSnapshot) {
    if (!live() || locked.has(key)) return;
    const token = { sentVersion: sent?.key === key ? sent.version : undefined };
    locked.set(key, token);
    notify();
    return () => {
      if (locked.get(key) !== token) return;
      locked.delete(key);
      notify();
    };
  }
  function setText(change: string | ((current: string) => string)) {
    if (!live()) return;
    const current = editorText();
    const next = typeof change === "string" ? change : change(current);
    if (next === current) return;
    // Bind when composing begins. Edits, reloads and retries must never target
    // a different expense or answer if another device refreshed the account.
    const ref = current.trim() ? read(key).expenseRef : pendingExpense;
    const info = readDetails(key);
    const reply = current.trim() ? read(key).replyToId : info.files.length ? info.replyToId : visibleReplyId;
    write(key, next, next.trim() ? ref : undefined, next.trim() ? reply : undefined);
    if (!next.trim() && !info.files.length && info.route && !info.route.inboxId) {
      writeDetails(key, { ...info, route: undefined });
    }
  }
  // A submitted update can replace only the exact draft the user selected.
  // Keep the first request's bindings, even if other replies arrived meanwhile.
  function revise(version: string, message: string, original?: DraftState) {
    if (!live() || read(key).version !== version || (original && original.key !== key)
        || (!volatile && localRead(key).version > version)) return;
    write(key, message, original?.expenseRef, original?.replyToId ?? original?.details.replyToId);
    return read(key).version;
  }
  async function retrySave() {
    if (!live() || volatile || !ready.has(key)) return;
    if (database && !(await database)) database = undefined;
    if (!live()) return;
    const metaKey = key + "~input";
    const textTask = writes.get(key) === "failed" ? persist(key, read(key), localWrite(key, read(key))) : undefined;
    const detailsTask = writes.get(metaKey) === "failed" ? persist(metaKey, readDetails(key)) : undefined;
    notify();
    await Promise.all([textTask, detailsTask]);
  }
  function snapshot(): DraftState { return { key, ...read(key), details: readDetails(key) }; }
  const refreshStored = () => refreshStoredInput(key, live);
  async function checkSubmission(sent: DraftState) {
    if (!live() || sent.key !== key) return "inputMoveChanged";
    if (!volatile && await refreshStored() === "unavailable") return "chatPhotoCheckFailed";
    const current = snapshot();
    if (!live() || current.version !== sent.version || current.details.version !== sent.details.version)
      return "inputMoveChanged";
  }
  function update(change: (current: DraftDetails) => Omit<DraftDetails, "version">) {
    if (!live() || (!volatile && !ready.has(key))) return;
    const current = readDetails(key);
    const next = change(current);
    // Keep attachment-only sends anchored even if a different answer arrives
    // while the file is being uploaded, or before retrying after a reload.
    if (next.files.length && !current.files.length) {
      const draft = read(key);
      next.replyToId = draft.text.trim() ? draft.replyToId : visibleReplyId;
    } else if (!next.files.length) {
      next.replyToId = undefined;
    }
    if (current.files.length && !next.files.length && !read(key).text.trim() && !next.route?.inboxId) {
      writeDetails(key, { ...next, route: undefined });
    } else writeDetails(key, next);
  }
  async function clearSent(sent: DraftState, fileIds: readonly string[] = [], clearText = true, clearRoute = false) {
    if (!live() || sent.key !== key) return false;
    // Consume only the submitted IDs. A new caption or a later attachment
    // belongs to the next message, even if its storage event never arrived.
    // A transient abort after delivery should retry only the local read.
    if (!volatile && await refreshStored() === "unavailable" && await refreshStored() === "unavailable") return false;
    if (!live()) return false;
    const current = snapshot();
    if (clearText && current.text && current.version === sent.version && current.text === sent.text
        && (volatile || localRead(key).version <= sent.version)) write(key, "");
    update((value) => {
      const files = value.files.filter((file) => !fileIds.includes(file.id));
      const route = (clearRoute || (clearText && !read(key).text)) && value.route === sent.details.route && !files.length ? undefined : value.route;
      return { ...value, route, files: files.length === value.files.length ? value.files : files };
    });
    return true;
  }
  return { key, text, setText, snapshot, revise, clearSent, info, update, refreshStored, checkSubmission, restored, busy, reserve, saveLabel, retrySave };
}

export async function restoreInputBackup(key: string, text: string, files: DraftFile[], isCurrent: () => boolean) {
  await hydrate(key);
  if (!isCurrent() || isTemporaryDevice() || key.startsWith("volatile.") || read(key).text || readDetails(key).files.length) return false;
  write(key, text);
  if (files.length) writeDetails(key, { files });
  return true;
}

// A capture and Today have independent keys. Clearing a capture on dispatch
// loses the only durable attachment if the destination write then aborts.
// Hold both editor reservations until all four records commit together.
export async function moveInputToToday(uid: number, source: DraftState, target: DraftState, isCurrent: () => boolean) {
  const generation = reset;
  const live = () => generation === reset && !isTemporaryDevice() && isCurrent();
  if (!live() || target.key !== chatDraftKey(uid) ||
      !(source.key.startsWith(target.key + ".capture.") || source.key.startsWith(target.key + ".share.")) ||
      target.text.trim() || target.details.files.length || target.details.route) return "inputMoveChanged";

  const next = [
    { key: target.key, text: { text: source.text, version: nextVersion(target.version) },
      info: { files: source.details.files, version: nextVersion(target.details.version) } },
    { key: source.key, text: { text: "", version: nextVersion(source.version) },
      info: { files: [], version: nextVersion(source.details.version) } },
  ];
  function unchanged(draft: DraftState, text?: DraftRecord, info?: DraftDetails) {
    const local = localRead(draft.key);
    return read(draft.key).version === draft.version && readDetails(draft.key).version === draft.details.version &&
      local.version <= draft.version && (!text || text.version <= draft.version) &&
      (!info || info.version <= draft.details.version) &&
      (!draft.text || local.version === draft.version || text?.version === draft.version) &&
      (!draft.details.files.length || info?.version === draft.details.version);
  }
  function refresh({ key }: DraftState, text?: DraftRecord, info?: DraftDetails) {
    // Reconcile the conflict read-only. Normal hydration can write back stale
    // in-memory text when another window has already removed the record.
    const local = localRead(key);
    const latest = text && text.version > local.version ? text : local;
    if (latest.version > read(key).version || (!text && !local.version && !writes.has(key))) {
      memory.set(key, latest);
      writes.delete(key);
    }
    if (info && info.version > readDetails(key).version) {
      details.set(key, info);
      writes.delete(key + "~input");
    } else if (!info && !writes.has(key + "~input")) details.delete(key);
  }
  const db = await openDatabase();
  if (!live()) return "inputMoveChanged";
  if (!db) {
    // Text-only browsers can still copy before clearing. Never consume a
    // file or linked inbox item when its database is inaccessible.
    if (source.details.files.length || source.details.route || !unchanged(source) || !unchanged(target))
      return "inputMoveSaveFailed";
    if (!localWrite(target.key, next[0].text)) return "inputMoveSaveFailed";
    if (!localWrite(source.key, next[1].text)) return "inputMoveSaveFailed";
  } else {
    let changed = false;
    const committed = await new Promise<boolean>((resolve) => {
      const tx = transaction(db, "readwrite");
      const store = tx.objectStore("drafts");
      tx.onabort = () => resolve(false);
      tx.oncomplete = () => resolve(true);
      // Storage events may be delayed, or absent if localStorage is full.
      // Check disk under the same lock used for the transfer.
      const fromText = store.get(source.key), fromInfo = store.get(source.key + "~input");
      const toText = store.get(target.key), toInfo = store.get(target.key + "~input");
      toInfo.onsuccess = () => {
        if (!live()) { tx.abort(); return; }
        if (!unchanged(source, fromText.result, fromInfo.result) || !unchanged(target, toText.result, toInfo.result)) {
          changed = true;
          refresh(source, fromText.result, fromInfo.result);
          refresh(target, toText.result, toInfo.result);
          tx.abort();
          return;
        }
        try {
          for (const item of next) {
            store.put(item.text, item.key);
            store.put(item.info, item.key + "~input");
          }
        } catch { try { tx.abort(); } catch { /* already aborted */ } }
      };
    }).catch(() => false);
    if (!live()) return "inputMoveChanged";
    if (changed) {
      notify();
      return "inputMoveChanged";
    }
    if (!committed) return "inputMoveSaveFailed";
  }
  for (const { key, text, info } of next) {
    const local = localRead(key);
    if (local.version > read(key).version) memory.set(key, local);
    if (read(key).version <= text.version) {
      memory.set(key, text);
      writes.delete(key);
      if (db) localWrite(key, text);
    }
    if (readDetails(key).version <= info.version) {
      details.set(key, info);
      writes.delete(key + "~input");
      if (db) {
        try { localStorage.setItem(key + "~input", info.version); } catch { /* durable in IndexedDB */ }
      }
    }
  }
  notify();
}

// A mail copy has an explicitly selected destination. Do not send it to
// automatic classification, mutate the saved source, or replace a chat draft.
export async function stageMailCopy(key: string, text: string, route: DraftRoute, isCurrent: () => boolean) {
  await hydrate(key);
  if (!isCurrent() || isTemporaryDevice() || !text.trim() || route.target === "auto") return;
  write(key, text);
  writeDetails(key, {files: [], route});
  return key;
}

// One editable copy per saved inbox item. Opening its receipt again must
// resume edits and must never replace the user's unsent Today message.
export async function stageInboxCopy(
  base: string, text: string, files: DraftFile[], route: DraftRoute & { inboxId: string }, isCurrent: () => boolean,
) {
  const key = base + ".capture." + route.inboxId;
  await hydrate(key);
  if (!isCurrent() || isTemporaryDevice() || locked.has(key)) return;
  const current = readDetails(key);
  if (current.route?.inboxId && current.route.inboxId !== route.inboxId) return;
  if (current.files.length || read(key).text.trim()) {
    // An interrupted metadata write can leave the user's text on disk by
    // itself. Relink this dedicated editor without replacing their edits.
    if (!current.route?.inboxId) {
      writeDetails(key, { files: current.version ? current.files : files, route });
    }
    return key;
  }
  // Closing an empty editor leaves the private original available to reopen.
  write(key, text);
  writeDetails(key, { files, route });
  return key;
}

export async function stageSharedInput(base: string, shareId: string, text: string, files: DraftFile[], isCurrent: () => boolean) {
  if (!isCurrent() || (!text && !files.length)) return;
  const key = base + ".share." + shareId;
  await hydrate(key);
  if (!isCurrent()) return;
  write(key, text);
  writeDetails(key, { files });
  return key;
}

export async function seedChatInput(key: string, text: string) {
  const generation = volatileGeneration;
  await hydrate(key);
  if (generation !== volatileGeneration || read(key).text.trim() || readDetails(key).files.length || readDetails(key).route) return;
  write(key, text);
}
