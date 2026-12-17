const CACHE = "orbit-shell-v88";
const DATA_CACHE = "orbit-offline-data-v1";
const FILES_CACHE = "orbit-offline-files-v1";
const KEEP_CACHES = new Set([CACHE, DATA_CACHE, FILES_CACHE]);
// This cache only stores the anonymous device preference across SW updates.
KEEP_CACHES.add("orbit-device-v1");
const SHARE_INBOX_KEY = "/__orbit_share_inbox__";
const HASHED_BUNDLE = /^\/assets\/[\w.-]+-[\w-]{8,}\.(?:js|css)$/;
const ICONS = [
  "/favicon.svg?v=center",
  "/icons/icon-32.png?v=center",
  "/icons/icon-192.png?v=center",
  "/icons/apple-touch-icon.png?v=center",
  "/icons/dusk.svg?v=center",
  "/icons/dusk-icon-32.png?v=center",
  "/icons/dusk-icon-192.png?v=center",
  "/icons/dusk-apple-touch-icon.png?v=center",
];

// Only advance the offline entry point when all pages for that build are
// present. A partial deploy or dropped connection must not strand a user
// with an index that references missing code.
function isBundle(path, response) {
  const type = response.headers.get("Content-Type") || "";
  return response.status === 200 && !response.redirected &&
    (path.endsWith(".css") ? /^text\/css\b/i : /^(?:text|application)\/javascript\b/i).test(type);
}

async function olderShells() {
  const version = key => Number(key.slice("orbit-shell-v".length));
  return (await caches.keys()).filter(key => /^orbit-shell-v\d+$/.test(key) && !KEEP_CACHES.has(key) && version(key) < version(CACHE))
    .sort((a, b) => version(a) - version(b));
}

// Multiple tabs may start the same update before the first import completes.
// Serialize different builds so a slow older download cannot publish last.
let warming;
async function storeShell(root) {
  if (root.status !== 200 || root.redirected || !root.headers.get("Content-Type")?.includes("text/html")) throw new Error("shell");
  const html = await root.clone().text();
  if (warming?.html === html) return warming.task;
  const task = (warming?.task || Promise.resolve()).catch(() => undefined).then(() => writeShell(root, html));
  warming = {html, task};
  try { await task; }
  finally { if (warming?.task === task) warming = undefined; }
}

async function writeShell(root, html) {
  const cache = await caches.open(CACHE);
  const assets = [...new Set(html.match(/\/assets\/[A-Za-z0-9_.-]+\.(?:js|css)/g) || [])];
  const routes = html.match(/<meta\b[^>]*\bname=["']orbit-pages["'][^>]*>/i)?.[0];
  if (!/<link\b[^>]*\bhref=["']\/assets\/[\w.-]+\.css["']/i.test(html) ||
      !/<script\b[^>]*\bsrc=["']\/assets\/index-[\w-]+\.js["']/i.test(html) ||
      !routes || !/\/assets\/[\w.-]+\.js/.test(routes)) throw new Error("incomplete shell");
  // Precache exactly the boot script referenced by this HTML, including its
  // revision. A bare script from older builds is never a versioned fallback.
  const boot = html.match(/<script\b[^>]*\bsrc=["'](\/boot\.js(?:\?v=\d+)?)["']/i)?.[1];
  if (!boot) throw new Error("missing boot");
  assets.unshift(boot);
  const previous = await cache.match("/");
  const existing = new Set((await cache.keys()).map(key => key.url));
  const missing = assets.filter(path => !existing.has(new URL(path, self.location.origin).href));
  if (!missing.length && previous && await previous.text() === html) return;
  // Reuse only exact immutable URLs from Orbit's previous shell. Never copy
  // account data, HTML, expiring signed links or content from unrelated caches.
  const oldKey = missing.length && (await olderShells()).pop();
  const old = oldKey && await caches.open(oldKey);
  // Leave bandwidth for an interactive request during installation. Never
  // cache a login page, redirect or HTML fallback as a JavaScript module.
  async function download() {
    while (missing.length) {
      const path = missing.shift();
      let res = old && HASHED_BUNDLE.test(path) && await old.match(path);
      if (!res || !isBundle(path, res)) res = await fetch(path, {redirect: "error", priority: "low"});
      if (!isBundle(path, res)) throw new Error("invalid bundle");
      await cache.put(path, res);
    }
  }
  await Promise.all(Array.from({length: Math.min(missing.length, 3)}, download));
  await cache.put("/", root);
}

async function precacheShellAndBundle() {
  const cache = await caches.open(CACHE);
  // A missing favicon must not prevent a complete app from going offline.
  async function icon(path) {
    const response = await fetch(path, {redirect: "error", priority: "low", signal: AbortSignal.timeout?.(3500)});
    if (response.status === 200 && /^image\//i.test(response.headers.get("Content-Type") || "")) {
      await cache.put(path, response);
    }
  }
  await Promise.all([
    fetch("/", {cache: "no-cache", redirect: "error", priority: "low"}).then(storeShell),
    ...ICONS.map(path => icon(path).catch(() => undefined)),
  ]);
}

self.addEventListener("install", (event) => {
  event.waitUntil(precacheShellAndBundle().then(() => self.skipWaiting()));
});

// Old versions also cached passcode-protected guest pages by URL. Remove
// only these network responses, keeping members' offline travel packs.
function requiresFreshAccess(url) {
  return url.pathname.startsWith("/api/public/") || url.pathname.startsWith("/api/pwa/push/") || url.pathname === "/api/pwa/status" ||
    /^\/api\/trips\/\d+\/expense-summary-share$/.test(url.pathname);
}

// Same projection as offlineVault.ts. Only modify freshly parsed cache data.
const LOCAL_CALENDAR = "X-Orbit-Local-Calendar";
function localConflicts(blocks) {
  if (!Array.isArray(blocks)) return;
  for (const block of blocks) {
    if (block.kind !== "focus" || block.track !== "human") continue;
    block.local_conflict ??= block.conflict && blocks.some(other =>
      other !== block && other.track === "human" && other.start < block.end && block.start < other.end);
    block.conflict = block.local_conflict;
  }
}
function stripDeliveryLinks(data) {
  localConflicts(data.schedule);
  localConflicts(data.today_schedule);
  if (Array.isArray(data.free_slots)) {
    data.free_slots = [];
    data.free_slots_unchecked = true;
  }
  for (const day of data.days || []) {
    if (!Array.isArray(day.blocks)) continue;
    localConflicts(day.blocks);
    if ("conflict_count" in day) {
      day.conflict_count = day.blocks.filter(b => b.track === "human" && b.conflict).length;
    }
  }
  if (data.user) data.user.ics_path = "";
  for (const channel of data.channels || []) channel.webhook_url = "";
  return data;
}

async function forgetGuestSnapshots() {
  for (const bucket of [DATA_CACHE, FILES_CACHE]) {
    if (!(await caches.has(bucket))) continue;
    const cache = await caches.open(bucket);
    for (const key of await cache.keys()) {
      const url = new URL(key.url);
      if (requiresFreshAccess(url)) await cache.delete(key);
      if (bucket === DATA_CACHE && (url.pathname === "/api/state" || url.pathname === "/api/me" ||
          /^\/api\/schedule\/(week|month)$/.test(url.pathname))) {
        // A previous migration stripped links but retained temporary busy flags.
        const epoch = accountEpoch;
        const hit = await cache.match(key);
        if (!hit || hit.headers.has(LOCAL_CALENDAR)) continue;
        const data = await hit.json().catch(() => null);
        if (epoch === accountEpoch && data && typeof data === "object") {
          const headers = new Headers(hit.headers);
          headers.set("X-Orbit-Links-Stripped", "1");
          headers.set(LOCAL_CALENDAR, "1");
          const fresh = await cache.match(key);
          if (!fresh || fresh.headers.has(LOCAL_CALENDAR) || epoch !== accountEpoch) continue;
          await cache.put(key, new Response(JSON.stringify(stripDeliveryLinks(data)), { headers }));
        }
      }
    }
  }
}

// Already-open tabs may still request their old route modules. Keep only
// hashed public code from the previous shell, never a previous inbox or HTML.
async function retireShells() {
  const old = await olderShells();
  const previous = old.pop();
  await Promise.all(old.map(key => caches.delete(key)));
  if (!previous) return;
  const cache = await caches.open(previous);
  for (const req of await cache.keys()) {
    const url = new URL(req.url);
    if (url.origin !== self.location.origin || url.search || !HASHED_BUNDLE.test(url.pathname)) {
      await cache.delete(req);
    }
  }
}

self.addEventListener("activate", (event) => {
  event.waitUntil(
    retireShells().then(() => forgetGuestSnapshots().catch(() => undefined))
      .then(() => self.clients.claim()).then(recheckNotices),
  );
});

self.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data && data.type === "ORBIT_CLEAR_OFFLINE") {
    event.waitUntil(
      clearPrivateCaches().catch(() => undefined),
    );
  } else if (data.type === "ORBIT_HIDE_NOTICES") {
    accountEpoch += 1;
    event.waitUntil(closeNotices());
  } else if (data.type === "ORBIT_RETIRE_PUSH") {
    if (validOwner(data.owner) && validOwner(data.subscription)) {
      for (const retired of inFlightNotices) retired.add(data.owner + ":" + data.subscription);
    }
  } else if (data.type === "ORBIT_RECHECK_NOTICES") {
    noticeRevision++;
    event.waitUntil(recheckNotices());
  }
});

function bytesToBase64(bytes) {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function canonicalFileUrl(urlObj) {
  const copy = new URL(urlObj.toString());
  copy.searchParams.delete("download");
  copy.hash = "";
  return copy.toString();
}

function isBinaryVaultPath(pathname) {
  return (
    /^\/api\/trips\/\d+\/documents\/[^/]+\/file$/.test(pathname) ||
    /^\/api\/chat\/attachments\/[^/]+$/.test(pathname)
  );
}

function isCacheableApiPath(pathname) {
  if (!pathname.startsWith("/api/")) return false;
  if (/^\/api\/trips\/\d+\/(?:watches|ingest)(?:\/|$)/.test(pathname)) return false;
  if (pathname.startsWith("/api/public/trip-expense-summary/") || /^\/api\/trips\/\d+\/expense-summary-share$/.test(pathname)) return false;
  // Week/month need the page's calendar fingerprint. A URL match alone
  // cannot authorize old banners, blocks and totals after a workspace update.
  if (/^\/api\/schedule\/(focus-timer|week|month)$/.test(pathname)) return false;
  if (pathname === "/api/events/stream" || pathname.startsWith("/api/pwa/notifications/pull")) return false;
  if (isBinaryVaultPath(pathname)) return false;
  return (
    pathname === "/api/me" ||
    pathname === "/api/state" ||
    pathname.startsWith("/api/trips/") ||
    pathname.startsWith("/api/schedule/") ||
    pathname.startsWith("/api/tasks/") ||
    pathname.startsWith("/api/trash")
  );
}

const temporaryShares = new Map();
const SHARE_TTL = 5 * 60 * 1000;
function freshShare(data) {
  return data && Number.isFinite(data.ts) && Date.now() >= data.ts && Date.now() - data.ts < SHARE_TTL;
}

async function consumeShare(request) {
  const epoch = accountEpoch;
  const empty = () => new Response(null, {status: 204});
  const id = new URL(request.url).searchParams.get("delivery");
  if (!id || !/^[0-9a-f-]{36}$/.test(id)) return empty();
  if (await temporaryDevice()) {
    const data = temporaryShares.get(id);
    temporaryShares.delete(id);
    return epoch === accountEpoch && freshShare(data) &&
      String(data.owner) === request.headers.get("X-Orbit-Share-Owner") ? Response.json(data) : empty();
  }
  const cache = await caches.open(DATA_CACHE);
  const key = SHARE_INBOX_KEY + "?delivery=" + id;
  const hit = await cache.match(key);
  if (!hit || !await cache.delete(key)) return empty();
  const data = await hit.json();
  if (!freshShare(data) || epoch !== accountEpoch ||
      String(data.owner) !== request.headers.get("X-Orbit-Share-Owner")) return empty();
  return Response.json(data);
}

async function temporaryDevice() {
  try { return !!await (await caches.open("orbit-device-v1")).match("/__orbit_temporary__"); }
  catch { return true; }
}

async function handleShareTarget(request) {
  const epoch = accountEpoch;
  const id = crypto.randomUUID();
  const redirect = (error = "") => Response.redirect(new URL(
    "/?shared=1&delivery=" + id + (error ? "&share_error=" + error : ""), self.location.origin), 303);
  try {
    // Pending imports belong with account snapshots, not with versioned public JS.
    const temporary = await temporaryDevice();
    const cache = temporary ? null : await caches.open(DATA_CACHE);
    const form = await request.formData();
    const files = form.getAll("media").filter(file => file && typeof file.arrayBuffer === "function" && (file.name || file.size));
    if (files.length > 1) return redirect("multiple");
    if (temporary && files.length) return redirect("temporary");
    // Bind volatile shares to the current session even without a cached snapshot.
    const me = await cache?.match("/api/me") ?? await fetch(new URL("/api/me", self.location.origin), {
      credentials: "same-origin", cache: "no-store", headers: temporary ? {"X-Orbit-Temporary": "1"} : {},
    });
    const owner = me.ok && (await me.json()).user?.id;
    if (!owner || epoch !== accountEpoch) return redirect();
    const title = String(form.get("title") || "").trim();
    const text = String(form.get("text") || "").trim();
    const sharedUrl = String(form.get("url") || "").trim();
    const joinedText = [title, text, sharedUrl].filter(Boolean).join("\n");
    let filename = "";
    let imageDataUrl = "";
    const [media] = files;
    if (media) {
      if (!media.size) return redirect("empty");
      let mime = media.type.toLowerCase();
      if (!mime || mime === "application/octet-stream") {
        const ext = media.name.split(".").pop().toLowerCase();
        mime = ({jpeg: "image/jpeg", jpg: "image/jpeg", png: "image/png", webp: "image/webp", pdf: "application/pdf"})[ext];
      }
      if (!["application/pdf", "image/png", "image/jpeg", "image/webp"].includes(mime)) return redirect("format");
      const pdf = mime === "application/pdf";
      if (media.size > (pdf ? 15 : 8) * 1024 * 1024) return redirect(pdf ? "pdf" : "image");
      filename = media.name || "shared." + mime.split("/")[1];
      imageDataUrl = "data:" + mime + ";base64," + bytesToBase64(new Uint8Array(await media.arrayBuffer()));
    }
    if (epoch !== accountEpoch || (!joinedText && !imageDataUrl)) return redirect();
    const share = {text: joinedText, filename, image_data_url: imageDataUrl, ts: Date.now(), owner, id};
    if (cache) {
      const previous = (await cache.keys()).filter(key => new URL(key.url).pathname === SHARE_INBOX_KEY);
      for (const key of previous) {
        const saved = await cache.match(key);
        const ts = Number(saved?.headers.get("X-Orbit-Shared-At"));
        if (!freshShare({ts})) await cache.delete(key);
      }
      if (epoch === accountEpoch) {
        await cache.put(SHARE_INBOX_KEY + "?delivery=" + id, Response.json(share, {
          headers: {"X-Orbit-Shared-At": String(share.ts)},
        }));
      }
    } else {
      for (const [key, value] of temporaryShares) if (!freshShare(value)) temporaryShares.delete(key);
      if (temporaryShares.size >= 20) return redirect();
      temporaryShares.set(id, share);
    }
  } catch {
    // The recipient will show how to resend a missing share.
  }
  return redirect();
}

const accessDenied = (status) => [401, 403, 404].includes(status);
let accountEpoch = 0;

async function clearPrivateCaches() {
  accountEpoch += 1;
  temporaryShares.clear();
  await Promise.all([closeNotices(), caches.delete(DATA_CACHE), caches.delete(FILES_CACHE)]);
}

async function purgeTripCache(prefix, visibleUrls = null) {
  const files = await caches.open(FILES_CACHE);
  const keys = await files.keys();
  await Promise.all(keys.filter((req) => {
    const url = new URL(req.url);
    return url.pathname.startsWith(prefix + "/documents/") && (!visibleUrls || !visibleUrls.has(url.pathname));
  }).map((req) => files.delete(req)));
  if (visibleUrls) return;
  const data = await caches.open(DATA_CACHE);
  await Promise.all((await data.keys()).filter((req) => {
    const path = new URL(req.url).pathname;
    return path === prefix || path.startsWith(prefix + "/") || (prefix.startsWith("/api/trips/") && path === "/api/state");
  }).map((req) => data.delete(req)));
}

async function handleDenied(url, status) {
  if (!accessDenied(status)) return;
  if (status === 401 && !url.pathname.startsWith("/api/public/")) {
    await clearPrivateCaches();
    return;
  }
  const trip = url.pathname.match(/^((?:\/api\/trips\/\d+|\/api\/public\/trip-coop\/[^/]+))(?:\/|$)/);
  if (isBinaryVaultPath(url.pathname)) {
    const files = await caches.open(FILES_CACHE);
    await files.delete(canonicalFileUrl(url), {ignoreSearch: true});
    if (trip) {
      const cache = await caches.open(DATA_CACHE);
      const hub = trip[1] + (trip[1].startsWith("/api/trips/") ? "/hub" : "");
      await cache.delete(url.origin + hub);
    }
  } else if (trip) {
    await purgeTripCache(trip[1]);
  } else {
    const cache = await caches.open(DATA_CACHE);
    await cache.delete(url.toString());
  }
}

// Recheck the current workspace even if a late download recreated a revoked
// file or hub after cleanup. Keep in sync with offlineVault.canReadTrip.
async function canReadTrip(pathname) {
  const id = pathname.match(/^\/api\/trips\/(\d+)\//)?.[1];
  if (!id) return true;
  const cache = await caches.open(DATA_CACHE);
  const state = await (await cache.match("/api/state"))?.json();
  const me = await (await cache.match("/api/me"))?.json();
  if (!state?.user?.id || state.user.id !== me?.user?.id ||
      !state.projects.some(p => p.domain === "trip" && p.id === Number(id))) return false;
  if (!isBinaryVaultPath(pathname)) return true;
  const hub = await (await cache.match("/api/trips/" + id + "/hub"))?.json();
  return !!hub?.documents?.some(doc => new URL(doc.file_url, self.location.origin).pathname === pathname);
}

async function handleBinaryVaultFetch(req, url) {
  const epoch = accountEpoch;
  const key = canonicalFileUrl(url);
  const cache = await caches.open(FILES_CACHE);
  let res;
  try {
    res = await fetch(req, { cache: "no-store" });
  } catch (error) {
    const cached = epoch === accountEpoch && await cache.match(key);
    if (!cached || !await canReadTrip(url.pathname) || epoch !== accountEpoch) throw error;
    const headers = new Headers(cached.headers);
    headers.set("X-Orbit-Offline", "1");
    if (url.searchParams.get("download") === "1") headers.set("Content-Disposition", "attachment");
    return new Response(cached.body, { status: 200, headers });
  }
  if (!res.ok) {
    if (epoch === accountEpoch) await handleDenied(url, res.status);
  } else if (epoch === accountEpoch && res.status === 200) {
    const blob = await res.clone().blob();
    if (!await canReadTrip(url.pathname).catch(() => false) || epoch !== accountEpoch) return res;
    const headers = new Headers(res.headers);
    headers.delete("Cache-Control");
    headers.set("X-Orbit-Bytes", String(blob.size));
    headers.set("X-Orbit-Cached-At", String(Date.now()));
    await cache.put(key, new Response(blob, { status: 200, headers })).catch(() => undefined);
    if (epoch === accountEpoch && !await canReadTrip(url.pathname).catch(() => false)) {
      await cache.delete(key);
    }
  }
  return res;
}

async function handleApiDataFetch(req, url) {
  const epoch = accountEpoch;
  let cache = await caches.open(DATA_CACHE);
  const cleanKey = new URL(url);
  cleanKey.hash = "";
  const keyStr = cleanKey.toString();
  let res;
  try {
    res = await fetch(req, {cache: "no-store"});
  } catch (err) {
    if (epoch !== accountEpoch) throw err;
    // A dated response also contains a full workspace. Only the page may
    // overlay its calendar fields after validating them against current access.
    const hit = await cache.match(url.pathname === "/api/state" ? url.origin + "/api/state" : keyStr);
    if (!hit || !await canReadTrip(url.pathname) || epoch !== accountEpoch) throw err;
    const headers = new Headers(hit.headers);
    headers.set("X-Orbit-Offline", "1");
    if (url.pathname === "/api/state" || url.pathname === "/api/me") {
      const data = stripDeliveryLinks(await hit.json());
      if (url.pathname === "/api/state") {
        const me = await cache.match("/api/me");
        if (!me || (await me.json()).user?.id !== data.user?.id) throw err;
      }
      if (epoch !== accountEpoch) throw err;
      return new Response(JSON.stringify(data), { status: 200, headers });
    }
    return new Response(hit.body, {status: 200, headers});
  }
  if (!res.ok) {
    if (epoch === accountEpoch) await handleDenied(url, res.status);
    return res;
  }
  if (epoch !== accountEpoch) return res;
  // The page serializes workspace writes across tabs. Never overwrite that
  // canonical copy from a raw fetch, a filtered read or a late worker reply.
  if (url.pathname === "/api/state" && (!url.search || req.headers.get("X-Orbit-Workspace") === "page")) return res;
  // Only the page can order trip snapshots by request start across tabs.
  if (/^\/api\/trips\/\d+\/hub$/.test(url.pathname)) return res;
  try {
    let body = await res.clone().text();
    if (epoch !== accountEpoch) return res;
    const trip = url.pathname.match(/^(\/api\/trips\/\d+)\/hub$|^(\/api\/public\/trip-coop\/[^/]+)$/);
    if (trip) {
      const hub = JSON.parse(body);
      delete hub.recoverable_attachments;
      body = JSON.stringify(hub);
      if (Array.isArray(hub.documents) || hub.locked === true) {
        const visible = new Set((hub.documents || []).map((doc) => new URL(doc.file_url, url.origin).pathname));
        await purgeTripCache(trip[1] || trip[2], visible);
      }
    }
    if (url.pathname === "/api/me" || url.pathname === "/api/state") {
      const snapshot = stripDeliveryLinks(JSON.parse(body));
      body = JSON.stringify(snapshot);
      const current = snapshot.user?.id;
      const prev = await cache.match(url.origin + "/api/me");
      const previousId = prev && (await prev.json()).user?.id;
      if (epoch !== accountEpoch) return res;
      if (previousId && current && previousId !== current) {
        if (url.pathname === "/api/state") return res;
        await clearPrivateCaches();
        if (url.pathname === "/api/me") {
          // The page can no longer compare the former /me after this worker
          // replaces it. Signal the handoff without exposing either user ID.
          const headers = new Headers(res.headers);
          headers.set("X-Orbit-Session-Changed", "1");
          res = new Response(res.body, { status: res.status, headers });
        }
        cache = await caches.open(DATA_CACHE);
      }
    }
    const headers = {"Content-Type": "application/json", "X-Orbit-Cached-At": String(Date.now()), "X-Orbit-Offline": "1"};
    headers["X-Orbit-Links-Stripped"] = "1";
    headers[LOCAL_CALENDAR] = "1";
    await cache.put(keyStr, new Response(body, { status: 200, headers }));
  } catch {
    /* Cache/quota errors must not change an authoritative network response. */
  }
  return res;
}

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);

  if (url.origin !== self.location.origin) return;

  // Android / Desktop Web Share Target POST receiver
  if (req.method === "POST" && url.pathname === "/share-target") {
    event.respondWith(handleShareTarget(req));
    return;
  }

  // A new authenticated session replaces every previous account's private offline state.
  if (req.method === "POST" && /^\/api\/auth\/(login|register|demo)$/.test(url.pathname)) {
    event.respondWith(fetch(req).then(async (res) => {
      if (res.ok) await clearPrivateCaches();
      return res;
    }));
    return;
  }

  // Clear private offline caches automatically on sign-out
  if (req.method === "POST" && url.pathname === "/api/auth/logout") {
    event.respondWith(
      fetch(req).then(async (res) => {
        if (res.ok || res.status === 401) await clearPrivateCaches().catch(() => undefined);
        return res;
      }),
    );
    return;
  }

  // One-time synthetic inbox read for shared payload
  if (req.method === "GET" && url.pathname === SHARE_INBOX_KEY) {
    event.respondWith(consumeShare(req));
    return;
  }

  if (req.method !== "GET") return;
  if (requiresFreshAccess(url) || req.headers.get("X-Orbit-Temporary") === "1") {
    event.respondWith(fetch(req, {cache:"no-store"}));
    return;
  }

  // Keep versioned motion clips in the browser's media cache so native byte-range
  // requests reach the server and Safari can seek without a second buffered copy.
  if (url.pathname.startsWith("/companions/motion/") && /\.(?:webm|mov)$/.test(url.pathname)) return;

  // 1. Binary PDFs, photos, and chat attachments (check access online; fall back only when disconnected)
  if (isBinaryVaultPath(url.pathname)) {
    if (url.pathname.startsWith("/api/chat/attachments/") && url.searchParams.get("recovery") === "1") {
      event.respondWith(fetch(req, {cache: "no-store"}));
      return;
    }
    event.respondWith(temporaryDevice().then((on) => on ? fetch(req, {cache:"no-store"}) : handleBinaryVaultFetch(req, url)));
    return;
  }

  // 2. Read-only JSON API snapshots (network-first with offline cache fallback)
  if (isCacheableApiPath(url.pathname)) {
    event.respondWith(temporaryDevice().then((on) => on ? fetch(req, {cache:"no-store"}) : handleApiDataFetch(req, url)));
    return;
  }

  if (url.pathname.startsWith("/api/")) return;

  // This script blocks HTML parsing. Only an exact, versioned boot can
  // bypass the network. Keep unversioned pages network-first for upgrades.
  if (url.pathname === "/boot.js" && /^\?v=\d+$/.test(url.search)) {
    const fresh = fetch(req, {redirect: "error", priority: "low"});
    event.waitUntil(fresh.then(res => {
      if (!isBundle(url.pathname, res)) return;
      const copy = res.clone();
      return caches.open(CACHE).then(cache => cache.put(req, copy));
    }).catch(() => undefined));
    event.respondWith(caches.open(CACHE).then(cache => cache.match(req)).catch(() => undefined)
      .then(hit => hit && isBundle(url.pathname, hit) ? hit : fresh));
    return;
  }

  // 3. Immutable hashed Vite bundles (`/assets/*`): cache-first for instant cold-boot
  if (url.pathname.startsWith("/assets/")) {
    event.respondWith(
      caches.match(req).then((hit) => {
        if (hit && isBundle(url.pathname, hit)) return hit;
        return fetch(req).then((res) => {
          if (isBundle(url.pathname, res)) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => undefined);
          }
          return res;
        });
      }),
    );
    return;
  }

  // A background shell refresh must not block the online navigation.
  if (url.pathname === "/" && !url.search) {
    const response = fetch(req);
    event.waitUntil(response.then(res => storeShell(res.clone())).catch(() => undefined));
    event.respondWith(response.catch(() => caches.match("/").then(hit => hit || Response.error())));
    return;
  }
  // 4. Dynamic manifest, companion sprites, and other SPA navigations
  const staticAsset =
    url.pathname === "/boot.js" ||
    url.pathname === "/manifest.webmanifest" ||
    url.pathname.startsWith("/icons/") ||
    url.pathname.startsWith("/companions/") ||
    /\.(?:svg|png|webp|jpg|jpeg|woff2|json)$/i.test(url.pathname);

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok && staticAsset && (url.pathname !== "/boot.js" || isBundle(url.pathname, res))) {
          const copy = res.clone();
          caches.open(CACHE).then((cache) => cache.put(req, copy)).catch(() => undefined);
        }
        return res;
      })
      .catch(() =>
        caches.match(req).then((hit) => hit || (req.mode === "navigate" || url.pathname === "/" ? caches.match("/") : Response.error())),
      ),
  );
});

// Serialize only OS writes. An older clear (including its badge update) must
// finish before a newly signed-in account publishes its first notification.
let noticeWrites = Promise.resolve();
function writeNotices(change) {
  const task = noticeWrites.then(change);
  noticeWrites = task.catch(() => undefined);
  return task;
}

function closeNotices() {
  return writeNotices(async () => {
    try {
      for (const item of await self.registration.getNotifications()) item.close();
    } catch { /* best effort on older browsers */ }
    try { await self.navigator?.clearAppBadge?.(); } catch { /* optional */ }
  });
}

const validNotice = id => typeof id === "string" && /^(wp\.[\w-]{32}|dp\.[1-9]\d{0,17})$/.test(id);
const validOwner = id => Number.isSafeInteger(id) && id > 0;
const noticeAllowed = () => globalThis.Notification?.permission === undefined || Notification.permission === "granted";

async function checkDisplayedNotices() {
  const epoch = accountEpoch;
  const entries = await self.registration.getNotifications();
  if (!entries.length || epoch !== accountEpoch) return;
  const temporary = await temporaryDevice();
  if (epoch !== accountEpoch) return;
  if (temporary || !noticeAllowed()) return closeNotices();
  // Never submit keys supplied by a tab. Only inspect OS notifications this
  // registration still owns, without sending their titles, bodies or routes.
  const keys = new Set();
  for (const item of entries) {
    if (validNotice(item.data?.notice)) keys.add(item.data.notice);
    else item.close();
  }
  const ids = [...keys];
  for (let i = 0; i < ids.length && epoch === accountEpoch; i += 48) {
    const batch = ids.slice(i, i + 48);
    const response = await fetch("/api/pwa/push/active", {
      cache: "no-store", credentials: "same-origin", redirect: "error",
      headers: { "X-Orbit-Notices": batch.join(",") }, signal: globalThis.AbortSignal?.timeout?.(5000),
    });
    if (response.status === 401 && epoch === accountEpoch && !reviewAgain) {
      // A session can expire with no workspace tab left to send a sign-out.
      // Retire only the original snapshot, never a new account's arrivals.
      for (const item of entries) item.close();
      return;
    }
    if (!response.ok) return;
    const { active, owner } = await response.json();
    if (epoch !== accountEpoch || reviewAgain || !validOwner(owner) || !Array.isArray(active) ||
        active.some(id => !batch.includes(id))) return;
    const retired = new Set(batch.filter(id => !active.includes(id)));
    if (!retired.size) continue;
    // A newer notice can reuse the same tag while this check is in flight.
    // Close by the original opaque key only. The workspace owns its badge.
    const current = await self.registration.getNotifications();
    if (epoch !== accountEpoch || reviewAgain) return;
    for (const item of current) if (retired.has(item.data?.notice)) item.close();
  }
}

let noticeReview, reviewAgain, noticeRevision = 0;
function recheckNotices() {
  if (noticeReview) {
    reviewAgain = true;
    return noticeReview;
  }
  // Coalesce tabs and retain one trailing check for changes during a request.
  noticeReview = (async () => {
    do {
      reviewAgain = false;
      await checkDisplayedNotices().catch(() => undefined); // Offline is not a revocation.
    } while (reviewAgain);
    noticeReview = undefined;
  })();
  return noticeReview;
}

// A page can close visible copies, but not a click, a delayed response or an
// OS handoff in progress. Scope revocations to those operations only. Never
// persist account/device identifiers in a notification or the worker cache.
const inFlightNotices = new Set();
async function trackNotice(run) {
  const retired = new Set();
  inFlightNotices.add(retired);
  try {
    return await run(payload => retired.has(payload.owner + ":" + payload.subscription_id));
  } finally {
    inFlightNotices.delete(retired);
  }
}

async function resolveNotice(notice, epoch, display, retired, claim) {
  if (!validNotice(notice) || await temporaryDevice() || !noticeAllowed() || epoch !== accountEpoch) return;
  // A refresh can invalidate the response already in flight. Retry once
  // without claiming a second delivery, then decline an unstable destination.
  for (let attempt = 0; attempt < 2; attempt++) {
    const revision = noticeRevision;
    const pickup = display && !attempt;
    const res = await fetch("/api/pwa/push/resolve", {
      cache: "no-store", credentials: "same-origin", redirect: "error",
      headers: { "X-Orbit-Notice": notice, "X-Orbit-Display": pickup ? "1" : "0",
        ...(pickup ? { "X-Orbit-Handoff": "1" } : {}) },
      signal: globalThis.AbortSignal?.timeout?.(15_000),
    });
    if (!res.ok) return;
    const payload = await res.json();
    if (!validOwner(payload.owner) || await temporaryDevice() || !noticeAllowed() || epoch !== accountEpoch) return;
    if (retired(payload)) return;
    if (pickup) claim = payload;
    if (claim && (claim.owner !== payload.owner || claim.subscription_id !== payload.subscription_id)) return;
    if (revision === noticeRevision) return { ...payload, handoff: claim?.handoff };
  }
}

// Never store a receipt in OS notification data, a URL or an offline cache.
// Losing this POST leaves the outcome unknown and must not repeat the alert.
async function reportHandoff(payload, result, epoch, retired) {
  const proof = payload.handoff;
  if (!proof?.token || !proof.csrf || await temporaryDevice() || epoch !== accountEpoch || retired(payload)) return;
  await fetch("/api/pwa/push/handoff", {
    method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error",
    headers: { "X-Orbit-Handoff": proof.token, "X-Orbit-CSRF": proof.csrf, "X-Orbit-Result": result },
    signal: globalThis.AbortSignal?.timeout?.(5000),
  });
}

const delivering = new Map(), newestTag = new Map();
let deliveryOrder = 0;
async function receivePush(event) {
  const epoch = accountEpoch;
  const notice = event.data?.json()?.notice;
  if (!validNotice(notice) || !notice.startsWith("wp.")) return;
  const key = epoch + ":" + notice;
  if (delivering.has(key)) return delivering.get(key);
  const order = ++deliveryOrder;
  const delivery = trackNotice(retired => displayPush(notice, epoch, order, retired));
  delivering.set(key, delivery);
  try {
    await delivery;
  } finally {
    delivering.delete(key);
    if (!delivering.size) newestTag.clear();
  }
}

async function displayPush(notice, epoch, order, retired, previous) {
  const payload = await resolveNotice(notice, epoch, !previous, retired, previous);
  if (!payload || epoch !== accountEpoch) return;
  const revision = noticeRevision;
  const independent = payload.tag === "orbit-quick-import" || payload.tag === "orbit-briefing";
  const tag = independent ? payload.tag + "-" + notice : payload.tag || "orbit-push";
  if (newestTag.get(tag) > order) return;
  newestTag.set(tag, order);
  const shown = await writeNotices(async () => {
    if (await temporaryDevice() || !noticeAllowed() || epoch !== accountEpoch || newestTag.get(tag) !== order) return false;
    if (retired(payload)) return false;
    if (revision !== noticeRevision) return "retry";
    try {
      await self.registration.showNotification(payload.title || "Orbit", {
        body: payload.body || "", icon: "/icons/icon-192.png", badge: "/icons/icon-192.png",
        tag, data: { notice },
      });
    } catch {
      return "rejected";
    }
    if (epoch !== accountEpoch) return false; // Pending account cleanup runs next.
    if (retired(payload)) {
      // The OS may have committed after the page's sweep. Even offline, close
      // only this handle, never its same-tag replacement or the workspace badge.
      for (const item of await self.registration.getNotifications()) {
        if (item.data?.notice === notice) item.close();
      }
      return false;
    }
    if (!noticeAllowed() || revision !== noticeRevision) return true; // Recheck the visible copy below.
    try {
      if (payload.badge > 0) await self.navigator?.setAppBadge?.(payload.badge);
      else await self.navigator?.clearAppBadge?.();
    } catch { /* optional */ }
    return true;
  });
  // Reverify outside the write queue so sign-out never waits for the network.
  if (shown === "retry" && !previous) return displayPush(notice, epoch, order, retired, payload);
  if (shown === true || shown === "rejected") {
    await Promise.all([
      reportHandoff(payload, shown === true ? "accepted" : "rejected", epoch, retired).catch(() => undefined),
      shown === true && recheckNotices(),
    ]);
  }
}

self.addEventListener("push", (event) => {
  event.waitUntil(receivePush(event).catch(() => undefined));
});

// Guest links and other same-origin applications are not workspaces. Ask
// candidate tabs if they are signed in before sending any private destination.
async function noticeClients(clients) {
  const candidates = clients.filter(client => {
    const url = new URL(client.url);
    return url.origin === self.location.origin && url.pathname === "/" && "focus" in client
      && !url.hash.includes("=") && (!url.search || /^\?trip_reminder=\d+$/.test(url.search));
  });
  if (typeof MessageChannel === "undefined") return [];
  const ready = await Promise.all(candidates.map(client => new Promise(resolve => {
    const { port1, port2 } = new MessageChannel();
    const timer = setTimeout(() => finish(false), 300);
    function finish(ok) {
      clearTimeout(timer);
      port1.close();
      resolve(ok);
    }
    port1.onmessage = event => finish(event.data);
    try { client.postMessage({ type: "ORBIT_NAV_PROBE" }, [port2]); }
    catch { finish(false); }
  })));
  return candidates.map((client, index) => ({ client, owner: ready[index] }));
}

let navigationRequest = 0;
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const epoch = accountEpoch;
  const request = ++navigationRequest;
  event.waitUntil(trackNotice(async retired => {
    const notice = event.notification.data?.notice;
    if (!validNotice(notice) || await temporaryDevice() || !noticeAllowed() || epoch !== accountEpoch) return;
    // Resolve only after potentially slow tab probes. Nothing in the probes
    // discloses which notification was clicked or the intended destination.
    const list = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const tabs = await noticeClients(list);
    if (epoch !== accountEpoch || request !== navigationRequest) return;
    const payload = await resolveNotice(notice, epoch, false, retired);
    if (!payload || retired(payload) || epoch !== accountEpoch || request !== navigationRequest ||
        !/^\/(?:\?trip_reminder=\d+)?#[a-z]+$/.test(payload.url)) return;
    const revision = noticeRevision;
    // A cold window gets only the opaque handle, in the fragment. Never put
    // itinerary identifiers or a notification credential in a request URL.
    const flight = payload.flight && payload.url.endsWith("#trips");
    const client = tabs.find(tab => tab.owner === payload.owner)?.client;
    if (client) {
      try {
        client.postMessage({ type: "ORBIT_NAV", url: flight ? "/#trips" : payload.url, owner: payload.owner,
          ...(flight ? { notice } : {}) });
        return await client.focus();
      } catch { /* The tab closed while the notification was being resolved. */ }
    }
    if (!retired(payload) && noticeAllowed() && epoch === accountEpoch && request === navigationRequest && revision === noticeRevision) {
      return self.clients.openWindow(flight ? "/#trips?notice=" + notice : payload.url);
    }
  }).catch(() => undefined));
});
