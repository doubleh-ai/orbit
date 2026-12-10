import { ApiError } from "./api";

export interface TripVaultUploadFailure { name: string; reason: string }

export function tripVaultFileFailure(file: File): TripVaultUploadFailure | null {
  const isPdf = file.type === "application/pdf" || /\.pdf$/i.test(file.name);
  if (!file.size) return { name: file.name, reason: "tripVaultErrorEmpty" };
  if (file.size > (isPdf ? 15 : 8) * 1024 * 1024) {
    return { name: file.name, reason: isPdf ? "tripVaultErrorPdfSize" : "tripVaultErrorImageSize" };
  }
  return null;
}

export function tripVaultRequestFailure(file: File, error: unknown): TripVaultUploadFailure {
  let reason = "tripVaultErrorRetry";
  if (error instanceof ApiError) {
    if (error.status === 413) reason = "tripVaultErrorRequestSize";
    else if (error.status === 422 || error.status === 400) reason = "tripVaultErrorValidation";
    else if (error.status === 401 || error.status === 403) reason = "tripVaultErrorPermission";
  } else if (error instanceof TypeError) reason = "tripVaultErrorNetwork";
  return { name: file.name, reason };
}
