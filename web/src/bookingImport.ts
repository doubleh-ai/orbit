import { newUploadId, uploadFile } from "./api";
import { cacheBlobDirect, currentOfflineEpoch } from "./offlineVault";
import { isTripPdf } from "./tripVaultUpload";
import type { DocumentVisibility, TripDocument } from "./types";

export function bookingFile(file: File) {
  return { file, epoch: currentOfflineEpoch(), id: newUploadId() };
}

export type BookingFile = ReturnType<typeof bookingFile>;
export async function uploadTripDocument(upload: BookingFile, uid: number, tripId: number,
  visibility: DocumentVisibility, onProgress: (n: number) => void, autoExtract = false, transitTraveler?: string) {
  const { file, id, epoch } = upload;
  const mime = isTripPdf(file) ? "application/pdf" : file.type;
  const { document } = await uploadFile<{ document: TripDocument }>(
    "/api/trips/" + tripId + "/documents", file, {
      filename: file.name, mime_type: mime, auto_parse: autoExtract, auto_commit: autoExtract, transit_traveler: transitTraveler, visibility,
    }, id, onProgress, String(uid), epoch);
  void cacheBlobDirect(document.file_url, file, mime, epoch).catch(() => undefined);
  return document;
}

// Hand the browser File directly to the same review dialog even if Trips mounts after navigation.
// Nothing about the original or the text is persisted in URL/history/local storage.
type Transfer = { draftId?: string; uid: number; tripId: number; upload: BookingFile; text: string; visibility: DocumentVisibility };
let incoming: Transfer | null = null;
export function prepareBookingReview(transfer: Transfer) {
  incoming = transfer;
  window.setTimeout(() => { if (incoming === transfer) incoming = null; }, 60000);
  window.dispatchEvent(new Event("orbit:booking-review"));
}

export function takeBookingReview(uid: number) {
  const transfer = incoming;
  incoming = null;
  return transfer?.uid === uid && transfer.upload.epoch === currentOfflineEpoch() ? transfer : null;
}
