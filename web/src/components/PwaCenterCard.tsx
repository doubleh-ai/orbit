import { useEffect, useState } from "react";
import { Bell, BellRing, Copy, Download, RefreshCw, Share2, Smartphone, Trash2 } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";

interface PwaSub {
  id: number;
  device_label: string;
  created_at: number;
  last_used_at: number;
}

interface PwaStatus {
  vapid_public_key: string;
  subscriptions: PwaSub[];
  ingest_token: string;
  ingest_endpoint: string;
}

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

let _deferredPrompt: BeforeInstallPromptEvent | null = null;
const _promptListeners = new Set<() => void>();

export function registerPwaInstallListener() {
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    _deferredPrompt = e as BeforeInstallPromptEvent;
    _promptListeners.forEach((fn) => fn());
  });
  window.addEventListener("appinstalled", () => {
    _deferredPrompt = null;
    _promptListeners.forEach((fn) => fn());
  });
}

function urlBase64ToUint8Array(base64Url: string): Uint8Array {
  const padding = "=".repeat((4 - (base64Url.length % 4)) % 4);
  const b64 = (base64Url + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(b64);
  const arr = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) arr[i] = raw.charCodeAt(i);
  return arr;
}

function uint8ToBase64Url(buf: ArrayBuffer | null): string {
  if (!buf) return "";
  const bytes = new Uint8Array(buf);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function detectPlatform() {
  const ua = navigator.userAgent || "";
  const isIOS = /iPad|iPhone|iPod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isAndroid = /Android/i.test(ua);
  const isStandalone =
    window.matchMedia("(display-mode: standalone)").matches ||
    Boolean((navigator as Navigator & { standalone?: boolean }).standalone);
  return { isIOS, isAndroid, isStandalone };
}

export function PwaCenterCard({ onOpenQuickImport }: { onOpenQuickImport?: () => void }) {
  const { t, locale, toast } = useApp();
  const [status, setStatus] = useState<PwaStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [canInstall, setCanInstall] = useState(() => Boolean(_deferredPrompt));
  const { isIOS, isAndroid, isStandalone } = detectPlatform();

  async function refresh() {
    try {
      const data = await api<PwaStatus>("/api/pwa/status");
      setStatus(data);
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    void refresh();
    const onPrompt = () => setCanInstall(Boolean(_deferredPrompt));
    _promptListeners.add(onPrompt);
    return () => { _promptListeners.delete(onPrompt); };
  }, []);

  async function triggerInstall() {
    if (!_deferredPrompt) return;
    try {
      await _deferredPrompt.prompt();
      const choice = await _deferredPrompt.userChoice;
      if (choice.outcome === "accepted") toast(t("pwaInstallStarted"));
      _deferredPrompt = null;
      setCanInstall(false);
    } catch {
      /* ignore */
    }
  }

  async function subscribePush() {
    if (!status?.vapid_public_key) return;
    if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
      toast(isIOS && !isStandalone ? t("pwaIosAddHomeFirst") : t("pwaPushUnsupported"));
      return;
    }
    setBusy(true);
    try {
      const perm = await Notification.requestPermission();
      if (perm !== "granted") {
        toast(t("pwaPushDenied"));
        return;
      }
      const reg = await navigator.serviceWorker.ready;
      let sub = await reg.pushManager.getSubscription();
      if (!sub) {
        sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(status.vapid_public_key) as BufferSource,
        });
      }
      const p256dh = uint8ToBase64Url(sub.getKey("p256dh"));
      const auth = uint8ToBase64Url(sub.getKey("auth"));
      const label = isIOS ? "iPhone / iPad" : isAndroid ? "Android" : "Desktop";
      await api("/api/pwa/push/subscribe", "POST", {
        endpoint: sub.endpoint,
        p256dh,
        auth,
        device_label: label,
      });
      await refresh();
      toast(t("pwaPushSubscribed"));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function removeSub(id: number) {
    try {
      await api(`/api/pwa/push/subscriptions/${id}`, "DELETE");
      await refresh();
      toast(t("pwaPushRemoved"));
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function sendTestPush() {
    setTesting(true);
    try {
      const res = await api<{ sent: number; total: number }>("/api/pwa/push/test", "POST");
      toast(res.sent > 0 ? t("pwaPushTestSent", { n: res.sent }) : t("pwaPushTestFailed"));
      await refresh();
    } catch {
      toast(t("pwaPushTestFailed"));
    } finally {
      setTesting(false);
    }
  }

  async function rotateToken() {
    setRotating(true);
    try {
      const res = await api<{ ingest_token: string }>("/api/pwa/ingest-token/rotate", "POST");
      setStatus((cur) => (cur ? { ...cur, ingest_token: res.ingest_token } : cur));
      toast(t("pwaTokenRotated"));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setRotating(false);
    }
  }

  function copyText(val: string) {
    navigator.clipboard?.writeText(val).then(() => toast(t("copied"))).catch(() => toast(val));
  }

  const fullIngestUrl = status ? `${window.location.origin}${status.ingest_endpoint}` : "";
  const shortcutGuide = status
    ? (locale === "zh"
      ? [
          "iOS 快捷指令「分享导入到 Orbit」配置（3 步）：",
          "1. 新建快捷指令，勾选「在共享表单中显示」，接收类型选「文本 + 图像」",
          `2. 添加操作「获取 URL 内容」：URL 填 ${fullIngestUrl}，方法选 POST`,
          `3. 请求头添加 Authorization: Bearer ${status.ingest_token}；请求体 JSON 填 {"text": 快捷指令输入}（或传 image_data_url）`,
        ].join("\n")
      : [
          "iOS Shortcut 'Share to Orbit' setup (3 steps):",
          "1. Create a Shortcut, enable 'Show in Share Sheet' for Text & Images",
          `2. Add 'Get Contents of URL': ${fullIngestUrl}, Method: POST`,
          `3. Add Header Authorization: Bearer ${status.ingest_token}; JSON body: {"text": Shortcut Input}`,
        ].join("\n"))
    : "";

  return (
    <section className="card pad stack pwa-card">
      <div className="row-gap wrap">
        <div className="grow">
          <div className="row-gap wrap">
            <Smartphone size={16} strokeWidth={1.75} />
            <h3>{t("pwaCenterTitle")}</h3>
            <span className={`badge ${isStandalone ? "shield" : ""}`}>
              {isStandalone ? t("pwaModeStandalone") : t("pwaModeBrowser")}
            </span>
          </div>
          <p className="muted small">{t("pwaCenterHint")}</p>
        </div>
        <div className="row-gap wrap">
          {canInstall && (
            <button type="button" className="btn primary sm" onClick={() => void triggerInstall()}>
              <Download size={13} strokeWidth={1.75} /> {t("pwaInstallBtn")}
            </button>
          )}
          {onOpenQuickImport && (
            <button type="button" className="btn sm" onClick={onOpenQuickImport}>
              <Share2 size={13} strokeWidth={1.75} /> {t("pwaQuickImportBtn")}
            </button>
          )}
        </div>
      </div>

      {/* Platform install hints */}
      {!isStandalone && (
        <div className="notice small">
          <strong>{isIOS ? t("pwaGuideIosTitle") : isAndroid ? t("pwaGuideAndroidTitle") : t("pwaGuideDesktopTitle")}</strong>
          {" · "}
          {isIOS ? t("pwaGuideIosBody") : isAndroid ? t("pwaGuideAndroidBody") : t("pwaGuideDesktopBody")}
        </div>
      )}

      {/* Web Push Notifications */}
      <div className="pwa-subbox stack">
        <div className="row-gap wrap">
          <strong className="grow">
            <Bell size={14} strokeWidth={1.75} style={{ verticalAlign: "-2px", marginInlineEnd: 6 }} />
            {t("pwaPushTitle")}
          </strong>
          <button type="button" className="btn primary sm" disabled={busy || !status} onClick={() => void subscribePush()}>
            <BellRing size={13} strokeWidth={1.75} /> {busy ? t("parsing") : t("pwaPushEnableBtn")}
          </button>
          {status && status.subscriptions.length > 0 && (
            <button type="button" className="btn sm" disabled={testing} onClick={() => void sendTestPush()}>
              {testing ? t("parsing") : t("pwaPushTestBtn")}
            </button>
          )}
        </div>
        <small className="muted">{t("pwaPushHint")}</small>
        {status && status.subscriptions.length > 0 ? (
          <div className="list">
            {status.subscriptions.map((sub) => (
              <div key={sub.id} className="list-row">
                <span className="badge shield">{sub.device_label}</span>
                <span className="grow small muted tnum">#{sub.id}</span>
                <button
                  type="button"
                  className="icon-btn sm trip-del-btn"
                  aria-label={t("delete")}
                  onClick={() => void removeSub(sub.id)}
                >
                  <Trash2 size={13} strokeWidth={1.7} />
                </button>
              </div>
            ))}
          </div>
        ) : (
          <small className="muted">{t("pwaPushEmpty")}</small>
        )}
      </div>

      {/* Cross-App Share & iOS Shortcuts Quick-Ingest */}
      {status && (
        <div className="pwa-subbox stack">
          <div className="row-gap wrap">
            <strong className="grow">{t("pwaShareIngestTitle")}</strong>
            <button type="button" className="btn sm" onClick={() => copyText(shortcutGuide)}>
              <Copy size={13} strokeWidth={1.75} /> {t("pwaCopyShortcutGuide")}
            </button>
            <button type="button" className="btn ghost sm" disabled={rotating} onClick={() => void rotateToken()}>
              <RefreshCw size={13} strokeWidth={1.75} /> {t("pwaRotateToken")}
            </button>
          </div>
          <small className="muted">{t("pwaShareIngestHint")}</small>
          <div className="copy-row">
            <code>{fullIngestUrl}</code>
            <button type="button" className="btn sm" onClick={() => copyText(fullIngestUrl)}>
              <Copy size={13} /> {t("copy")}
            </button>
          </div>
          <div className="copy-row">
            <code>{`Bearer ${status.ingest_token.slice(0, 12)}••••••••`}</code>
            <button type="button" className="btn sm" onClick={() => copyText(status.ingest_token)}>
              <Copy size={13} /> {t("pwaCopyToken")}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
