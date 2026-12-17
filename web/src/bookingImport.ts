import { api, matchVaultUpload, newUploadId, uploadFile } from "./api";
import { cacheBlobDirect, currentOfflineEpoch } from "./offlineVault";
import { isTripPdf } from "./tripVaultUpload";
import type { DocumentVisibility, TripDocument } from "./types";

export function bookingFile(file: File) {
  return { file, epoch: currentOfflineEpoch(), id: newUploadId() };
}

export type BookingFile = ReturnType<typeof bookingFile>;

export async function stageBookingFile(upload: BookingFile, uid: number, tripId: number,
  visibility: DocumentVisibility, onProgress: (n: number) => void, signal?: AbortSignal, onRetry?: () => void) {
  const { file, id, epoch } = upload;
  const { stage_id } = await uploadFile<{ stage_id: string }>(
    "/api/trips/" + tripId + "/ingest/stage", file, {
      filename: file.name, mime_type: isTripPdf(file) ? "application/pdf" : file.type, visibility,
    }, id, onProgress, String(uid), epoch, signal, onRetry);
  return { tripId, epoch, id: stage_id };
}

export type BookingStage = Awaited<ReturnType<typeof stageBookingFile>>;

export function discardBookingStage(stage?: BookingStage) {
  if (!stage || stage.epoch !== currentOfflineEpoch()) return;
  // If the tab disappeared or connectivity dropped, the server expires unused stages.
  void api(`/api/trips/${stage.tripId}/ingest/stage/${stage.id}`, "DELETE").catch(() => undefined);
}

// The exact field order also identifies interrupted uploads from older tabs.
function documentMetadata(file: File, visibility: DocumentVisibility, autoExtract: boolean,
  traveler?: string, members?: string, audience?: string) {
  return {
    filename: file.name, mime_type: isTripPdf(file) ? "application/pdf" : file.type,
    auto_parse: autoExtract, auto_commit: autoExtract, transit_traveler: traveler, visibility,
    members_version: members, vault_scope: audience,
  };
}

export function pendingDocument(file: File, uid: number, tripId: number, traveler?: string,
  members?: string, audience?: Record<DocumentVisibility, string>) {
  // File visibility and itinerary extraction can differ for the same original.
  const choices = (["private", "shared"] as const).flatMap(visibility => [
    documentMetadata(file, visibility, false, undefined,
      visibility === "shared" ? members : undefined, visibility === "shared" ? audience?.shared : undefined),
    documentMetadata(file, visibility, true, traveler, members, audience?.[visibility]),
  ]);
  return matchVaultUpload(String(uid), `/api/trips/${tripId}/documents`, file, choices);
}

export async function uploadTripDocument(upload: BookingFile, uid: number, tripId: number,
  visibility: DocumentVisibility, onProgress: (n: number) => void, autoExtract = false, transitTraveler?: string, membersVersion?: string,
  signal?: AbortSignal, onRetry?: () => void, vaultScope?: string) {
  const { file, id, epoch } = upload;
  const metadata = documentMetadata(file, visibility, autoExtract, transitTraveler, membersVersion, vaultScope);
  const { document } = await uploadFile<{ document: TripDocument }>(
    "/api/trips/" + tripId + "/documents", file, metadata, id, onProgress, String(uid), epoch, signal, onRetry);
  void cacheBlobDirect(document.file_url, file, metadata.mime_type, epoch).catch(() => undefined);
  return document;
}

// Hand a pasted order or a browser File to the same review dialog, even across navigation.
// Nothing about the original or the text is persisted in URL/history/local storage.
type Transfer = {
  draftId?: string;
  source?: import("./chatDraft").SubmittedInput;
  uid: number;
  tripId: number;
  upload: BookingFile | null;
  text: string;
  visibility: DocumentVisibility | null;
  onConfirmed?: (fileOnly: boolean, reviewText: string) => void;
};
let incoming: (Transfer & { epoch: BookingFile["epoch"] }) | null = null;
export function prepareBookingReview(transfer: Transfer) {
  const review = { ...transfer, epoch: transfer.upload?.epoch ?? currentOfflineEpoch() };
  incoming = review;
  window.setTimeout(() => { if (incoming === review) incoming = null; }, 60000);
  window.dispatchEvent(new Event("orbit:booking-review"));
}

export function takeBookingReview(uid: number) {
  const transfer = incoming;
  incoming = null;
  return transfer?.uid === uid && transfer.epoch === currentOfflineEpoch() ? transfer : null;
}
