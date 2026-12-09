import { api } from "./api";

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

export function getSavedDirectClientId(): string {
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

export interface DirectNotificationItem {
  id?: number;
  title: string;
  body: string;
  url?: string;
  badge?: number;
  tag?: string;
}

export async function showSystemNotification(item: DirectNotificationItem): Promise<boolean> {
  if (typeof window === "undefined" || !("Notification" in window) || Notification.permission !== "granted") {
    return false;
  }
  try {
    const nav = navigator as Navigator & {
      setAppBadge?: (n: number) => Promise<void>;
      clearAppBadge?: () => Promise<void>;
    };
    if (typeof item.badge === "number") {
      if (item.badge > 0 && typeof nav.setAppBadge === "function") await nav.setAppBadge(item.badge);
      else if (item.badge === 0 && typeof nav.clearAppBadge === "function") await nav.clearAppBadge();
    }
  } catch {
    /* optional badge API */
  }
  const opts: NotificationOptions = {
    body: item.body || "",
    icon: "/icons/icon-192.png",
    badge: "/icons/icon-192.png",
    tag: item.tag || "orbit-direct",
    data: { url: item.url || "/#triage" },
  };
  try {
    if ("serviceWorker" in navigator) {
      const reg = await navigator.serviceWorker.getRegistration();
      if (reg && typeof reg.showNotification === "function") {
        await reg.showNotification(item.title || "Orbit", opts);
        return true;
      }
    }
  } catch {
    /* fall through to window Notification */
  }
  try {
    const n = new Notification(item.title || "Orbit", opts);
    n.onclick = () => {
      window.focus();
      const target = item.url || "/#triage";
      if (target.includes("#")) window.location.hash = target.split("#")[1];
      n.close();
    };
    return true;
  } catch {
    return false;
  }
}

let _pullInFlight = false;

export async function pullDirectNotifications(): Promise<number> {
  if (_pullInFlight) return 0;
  const cid = getSavedDirectClientId();
  if (!cid || cid.length < 8) return 0;
  if (typeof window === "undefined" || !("Notification" in window) || Notification.permission !== "granted") {
    return 0;
  }
  _pullInFlight = true;
  try {
    const res = await api<{ items: DirectNotificationItem[]; badge: number }>(
      `/api/pwa/push/pull?client_id=${encodeURIComponent(cid)}`,
    );
    let shown = 0;
    for (const item of res.items || []) {
      const ok = await showSystemNotification({ ...item, badge: res.badge });
      if (ok) shown += 1;
    }
    return shown;
  } catch {
    return 0;
  } finally {
    _pullInFlight = false;
  }
}
