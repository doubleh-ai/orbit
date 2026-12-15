import { isTemporaryDevice } from "./devicePrivacy";
import { useEffect, useSyncExternalStore } from "react";
import type { ChatAttachment, DocumentVisibility } from "./types";

type ExpenseRef = { id: number; version: number };
type DraftRecord = { text: string; version: string; expenseRef?: ExpenseRef };
type DraftSnapshot = DraftRecord & { key: string };
export type DraftFile = { id: string; file: File; uploaded?: ChatAttachment };
export type IngestTarget = "auto" | "booking" | "expense" | "vault" | "task";
export type DraftRoute = { target: IngestTarget; tripId: string; visibility: DocumentVisibility; inboxId?: string };
type DraftDetails = { version: string; files: DraftFile[]; route?: DraftRoute; shares?: string[] };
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
      return { text: value.text, version: value.version,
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
async function persist(key: string, record: { version: string }, fallback = false) {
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
        const previous = get.result as DraftRecord | undefined;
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
export function clearEphemeralDrafts() {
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
function write(key: string, text: string, expenseRef?: ExpenseRef) {
  const record = { text, version: nextVersion(read(key).version), ...(expenseRef ? { expenseRef } : {}) };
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
  if (current.files === next.files && current.route === next.route && current.shares === next.shares) return;
  const value = { ...next, version: nextVersion(current.version) };
  details.set(key, value);
  if (!key.startsWith("volatile.")) void persist(key + "~input", value);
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

export async function clearInputDrafts(uid?: number) {
  const prefix = draftPrefix(uid);
  reset++;
  clearEphemeralDrafts();
  for (const collection of [memory, details, writes, hydration, ready]) {
    for (const key of collection.keys()) if (key.startsWith(prefix)) collection.delete(key);
  }
  for (const key of localKeys(prefix)) {
    try { localStorage.removeItem(key); } catch { /* Continue with IndexedDB. */ }
  }
  notify();
  const db = await openDatabase();
  if (!db) return;
  await new Promise<void>((resolve, reject) => {
    const tx = transaction(db, "readwrite");
    tx.objectStore("drafts").delete(rangeFor(prefix));
    tx.oncomplete = () => resolve();
    tx.onabort = () => reject(tx.error);
  });
}

// The inbox is a view of the original conversations, never a second copy of
// each keystroke or attachment. Submitted versions and shared captures have
// their own recovery UI and should not be offered here a second time.
export function useInboxDrafts(uid: number, enabled: boolean) {
  const prefix = draftPrefix(uid);
  const available = enabled && !isTemporaryDevice();
  useSyncExternalStore(subscribe, () => available ? revision : 0, () => 0);
  useEffect(() => {
    if (!available) return;
    const generation = reset;
    let live = true;
    const discover = (keys: IDBValidKey[]) => {
      if (!live || generation !== reset || isTemporaryDevice()) return;
      for (const key of keys) {
        if (typeof key !== "string" || !key.startsWith(prefix) || key.includes(".share.")) continue;
        const scope = key.replace(/~input$/, "");
        // A localStorage-only draft must be visible even if IndexedDB is denied.
        read(scope);
        void hydrate(scope);
      }
    };
    discover(localKeys(prefix));
    void openDatabase().then((db) => {
      if (!db || !live) return;
      const request = transaction(db, "readonly").objectStore("drafts").getAllKeys(rangeFor(prefix));
      request.onsuccess = () => discover(request.result);
    }).catch(() => undefined);
    return () => { live = false; };
  }, [prefix, available]);
  if (!available) return [];
  return Array.from(new Set([...memory.keys(), ...details.keys()])).flatMap((key) => {
    if (!key.startsWith(prefix) || key.includes(".share.") || !ready.has(key) || locked.has(key)) return [];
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
  if (info.files.length || info.route) writeDetails(key, { files: [], shares: info.shares });
}

export function requestDraftReview(uid: number, key: string) { review = { uid, key }; }
export function requestedDraftReview(uid: number) { return review?.uid === uid ? review.key : undefined; }
export function clearDraftReview(uid: number) { if (review?.uid === uid) review = undefined; }

export function useInputDraft(key: string, pendingExpense?: ExpenseRef) {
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
    // a different expense just because another device refreshed the account.
    const ref = current.trim() ? read(key).expenseRef : pendingExpense;
    write(key, next, next.trim() ? ref : undefined);
    const info = readDetails(key);
    if (!next.trim() && !info.files.length && info.route && !info.route.inboxId) {
      writeDetails(key, { ...info, route: undefined });
    }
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
  function update(change: (current: DraftDetails) => Omit<DraftDetails, "version">) {
    if (!live() || (!volatile && !ready.has(key))) return;
    const current = readDetails(key);
    const next = change(current);
    if (current.files.length && !next.files.length && !read(key).text.trim() && !next.route?.inboxId) {
      writeDetails(key, { ...next, route: undefined });
    } else writeDetails(key, next);
  }
  function clearSent(sent: DraftState, fileIds: readonly string[] = [], clearText = true) {
    if (!live() || sent.key !== key) return;
    const current = snapshot();
    if (clearText && current.text && current.version === sent.version && current.text === sent.text) write(key, "");
    update((value) => {
      const files = value.files.filter((file) => !fileIds.includes(file.id));
      const route = clearText && value.route === sent.details.route && !read(key).text && !files.length ? undefined : value.route;
      return { ...value, route, files: files.length === value.files.length ? value.files : files };
    });
  }
  return { key, text, setText, snapshot, clearSent, info, update, restored, busy, reserve, saveLabel, retrySave };
}

export async function restoreInputBackup(key: string, text: string, files: DraftFile[], isCurrent: () => boolean) {
  await hydrate(key);
  if (!isCurrent() || isTemporaryDevice() || key.startsWith("volatile.") || read(key).text || readDetails(key).files.length) return false;
  write(key, text);
  if (files.length) writeDetails(key, { files });
  return true;
}

export async function stageSharedInput(base: string, shareId: string, text: string, files: DraftFile[], isCurrent: () => boolean) {
  await hydrate(base);
  if (!isCurrent() || (!text && !files.length)) return;
  const existing = readDetails(base);
  const occupied = locked.has(base) || !!read(base).text.trim() || !!existing.files.length || !!existing.route;
  const key = occupied ? base + ".share." + shareId : base;
  if (occupied) {
    await hydrate(key);
    if (!isCurrent()) return;
  }
  write(key, text);
  writeDetails(key, { files });
  if (occupied) writeDetails(base, { ...readDetails(base), shares: [...(readDetails(base).shares ?? []), key] });
  return key;
}

export async function seedChatInput(key: string, text: string) {
  const generation = volatileGeneration;
  await hydrate(key);
  if (generation !== volatileGeneration || read(key).text.trim() || readDetails(key).files.length || readDetails(key).route) return;
  write(key, text);
}
