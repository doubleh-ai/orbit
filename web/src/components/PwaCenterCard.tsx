import { useEffect, useRef, useState } from "react";
import { Bell, BellRing, Check, Copy, Download, HardDrive, RefreshCw, Share2, ShieldCheck, Smartphone, Trash2 } from "lucide-react";
import { api, ApiError } from "../api";
import type { AppState } from "../types";
import { useApp } from "../ctx";
import { Modal } from "../ui";
import { isTemporaryDevice } from "../devicePrivacy";
import {
  cacheTripOfflinePack,
  cachedWorkspace,
  OfflineSaveError,
  workspaceSnapshotTime,
  clearOfflineFilesOnly,
  currentOfflineEpoch,
  useOfflineVaultStats,
} from "../offlineVault";
import { formatBytes } from "../formatBytes";
import { useCanInstall, requestInstall } from "../pwaInstall";
import {
  canUsePush,
  detectDeviceProfile,
  forgetPushDevice,
  getOrCreateDirectClientId,
  getSavedDirectClientId,
  livePushStatus,
  localSubscriptionId,
  pullDirectNotifications,
  reconcileDirectFallback,
  rememberPushSubscription,
} from "../directPush";

interface PwaSub {
  id: number;
  device_label: string;
  mode?: "webpush" | "direct";
  client_id?: string;
  created_at: number;
  last_used_at: number;
  last_test_id?: number | null;
  test_receipt?: { status: string; created_at: number } | null;
}

interface PwaStatus {
  vapid_public_key: string;
  subscriptions: PwaSub[];
  subscriptions_version: string;
  ingest_token: string;
  ingest_token_version: string;
  ingest_endpoint: string;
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

function pausedResponse(error: unknown) {
  return error instanceof ApiError && error.status === 409 && error.message === "device notifications paused";
}

export function PwaCenterCard({ onOpenQuickImport, onShowPushSettings }: {
  onOpenQuickImport?: () => void; onShowPushSettings: () => void;
}) {
  const { state, t, locale, toast, offline, reload } = useApp();
  const paused = state.channels.some(c => c.provider === "webpush" && !c.enabled);
  const [status, setStatus] = useState<PwaStatus | null>(null);
  const [statusFailed, setStatusFailed] = useState(false);
  const statusRequest = useRef(0);
  const [subscribing, setSubscribing] = useState(false);
  const [removing, setRemoving] = useState<number | null>(null);
  const [testing, setTesting] = useState(false);
  const [checking, setChecking] = useState(false);
  const pushBusy = subscribing || removing !== null || testing || checking;
  const [rotating, setRotating] = useState(false);
  const [confirmVersion, setConfirmVersion] = useState("");
  const [tokenUncertain, setTokenUncertain] = useState(false);
  const [cachingAll, setCachingAll] = useState(false);
  const canInstall = useCanInstall();
  const offlineStats = useOfflineVaultStats();
  const temporary = isTemporaryDevice();
  const profile = detectDeviceProfile();
  const { isIOS, isAndroid, isStandalone } = profile;
  // Keep the latest result on its own device even when it leaves the ten-row history.
  useEffect(() => {
    if (!status) return;
    const subscriptions = status.subscriptions.map(sub => {
      const receipt = sub.test_receipt;
      if (!receipt) return sub;
      const next = livePushStatus(receipt.status, sub.last_test_id, state.notification_logs);
      return next === receipt.status ? sub : { ...sub, test_receipt: { ...receipt, status: next } };
    });
    if (subscriptions.some((sub, i) => sub !== status.subscriptions[i])) {
      setStatus(current => current === status ? { ...status, subscriptions } : current);
    }
  }, [status, state.notification_logs]);

  async function refresh() {
    const request = ++statusRequest.current;
    const epoch = currentOfflineEpoch();
    try {
      const data = await api<PwaStatus>("/api/pwa/status");
      if (request !== statusRequest.current || epoch !== currentOfflineEpoch()) return;
      reconcileDirectFallback(data.subscriptions, epoch);
      setStatus(data);
      setStatusFailed(false);
      setTokenUncertain(false);
      return data;
    } catch {
      if (request === statusRequest.current && epoch === currentOfflineEpoch()) setStatusFailed(true);
    }
  }

  // Pausing withdraws outstanding deliveries. Refresh their receipts as well.
  useEffect(() => { void refresh(); }, [paused]);

  async function syncPaused() {
    toast(t("pwaPushPaused"));
    await reload();
  }

  async function triggerInstall() {
    try {
      if (await requestInstall()) toast(t("pwaInstallStarted"));
    } catch {
      /* ignore */
    }
  }

  async function registerDirectFallback(epoch: string) {
    if (!canUsePush(epoch) || !status || !isAndroid) return;
    const cid = getSavedDirectClientId();
    if (status.subscriptions.some(s => s.mode === "webpush" &&
      (s.id === localSubscriptionId() || (cid && s.client_id === cid)))) {
      toast(t("pwaPushRetry"));
      return;
    }
    const client_id = getOrCreateDirectClientId();
    try {
      const sub = await api<PwaSub>("/api/pwa/push/subscribe/direct", "POST", {
        client_id, device_label: profile.deviceLabel, only_if_missing: true,
      });
      rememberPushSubscription(sub.id, epoch);
    } catch (error) {
      if (pausedResponse(error) || !canUsePush(epoch)) throw error;
      // A missing acknowledgement and a successful save both need the
      // same read-back, keyed to this device rather than its display name.
    }
    if (!canUsePush(epoch)) return;
    const current = await refresh();
    if (!canUsePush(epoch)) return;
    const direct = current?.subscriptions.find(s => s.mode === "direct" && s.client_id === client_id);
    if (direct) rememberPushSubscription(direct.id, epoch);
    toast(t(direct ? "pwaDirectSubscribed" : "pwaPushVerifyFailed"));
  }

  async function subscribePush() {
    const epoch = currentOfflineEpoch();
    if (paused || pushBusy || statusFailed || offline || navigator.onLine === false || !status?.vapid_public_key || !canUsePush(epoch)) return;
    if (!("Notification" in window)) {
      toast(isIOS && !isStandalone ? t("pwaIosAddHomeFirst") : t("pwaPushUnsupported"));
      return;
    }
    setSubscribing(true);
    try {
      const perm = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
      if (!canUsePush(epoch)) return;
      if (perm !== "granted") {
        toast(t("pwaPushDenied"));
        return;
      }
      if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
        if (isAndroid) await registerDirectFallback(epoch);
        else toast(t(isIOS && !isStandalone ? "pwaIosAddHomeFirst" : "pwaPushUnsupported"));
        return;
      }
      let sub: PushSubscription | null;
      try {
        const reg = await withTimeout(navigator.serviceWorker.ready, 2500);
        if (!canUsePush(epoch)) return;
        sub = await withTimeout(reg.pushManager.getSubscription(), 1500);
        if (!canUsePush(epoch)) return;
        if (!sub) {
          sub = await withTimeout(
            reg.pushManager.subscribe({
              userVisibleOnly: true,
              applicationServerKey: urlBase64ToUint8Array(status.vapid_public_key) as BufferSource,
            }),
            2800,
          );
        }
      } catch {
        if (!canUsePush(epoch)) return;
        if (Notification.permission !== "granted") toast(t("pwaPushDenied"));
        else if (isAndroid) await registerDirectFallback(epoch);
        else toast(t(isIOS && !isStandalone ? "pwaIosAddHomeFirst" : "pwaPushRetry"));
        return;
      }
      if (!canUsePush(epoch)) return;
      const legacy = !isAndroid && getSavedDirectClientId();
      const body = {
        endpoint: sub.endpoint,
        p256dh: uint8ToBase64Url(sub.getKey("p256dh")),
        auth: uint8ToBase64Url(sub.getKey("auth")),
        device_label: profile.deviceLabel,
        direct_client_id: isAndroid ? getOrCreateDirectClientId() : "",
        ...(legacy && status.subscriptions.some(s => s.mode === "direct" && s.client_id === legacy)
          ? { retire_direct_client_id: legacy } : {}),
      };
      let id: number | null;
      try {
        id = (await api<PwaSub>("/api/pwa/push/subscribe", "POST", body)).id;
      } catch (error) {
        if (!canUsePush(epoch) || (error instanceof ApiError && error.status < 500)) throw error;
        // The server may have committed. Never replace a real subscription
        // with Direct just because its acknowledgement did not reach this tab.
        try {
          id = (await api<{ id: number | null }>("/api/pwa/push/verify", "POST", body)).id;
        } catch (checkError) {
          if (pausedResponse(checkError)) throw checkError;
          id = null;
        }
      }
      if (!canUsePush(epoch)) return;
      if (!id) {
        await refresh();
        if (canUsePush(epoch)) toast(t("pwaPushVerifyFailed"));
        return;
      }
      rememberPushSubscription(id, epoch);
      const current = await refresh();
      if (canUsePush(epoch)) toast(t(current?.subscriptions.some(s => s.id === id)
        ? "pwaPushSubscribed" : "pwaPushVerifyFailed"));
    } catch (error) {
      if (!canUsePush(epoch)) return;
      if (pausedResponse(error)) await syncPaused();
      else toast(t("actionFailed"));
    } finally {
      setSubscribing(false);
    }
  }

  async function removeSub(sub: PwaSub) {
    if (pushBusy || statusFailed || offline || navigator.onLine === false) return;
    setRemoving(sub.id);
    const epoch = currentOfflineEpoch();
    try {
      await api(`/api/pwa/push/subscriptions/${sub.id}`, "DELETE");
      if (epoch !== currentOfflineEpoch()) return;
      const local = localSubscriptionId();
      if (sub.id === local || (local === undefined && sub.client_id && sub.client_id === getSavedDirectClientId())) {
        void forgetPushDevice(sub.id);
      }
      await refresh();
      toast(t("pwaPushRemoved"));
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        await refresh();
        toast(t("pwaPushDevicesChanged"));
      } else toast(t("actionFailed"));
    } finally {
      setRemoving(null);
    }
  }

  async function checkReceipts() {
    if (pushBusy || offline || navigator.onLine === false || isTemporaryDevice()) return;
    const epoch = currentOfflineEpoch();
    setChecking(true);
    try {
      // Retry only the read that failed. Never submit another test or claim a
      // pending device notification to repair a stale settings page.
      if (statusFailed) {
        await refresh();
        return;
      }
      if (!paused) await pullDirectNotifications();
      if (!canUsePush(epoch)) return;
      const current = await refresh();
      if (!current && canUsePush(epoch)) toast(t("pwaStatusStale"));
    } finally {
      setChecking(false);
    }
  }

  async function sendTestPush() {
    if (paused || pushBusy || statusFailed || offline || navigator.onLine === false || !status?.subscriptions_version || isTemporaryDevice()) return;
    const epoch = currentOfflineEpoch();
    setTesting(true);
    try {
      const res = await api<{ sent: number; total: number; results?: { id: number; log_id?: number; outcome?: string }[] }>("/api/pwa/push/test", "POST", undefined, {
        "If-Match": `"${status.subscriptions_version}"`,
      });
      if (!canUsePush(epoch)) return;
      await pullDirectNotifications();
      if (!canUsePush(epoch)) return;
      const current = await refresh();
      if (!canUsePush(epoch)) return;
      if (!current) { toast(t("pwaStatusStale")); return; }
      // A test in another tab may already have replaced this device's latest receipt.
      const outcomes = res.results?.map(r => !r.log_id ? r.outcome :
        current.subscriptions.find(s => s.id === r.id && s.last_test_id === r.log_id)?.test_receipt?.status ?? r.outcome);
      const submitted = outcomes?.every(Boolean) ? outcomes.filter(s =>
        s && ["delivered_direct", "delivered_webpush", "device_fetched", "browser_accepted"].includes(s)).length : res.sent;
      if (outcomes?.includes("browser_rejected")) toast(t("pwaPushRejected"));
      else if (outcomes?.includes("delivery_unknown")) toast(t("pwaPushUnconfirmed"));
      else if (submitted === 0) toast(t("pwaPushTestFailed"));
      else toast(t(submitted < res.total ? "pwaPushPartial" : "pwaPushTestSent", { n: submitted, total: res.total }));
    } catch (error) {
      if (!canUsePush(epoch)) return;
      if (pausedResponse(error)) {
        await syncPaused();
      } else if (error instanceof ApiError && error.status === 412) {
        await refresh();
        if (canUsePush(epoch)) toast(t("pwaPushTestChanged"));
      } else if (error instanceof ApiError && error.status === 409 && error.message === "notification test in progress") {
        toast(t("notificationTestBusy"));
      } else {
        toast(t("pwaPushUnconfirmed"));
        await refresh();
      }
    } finally {
      setTesting(false);
    }
  }

  async function rotateToken() {
    if (rotating || !confirmVersion || offline) return;
    const epoch = currentOfflineEpoch();
    setRotating(true);
    ++statusRequest.current;
    try {
      const res = await api<Pick<PwaStatus, "ingest_token" | "ingest_token_version">>(
        "/api/pwa/ingest-token/rotate", "POST", undefined, { "If-Match": `"${confirmVersion}"` },
      );
      if (epoch !== currentOfflineEpoch()) return;
      ++statusRequest.current;
      setStatus(cur => cur && { ...cur, ingest_token: res.ingest_token, ingest_token_version: res.ingest_token_version });
      toast(t("pwaTokenRotated"));
    } catch {
      if (epoch !== currentOfflineEpoch()) return;
      // The rotation may already have committed. Refresh, never rotate again
      // or offer the old token while the outcome is unknown.
      setTokenUncertain(true);
      const latest = await refresh();
      if (epoch === currentOfflineEpoch() && latest) {
        toast(t(latest.ingest_token_version === confirmVersion ? "actionFailed" : "pwaTokenChanged"));
      }
    } finally {
      setRotating(false);
      setConfirmVersion("");
    }
  }

  async function copyText(value: string) {
    const epoch = currentOfflineEpoch();
    try {
      await navigator.clipboard.writeText(value);
      if (epoch === currentOfflineEpoch()) toast(t("copiedGeneric"));
    } catch {
      // Clipboard access may be absent or denied. Never echo the payload.
      if (epoch === currentOfflineEpoch()) toast(t("pwaCopyDenied"));
    }
  }

  const fullIngestUrl = status ? `${window.location.origin}${status.ingest_endpoint}` : "";
  const shortcutGuide = (locale === "zh" ? [
    "将文本分享到 Orbit",
    "1. 创建快捷指令，允许从共享表单接收文本。每次新导入生成一个 UUID。",
    `2. 添加「获取 URL 内容」，选择 POST，请求地址填 ${fullIngestUrl}`,
    "3. 在「复制密钥」处单独复制个人密钥。请求头 Authorization 填 Bearer 加一个空格和密钥。请勿分享已填入密钥的指令。",
    "4. 请求体选 JSON。text 选快捷指令输入，request_id 选本次生成的 UUID。重试同一次导入时沿用原编号和原内容。",
    "若另配附件导入，会直接保存原件。请明确指定 target 为 booking、trip_id 为目标行程的数字编号、visibility 为 private。需要先预览时请使用 Orbit 快捷导入。",
  ] : [
    "Share text to Orbit",
    "1. Create a shortcut that accepts text from the share sheet. Generate a UUID for each new import.",
    `2. Add Get Contents of URL. Choose POST and enter ${fullIngestUrl}`,
    "3. Use Copy token separately. Set the Authorization header to Bearer, a space and your token. Keep the configured shortcut private.",
    "4. Choose JSON. Set text to Shortcut Input and request_id to the UUID. Reuse the original ID and content when retrying the same import.",
    "Separate attachment shortcuts save the original directly. Set target to booking, trip_id to the numeric trip ID and visibility to private. Use Quick Import in Orbit to preview first.",
  ]).join("\n");

  const ingestControls = status && <div className="stack pwa-ingest">
    <div className="copy-row">
      <code>{fullIngestUrl}</code>
      <button type="button" className="btn sm" onClick={() => void copyText(fullIngestUrl)}>
        <Copy size={13} /> {t("copy")}
      </button>
    </div>
    {tokenUncertain ? <div className="row-gap wrap" role="alert">
      <small className="grow">{t("pwaTokenUncertain")}</small>
      <button className="btn sm" disabled={offline || rotating} onClick={() => void refresh()} type="button">
        <RefreshCw size={13} /> {t("pwaTokenRefresh")}
      </button>
    </div> : <div className="row-gap wrap">
      <button type="button" className="btn sm" disabled={rotating || !status.ingest_token}
        onClick={() => void copyText(status.ingest_token)}>
        <Copy size={13} /> {t("pwaCopyToken")}
      </button>
      <button type="button" className="btn ghost sm" disabled={rotating || offline || !status.ingest_token_version}
        onClick={() => setConfirmVersion(status.ingest_token_version)}>
        <RefreshCw size={13} strokeWidth={1.75} /> {t("pwaRotateToken")}
      </button>
    </div>}
    <small className="muted">{t("pwaKeepTokenPrivate")}</small>
  </div>;

  const localId = temporary ? undefined : localSubscriptionId();
  const localDevice = status?.subscriptions.find(s => s.id === localId);
  const hasAndroidDirect = isAndroid && localDevice?.client_id && localDevice.client_id === getSavedDirectClientId();

  return (
    <section className="card pad stack pwa-card">
      <div className="row-gap wrap pwa-heading">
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
        <strong>
          <Bell size={14} strokeWidth={1.75} style={{ verticalAlign: "-2px", marginInlineEnd: 6 }} />
          {t("pwaPushTitle")}
        </strong>
        <div className="row-gap wrap">
          <button type="button" className={localDevice ? "btn sm" : "btn primary sm"} disabled={paused || pushBusy || statusFailed || offline || !status || temporary} onClick={() => void subscribePush()}>
            {localDevice ? <RefreshCw size={13} /> : <BellRing size={13} strokeWidth={1.75} />}
            {subscribing ? t("parsing") : t(localDevice ? "pwaPushRenew" : "pwaPushEnableBtn")}
          </button>
          {status && status.subscriptions.length > 0 && (
            <button type="button" className="btn sm" disabled={paused || pushBusy || statusFailed || offline || !status.subscriptions_version || isTemporaryDevice()} onClick={() => void sendTestPush()}>
              {testing ? t("parsing") : t("pwaPushTestBtn", { n: status.subscriptions.length })}
            </button>
          )}
        </div>
        {paused ? <div className="row-gap wrap">
          <small className="grow" role="status">{t("pwaPushPaused")}</small>
          <button type="button" className="btn sm" onClick={onShowPushSettings}>{t("pwaPushReviewChannel")}</button>
        </div> : <small className="muted">{t(isTemporaryDevice() ? "pwaPushTemporary" : "pwaPushHint")}</small>}
        {!paused && hasAndroidDirect && (
          <div className="notice small">
            <ShieldCheck size={14} strokeWidth={1.8} style={{ verticalAlign: "-2px", marginInlineEnd: 5 }} />
            <strong>{t("pwaAndroidBgTipTitle")}</strong>
            {" · "}
            {t("pwaAndroidBgTipBody")}
          </div>
        )}
        {(statusFailed || status?.subscriptions.some(sub => sub.test_receipt)) && (
          <div className="row-gap wrap">
            <small className="muted grow" role="status">{t(statusFailed
              ? status?.subscriptions.length ? "pwaDevicesStale" : "pwaDevicesUnavailable"
              : paused ? "pwaPushHistory" : "pwaPushCheckHint")}</small>
            <button type="button" className="btn ghost sm" aria-busy={checking}
              disabled={offline || pushBusy || rotating || isTemporaryDevice()} onClick={() => void checkReceipts()}>
              <RefreshCw size={13} /> {t(status?.subscriptions.length ? "pwaRefreshReceipts" : "pwaRefreshDevices")}
            </button>
          </div>
        )}
        {status && status.subscriptions.length > 0 ? (
          <div className="list" aria-live="polite" aria-busy={checking || testing}>
            {status.subscriptions.map((sub) => (
              <div key={sub.id} className="list-row pwa-device-row">
                <div className="grow">
                  <div className="row-gap wrap">
                    <span className="badge shield">{sub.device_label}</span>
                    <span className="badge">{t(sub.mode === "direct" ? "pwaModeDirectBadge" : "pwaModePushBadge")}</span>
                    <span className="small muted tnum">#{sub.id}{sub.id === localId && ` · ${t("pwaThisDevice")}`}</span>
                  </div>
                  {sub.test_receipt && <div className="pwa-device-receipt small" data-status={sub.test_receipt.status}>
                    <span>{t(`care_${sub.test_receipt.status}`)}</span>
                    <time className="muted tnum" dateTime={new Date(sub.test_receipt.created_at * 1000).toISOString()}>
                      {new Date(sub.test_receipt.created_at * 1000).toLocaleString(locale, {
                        timeZone: state.timezones.home.tz, month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
                        timeZoneName: "short",
                      })}
                    </time>
                    {sub.test_receipt.status === "browser_rejected" && <small className="muted">{t("careBrowserHelp")}</small>}
                  </div>}
                </div>
                <button
                  type="button"
                  className="icon-btn sm trip-del-btn"
                  disabled={pushBusy || statusFailed || offline}
                  aria-busy={removing === sub.id}
                  aria-label={t("pwaPushRemoveDevice", { label: sub.id === localId ? t("pwaThisDevice") : sub.device_label, id: sub.id })}
                  onClick={() => void removeSub(sub)}
                >
                  <Trash2 size={13} strokeWidth={1.7} />
                </button>
              </div>
            ))}
          </div>
        ) : (
          !paused && !statusFailed && <small className="muted" role="status">{t(status ? "pwaPushEmpty" : "loading")}</small>
        )}
      </div>

      {/* Offline Vault & Local PDF/Trip Snapshot Manager */}
      <div className="pwa-subbox stack pwa-offline-actions">
        <div className="row-gap wrap">
          <strong className="grow">
            <HardDrive size={14} strokeWidth={1.75} style={{ verticalAlign: "-2px", marginInlineEnd: 6 }} />
            {t("pwaOfflineTitle")}
          </strong>
          {!temporary && offlineStats.hasWorkspaceSnapshot && (
            <span className="badge shield">
              <Check size={11} strokeWidth={2.2} /> {t("pwaOfflineSnapshotReady")}
            </span>
          )}
        </div>
        <small className="muted">{t(temporary ? "offlineSaveTemporary" : "pwaOfflineHint")}</small>
        {!temporary && <div className="row-gap wrap">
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
                const latest = await api<AppState>("/api/state");
                if (latest.user.id !== state.user.id || workspaceSnapshotTime(latest) !== undefined || (await cachedWorkspace())?.user.id !== state.user.id) {
                  throw new OfflineSaveError();
                }
                const tripIds = latest.projects.filter((p) => p.domain === "trip").map((p) => p.id);
                let totalDocs = 0;
                for (const tid of tripIds) {
                  const r = await cacheTripOfflinePack(tid, (p) => api(p));
                  totalDocs += r.cachedDocs;
                }
                toast(t("pwaOfflineAllSavedToast", { n: totalDocs }));
              } catch (error) {
                toast(t(error instanceof OfflineSaveError ? error.key : "actionFailed"));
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
        </div>}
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
            {ingestControls}
          </details>
        </div>
      ) : status ? (
        <div className="pwa-subbox stack">
          <div className="row-gap wrap">
            <strong className="grow">{t("pwaShareIngestTitle")}</strong>
            <button type="button" className="btn sm" onClick={() => void copyText(shortcutGuide)}>
              <Copy size={13} strokeWidth={1.75} /> {t("pwaCopyShortcutGuide")}
            </button>
          </div>
          <small className="muted">{t("pwaShareIngestHint")}</small>
          {ingestControls}
        </div>
      ) : null}
      {confirmVersion && <Modal title={t("pwaConfirmRotate")} closeLabel={t("close")}
        onClose={() => { if (!rotating) setConfirmVersion(""); }}>
        <div className="stack">
          <p>{t("pwaRotateWarning")}</p>
          <div className="row-gap end wrap">
            <button type="button" className="btn" onClick={() => setConfirmVersion("")} disabled={rotating}>{t("cancel")}</button>
            <button type="button" className="btn danger" disabled={rotating || offline} aria-busy={rotating}
              onClick={() => void rotateToken()}>{t("pwaRotateToken")}</button>
          </div>
        </div>
      </Modal>}
    </section>
  );
}
