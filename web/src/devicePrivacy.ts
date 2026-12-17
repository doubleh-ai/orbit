// This is a device preference, not part of a user's synced profile.
const key = "orbit.device.no-cache";
// A quota-limited browser may allow reads but reject the preference write.
// Never lose an explicit shared-device selection in the current page.
let temporaryInMemory = false;
export const SAVE_PREFIX = "orbit.save.pending.";
export const LEDGER_TAB = "orbit.ledger.tab.";
export function clearLedgerTabs(keep: ReadonlySet<number> = new Set()) {
  try {
    for (const k of Object.keys(sessionStorage)) {
      if (k.startsWith(LEDGER_TAB) && !keep.has(Number(k.slice(LEDGER_TAB.length)))) sessionStorage.removeItem(k);
    }
  } catch { /* Optional tab storage. */ }
}
export const GOOGLE_RECEIPT = "orbit.google.pending.";
export function clearSaveReferences() {
  clearLedgerTabs();
  try {
    for (const k of Object.keys(sessionStorage)) if (k.startsWith(GOOGLE_RECEIPT)) sessionStorage.removeItem(k);
  } catch { /* No tab storage. */ }
  try {
    for (const k of Object.keys(localStorage)) if (k.startsWith(SAVE_PREFIX)) localStorage.removeItem(k);
  } catch { /* Device storage may be disabled. */ }
}
export function isTemporaryDevice() {
  if (temporaryInMemory) return true;
  try { return localStorage.getItem(key) === "1"; } catch { return false; }
}
// A second sign-in tab can change this device flag without switching accounts.
const DEVICE_CHANGED = "orbit:device-privacy";
export function subscribeDevicePrivacy(refresh: () => void) {
  const storage = (event: StorageEvent) => {
    if (event.key === key || event.key === null) refresh();
  };
  window.addEventListener("storage", storage);
  window.addEventListener("pageshow", refresh);
  window.addEventListener(DEVICE_CHANGED, refresh);
  return () => {
    window.removeEventListener("storage", storage);
    window.removeEventListener("pageshow", refresh);
    window.removeEventListener(DEVICE_CHANGED, refresh);
  };
}
export function setTemporaryDevice(on: boolean) {
  if (on) clearSaveReferences();
  try {
    localStorage.setItem(key, on ? "1" : "0");
    temporaryInMemory = false;
  } catch { temporaryInMemory = on; }
  void syncDevicePrivacy();
  window.dispatchEvent(new Event(DEVICE_CHANGED));
}
// A download link or image cannot carry a custom header. The service worker
// reads only this anonymous device flag so those requests also bypass storage.
export async function syncDevicePrivacy(on = isTemporaryDevice()) {
  if (on) {
    // Hide alerts already on screen while switching to a shared device.
    try { navigator.serviceWorker?.controller?.postMessage({ type: "ORBIT_HIDE_NOTICES" }); }
    catch { /* The registration can be unavailable in private browsing. */ }
  }
  try {
    const prefs = await caches.open("orbit-device-v1");
    const path = "/__orbit_temporary__";
    if (on) await prefs.put(path, new Response("1"));
    else await prefs.delete(path);
  } catch { /* Private browsing can disable Cache Storage. */ }
}
export function temporaryHeaders(): Record<string,string> {
  return isTemporaryDevice() ? { "X-Orbit-Temporary": "1" } : {};
}
