// Imported items (including Gmail) and older manually saved drafts have their
// own records. Unsent chat drafts stay in the per-conversation store.
import { clearInputDrafts, hasInputDrafts } from "./chatDraft";
import { isTemporaryDevice } from "./devicePrivacy";

const BACKUP_FORMAT = "orbit-private-draft-v1";
const MAX_BACKUP_BYTES = 25 * 1024 * 1024;
// A Sheets excerpt alone can contain up to 150 kB. Keep import and export
// symmetric, including when older drafts have more than one attachment.
const MAX_BACKUP_CHARS = 160_000;
function validDraft(text: string, files: File[]) {
  return typeof text === "string" && text.length <= MAX_BACKUP_CHARS && Array.isArray(files) && files.length <= 3
    && (!!text.trim() || !!files.length);
}

function validAttachment(file: { name: string; type: string }) {
  return file && typeof file.name === "string" && file.name && typeof file.type === "string"
    && (!file.type || /^(image\/[a-z0-9.+-]+|application\/pdf)$/i.test(file.type));
}

export async function downloadDraftBackup(text: string, files: File[], isCurrent: () => boolean) {
  if (isTemporaryDevice() || !isCurrent()) return false;
  if (!validDraft(text, files) || !files.every(validAttachment)) throw new Error("Invalid draft backup");
  const originals = await Promise.all(files.map((file) => new Promise<{ name: string; type: string; data: string }>((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error);
    reader.onabort = () => reject(new Error("Draft file read interrupted"));
    reader.onload = () => resolve({ name: file.name, type: file.type, data: String(reader.result).split(",")[1] });
    reader.readAsDataURL(file);
  })));
  if (isTemporaryDevice() || !isCurrent()) return false;
  const blob = new Blob([JSON.stringify({ format: BACKUP_FORMAT, text, files: originals })], { type: "application/json" });
  if (blob.size > MAX_BACKUP_BYTES) throw new Error("Draft backup is too large");
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "orbit-draft.json";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
  return true;
}

export async function readDraftBackup(backup: File): Promise<{ text: string; files: File[] }> {
  if (isTemporaryDevice() || backup.size > MAX_BACKUP_BYTES) throw new Error("Draft backup unavailable");
  const parsed = JSON.parse(await backup.text());
  if (!parsed || parsed.format !== BACKUP_FORMAT || !validDraft(parsed.text, parsed.files)) {
    throw new Error("Invalid draft backup");
  }
  const files = parsed.files.map((entry: { name: string; type: string; data: string }) => {
    if (!validAttachment(entry) || typeof entry.data !== "string") throw new Error("Invalid draft attachment");
    const bytes = Uint8Array.from(atob(entry.data), (char) => char.charCodeAt(0));
    return new File([bytes], entry.name, { type: entry.type });
  });
  return { text: parsed.text, files };
}

const STORE = "inbox";
export type ReviewedMail = {
  source: "gmail" | "paste";
  edited: boolean;
  excerpt: boolean;
  flight?: {
    itemId: number; version: string; date: string; badge: string;
    travelers: string[]; membersVersion?: string;
    guests: (string | null)[];
  };
};
export type LocalDraft = { id: string; uid: number; text: string; file?: File; created: number; tripId?: number; mail?: ReviewedMail };
export type LocalEdit = { id: string; uid: number; value: unknown };
const key = (uid: number, kind: string, id: string) => uid + ":" + kind + ":" + id;

function transaction<T>(task: (store: IDBObjectStore) => IDBRequest<T> | undefined) {
  return new Promise<T | undefined>((resolve, reject) => {
    const open = indexedDB.open("orbit.private-input", 1);
    open.onupgradeneeded = () => { open.result.createObjectStore(STORE, { keyPath: "id" }); };
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      try {
        const tx = db.transaction(STORE, "readwrite");
        const req = task(tx.objectStore(STORE));
        tx.oncomplete = () => resolve(req?.result);
        tx.onabort = () => reject(tx.error);
      } catch (err) { reject(err); }
      finally { db.close(); }
    };
  });
}

export async function savePrivateInbox(text: string, files: File[], uid: number, tripId?: number, isCurrent?: () => boolean) {
  if (isTemporaryDevice() || (!text.trim() && !files.length)) throw new Error("Cannot store this draft");
  await transaction(store => {
    // Opening the database can stall while the owner, selected message or permission changes.
    if (isTemporaryDevice() || (isCurrent && !isCurrent())) throw new Error("Draft context changed");
    for (const file of files.length ? files : [undefined]) {
      const id = key(uid, "draft", Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-"));
      store.add({ id, uid, text, file, tripId, created: Date.now() } satisfies LocalDraft);
    }
    return undefined;
  });
}

// Only a change signal crosses tabs. No mail text, account or draft ID.
const channel = "orbit:private-inbox";
function notifyInbox() {
  window.dispatchEvent(new Event(channel));
  try {
    const changes = new BroadcastChannel(channel);
    changes.postMessage(null);
    changes.close();
  } catch { /* Also recheck on focus and immediately before use. */ }
}

export function watchInbox(refresh: () => void) {
  let changes: BroadcastChannel | undefined;
  try { changes = new BroadcastChannel(channel); changes.onmessage = refresh; } catch { /* Focus fallback. */ }
  window.addEventListener("focus", refresh);
  window.addEventListener(channel, refresh);
  return () => {
    changes?.close();
    window.removeEventListener("focus", refresh);
    window.removeEventListener(channel, refresh);
  };
}

export async function savedMail(uid: number, id: string) {
  if (isTemporaryDevice() || !id.startsWith(key(uid, "draft", "mail-"))) return;
  const row: LocalDraft | undefined = await transaction(store => store.get(id));
  if (row?.uid === uid && row.mail && !isTemporaryDevice()) return row;
}

export async function saveReviewedMail(
  uid: number, text: string, tripId: number | undefined, mail: ReviewedMail, sourceKey: string, isCurrent: () => boolean,
) {
  if (!text || !isCurrent() || isTemporaryDevice()) throw new Error("Draft context changed");
  return saveReviewedCopy({ uid, text, tripId, mail }, "mail", [uid, sourceKey, text, tripId, mail], isCurrent);
}

export function isDriveDraft(uid: number, id: string) {
  return id.startsWith(key(uid, "draft", "drive-"));
}

export async function savedDriveDraft(uid: number, id: string) {
  if (isTemporaryDevice() || !isDriveDraft(uid, id)) return;
  const row: LocalDraft | undefined = await transaction(store => store.get(id));
  if (row?.uid === uid && !row.mail && !isTemporaryDevice()) return row;
}

export async function saveReviewedFile(
  uid: number, fileId: string, area: string, text: string, file: File | undefined, isCurrent: () => boolean,
) {
  if ((!text.trim() && !file) || !isCurrent() || isTemporaryDevice()) throw new Error("Draft context changed");
  // A Drive version can change because another cell changed. Compare the
  // selected content, including PDF bytes, without retaining the Drive URL.
  const attachment = file && [file.name, file.type,
    Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", await file.arrayBuffer())))];
  const cut = area.lastIndexOf("!") + 1;
  const address = area.slice(cut).toUpperCase().split(":");
  const target = area.slice(0, cut) + (address[0] === address[1] ? address[0] : address.join(":"));
  return saveReviewedCopy({ uid, text, file }, "drive", [uid, fileId, target, text, attachment], isCurrent);
}

async function saveReviewedCopy(
  draft: Omit<LocalDraft, "id" | "created">, source: "drive" | "mail", identity: unknown[], isCurrent: () => boolean,
) {
  // The lookup and insert must share a readwrite transaction. A fresh suffix
  // prevents an old window deleting a newly saved copy after manual removal.
  const bytes = new TextEncoder().encode(JSON.stringify(identity));
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  const prefix = key(draft.uid, "draft", source + "-" + Array.from(hash, b => b.toString(16).padStart(2, "0")).join("") + "-");
  const id = prefix + Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
  const existing = await transaction(store => {
    const find = store.getKey(IDBKeyRange.bound(prefix, prefix + "\uffff"));
    find.onsuccess = () => {
      if (!isCurrent() || isTemporaryDevice()) { store.transaction.abort(); return; }
      if (find.result === undefined) store.add({ id, ...draft, created: Date.now() } satisfies LocalDraft);
    };
    return find;
  });
  if (existing === undefined) notifyInbox();
  return { id: String(existing ?? id), duplicate: existing !== undefined };
}

// Two open windows can both verify the same receipt. Keep one local note.
export async function keepBookingNote(uid: number, tripId: number, requestId: string, text: string, isCurrent: () => boolean) {
  const id = key(uid, "draft", "booking-" + requestId);
  return !!await transaction(store => {
    if (isTemporaryDevice() || !isCurrent()) return;
    return store.put({ id, uid, text, tripId, created: Date.now() } satisfies LocalDraft);
  });
}

export async function localDrafts(uid: number): Promise<LocalDraft[]> {
  if (isTemporaryDevice()) return [];
  const prefix = key(uid, "draft", "");
  const drafts = await transaction(store => store.getAll(IDBKeyRange.bound(prefix, prefix + "\uffff")));
  return (drafts as LocalDraft[] ?? []).sort((a, b) => b.created - a.created);
}

export async function removeLocalDraft(uid: number, id: string) {
  if (!id.startsWith(key(uid, "draft", ""))) return;
  await transaction(store => store.delete(id));
  notifyInbox();
}

export async function hasPrivateDrafts(uid: number) {
  if (await hasInputDrafts(uid)) return true;
  if (isTemporaryDevice() || typeof indexedDB === "undefined") return false;
  const range = IDBKeyRange.bound(uid + ":", uid + ":\uffff");
  return !!await transaction(store => store.count(range));
}

export async function clearPrivateInbox(uid?: number) {
  await Promise.all([
    clearInputDrafts(uid),
    typeof indexedDB !== "undefined" && transaction(store => uid === undefined ? store.clear() :
      store.delete(IDBKeyRange.bound(uid + ":", uid + ":\uffff"))),
  ]);
  notifyInbox();
}

export async function readEdit<T>(uid: number, target: string) {
  if (isTemporaryDevice()) return undefined;
  const item = await transaction(store => store.get(key(uid, "edit", target)));
  return item?.value as T | undefined;
}

export async function keepEdit(uid: number, target: string, value: unknown) {
  if (isTemporaryDevice()) throw new Error("Temporary device");
  const id = key(uid, "edit", target);
  if (value === null) await transaction(store => store.delete(id));
  else await transaction(store => store.put({ id, uid, value } satisfies LocalEdit));
}

export async function pendingEdits<T>(uid: number, scope: string) {
  if (isTemporaryDevice()) return [];
  const prefix = key(uid, "edit", scope + ":");
  const rows = await transaction(store => store.getAll(IDBKeyRange.bound(prefix, prefix + "\uffff")));
  return (rows ?? []).map((entry: LocalEdit) => entry.value as T);
}
