import { ApiError, api, saveStamp } from "./api";
import { isTemporaryDevice, SAVE_PREFIX } from "./devicePrivacy";
import { currentOfflineEpoch } from "./offlineVault";
import type { Bi } from "./types";

// Store only opaque references. A booking may carry a short-lived, session-
// sealed retry envelope. Never put original attachments or raw fields here.
const kinds = ["project", "tripItem", "tripTodo", "booking", "book", "task", "subtask", "taskComment", "taskBreakdown", "meetingLink", "block", "expense", "ledger", "refund", "settlement", "habit", "journal", "vault", "contact"] as const;
type Kind = typeof kinds[number];
type Reference = {
  id: string; at: number; session: string; signature: string; expenseSignature?: string; kind: Kind; book?: number;
  trip?: number; sealed?: string;
};
export type SaveStatus = {
  status: "saved"; title: Bi;
  ledger_id?: number; entry_id?: number; project_id?: number; domain?: string; date?: string;
} & ({ kind: "habit"; id: string } | { kind: "journal"; id: string } | { kind: "booking"; id: number; project_id: number; ids: number[]; document_id?: string; saved_at: number }
  | { kind: Exclude<Kind, "habit" | "journal" | "booking">; id: number }) | { status: "unknown" | "unavailable" | "removed" | "offline" };
export const SAVE_CHECKED = "orbit:save-checked";
const lifetime = 24 * 60 * 60 * 1000;

function references(session: string): Reference[] {
  if (!session || isTemporaryDevice()) return [];
  const refs: Reference[] = [];
  try {
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(SAVE_PREFIX)) continue;
      const raw = localStorage.getItem(key);
      if (!raw) continue;
      let ref: Reference;
      try { ref = JSON.parse(raw); } catch { localStorage.removeItem(key); continue; }
      if (!ref || !/^[0-9a-f-]{36}$/.test(ref.id) || key !== SAVE_PREFIX + ref.id ||
          !Number.isFinite(ref.at) || Math.abs(Date.now() - ref.at) >= lifetime ||
          !kinds.includes(ref.kind) ||
          (ref.kind === "booking" ? !Number.isSafeInteger(ref.trip) || !ref.trip || ref.trip < 1 || ref.book !== undefined : ref.trip !== undefined) ||
          (ref.book !== undefined && !Number.isSafeInteger(ref.book))) {
        localStorage.removeItem(key);
        continue;
      }
      if (ref.session === session) refs.push(ref);
    }
  } catch { /* Private browsing may disallow access. */ }
  return refs.sort((a, b) => b.at - a.at);
}

export async function interruptedSaves() {
  return references(await saveStamp(""));
}

// A verified receipt may remain visible until the user dismisses it.
// Don't restore an already delivered local note on the next page load.
export function retireBookingPayload(ref: Reference) {
  try {
    const key = SAVE_PREFIX + ref.id;
    const latest: Reference | null = JSON.parse(localStorage.getItem(key) || "null");
    if (latest?.kind === "booking" && latest.session === ref.session && latest.sealed && latest.sealed === ref.sealed) {
      delete latest.sealed;
      localStorage.setItem(key, JSON.stringify(latest));
    }
  } catch { /* The local note is also keyed by the request ID. */ }
}

export function forgetSave(id: string) {
  try { localStorage.removeItem(SAVE_PREFIX + id); } catch { /* Storage is optional. */ }
  window.dispatchEvent(new CustomEvent(SAVE_CHECKED, { detail: id }));
}

export async function checkSave(ref: Pick<Reference, "id" | "book" | "trip">): Promise<SaveStatus> {
  if (!navigator.onLine) return { status: "offline" };
  try {
    return await api<SaveStatus>("/api/creation-receipts/status", "POST",
      { request_id: ref.id, ledger_id: ref.book, trip_id: ref.trip });
  } catch (error) {
    if (error instanceof ApiError && [403, 404].includes(error.status)) return { status: "unavailable" };
    return { status: "offline" };
  }
}

// The signature is session-bound and stable across form and command field
// order. Arrays stay ordered, just like the authoritative server digest.
function stableFields(_key: string, value: unknown) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return value;
  return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
}

export async function rememberSave(path: string, payload: object, id: string, booking?: { trip: number; sealed?: string }) {
  const epoch = currentOfflineEpoch();
  // Membership is a write precondition. The same interrupted expense can be
  // retried from a newer client or after someone else joined the ledger.
  const fields = "participant_ids" in payload
    ? Object.fromEntries(Object.entries(payload).filter(([key]) => key !== "participant_ids")) : null;
  const [session, signature, expenseSignature] = await Promise.all([
    saveStamp(""), saveStamp(JSON.stringify([path, payload], stableFields)),
    fields ? saveStamp(JSON.stringify([path, fields], stableFields)) : undefined,
  ]);
  if (!session || !signature || epoch !== currentOfflineEpoch() || isTemporaryDevice()) return;
  const saved = references(session);
  const prior = saved.find(r => r.signature === signature) ?? (expenseSignature
    ? saved.find(r => r.kind === "ledger" && (r.expenseSignature ?? r.signature) === expenseSignature)
    : undefined);
  if (prior) return { id: prior.id, retry: true, prior, changedRoster: prior.signature !== signature };
  const book = path.match(/^\/api\/ledgers\/(\d+)\/entries$/);
  const kind: Kind = booking ? "booking" : book ? ("entry_type" in payload && payload.entry_type === "settlement" ? "settlement" : "ledger")
    : path === "/api/projects" ? "project" : path === "/api/ledgers" ? "book" : (path === "/api/tasks" || path === "/api/pwa/quick-ingest") ? "task" : (path === "/api/schedule/blocks" || path === "/api/schedule/timebox") ? "block"
    : path === "/api/schedule/booking-links" ? "meetingLink"
    : path.endsWith("/comments") ? "taskComment" : path.endsWith("/subtasks") ? "subtask"
    : path.endsWith("/ai-subtasks") ? "taskBreakdown"
    : path === "/api/journal" ? "journal" : path === "/api/habits" ? "habit"
    : path === "/api/life/vault" ? "vault" : path === "/api/connections/contacts" ? "contact"
    : path.endsWith("/items") ? "tripItem" : path.endsWith("/todos") ? "tripTodo"
    : path.endsWith("/refund") ? "refund" : "expense";
  const ref: Reference = { id, at: Date.now(), session, signature, expenseSignature, kind, book: book ? Number(book[1]) : undefined, ...booking };
  try {
    localStorage.setItem(SAVE_PREFIX + id, JSON.stringify(ref));
    for (const old of saved.slice(31)) localStorage.removeItem(SAVE_PREFIX + old.id);
  } catch {
    if (booking?.sealed) {
      // Even at storage quota a receipt lookup may fit.
      try { localStorage.setItem(SAVE_PREFIX + id, JSON.stringify({ ...ref, sealed: undefined })); } catch { /* In-memory only. */ }
    }
  }
  return { id, retry: false };
}
