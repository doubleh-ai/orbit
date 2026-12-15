// Imported items (including Gmail) and older manually saved drafts have their
// own records. Unsent chat drafts stay in the per-conversation store.
import { clearInputDrafts } from "./chatDraft";
import { isTemporaryDevice } from "./devicePrivacy";

const BACKUP_FORMAT = "orbit-private-draft-v1";
const MAX_BACKUP_BYTES = 25 * 1024 * 1024;

export async function downloadDraftBackup(text: string, files: File[], isCurrent: () => boolean) {
  if (isTemporaryDevice() || !isCurrent()) return false;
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
  if (!parsed || parsed.format !== BACKUP_FORMAT || typeof parsed.text !== "string" || parsed.text.length > 64_000
      || !Array.isArray(parsed.files) || parsed.files.length > 3 || (!parsed.text.trim() && !parsed.files.length)) {
    throw new Error("Invalid draft backup");
  }
  const files = parsed.files.map((entry: { name: string; type: string; data: string }) => {
    if (!entry || typeof entry.name !== "string" || !entry.name || typeof entry.type !== "string"
        || (entry.type && !/^(image\/[a-z0-9.+-]+|application\/pdf)$/i.test(entry.type))
        || typeof entry.data !== "string") throw new Error("Invalid draft attachment");
    const bytes = Uint8Array.from(atob(entry.data), (char) => char.charCodeAt(0));
    return new File([bytes], entry.name, { type: entry.type });
  });
  return { text: parsed.text, files };
}

const STORE = "inbox";
export type LocalDraft = { id: string; uid: number; text: string; file?: File; created: number; tripId?: number };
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

export async function savePrivateInbox(text: string, files: File[], uid: number, tripId?: number) {
  if (isTemporaryDevice() || (!text.trim() && !files.length)) throw new Error("Cannot store this draft");
  await transaction(store => {
    for (const file of files.length ? files : [undefined]) {
      const id = key(uid, "draft", Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-"));
      store.add({ id, uid, text, file, tripId, created: Date.now() } satisfies LocalDraft);
    }
    return undefined;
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
}

export async function clearPrivateInbox(uid?: number) {
  await Promise.all([
    clearInputDrafts(uid),
    typeof indexedDB !== "undefined" && transaction(store => uid === undefined ? store.clear() :
      store.delete(IDBKeyRange.bound(uid + ":", uid + ":\uffff"))),
  ]);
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
