export const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];

// Leave compatible inputs untouched. Callers still validate the resulting format and size.
export async function normalizeImage(file: File, maxBytes: number): Promise<File> {
  if (IMAGE_TYPES.includes(file.type) && file.size > 0 && file.size <= maxBytes) {
    return file;
  }
  const looksImage = file.type.startsWith("image/") || /\.(heic|heif|jpg|jpeg|png|webp|gif|bmp)$/i.test(file.name);
  if (!looksImage || typeof document === "undefined") return file;
  const objUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("decode"));
      el.src = objUrl;
    });
    const maxSide = 2048;
    const w0 = img.naturalWidth || 1;
    const h0 = img.naturalHeight || 1;
    const scale = Math.min(1, maxSide / Math.max(w0, h0));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(w0 * scale));
    canvas.height = Math.max(1, Math.round(h0 * scale));
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.86));
    if (!blob || blob.size === 0) return file;
    const baseName = (file.name || "photo").replace(/\.[^.]+$/, "");
    return new File([blob], `${baseName}.jpg`, { type: "image/jpeg" });
  } catch {
    return file;
  } finally {
    URL.revokeObjectURL(objUrl);
  }
}
