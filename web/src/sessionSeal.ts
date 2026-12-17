import { saveStamp } from "./api";

// Derive independent keys per operation. Never use the public session lookup
// tag as the key, and keep the existing booking format readable.
async function recoveryKey(scope: string) {
  const stamp = await saveStamp(scope);
  if (!stamp) return;
  const raw = Uint8Array.from(stamp.match(/../g)!, s => parseInt(s, 16));
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}

export async function sealForSession(scope: string, input: unknown) {
  const key = await recoveryKey(scope);
  if (!key) return;
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const data = new TextEncoder().encode(JSON.stringify(input));
  const ciphertext = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, data);
  const bytes = new Uint8Array(iv.length + ciphertext.byteLength);
  bytes.set(iv);
  bytes.set(new Uint8Array(ciphertext), iv.length);
  // Chunk conversion so 24 long itinerary items cannot exhaust the call stack.
  let binary = "";
  for (let i = 0; i < bytes.length; i += 8192) binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
  return btoa(binary);
}

export async function openForSession(scope: string, sealed: string): Promise<unknown> {
  const key = await recoveryKey(scope);
  if (!key) return;
  const bytes = Uint8Array.from(atob(sealed), c => c.charCodeAt(0));
  const raw = await crypto.subtle.decrypt({ name: "AES-GCM", iv: bytes.subarray(0, 12) }, key, bytes.subarray(12));
  return JSON.parse(new TextDecoder().decode(raw));
}
