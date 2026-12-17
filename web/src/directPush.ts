import { api, ApiError } from "./api";
import { isTemporaryDevice } from "./devicePrivacy";
import { currentOfflineEpoch } from "./offlineVault";
import type { NotifLog } from "./types";

// Only advance the matching delivery. Different devices can share labels and timestamps.
export function livePushStatus(status: string, id: number | null | undefined, logs: NotifLog[]) {
  if (!id || !["delivered_direct", "delivered_webpush", "accepted", "delivery_unknown", "device_fetched"].includes(status)) return status;
  const latest = logs.find(log => log.id === id && log.provider === "PWA Push")?.status;
  return latest && ["device_fetched", "browser_accepted", "browser_rejected"].includes(latest) ? latest : status;
}

export const DIRECT_PUSH_KEY = "orbit.direct_push_id";

export type PlatformKind = "ios" | "android" | "desktop";
export type FormFactorKind = "phone" | "fold" | "desktop";

export interface DeviceProfile {
  platform: PlatformKind;
  form: FormFactorKind;
  isIOS: boolean;
  isAndroid: boolean;
  isOppo: boolean;
  isStandalone: boolean;
  deviceLabel: string;
}

export function computeFormFactor(w: number): FormFactorKind {
  if (w >= 1081) return "desktop";
  if (w >= 640) return "fold";
  return "phone";
}

export function detectDeviceProfile(): DeviceProfile {
  const ua = typeof navigator !== "undefined" ? navigator.userAgent || "" : "";
  const isIOS =
    /iPad|iPhone|iPod/i.test(ua) ||
    (typeof navigator !== "undefined" && navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isAndroid = !isIOS && /Android/i.test(ua);
  const isOppo =
    isAndroid && /(OPPO|ColorOS|HeyTap|OnePlus|CPH\d{4}|PJ[A-Z]\d{3}|PG[A-Z]\d{3}|PK[A-Z]\d{3}|PH[A-Z]\d{3})/i.test(ua);
  const platform: PlatformKind = isIOS ? "ios" : isAndroid ? "android" : "desktop";
  const form = computeFormFactor(typeof window !== "undefined" ? window.innerWidth : 1280);
  const isStandalone =
    typeof window !== "undefined" &&
    (window.matchMedia("(display-mode: standalone)").matches ||
      Boolean((navigator as Navigator & { standalone?: boolean }).standalone));
  const deviceLabel = isIOS
    ? "iPhone / iPad"
    : isOppo
      ? "Android · OPPO"
      : isAndroid
        ? "Android"
        : /Mac/i.test(ua)
          ? "Mac"
          : "Desktop";
  return { platform, form, isIOS, isAndroid, isOppo, isStandalone, deviceLabel };
}

const subscriptionKey = "orbit.push.subscription";
const windowNotices = new Set<Notification>();
let activeOwner = 0;
let activeEpoch = "";
let deviceTurn = 0;

export function setPushOwner(id: number): void {
  if (id) deviceTurn++;
  interrupted = undefined;
  activeOwner = id;
  activeEpoch = currentOfflineEpoch();
  for (const n of windowNotices) n.close();
  windowNotices.clear();
}

export function canUsePush(epoch: string): boolean {
  return !!activeOwner && epoch === activeEpoch && currentOfflineEpoch() === epoch && !isTemporaryDevice();
}

function localSubscription(): { owner: number; id: number } | null {
  try { return JSON.parse(localStorage.getItem(subscriptionKey) || "null"); }
  catch { return null; }
}

export function rememberPushSubscription(id: number, epoch: string): void {
  if (!canUsePush(epoch)) return;
  if (id !== localSubscriptionId()) deviceTurn++;
  try { localStorage.setItem(subscriptionKey, JSON.stringify({ owner: activeOwner, id })); }
  catch { /* No persistent device storage. Delivery still requires a live session. */ }
}

export function localSubscriptionId(): number | undefined {
  const sub = localSubscription();
  return sub && sub.owner === activeOwner ? sub.id : undefined;
}

export function pushLogoutHeaders(): Record<string, string> {
  const id = localSubscriptionId();
  return id ? { "X-Orbit-Push-Subscription": String(id) } : {};
}

export async function forgetPushDevice(removedId?: number): Promise<void> {
  const saved = localSubscription();
  const owner = activeOwner;
  const id = removedId ?? saved?.id;
  // A delayed DELETE must never retire a replacement account or device.
  if (!owner || currentOfflineEpoch() !== activeEpoch || (saved && (saved.owner !== owner || saved.id !== id))) return;
  const turn = ++deviceTurn;
  const unchanged = () => turn === deviceTurn && !localSubscription() && (!activeOwner || currentOfflineEpoch() === activeEpoch);
  const retire = (worker?: ServiceWorker | null) => {
    if (!id || !worker) return;
    try {
      worker.postMessage({ type: "ORBIT_RETIRE_PUSH", owner, subscription: id });
      return worker;
    } catch { /* Try the active registration if this controller is retiring. */ }
  };
  clearDirectClientId();
  try { localStorage.removeItem(subscriptionKey); } catch { /* storage unavailable */ }
  for (const n of windowNotices) n.close();
  windowNotices.clear();
  try {
    const notified = retire(navigator.serviceWorker?.controller);
    const reg = await navigator.serviceWorker?.getRegistration();
    if (!reg || !unchanged()) return;
    if (reg.active !== notified) retire(reg.active);
    const entries = await reg.getNotifications?.();
    if (!unchanged()) return;
    entries?.forEach((item) => item.close());
    if (!saved) return;
    const sub = await reg.pushManager?.getSubscription();
    if (sub && unchanged()) await sub.unsubscribe();
  } catch { /* Server revocation is authoritative even if offline or unsupported. */ }
}

export function getSavedDirectClientId(): string {
  const sub = localSubscription();
  if (sub && sub.owner !== activeOwner) return "";
  try {
    return localStorage.getItem(DIRECT_PUSH_KEY) || "";
  } catch {
    return "";
  }
}

export function getOrCreateDirectClientId(): string {
  const existing = getSavedDirectClientId();
  if (existing.length >= 8) return existing;
  const bytes = new Uint8Array(12);
  if (typeof crypto !== "undefined" && crypto.getRandomValues) {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  }
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  const cid = `dp_${hex}`;
  try {
    localStorage.setItem(DIRECT_PUSH_KEY, cid);
  } catch {
    /* ignore storage quota */
  }
  return cid;
}

export function clearDirectClientId(): void {
  try {
    localStorage.removeItem(DIRECT_PUSH_KEY);
  } catch {
    /* ignore */
  }
}

/** A previous version allocated a Direct id even on Web Push-only devices.
 * Retire it only if this account's full subscription list proves it unused. */
export function reconcileDirectFallback(subscriptions: { id: number; mode?: string; client_id?: string }[], epoch: string) {
  if (!canUsePush(epoch)) return;
  const id = localSubscriptionId();
  const cid = getSavedDirectClientId();
  if (!cid || !id || !subscriptions.some(sub => sub.id === id && sub.mode === "webpush" && sub.client_id === "")) return;
  if (subscriptions.every(sub => sub.client_id !== undefined && sub.client_id !== cid)) clearDirectClientId();
}

export interface FlightNotice {
  project_id: number;
  item_id: number;
  version: string;
  kind: "departure" | "landing" | "meetup" | "landing_meetup";
  at: number;
}

interface Notice {
  flight?: FlightNotice;
  subscription_id?: number;
  handoff?: { token: string };
  owner: number;
  title: string;
  body: string;
  url: string;
  badge: number;
  tag: string;
}

let noticeRevision = 0;
let lastClick = 0;

// Keep only a proof of an interrupted read, in this page's memory. Never
// recover after OS handoff, from another page or after changing accounts.
let interrupted: { notice: string; nonce: string; current: () => boolean } | undefined;

async function resolveNotice(notice: string, current: () => boolean, clientId?: string, nonce?: string) {
  let claim: Notice | undefined;
  for (let attempt = 0; attempt < 2 && current(); attempt++) {
    const revision = noticeRevision;
    const headers: Record<string, string> = { "X-Orbit-Notice": notice };
    if (clientId && !attempt) {
      headers["X-Orbit-Display"] = "1";
      headers["X-Orbit-Handoff"] = "1";
      headers["X-Orbit-Client"] = clientId;
      if (nonce) headers["X-Orbit-Pickup-Id"] = nonce;
    }
    const item = await api<Notice>("/api/pwa/push/resolve", "GET", undefined, headers,
      globalThis.AbortSignal?.timeout?.(15_000));
    if (!current()) return;
    if (clientId && !attempt) claim = item;
    if (item.owner !== activeOwner || (claim && claim.subscription_id !== item.subscription_id)) {
      // A different recipient isn't an interrupted pickup. Never recover that claim.
      if (clientId) throw new ApiError(404, "notification unavailable");
      return;
    }
    if (revision === noticeRevision) return { item, revision, token: claim?.handoff?.token };
  }
}

async function displayDirect(notice: string, clientId: string, sameDevice: () => boolean, retry?: string): Promise<boolean> {
  const enrolled = () => sameDevice() && "Notification" in window && Notification.permission === "granted";
  const current = () => enrolled() && navigator.onLine !== false;
  if (!/^dp\.[1-9]\d{0,17}$/.test(notice) || !current()) return false;
  const reg = await navigator.serviceWorker?.getRegistration().catch(() => undefined);
  const nonce = retry ?? globalThis.crypto?.randomUUID?.();
  const started = noticeRevision;
  const recover = () => {
    if (nonce && !retry && enrolled()) interrupted = { notice, nonce, current: enrolled };
  };
  const result = await resolveNotice(notice, current, clientId, nonce).catch((error) => {
    if (!(error instanceof ApiError) || error.status >= 500) recover();
    throw error;
  });
  if (!result || !current() || result.revision !== noticeRevision) {
    // A claim can commit before an offline event or repeated invalidation
    // discards its reply. Keep only this tab's one-use proof, never the copy.
    if (navigator.onLine === false || started !== noticeRevision) recover();
    return false;
  }
  const { item, revision } = result;
  let proof = result.token;
  // Report only the browser's own outcome. A failed or late POST must not
  // stop other notifications, trigger a new pickup or expose message text.
  const report = (outcome: "accepted" | "rejected") => {
    const token = proof;
    proof = undefined;
    // Revoking display permission can itself cause a rejection.
    if (!token || !sameDevice() || navigator.onLine === false) return;
    void api("/api/pwa/push/handoff", "POST", undefined,
      { "X-Orbit-Handoff": token, "X-Orbit-Result": outcome },
      globalThis.AbortSignal?.timeout?.(5000)).catch(() => undefined);
  };
  const independent = item.tag === "orbit-quick-import" || item.tag === "orbit-briefing";
  const opts: NotificationOptions = {
    body: item.body, icon: "/icons/icon-192.png", badge: "/icons/icon-192.png",
    tag: independent ? item.tag + "-" + notice : item.tag || "orbit-direct", data: { notice },
  };
  if (reg?.showNotification) {
    // Some browsers reject Web Locks. A claim that was already in flight
    // before a newer claim can arrive last, after server-side validation.
    if (reg.getNotifications && /^(orbit-test$|orbit-morning-|orbit-trip-)/.test(item.tag)) {
      const visible = await reg.getNotifications({ tag: item.tag }).catch(() => []);
      if (visible.some(n =>
        n.tag === item.tag && /^dp\.[1-9]\d{0,17}$/.test(n.data?.notice) &&
        BigInt(n.data.notice.slice(3)) >= BigInt(notice.slice(3)))) return false;
      if (!current() || revision !== noticeRevision) {
        // No OS handoff yet. Revalidate with the same one-use proof on wake.
        recover();
        return false;
      }
    }
    try {
      await reg.showNotification(item.title || "Orbit", opts);
    } catch {
      report("rejected");
      return false;
    }
    report("accepted");
    // Losing the network after handoff does not revoke a displayed notice.
    if (!enrolled()) {
      const entries = await reg.getNotifications();
      entries.filter((n) => n.data?.notice === notice).forEach((n) => n.close());
      return false;
    }
  } else {
    let n: Notification;
    try {
      n = new Notification(item.title || "Orbit", opts);
    } catch {
      report("rejected");
      return false;
    }
    n.onshow = () => report("accepted");
    n.onerror = () => report("rejected");
    windowNotices.add(n);
    n.onclose = () => windowNotices.delete(n);
    n.onclick = () => {
      n.close();
      if (!current()) return;
      const click = ++lastClick;
      const latest = () => click === lastClick && current();
      void resolveNotice(notice, latest).then((fresh) => {
        if (!fresh || !latest() || fresh.revision !== noticeRevision ||
            !/^\/(?:\?trip_reminder=\d+)?#[a-z]+$/.test(fresh.item.url)) return;
        window.focus();
        if (fresh.item.flight && fresh.item.url.endsWith("#trips")) {
          // Keep the current workspace and its drafts alive without a worker.
          window.dispatchEvent(new MessageEvent("orbit:direct-click", {
            data: { type: "ORBIT_NAV", owner: fresh.item.owner, url: "/#trips", notice },
          }));
        } else window.location.assign(fresh.item.url);
      }).catch(() => undefined);
    };
  }
  if (revision !== noticeRevision) return true; // The workspace has a newer badge count.
  try {
    if (item.badge > 0) await navigator.setAppBadge?.(item.badge);
    else await navigator.clearAppBadge?.();
  } catch { /* optional */ }
  return true;
}

export function recheckNotices(): void {
  const epoch = currentOfflineEpoch();
  if (!canUsePush(epoch) || navigator.onLine === false) return;
  // A change also invalidates in-flight display and click results when the
  // last page-owned notification has already been closed by its click.
  const request = ++noticeRevision;
  try {
    navigator.serviceWorker?.controller?.postMessage({ type: "ORBIT_RECHECK_NOTICES" });
  } catch { /* A retiring worker may disappear before the next sync. */ }
  if (!windowNotices.size) return;
  // Browsers without showNotification use page-owned notifications. Review
  // a snapshot so a late result can never close a replacement with the same tag.
  const notices = Array.from(windowNotices);
  void (async () => {
    for (let i = 0; i < notices.length; i += 48) {
      const batch = notices.slice(i, i + 48);
      const result = await api<{ owner: number; active: string[] }>("/api/pwa/push/active", "GET", undefined,
        { "X-Orbit-Notices": batch.map(n => n.data.notice).join(",") });
      if (request !== noticeRevision || !canUsePush(epoch) || result.owner !== activeOwner ||
          !Array.isArray(result.active)) return;
      for (const item of batch) {
        if (windowNotices.has(item) && !result.active.includes(item.data.notice)) {
          windowNotices.delete(item);
          item.close();
        }
      }
    }
  })().catch(() => undefined); // Offline does not imply withdrawal.
}

// A private browser can expose Web Locks while rejecting lock requests.
// Fall back only before the callback starts, never after an ambiguous handoff.
async function serializeDisplay(display: () => Promise<boolean>): Promise<boolean> {
  let entered = false;
  try {
    if (navigator.locks?.request) {
      return await navigator.locks.request("orbit:direct-notice", () => {
        entered = true;
        return display();
      });
    }
  } catch (error) {
    if (entered) throw error;
  }
  return display();
}

let pullEpoch: string | undefined;

export async function pullDirectNotifications(): Promise<number> {
  const epoch = currentOfflineEpoch();
  const turn = deviceTurn;
  const subscription = localSubscriptionId();
  const cid = getSavedDirectClientId();
  const sameDevice = () => turn === deviceTurn && canUsePush(epoch)
    && subscription === localSubscriptionId() && cid === getSavedDirectClientId();
  const current = () => sameDevice() && navigator.onLine !== false
    && "Notification" in window && Notification.permission === "granted";
  if (pullEpoch === epoch || cid.length < 8 || !current()) return 0;
  pullEpoch = epoch;
  let shown = 0;
  try {
    const res = await api<{ items: { notice: string }[] }>(
      `/api/pwa/push/pull?client_id=${encodeURIComponent(cid)}`,
      "GET", undefined, { "X-Orbit-Pickup": "deferred" }, globalThis.AbortSignal?.timeout?.(15_000),
    );
    if (!current()) return 0;
    const lost = interrupted?.current() ? interrupted : undefined;
    interrupted = undefined;
    // An unclaimed item is still in the queue. A claimed one requires the
    // original tab's proof, and expires or is revoked just like any other read.
    const notices = new Set(lost ? [lost.notice] : []);
    for (const item of res.items) notices.add(item.notice);
    for (const notice of notices) {
      if (!current()) break;
      try {
        // Claims are unique per item. Serialize through browser handoff too:
        // a slow response in another tab must not replace a newer same-tag item.
        const display = () => displayDirect(notice, cid, sameDevice, notice === lost?.notice ? lost.nonce : undefined);
        if (await serializeDisplay(display)) shown++;
        // Preserve the single interrupted claim. Later items have not been
        // taken yet and remain available to this device on the next pull.
        if (interrupted) break;
      } catch (error) {
        // Another tab may have claimed this item. On connection or display
        // failures, leave the rest of the batch for a later wake instead.
        if (!(error instanceof ApiError && error.status === 404)) break;
      }
    }
  } catch {
    /* Recheck with an authenticated session on the next wake. */
  } finally {
    if (pullEpoch === epoch) pullEpoch = undefined;
    if (shown && current()) recheckNotices();
  }
  return shown;
}
