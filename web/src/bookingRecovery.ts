import { openForSession, sealForSession } from "./sessionSeal";
import { sha256 } from "./api";
import { acknowledgeInput, type SubmittedInput } from "./chatDraft";
import { isTemporaryDevice } from "./devicePrivacy";
import { currentOfflineEpoch } from "./offlineVault";
import { removeLocalDraft } from "./privateInbox";
import { rememberSave, type SaveStatus } from "./saveRecovery";
import type { BookingDraft, DocumentVisibility } from "./types";

export type BookingBatch = {
  items: Omit<BookingDraft, "engine">[];
  request_id: string;
  stage_id?: string;
  audience_version?: string;
};

export type BookingRetry = {
  batch: BookingBatch;
  source?: SubmittedInput;
  inboxId?: string;
  filename?: string;
  visibility?: DocumentVisibility;
  note?: string;
};

type Ref = { id: string; trip?: number; sealed?: string };

// The server holds any staged bytes. Keep just the approved fields and source
// versions for a user-initiated retry, bound to this session, trip and request.
// saveStamp("") (the public lookup tag) must never double as a decryption key.
export async function readBooking(ref: Ref): Promise<BookingRetry | undefined> {
  if (!ref.sealed || !ref.trip || isTemporaryDevice()) return;
  const epoch = currentOfflineEpoch();
  try {
    const input = await openForSession("booking/retry/v1/" + ref.trip + "/" + ref.id, ref.sealed) as BookingRetry | undefined;
    if (input?.batch.request_id === ref.id && epoch === currentOfflineEpoch() && !isTemporaryDevice()) return input;
  } catch { /* A lost key or a corrupt envelope still permits a read-only status check. */ }
}

export async function rememberBooking(trip: number, input: BookingRetry, original?: File) {
  if (isTemporaryDevice()) return;
  const epoch = currentOfflineEpoch();
  const { batch, source } = input;
  // A second review of the same draft may have a different stage ID or
  // differently parsed fields. Resolve its first save before starting another.
  const file = !source && original && await original.arrayBuffer().then(sha256).catch(() => undefined);
  const sealed = await sealForSession("booking/retry/v1/" + trip + "/" + batch.request_id, input).catch(() => undefined);
  if (epoch !== currentOfflineEpoch() || isTemporaryDevice()) return;
  return rememberSave("/api/trips/" + trip + "/ingest/commit-batch",
    source ?? { file, name: input.filename, items: batch.items }, batch.request_id, { trip, sealed });
}

export function matchesBooking(result: SaveStatus, trip: number, retry?: BookingRetry) {
  return result.status === "saved" && result.kind === "booking" && result.project_id === trip
    && Array.isArray(result.ids) && result.ids.every(n => Number.isSafeInteger(n) && n > 0)
    && (!!result.ids.length || !!result.document_id)
    && (!retry || (retry.batch.items.length === result.ids.length && !!retry.batch.stage_id === !!result.document_id));
}

export async function finishBookingSource(uid: number, retry: BookingRetry) {
  const epoch = currentOfflineEpoch();
  if (retry.source) await acknowledgeInput(uid, retry.source, retry.note);
  if (retry.inboxId && epoch === currentOfflineEpoch() && !isTemporaryDevice()) {
    await removeLocalDraft(uid, retry.inboxId).catch(() => undefined);
  }
}
