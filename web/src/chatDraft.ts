import { isTemporaryDevice } from "./devicePrivacy";
import { useEffect, useSyncExternalStore } from "react";
import type { ChatAttachment, DocumentVisibility } from "./types";

type DraftRecord = { text: string; version: string };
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
function notify() { for (const listener of listeners) listener(); }
function parse(raw: string | null): DraftRecord {
  if (!raw) return { text: "", version: "" };
  try {
    const value: unknown = JSON.parse(raw);
    if (value && typeof value === "object" && "text" in value && "version" in value &&
        typeof value.text === "string" && typeof value.version === "string") {
      return { text: value.text, version: value.version };
    }
  } catch { /* legacy plain text */ }
  return { text: raw, version: "" };
}
function localRead(key: string): DraftRecord {
  try { return parse(localStorage.getItem(key)); } catch { return { text: "", version: "" }; }
}
function localWrite(key: string, record: DraftRecord) {
  try { localStorage.setItem(key, JSON.stringify(record)); } catch { /* memory and IndexedDB remain available */ }
}
function openDatabase(): Promise<IDBDatabase | null> {
  if (database) return database;
  database = new Promise((resolve) => {
    try {
      const request = indexedDB.open("orbit-chat-drafts", 1);
      request.onupgradeneeded = () => { if (!request.result.objectStoreNames.contains("drafts")) request.result.createObjectStore("drafts"); };
      request.onsuccess = () => resolve(request.result);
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
function persist(key: string, record: { version: string }, committed?: () => void) {
  void openDatabase().then((db) => {
    if (!db) return;
    try {
      const tx = transaction(db, "readwrite");
      const store = tx.objectStore("drafts");
      const get = store.get(key);
      let changed = false;
      get.onsuccess = () => {
        const previous = get.result as DraftRecord | undefined;
        if (!previous || typeof previous.version !== "string" || previous.version < record.version) {
          store.put(record, key);
          changed = true;
        }
      };
      if (committed) tx.oncomplete = () => { if (changed) committed(); };
    } catch { /* localStorage remains the fallback */ }
  });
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
  const loading = openDatabase().then((db) => {
    if (!db) return;
    return new Promise<void>((resolve) => {
      const tx = transaction(db, "readonly");
      tx.oncomplete = () => resolve();
      tx.onabort = () => resolve();
      const store = tx.objectStore("drafts");
      const textRequest = store.get(key);
      textRequest.onsuccess = () => {
        const saved = textRequest.result as DraftRecord | undefined;
        const current = read(key);
        if (saved && typeof saved.text === "string" && typeof saved.version === "string" && saved.version > current.version) {
          memory.set(key, saved);
          localWrite(key, saved);
        } else if (current.version && (!saved || current.version > saved.version)) persist(key, current);
      };
      const detailRequest = store.get(key + "~input");
      detailRequest.onsuccess = () => {
        const saved = detailRequest.result as DraftDetails | undefined;
        if (saved && Array.isArray(saved.files) && typeof saved.version === "string") details.set(key, saved);
      };
    });
  }).catch(() => undefined).then(() => {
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
  if (key.endsWith("~input")) {
    const scope = key.slice(0, -"~input".length);
    if (!hydration.has(scope)) return;
    void openDatabase().then((db) => {
      if (!db) return;
      const request = transaction(db, "readonly").objectStore("drafts").get(key);
      request.onsuccess = () => {
        const saved = request.result as DraftDetails | undefined;
        if (saved && Array.isArray(saved.files) && saved.version > readDetails(scope).version) {
          details.set(scope, saved);
          notify();
        }
      };
    }).catch(() => undefined);
    return;
  }
  const incoming = parse(event.newValue);
  if (incoming.version > read(key).version) {
    memory.set(key, incoming);
    persist(key, incoming);
    notify();
  }
}
function write(key: string, text: string) {
  const record = { text, version: nextVersion(read(key).version) };
  memory.set(key, record);
  if (key.startsWith("volatile.")) {notify();return;}
  localWrite(key, record); // immediate fallback; never delete tombstones
  persist(key, record);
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
  if (!key.startsWith("volatile.")) persist(key + "~input", value, () => {
    try { localStorage.setItem(key + "~input", value.version); } catch { /* IndexedDB remains authoritative */ }
  });
  notify();
}

export function requestDraftReview(uid: number, key: string) { review = { uid, key }; }
export function requestedDraftReview(uid: number) { return review?.uid === uid ? review.key : undefined; }
export function clearDraftReview(uid: number) { if (review?.uid === uid) review = undefined; }

export function useInputDraft(key: string) {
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
    if (next !== current) write(key, next);
  }
  function snapshot(): DraftState { return { key, ...read(key), details: readDetails(key) }; }
  function update(change: (current: DraftDetails) => Omit<DraftDetails, "version">) {
    if (live() && (volatile || ready.has(key))) writeDetails(key, change(readDetails(key)));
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
  return { key, text, setText, snapshot, clearSent, info, update, restored, busy, reserve };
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
