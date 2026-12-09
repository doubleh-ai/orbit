const CACHE = "orbit-shell-v43";
const DATA_CACHE = "orbit-offline-data-v1";
const FILES_CACHE = "orbit-offline-files-v1";
const KEEP_CACHES = new Set([CACHE, DATA_CACHE, FILES_CACHE]);
const SHARE_INBOX_KEY = "/__orbit_share_inbox__";
const SHELL = [
  "/",
  "/boot.js",
  "/favicon.svg",
  "/icons/icon-192.png",
  "/icons/apple-touch-icon.png",
];

async function precacheShellAndBundle() {
  const cache = await caches.open(CACHE);
  await cache.addAll(SHELL);
  try {
    const rootRes = await cache.match("/");
    if (rootRes) {
      const html = await rootRes.clone().text();
      const assetMatches = html.match(/\/assets\/[A-Za-z0-9_.-]+\.(?:js|css)/g) || [];
      const uniqueAssets = Array.from(new Set(assetMatches));
      if (uniqueAssets.length > 0) {
        await Promise.all(uniqueAssets.map((asset) => cache.add(asset).catch(() => undefined)));
      }
    }
  } catch {
    /* bundle assets will also cache dynamically on fetch */
  }
}

self.addEventListener("install", (event) => {
  event.waitUntil(precacheShellAndBundle().then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => !KEEP_CACHES.has(k)).map((k) => caches.delete(k))),
    ).then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data && data.type === "ORBIT_CLEAR_OFFLINE") {
    event.waitUntil(
      Promise.all([caches.delete(DATA_CACHE), caches.delete(FILES_CACHE)]).catch(() => undefined),
    );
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
    /^\/api\/public\/trip-coop\/[^/]+\/documents\/[^/]+\/file$/.test(pathname) ||
    /^\/api\/chat\/attachments\/[^/]+$/.test(pathname)
  );
}

function isCacheableApiPath(pathname) {
  if (!pathname.startsWith("/api/")) return false;
  if (pathname === "/api/events/stream" || pathname.startsWith("/api/pwa/notifications/pull")) return false;
  if (isBinaryVaultPath(pathname)) return false;
  return (
    pathname === "/api/me" ||
    pathname === "/api/state" ||
    pathname === "/api/pwa/status" ||
    pathname.startsWith("/api/trips/") ||
    pathname.startsWith("/api/schedule/") ||
    pathname.startsWith("/api/tasks/") ||
    pathname.startsWith("/api/trash") ||
    pathname.startsWith("/api/public/")
  );
}

async function handleShareTarget(request) {
  try {
    const form = await request.formData();
    const title = String(form.get("title") || "").trim();
    const text = String(form.get("text") || "").trim();
    const sharedUrl = String(form.get("url") || "").trim();
    const joinedText = [title, text, sharedUrl].filter(Boolean).join("\n");
    let filename = "";
    let imageDataUrl = "";
    const media = form.get("media");
    if (media && typeof media === "object" && "arrayBuffer" in media) {
      const buf = new Uint8Array(await media.arrayBuffer());
      if (buf.byteLength > 0 && buf.byteLength <= 4_200_000) {
        const mime = media.type || "image/png";
        filename = media.name || "shared-image.png";
        imageDataUrl = `data:${mime};base64,${bytesToBase64(buf)}`;
      }
    }
    const cache = await caches.open(CACHE);
    await cache.put(
      SHARE_INBOX_KEY,
      new Response(JSON.stringify({ text: joinedText, filename, image_data_url: imageDataUrl, ts: Date.now() }), {
        headers: { "Content-Type": "application/json" },
      }),
    );
  } catch {
    /* ignore malformed share payload */
  }
  return Response.redirect("/?shared=1", 303);
}

async function handleBinaryVaultFetch(req, url) {
  const key = canonicalFileUrl(url);
  const wantDownload = url.searchParams.get("download") === "1";
  const cache = await caches.open(FILES_CACHE);
  const cached = await cache.match(key);
  if (cached) {
    if (!wantDownload) return cached;
    const headers = new Headers(cached.headers);
    if (!headers.has("Content-Disposition")) {
      headers.set("Content-Disposition", "attachment");
    }
    return new Response(cached.body, { status: cached.status, headers });
  }
  const res = await fetch(req);
  if (res.ok) {
    const clone = res.clone();
    const blob = await clone.blob();
    const headers = new Headers(res.headers);
    headers.delete("Cache-Control");
    headers.set("X-Orbit-Bytes", String(blob.size));
    headers.set("X-Orbit-Cached-At", String(Date.now()));
    await cache.put(key, new Response(blob, { status: 200, headers })).catch(() => undefined);
  }
  return res;
}

async function handleApiDataFetch(req, url) {
  const cache = await caches.open(DATA_CACHE);
  const cleanKey = new URL(url.toString());
  cleanKey.hash = "";
  const keyStr = cleanKey.toString();
  try {
    const res = await fetch(req);
    if (res.ok) {
      const bodyText = await res.clone().text();
      const headers = {
        "Content-Type": res.headers.get("Content-Type") || "application/json",
        "X-Orbit-Cached-At": String(Date.now()),
        "X-Orbit-Offline": "1",
      };
      await cache.put(keyStr, new Response(bodyText, { status: 200, headers })).catch(() => undefined);
      if (url.pathname === "/api/state" && url.search) {
        await cache.put(`${url.origin}/api/state`, new Response(bodyText, { status: 200, headers })).catch(() => undefined);
      }
    }
    return res;
  } catch (err) {
    let hit = await cache.match(keyStr);
    if (!hit && url.pathname === "/api/state" && url.search) {
      hit = await cache.match(`${url.origin}/api/state`);
    }
    if (hit) return hit;
    throw err;
  }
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

  // Clear private offline caches automatically on sign-out
  if (req.method === "POST" && url.pathname === "/api/auth/logout") {
    event.respondWith(
      fetch(req).finally(() =>
        Promise.all([caches.delete(DATA_CACHE), caches.delete(FILES_CACHE)]).catch(() => undefined),
      ),
    );
    return;
  }

  // One-time synthetic inbox read for shared payload
  if (req.method === "GET" && url.pathname === SHARE_INBOX_KEY) {
    event.respondWith(
      caches.open(CACHE).then(async (cache) => {
        const hit = await cache.match(SHARE_INBOX_KEY);
        if (!hit) return new Response(null, { status: 204 });
        await cache.delete(SHARE_INBOX_KEY);
        return hit;
      }),
    );
    return;
  }

  if (req.method !== "GET") return;

  // 1. Binary PDFs, photos, and chat attachments (cache-first for instant offline open)
  if (isBinaryVaultPath(url.pathname)) {
    event.respondWith(handleBinaryVaultFetch(req, url));
    return;
  }

  // 2. Read-only JSON API snapshots (network-first with offline cache fallback)
  if (isCacheableApiPath(url.pathname)) {
    event.respondWith(handleApiDataFetch(req, url));
    return;
  }

  if (url.pathname.startsWith("/api/")) return;

  // 3. Immutable hashed Vite bundles (`/assets/*`): cache-first for instant cold-boot
  if (url.pathname.startsWith("/assets/")) {
    event.respondWith(
      caches.match(req).then((hit) => {
        if (hit) return hit;
        return fetch(req).then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => undefined);
          }
          return res;
        });
      }),
    );
    return;
  }

  // 4. App shell, dynamic manifest, companion sprites, and SPA navigations
  const staticAsset =
    url.pathname === "/" ||
    url.pathname === "/boot.js" ||
    url.pathname === "/manifest.webmanifest" ||
    url.pathname.startsWith("/icons/") ||
    url.pathname.startsWith("/companions/") ||
    /\.(?:svg|png|webp|jpg|jpeg|woff2|json)$/i.test(url.pathname);

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok && staticAsset) {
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

self.addEventListener("push", (event) => {
  let payload = { title: "Orbit", body: "", url: "/#triage", badge: 0, tag: "orbit-push" };
  try {
    if (event.data) {
      const parsed = event.data.json();
      payload = { ...payload, ...parsed };
    }
  } catch {
    try {
      payload.body = event.data ? event.data.text() : "";
    } catch {
      /* ignore */
    }
  }
  event.waitUntil(
    (async () => {
      try {
        if (self.navigator && typeof self.navigator.setAppBadge === "function") {
          if (payload.badge > 0) await self.navigator.setAppBadge(payload.badge);
          else if (typeof self.navigator.clearAppBadge === "function") await self.navigator.clearAppBadge();
        }
      } catch {
        /* badge API optional */
      }
      await self.registration.showNotification(payload.title || "Orbit", {
        body: payload.body || "",
        icon: "/icons/icon-192.png",
        badge: "/icons/icon-192.png",
        tag: payload.tag || "orbit-push",
        data: { url: payload.url || "/#triage" },
      });
    })(),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = (event.notification.data && event.notification.data.url) || "/#triage";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
      for (const client of list) {
        if (new URL(client.url).origin === self.location.origin && "focus" in client) {
          client.postMessage({ type: "ORBIT_NAV", url: targetUrl });
          return client.focus();
        }
      }
      return self.clients.openWindow(targetUrl);
    }),
  );
});
