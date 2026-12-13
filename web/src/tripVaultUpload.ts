import { uploadFailureReason } from "./uploadUi";

export interface TripVaultUploadFailure { name: string; reason: string }

export function tripVaultFileFailure(file: File): TripVaultUploadFailure | null {
  const isPdf = isTripPdf(file);
  if (!isPdf && !/^image\/(png|jpe?g|webp)$/i.test(file.type) &&
    !((!file.type || file.type === "application/octet-stream") && /\.(png|jpe?g|webp)$/i.test(file.name))) {
    return { name: file.name, reason: "chatFileFormat" };
  }
  if (!file.size) return { name: file.name, reason: "tripVaultErrorEmpty" };
  if (file.size > (isPdf ? 15 : 8) * 1024 * 1024) {
    return { name: file.name, reason: isPdf ? "tripVaultErrorPdfSize" : "tripVaultErrorImageSize" };
  }
  return null;
}

export function tripVaultRequestFailure(file: File, error: unknown): TripVaultUploadFailure {
  return { name: file.name, reason: uploadFailureReason(error) };
}

export function isTripPdf(file: File) {
  return file.type === "application/pdf" || /\.pdf$/i.test(file.name);
}

export const TRIP_FILE_ACCEPT = "image/png,image/jpeg,image/webp,application/pdf,.pdf";
