import { isTemporaryDevice } from "./devicePrivacy";
import { useEffect, useSyncExternalStore } from "react";

type DraftRecord = { text: string; version: string };
type DraftSnapshot = DraftRecord & { key: string };
const listeners = new Set<() => void>();
const memory = new Map<string, DraftRecord>();
const loaded = new Set<string>();
const hydrating = new Set<string>();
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
function persist(key: string, record: DraftRecord) {
  void openDatabase().then((db) => {
    if (!db) return;
    try {
      const tx = transaction(db, "readwrite");
      const store = tx.objectStore("drafts");
      const get = store.get(key);
      get.onsuccess = () => {
        const previous = get.result as DraftRecord | undefined;
        if (!previous || typeof previous.version !== "string" || previous.version < record.version) store.put(record, key);
      };
    } catch { /* localStorage remains the fallback */ }
  });
}
export function clearEphemeralDrafts() {
  for (const key of memory.keys()) if (key.startsWith("volatile.")) memory.delete(key);
  notify();
}
function read(key: string): DraftRecord {
  if (!memory.has(key)) memory.set(key, key.startsWith("volatile.") ? {text:"",version:""} : localRead(key));
  return memory.get(key)!;
}
function hydrate(key: string) {
  if (loaded.has(key) || hydrating.has(key)) return;
  hydrating.add(key);
  void openDatabase().then((db) => {
    if (!db) { hydrating.delete(key); loaded.add(key); return; }
    try {
      const request = transaction(db, "readonly").objectStore("drafts").get(key);
      request.onsuccess = () => {
        hydrating.delete(key); loaded.add(key);
        const saved = request.result as DraftRecord | undefined;
        const current = read(key);
        if (saved && typeof saved.text === "string" && typeof saved.version === "string" && saved.version > current.version) {
          memory.set(key, saved);
          localWrite(key, saved);
          notify();
        } else if (current.version && (!saved || current.version > saved.version)) persist(key, current);
      };
      request.onerror = () => { hydrating.delete(key); loaded.add(key); };
    } catch { hydrating.delete(key); loaded.add(key); }
  });
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  const storage = (event: StorageEvent) => {
    if (!event.key?.startsWith("orbit.chat.draft.")) return;
    const incoming = parse(event.newValue);
    if (incoming.version > read(event.key).version) {
      memory.set(event.key, incoming);
      persist(event.key, incoming);
      notify();
    }
  };
  window.addEventListener("storage", storage);
  return () => { listeners.delete(listener); window.removeEventListener("storage", storage); };
}
function write(key: string, text: string) {
  const record = { text, version: nextVersion(read(key).version) };
  memory.set(key, record);
  if (key.startsWith("volatile.")) {notify();return;}
  localWrite(key, record); // immediate fallback; never delete tombstones
  persist(key, record);
  notify();
}
export function useChatDraft(userId: number, mode: string, target: string, destination: string, temporary: boolean) {
  const volatile = temporary || isTemporaryDevice();
  const key = (volatile ? "volatile." : "") + `orbit.chat.draft.${userId}.${mode}${mode === "direct" ? "." + target : ""}` + destination;
  const text = useSyncExternalStore(subscribe, () => read(key).text, () => "");
  useEffect(() => { if (!volatile) hydrate(key); }, [key, volatile]);
  function setText(change: string | ((current: string) => string)) {
    const current = read(key).text;
    const next = typeof change === "string" ? change : change(current);
    if (next !== current) write(key, next);
  }
  function snapshot(): DraftSnapshot { return { key, ...read(key) }; }
  function clearSent(sent: DraftSnapshot) {
    const current = read(sent.key);
    if (current.version === sent.version && current.text === sent.text) write(sent.key, "");
  }
  return [text, setText, snapshot, clearSent] as const;
}
