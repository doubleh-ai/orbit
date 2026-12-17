import { api, ApiError } from "./api";
import { rememberSave, forgetSave, checkSave } from "./saveRecovery";
import { requestId } from "./ledgerFields";
import { currentOfflineEpoch } from "./offlineVault";
import type { ScheduleSlot, TaskComment, TaskSubtask } from "./types";

type Timebox = ScheduleSlot & { id: number; reused: boolean };
type Breakdown = { id: number; subtasks: TaskSubtask[]; source: "live" | "local" };
type MeetingLink = { id: number; path: string; token: string; target_date: string };
type Created = { id: number | string };
type Attempt = { id: string; pending?: Promise<Created & { requestId: string }> };

export class CreationError extends Error {
  constructor(readonly key: "creationUnconfirmed" | "creationMoved") { super(key); }
}

// Only a successful write or a matching read-only receipt can clear an ambiguous
// attempt. Never POST a second mutation automatically, even on a lost connection.
export async function writeWithReceipt(path: string, payload: object, id: string,
  resume?: (prior: string) => Promise<boolean>, uid?: number, retryInMemory = false): Promise<Created> {
  const epoch = currentOfflineEpoch();
  const pending = await rememberSave(path, payload, id);
  // A matching interrupted request may already have a different identifier.
  // Checkpoint the actual receipt key before the write can leave this tab.
  if (resume && pending?.retry && pending.id !== id && !await resume(pending.id))
    throw new CreationError("creationUnconfirmed");
  if (epoch !== currentOfflineEpoch()) throw new ApiError(409, "session changed");
  try {
    if (pending?.changedRoster && pending.prior) {
      const receipt = await checkSave(pending.prior);
      if (epoch !== currentOfflineEpoch()) throw new ApiError(409, "session changed");
      if (receipt.status === "saved" && receipt.kind === "ledger" && receipt.ledger_id === pending.prior.book) {
        forgetSave(pending.id);
        return { id: receipt.id };
      }
      if (receipt.status === "removed") throw new CreationError("creationMoved");
      if (receipt.status !== "unknown") throw new CreationError("creationUnconfirmed");
    }
    const result = await submitAndCheck(path, { ...payload, request_id: pending?.id ?? id }, epoch, uid, retryInMemory || pending?.retry);
    if (pending) forgetSave(pending.id);
    return result;
  } catch (error) {
    if (pending && ((error instanceof ApiError && !pending.retry) ||
        (error instanceof CreationError && error.key === "creationMoved"))) forgetSave(pending.id);
    throw error;
  }
}

function matchesChild(row: unknown, task: string, uid: number | undefined, comment: boolean) {
  if (!row || typeof row !== "object" || !uid) return false;
  const child = row as Partial<TaskComment & TaskSubtask>;
  return child.task_id === task && child.user_id === String(uid) &&
    typeof child.id === "string" && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(child.id) &&
    (comment ? typeof child.body === "string" && typeof child.author_name === "string" :
      typeof child.title === "string" && typeof child.done === "boolean");
}

async function submitAndCheck(path: string, body: { request_id: string }, epoch: string,
  uid?: number, retry?: boolean): Promise<Created> {
  const detail = path.match(/^\/api\/tasks\/(\d+)\/(subtasks|comments|ai-subtasks)$/);
  const lookup = async (url: string) => {
    const result = await api<Created | null>(url, "POST", body);
    // Only a literal null from the receipt endpoint confirms there is no record.
    // A malformed (or wrong-account) result must not authorize another write.
    if (result === null) return null;
    if (!result) return undefined;
    if (path === "/api/journal" || path === "/api/habits")
      return typeof result.id === "string" && /^[a-f0-9]{32}$/.test(result.id) ? result : undefined;
    if (detail && detail[2] !== "ai-subtasks")
      return matchesChild(result, detail[1], uid, detail[2] === "comments") ? result : undefined;
    if (!Number.isSafeInteger(result.id) || typeof result.id !== "number" || result.id <= 0) return undefined;
    if (detail) {
      const batch = result as Breakdown;
      if (batch.id !== Number(detail[1]) || !["live", "local"].includes(batch.source) ||
          !Array.isArray(batch.subtasks) || !batch.subtasks.every(item => matchesChild(item, detail[1], uid, false))) return undefined;
    } else if (path === "/api/schedule/timebox") {
      const slot = result as Timebox;
      const time = /^([01]\d|2[0-3]):[0-5]\d$/;
      if (!/^\d{4}-\d\d-\d\d$/.test(slot.date) || !time.test(slot.start) || !time.test(slot.end) ||
          slot.start >= slot.end || typeof slot.reused !== "boolean") return undefined;
    } else if (path === "/api/schedule/booking-links") {
      const link = result as MeetingLink;
      if (!/^[\w-]{16}$/.test(link.token) || link.path !== "/?meet=" + link.token) return undefined;
    }
    return result;
  };
  function check(error: unknown, reading = false) {
    if (error instanceof ApiError) {
      if (error.status === 409 && error.message === "record moved or removed") throw new CreationError("creationMoved");
      // A refused receipt lookup says nothing about the original write.
      if (!reading && error.status >= 400 && error.status < 500 && error.status !== 408) throw error;
    }
  }
  // When both the write and its receipt went missing, retry the read first.
  // Only an explicit retry with a confirmed absent receipt may submit again.
  if (retry && (detail || path === "/api/schedule/timebox" || path === "/api/schedule/booking-links")) {
    try {
      const saved = await lookup(path + "/receipt");
      if (saved) return saved;
      if (saved !== null) throw new CreationError("creationUnconfirmed");
    } catch (error) {
      check(error, true);
      throw new CreationError("creationUnconfirmed");
    }
    if (epoch !== currentOfflineEpoch()) throw new ApiError(409, "session changed");
  }
  try {
    const saved = await lookup(path);
    if (saved) return saved;
  } catch (error) { check(error); }
  if (epoch === currentOfflineEpoch() && navigator.onLine) {
    try {
      if (path === "/api/pwa/quick-ingest") {
        const result = await checkSave({ id: body.request_id });
        if (result.status === "removed") throw new ApiError(409, "record moved or removed");
        if (result.status === "saved" && result.kind === "task" && Number.isSafeInteger(result.id) && result.id > 0)
          return { id: result.id };
      } else {
        const saved = await lookup(path + "/receipt");
        if (saved) return saved;
      }
    } catch (error) { check(error, true); }
  }
  throw new CreationError("creationUnconfirmed");
}

// Submitted contents stay in memory. Both the command bar and the
// regular form may be used to retry. Field order must not turn it into a new job.
export class CreationAttempts {
  constructor(private readonly uid?: number) {}
  private attempts = new Map<string, Attempt>();

  private key(path: string, payload: object) {
    const fields = Object.entries(payload).filter(([, v]) => v !== undefined).sort(([a], [b]) => a.localeCompare(b));
    return JSON.stringify([path, fields]);
  }

  unresolvedId(path: string, payload: object) {
    return this.attempts.get(this.key(path, payload))?.id;
  }

  submit(path: `/api/tasks/${number}/comments`, payload: object): Promise<TaskComment & { requestId: string }>;
  submit(path: `/api/tasks/${number}/subtasks`, payload: object): Promise<TaskSubtask & { requestId: string }>;
  submit(path: `/api/tasks/${number}/ai-subtasks`, payload: object): Promise<Breakdown & { requestId: string }>;
  submit(path: "/api/schedule/timebox", payload: object): Promise<Timebox & { requestId: string }>;
  submit(path: "/api/schedule/booking-links", payload: object): Promise<MeetingLink & { requestId: string }>;
  submit(path: "/api/habits" | "/api/journal", payload: object): Promise<{ id: string; requestId: string }>;
  submit(path: string, payload: object): Promise<{ id: number; requestId: string }>;
  submit(path: string, payload: object) {
    const key = this.key(path, payload);
    const saved = this.attempts.get(key);
    if (saved?.pending) return saved.pending;
    const attempt: Attempt = saved ?? { id: requestId() };
    this.attempts.set(key, attempt);
    // Another tab can dismiss the shared reference while this tab is offline.
    // Hold the actual restored key in memory even if the next lookup fails.
    attempt.pending = writeWithReceipt(path, payload, attempt.id, async prior => {
      attempt.id = prior;
      return true;
    }, this.uid, !!saved).then(result => {
      this.attempts.delete(key);
      return { ...result, requestId: attempt.id };
    }, error => {
      // The exact request stays retryable. A definite initial refusal did not write anything.
      if ((error instanceof ApiError && !saved) || (error instanceof CreationError && error.key === "creationMoved")) {
        this.attempts.delete(key);
      }
      attempt.pending = undefined;
      throw error;
    });
    return attempt.pending;
  }
}
