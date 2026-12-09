const CACHE = "orbit-shell-v41";
const SHARE_INBOX_KEY = "/__orbit_share_inbox__";
const SHELL = [
  "/",
  "/boot.js",
  "/favicon.svg",
  "/icons/icon-192.png",
  "/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))),
    ).then(() => self.clients.claim()),
  );
});

function bytesToBase64(bytes) {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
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

self.addEventListener("fetch", (event) => {
  const req = event.request;
  const url = new URL(req.url);

  // Android / Desktop Web Share Target POST receiver
  if (req.method === "POST" && url.origin === self.location.origin && url.pathname === "/share-target") {
    event.respondWith(handleShareTarget(req));
    return;
  }

  // One-time synthetic inbox read for shared payload
  if (req.method === "GET" && url.origin === self.location.origin && url.pathname === SHARE_INBOX_KEY) {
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
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/") || url.pathname === "/manifest.webmanifest") return;
  const guestLink = url.searchParams.has("meet") || url.searchParams.has("trip") || url.searchParams.has("trip_coop") || url.searchParams.has("portal") || url.searchParams.has("ledger") || url.searchParams.has("project");
  const shellAsset =
    url.pathname === "/" ||
    url.pathname.startsWith("/assets/") ||
    url.pathname.startsWith("/icons/") ||
    url.pathname.endsWith(".svg");

  event.respondWith(
    fetch(req)
      .then((res) => {
        if (res.ok && shellAsset && !guestLink && !/\bno-store\b/i.test(res.headers.get("Cache-Control") || "")) {
          const copy = res.clone();
          caches.open(CACHE).then((cache) => cache.put(req, copy)).catch(() => undefined);
        }
        return res;
      })
      .catch(() => caches.match(req).then((hit) => hit || caches.match("/"))),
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
