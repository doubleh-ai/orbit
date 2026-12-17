import { ApiError } from "./api";

export type UploadStatus = "queued" | "uploading" | "processing" | "done" | "failed";

export function uploadStatusLabel(
  job: { status: UploadStatus; progress: number; reason?: string },
  t: (key: string) => string,
  fallback: string,
): string {
  switch (job.status) {
    case "queued": return t("uploadQueued");
    case "uploading": return `${job.progress}%`;
    case "processing": return t("uploadProcessing");
    case "done": return t("uploadDone");
    case "failed": return t(job.reason || fallback);
  }
}

export function uploadFailureReason(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "uploadErrorSession";
    if (error.status === 403 && error.message === "temporary upload disabled") return "uploadTemporary";
    if (error.status === 403 || error.status === 404) return "uploadErrorPermission";
    if (error.status === 408 || error.status === 0) return "uploadErrorNetwork";
    if (error.status === 413) return "uploadErrorSize";
    if ([400, 415, 422].includes(error.status)) return "uploadErrorFormat";
    if (error.status === 409 && error.message === "trip sharing changed") return "tripReviewSharing";
    if (error.status === 409 && error.message === "project members changed") return "tripReviewRoster";
    if (error.status === 410 && error.message === "attachment expired") return "uploadAttachmentExpired";
    if ((error.status === 410 && error.message === "uploaded document is no longer available") ||
        (error.status === 409 && ["earlier import changed; check the current itinerary",
          "earlier upload or its links unavailable", "booking file unavailable"].includes(error.message))) return "uploadCheckTrip";
    if (error.status === 409 || error.status === 410) return "uploadErrorConflict";
    if (error.status === 429) return "uploadErrorRate";
    if (error.status >= 500) return "uploadErrorServer";
  }
  if (error instanceof TypeError || (error instanceof DOMException && ["TimeoutError", "NetworkError"].includes(error.name))) return "uploadErrorNetwork";
  return "uploadErrorUnknown";
}
