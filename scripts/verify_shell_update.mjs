// Run with node scripts/verify_shell_update.mjs after a production build.
// Exercise the real worker against an isolated cache, including a partial update.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { runInNewContext } from "node:vm";

const root = "https://orbit.invalid";
const index = readFileSync(process.env.ORBIT_ACCEPTANCE_DIST
  ? resolve(process.env.ORBIT_ACCEPTANCE_DIST, "index.html")
  : new URL("../web/dist/index.html", import.meta.url), "utf8");
const sw = readFileSync(new URL("../web/public/sw.js", import.meta.url), "utf8");
const boot = index.match(/src="(\/boot\.js(?:\?v=\d+)?)"/)[1];
const entry = index.match(/\/assets\/index-[\w-]+\.js/)[0];
const trip = index.match(/\/assets\/TripsView-[\w-]+\.js/)[0];
const next = "/assets/TripsView-newbuild.js";
const replacement = index.replaceAll(trip, next);
const handlers = {};
const self = {skipWaiting: async () => {}, location: {origin: root}, addEventListener: (name, fn) => { handlers[name] = fn; }};
const stores = new Map();
const absolute = value => new URL(value.url || value, root).href;
const caches = {
  keys: async () => [...stores.keys()],
  delete: async name => stores.delete(name),
  async open(name) {
    if (!stores.has(name)) stores.set(name, new Map());
    const map = stores.get(name);
    return {
      keys: async () => [...map.keys()].map(url => ({url})),
      addAll: urls => Promise.all(urls.map(async path => {
        const res = await fetch(path);
        if (!res.ok) throw new Error("missing static asset");
        map.set(absolute(path), res);
      })),
      match: async path => map.get(absolute(path))?.clone(),
      put: async (path, response) => map.set(absolute(path), response),
      delete: async path => map.delete(absolute(path)),
    };
  },
};
const html = value => new Response(value, {headers: {"Content-Type":"text/html"}});
let broken = true;
let downloads = 0;
let failIcon = false;
let invalidBoot = false;
let releaseBoot;
const fetch = async path => {
  if (path.url) return new Promise(resolve => { releaseBoot = resolve; });
  if (path === "/") return html(index);
  if (invalidBoot && path === boot) return html("bad boot");
  const file = new URL(path, root).pathname;
  if (file.endsWith(".png") || file.endsWith(".svg")) return new Response("icon", {
    status: failIcon && path === "/favicon.svg?v=center" ? 404 : 200,
    headers: {"Content-Type": file.endsWith(".png") ? "image/png" : "image/svg+xml"},
  });
  if (path.startsWith("/assets/")) downloads++;
  if (path === next && broken) return html("temporary gateway response");
  return new Response("code", {headers: {"Content-Type": path.split("?")[0].endsWith(".js") ? "text/javascript; charset=utf-8" : "text/css"}});
};
const {storeShell, retireShells, name, inbox, consumeShare} = runInNewContext(
  sw + "\n;({storeShell, retireShells, name:CACHE, inbox:DATA_CACHE, consumeShare})",
  {caches, fetch, self, URL, Response, AbortSignal},
);
const cache = await caches.open(name);
await storeShell(html(index));
assert.ok(await cache.match(entry));
assert.ok(await cache.match(trip));
const before = downloads;
await storeShell(html(index));
assert.equal(downloads, before);
await assert.rejects(storeShell(html("<html>maintenance</html>")));
await assert.rejects(storeShell(html(index.replace(/<meta name="orbit-pages"[^>]+>/, '<meta name="orbit-pages" content="">'))));
await assert.rejects(storeShell(html(index.replace(`src="${entry}"`, 'src="/unavailable.js"'))));
await assert.rejects(storeShell(html(replacement)));
assert.equal(await (await cache.match("/")).text(), index);
assert.ok(!await cache.match(next));
broken = false;
await storeShell(html(replacement));
assert.equal(await (await cache.match("/")).text(), replacement);
assert.ok(await cache.match(next));
assert.ok(await cache.match(trip));

await caches.open("orbit-shell-v1");
const previous = await caches.open("orbit-shell-v2");
for (const path of ["/", "/__orbit_share_inbox__", "/assets/TripsView-previous.js", "/assets/TripsView-previous.js?private=1"]) {
  await previous.put(path, html("old"));
}
const other = await caches.open("other-app");
await other.put("/", html("leave me"));
const shared = await caches.open(inbox);
const request = new Request(root + "/__orbit_share_inbox__?delivery=11111111-1111-1111-1111-111111111111",
  {headers: {"X-Orbit-Share-Owner":"7"}});
const share = {owner:7, ts:Date.now(), text:"sample"};
await shared.put(request, Response.json(share));
await retireShells();
assert.equal((await (await consumeShare(request)).json()).text, "sample");
assert.equal((await consumeShare(request)).status, 204);
await shared.put(request, Response.json({...share, ts: Date.now() - 310_000}));
assert.equal((await consumeShare(request)).status, 204);
assert.ok(!stores.has("orbit-shell-v1"));
assert.ok(await other.match("/"));
assert.deepEqual((await previous.keys()).map(r=>r.url), [root + "/assets/TripsView-previous.js"]);
console.log("Warm cache, interrupted upgrade, retry, old tab, single-use shares, timeout and cache isolation checks passed.");

// Simulate a second worker with the same content hashes. Keep a bad bundle and
// an unrelated origin cache around to catch blind cross-cache hits.
const old = await caches.open("orbit-shell-v3");
const assets = [...new Set(index.match(/\/assets\/[\w.-]+\.(?:js|css)/g))];
for (const asset of assets) {
  await old.put(asset, asset === trip ? html("wrong") : await cache.match(asset));
  await cache.delete(asset);
}
await other.put(trip, new Response("unrelated", {headers: {"Content-Type":"text/javascript"}}));
downloads = 0;
await Promise.all([storeShell(html(index)), storeShell(html(index))]);
const reusedDownloads = downloads;
console.log("Concurrent refresh downloads:", reusedDownloads, "for", assets.length, "assets with 1 invalid previous file");
assert.equal(await (await cache.match(trip)).text(), "code");
function install() {
  let done;
  handlers.install({waitUntil(task) { done = task; }});
  return done;
}
failIcon = true;
const installed = await install().then(() => true, () => false);
console.log("Install with one unavailable optional icon:", installed);
assert.equal(reusedDownloads, 1);
assert.ok(installed);
assert.ok(await cache.match(boot));
assert.ok(await cache.match("/icons/icon-192.png?v=center"));
assert.ok(await cache.match("/icons/dusk.svg?v=center"));
assert.ok(!await cache.match("/favicon.svg?v=center"));
failIcon = false;
invalidBoot = true;
await cache.delete(boot);
await assert.rejects(install());
console.log("Optional icon isolation, required boot validation and concurrent shell reuse OK.");

// Never let a slow boot fetch hold back an exact version already available offline.
const bootV1 = "/boot.js?v=100";
const bootV2 = "/boot.js?v=200";
const code = body => new Response(body, {headers: {"Content-Type":"text/javascript"}});
await cache.put(bootV1, code("v1"));
function requestBoot(path) {
  let response, completion;
  handlers.fetch({
    request: new Request(root + path),
    waitUntil(task) { completion = task; },
    respondWith(task) { response = task; },
  });
  return {response, completion};
}
const warm = requestBoot(bootV1);
assert.equal(await (await warm.response).text(), "v1");
releaseBoot(html("wrong content type"));
await warm.completion;
assert.equal(await (await cache.match(bootV1)).text(), "v1");
const cold = requestBoot(bootV2);
releaseBoot(code("v2"));
assert.equal(await (await cold.response).text(), "v2");
await cold.completion;
assert.equal(await (await cache.match(bootV2)).text(), "v2");
console.log("Versioned parser-blocking boot: immediate exact match, invalid refresh ignored, new revision isolated.");
