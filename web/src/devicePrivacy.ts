// This is a device preference, not part of a user's synced profile.
const key = "orbit.device.no-cache";
let volatile = false;
export function isTemporaryDevice() {
  try { return localStorage.getItem(key) === "1"; } catch { return volatile; }
}
export function setTemporaryDevice(on: boolean) {
  volatile = on;
  void syncDevicePrivacy(on);
  try { localStorage.setItem(key,on ? "1" : "0"); } catch { /* In-memory only. */ }
}
// A download link or image cannot carry a custom header. The service worker
// reads only this anonymous device flag so those requests also bypass storage.
export async function syncDevicePrivacy(on = isTemporaryDevice()) {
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
