import { useEffect, useState } from "react";
import { Bell, BellRing, Check, Copy, Download, HardDrive, RefreshCw, Share2, ShieldCheck, Smartphone, Trash2 } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import {
  cacheTripOfflinePack,
  clearOfflineFilesOnly,
  useOfflineVaultStats,
} from "../offlineVault";
import { formatBytes } from "./TripHubPanels";
import {
  clearDirectClientId,
  detectDeviceProfile,
  getOrCreateDirectClientId,
  getSavedDirectClientId,
  pullDirectNotifications,
  showSystemNotification,
} from "../directPush";

interface PwaSub {
  id: number;
  device_label: string;
  mode?: "webpush" | "direct";
  client_id?: string;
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

function withTimeout<T>(promise: Promise<T>, ms: number): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error("timeout")), ms);
    promise.then(
      (v) => {
        window.clearTimeout(timer);
        resolve(v);
      },
      (err) => {
        window.clearTimeout(timer);
        reject(err);
      },
    );
  });
}

export function PwaCenterCard({ onOpenQuickImport }: { onOpenQuickImport?: () => void }) {
  const { state, t, locale, toast } = useApp();
  const [status, setStatus] = useState<PwaStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [rotating, setRotating] = useState(false);
  const [cachingAll, setCachingAll] = useState(false);
  const [canInstall, setCanInstall] = useState(() => Boolean(_deferredPrompt));
  const offlineStats = useOfflineVaultStats();
  const profile = detectDeviceProfile();
  const { isIOS, isAndroid, isStandalone } = profile;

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
    return () => {
      _promptListeners.delete(onPrompt);
    };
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

  async function registerDirectFallback(directCid: string) {
    await api("/api/pwa/push/subscribe/direct", "POST", {
      client_id: directCid,
      device_label: profile.deviceLabel,
    });
    await showSystemNotification({
      title: t("pwaDirectReadyTitle"),
      body: t("pwaDirectReadyBody"),
      url: "/#agents",
      tag: "orbit-direct-welcome",
    });
    await refresh();
    toast(t("pwaDirectSubscribed"));
  }

  async function subscribePush() {
    if (!status?.vapid_public_key) return;
    if (!("Notification" in window)) {
      toast(isIOS && !isStandalone ? t("pwaIosAddHomeFirst") : t("pwaPushUnsupported"));
      return;
    }
    setBusy(true);
    try {
      const perm = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
      if (perm !== "granted") {
        toast(t("pwaPushDenied"));
        return;
      }
      const directCid = getOrCreateDirectClientId();
      if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
        await registerDirectFallback(directCid);
        return;
      }
      try {
        const reg = await withTimeout(navigator.serviceWorker.ready, 2500);
        let sub = await withTimeout(reg.pushManager.getSubscription(), 1500);
        if (!sub) {
          sub = await withTimeout(
            reg.pushManager.subscribe({
              userVisibleOnly: true,
              applicationServerKey: urlBase64ToUint8Array(status.vapid_public_key) as BufferSource,
            }),
            2800,
          );
        }
        const p256dh = uint8ToBase64Url(sub.getKey("p256dh"));
        const auth = uint8ToBase64Url(sub.getKey("auth"));
        await api("/api/pwa/push/subscribe", "POST", {
          endpoint: sub.endpoint,
          p256dh,
          auth,
          device_label: profile.deviceLabel,
          direct_client_id: isAndroid ? directCid : "",
        });
        await refresh();
        toast(t("pwaPushSubscribed"));
      } catch {
        // Automatic zero-FCM direct notification fallback (OPPO ColorOS / China Android Chrome)
        await registerDirectFallback(directCid);
      }
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  async function removeSub(sub: PwaSub) {
    try {
      await api(`/api/pwa/push/subscriptions/${sub.id}`, "DELETE");
      if (sub.client_id && sub.client_id === getSavedDirectClientId()) {
        clearDirectClientId();
      }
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
      await pullDirectNotifications();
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

  const hasAndroidDirect = Boolean(
    isAndroid && status?.subscriptions.some((s) => s.mode === "direct" || (s.client_id && s.client_id === getSavedDirectClientId())),
  );

  return (
    <section className="card pad stack pwa-card">
      <div className="row-gap wrap">
        <div className="grow">
          <div className="row-gap wrap">
            <h3>
              <Smartphone size={16} strokeWidth={1.75} style={{ verticalAlign: "-3px", marginInlineEnd: 6 }} />
              {t("pwaCenterTitle")}
            </h3>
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

      {/* System Notifications (APNs Web Push + Zero-FCM Android Direct Mode) */}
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
        {hasAndroidDirect && (
          <div className="notice small">
            <ShieldCheck size={14} strokeWidth={1.8} style={{ verticalAlign: "-2px", marginInlineEnd: 5 }} />
            <strong>{t("pwaAndroidBgTipTitle")}</strong>
            {" · "}
            {t("pwaAndroidBgTipBody")}
          </div>
        )}
        {status && status.subscriptions.length > 0 ? (
          <div className="list">
            {status.subscriptions.map((sub) => (
              <div key={sub.id} className="list-row">
                <span className="badge shield">{sub.device_label}</span>
                <span className="badge">{t(sub.mode === "direct" ? "pwaModeDirectBadge" : "pwaModePushBadge")}</span>
                <span className="grow small muted tnum">#{sub.id}</span>
                <button
                  type="button"
                  className="icon-btn sm trip-del-btn"
                  aria-label={t("delete")}
                  onClick={() => void removeSub(sub)}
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

      {/* Offline Vault & Local PDF/Trip Snapshot Manager */}
      <div className="pwa-subbox stack">
        <div className="row-gap wrap">
          <strong className="grow">
            <HardDrive size={14} strokeWidth={1.75} style={{ verticalAlign: "-2px", marginInlineEnd: 6 }} />
            {t("pwaOfflineTitle")}
          </strong>
          {offlineStats.hasWorkspaceSnapshot && (
            <span className="badge shield">
              <Check size={11} strokeWidth={2.2} /> {t("pwaOfflineSnapshotReady")}
            </span>
          )}
        </div>
        <small className="muted">{t("pwaOfflineHint")}</small>
        <div className="row-gap wrap">
          <span className="badge tnum">
            {t("pwaOfflineFilesSummary", { count: offlineStats.count, size: formatBytes(offlineStats.totalBytes) })}
          </span>
          <div className="grow" />
          <button
            type="button"
            className="btn primary sm"
            disabled={cachingAll}
            onClick={async () => {
              setCachingAll(true);
              try {
                await api("/api/state");
                const tripIds = state.projects.filter((p) => p.domain === "trip").map((p) => p.id);
                let totalDocs = 0;
                for (const tid of tripIds) {
                  const r = await cacheTripOfflinePack(tid, (p) => api(p));
                  totalDocs += r.cachedDocs;
                }
                toast(t("pwaOfflineAllSavedToast", { n: totalDocs }));
              } catch {
                toast(t("actionFailed"));
              } finally {
                setCachingAll(false);
              }
            }}
          >
            <Download size={13} strokeWidth={1.75} />
            <span>{cachingAll ? t("offlineCachingBtn") : t("pwaOfflineCacheAllBtn")}</span>
          </button>
          {offlineStats.count > 0 && (
            <button
              type="button"
              className="btn ghost sm"
              onClick={async () => {
                await clearOfflineFilesOnly();
                toast(t("pwaOfflineClearedToast"));
              }}
            >
              <Trash2 size={13} strokeWidth={1.7} /> {t("pwaOfflineClearBtn")}
            </button>
          )}
        </div>
      </div>

      {/* Platform-tailored Cross-App Share & Ingest */}
      {status && isAndroid ? (
        <div className="pwa-subbox stack">
          <div className="row-gap wrap">
            <strong className="grow">{t("pwaAndroidShareTitle")}</strong>
          </div>
          <small className="muted">{t("pwaAndroidShareHint")}</small>
          <details className="pwa-api-details">
            <summary className="small muted" style={{ cursor: "pointer" }}>{t("pwaApiAdvancedToggle")}</summary>
            <div className="stack" style={{ marginTop: 8 }}>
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
                <button type="button" className="btn ghost sm" disabled={rotating} onClick={() => void rotateToken()}>
                  <RefreshCw size={13} strokeWidth={1.75} />
                </button>
              </div>
            </div>
          </details>
        </div>
      ) : status ? (
        <div className="pwa-subbox stack">
          <div className="row-gap wrap">
            <strong className="grow">{t("pwaShareIngestTitle")}</strong>
            {isIOS && (
              <button type="button" className="btn sm" onClick={() => copyText(shortcutGuide)}>
                <Copy size={13} strokeWidth={1.75} /> {t("pwaCopyShortcutGuide")}
              </button>
            )}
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
      ) : null}
    </section>
  );
}
