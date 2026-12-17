// Run with node scripts/verify_push_ownership.mjs after installing web dev dependencies.
// Execute production code against isolated browser doubles. No network, push providers or disk state.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { MessageChannel } from "node:worker_threads";

const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
const source = (path) => readFileSync(new URL("../web/" + path, import.meta.url), "utf8");
const receipt = { owner: 4, title: "Verified", body: "For this account", badge: 3, url: "/?trip_reminder=21#trips" };
const wp = "wp." + "a".repeat(32);
const dp = "dp.17";

function browser() {
  const shown = [];
  const nav = {
    setAppBadge: async n => { nav.badge = n; },
    clearAppBadge: async () => { nav.badge = 0; },
  };
  const reg = {
    getNotifications: async () => shown.filter(n => !n.closed),
    showNotification: async (title, options) => {
      shown.push({ title, ...options, close() { this.closed = true; } });
    },
  };
  return { shown, nav, reg };
}

async function workerTest() {
  const { shown, nav, reg } = browser();
  const handlers = {}, opened = [], messages = [], windows = [];
  let temporary = false, allowed = true, offline = false, reply = receipt, calls = 0, hold;
  const self = {
    registration: reg, navigator: nav, location: { origin: "https://app.invalid" },
    addEventListener: (name, fn) => { handlers[name] = fn; },
    clients: {
      matchAll: async () => windows, openWindow: async url => opened.push(url), claim: async () => {},
    },
  };
  const caches = {
    keys: async () => [], has: async () => false, delete: async () => true,
    open: async () => ({ match: async () => temporary, delete: async () => true }),
  };
  const fetch = async (url, opts) => {
    calls++;
    assert.equal(url, "/api/pwa/push/resolve");
    assert.equal(opts.cache, "no-store");
    assert.equal(opts.credentials, "same-origin");
    assert.ok([wp, dp].includes(opts.headers["X-Orbit-Notice"]));
    if (offline) throw new Error("offline");
    if (hold) await hold();
    return { ok: allowed, json: async () => reply };
  };
  runInNewContext(source("public/sw.js"), { self, caches, fetch, URL, MessageChannel, setTimeout, clearTimeout });
  const run = (kind, fields) => {
    let waiting;
    handlers[kind]({ ...fields, waitUntil(p) { waiting = p; } });
    return waiting;
  };
  const push = (notice = wp) => run("push", { data: { json: () => ({ notice, title: "Untrusted", url: "/#work" }) } });
  const click = (notice = wp) => run("notificationclick", {
    notification: { data: { notice, url: "https://other.invalid/" }, close() {} },
  });
  const clear = () => run("message", { data: { type: "ORBIT_CLEAR_OFFLINE" } });
  await push(null);
  await push(dp);
  await click(null);
  temporary = true;
  await push();
  await click();
  assert.equal(calls, 0);
  temporary = false;
  offline = true;
  await push();
  await click();
  offline = false;
  allowed = false;
  await push();
  await click();
  assert.equal(opened.length + shown.length, 0);
  allowed = true;
  await push();
  assert.equal(shown[0].title, receipt.title);
  assert.deepEqual({ ...shown[0].data }, { notice: wp });
  assert.equal(nav.badge, receipt.badge);
  await reg.showNotification("Old client", { data: { url: "/#triage" } });
  await run("activate", {});
  assert.ok(shown.pop().closed);
  assert.ok(!shown[0].closed);
  assert.equal(nav.badge, receipt.badge);
  reply = { ...receipt, url: "https://untrusted.invalid/" };
  await click();
  assert.equal(opened.length, 0);
  reply = { ...receipt, flight: { item_id: 19 } };
  await click();
  assert.equal(opened.pop(), "/#trips?notice=" + wp);
  reply = receipt;
  await click();
  assert.deepEqual(opened, [receipt.url]);
  windows.push({ url: self.location.origin + "/", postMessage(message, ports) {
    if (message.type === "ORBIT_NAV_PROBE") ports[0].postMessage(receipt.owner);
    else messages.push(message);
  }, focus() {} });
  await click(dp);
  assert.deepEqual({ ...messages[0] }, { type: "ORBIT_NAV", owner: receipt.owner, url: receipt.url });
  allowed = false;
  await click(dp);
  assert.equal(messages.length, 1);
  allowed = true;
  await run("message", { data: { type: "ORBIT_HIDE_NOTICES" } });
  assert.ok(shown[0].closed);
  assert.equal(nav.badge, 0);
  // An authorized response arriving after sign-out must never render or navigate.
  for (const action of [push, click]) {
    let release, signal;
    const started = new Promise(resolve => { signal = resolve; });
    hold = () => new Promise(resolve => { release = resolve; signal(); });
    const pending = action();
    await started;
    await clear();
    release();
    await pending;
  }
  assert.equal(shown.length, 1);
  assert.equal(messages.length, 1);
  assert.equal(nav.badge, 0);
}

async function directTest() {
  const { shown, nav, reg } = browser();
  const store = new Map(), direct = {}, selected = [];
  let check = async () => ({ owner: receipt.owner, active: [dp] });
  const reviewed = [];
  const pickups = [], resolutions = [], reports = [];
  let loseReport = false, rejectConstructor = false;
  let list = () => [{ notice: dp, title: "Untrusted" }]; // Older server includes message text.
  let epoch = "A", temporary = false, calls = 0, reply = receipt, duringResolve, removed = 0;
  const api = async (path, method, body, headers, signal) => {
    calls++;
    if (path === "/api/pwa/push/handoff") {
      reports.push({ method, body, headers: { ...headers }, bounded: signal?.ms > 0 && signal.ms <= 15_000 });
      if (loseReport) throw new Error("receipt response lost");
      return {};
    }
    if (path === "/api/pwa/push/active") {
      reviewed.push(headers["X-Orbit-Notices"]);
      return check();
    }
    if (path === "/api/pwa/push/pull?client_id=local-device") {
      pickups.push({ ...headers });
      return { items: list() };
    }
    assert.equal(path, "/api/pwa/push/resolve");
    resolutions.push({ ...headers });
    return duringResolve ? (await duringResolve(headers)) ?? reply : reply;
  };
  class ApiError extends Error {
    constructor(status) { super(); this.status = status; }
  }
  const modules = {
    "./api": { api, ApiError }, "./devicePrivacy": { isTemporaryDevice: () => temporary },
    "./offlineVault": { currentOfflineEpoch: () => epoch },
  };
  const localStorage = {
    setItem: (key, value) => store.set(key, value),
    getItem: key => store.get(key) || null, removeItem: key => store.delete(key),
  };
  class Notification {
    static permission = "granted";
    constructor(title, options) {
      if (rejectConstructor) throw new TypeError("browser refused");
      Object.assign(this, { title, ...options });
      shown.push(this);
    }
    close() { this.closed = true; this.onclose?.(); }
  }
  nav.serviceWorker = { getRegistration: async () => reg };
  reg.pushManager = { getSubscription: async () => ({ unsubscribe: () => { removed++; } }) };
  const window = { Notification, focus() {}, location: { assign: url => selected.push(url) } };
  const compiled = ts.transpileModule(source("src/directPush.ts"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  const crypto = {};
  runInNewContext(compiled.outputText, {
    exports: direct, require: name => modules[name], navigator: nav, window, Notification, localStorage, crypto,
    AbortSignal: { timeout: ms => ({ ms }) },
  });
  const pull = direct.pullDirectNotifications;
  store.set(direct.DIRECT_PUSH_KEY, "local-device");
  assert.equal(await pull(), 0);
  direct.setPushOwner(4);
  direct.rememberPushSubscription(22, epoch);
  assert.equal(direct.pushLogoutHeaders()["X-Orbit-Push-Subscription"], "22");
  temporary = true;
  assert.equal(await pull(), 0);
  temporary = false;
  nav.onLine = false;
  assert.equal(await pull(), 0);
  assert.equal(calls, 0);
  nav.onLine = true;
  reply = { ...receipt, owner: 5 };
  assert.equal(await pull(), 0);
  reply = receipt;
  assert.equal(await pull(), 1);
  assert.equal(shown[0].title, receipt.title);
  assert.deepEqual({ ...shown[0].data }, { notice: dp });
  const primary = { id: 22, mode: "webpush", client_id: "" };
  // A primary Web Push subscription may still have another active Direct route.
  direct.reconcileDirectFallback([primary, { id: 29, mode: "direct", client_id: "local-device" }], epoch);
  direct.reconcileDirectFallback([{ ...primary, client_id: "local-device" }], epoch);
  direct.reconcileDirectFallback([primary], "outdated");
  assert.equal(direct.getSavedDirectClientId(), "local-device");
  duringResolve = () => { epoch = "B"; direct.setPushOwner(5); };
  assert.equal(await pull(), 0);
  assert.equal(shown.length, 1);
  assert.equal(direct.getSavedDirectClientId(), "");
  assert.equal(direct.localSubscriptionId(), undefined);
  duringResolve = null;
  direct.setPushOwner(4);
  const sw = nav.serviceWorker;
  delete nav.serviceWorker;
  assert.equal(await pull(), 1);
  reply = { ...receipt, owner: 5 };
  shown[1].onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(selected.length, 0);
  reply = receipt;
  assert.equal(await pull(), 1);
  shown[2].onclick();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(selected, [receipt.url]);
  assert.deepEqual(reviewed, [dp, dp]);

  // Page-owned notifications survive a failed refresh and stale withdrawals.
  const settle = () => new Promise(resolve => setImmediate(resolve));
  let release;
  check = () => new Promise(resolve => { release = resolve; });
  assert.equal(await pull(), 1);
  const visible = shown.at(-1);
  check = async () => ({ owner: receipt.owner, active: [dp] });
  direct.recheckNotices();
  release({ owner: receipt.owner, active: [] });
  await settle();
  assert.ok(!visible.closed);
  for (const unavailable of [
    async () => { throw new Error("offline"); },
    async () => ({ owner: 5, active: [] }),
  ]) {
    check = unavailable;
    direct.recheckNotices();
    await settle();
    assert.ok(!visible.closed);
  }
  nav.serviceWorker = { controller: { postMessage() { throw new Error("retired worker"); } } };
  check = async () => ({ owner: receipt.owner, active: [] });
  direct.recheckNotices();
  await settle();
  assert.equal(visible.closed, true);
  assert.ok(reviewed.every(key => key === dp));

  // A deferred list only advertises handles. Losing the connection before a
  // claim must leave the entire batch available to the next authenticated poll.
  const claim = id => ({ "X-Orbit-Notice": id, "X-Orbit-Display": "1", "X-Orbit-Client": "local-device", "X-Orbit-Handoff": "1" });
  const read = id => ({ "X-Orbit-Notice": id });
  assert.deepEqual(resolutions[0], claim(dp));
  assert.ok(resolutions.some(headers => !headers["X-Orbit-Display"]));
  nav.serviceWorker = sw;
  const pending = new Set(["dp.31", "dp.32"]);
  list = () => [...pending].map(notice => ({ notice }));
  duringResolve = () => { nav.onLine = false; throw new TypeError("disconnected before claim"); };
  assert.equal(await pull(), 0);
  assert.equal(pending.size, 2);
  nav.onLine = true;
  const fetchItem = headers => {
    const id = headers["X-Orbit-Notice"];
    if (headers["X-Orbit-Display"] && !pending.delete(id)) throw new ApiError(404);
    return { ...receipt, url: "/?trip_reminder=" + id.slice(3) + "#trips" };
  };
  duringResolve = fetchItem;
  assert.equal(await pull(), 2);
  assert.deepEqual(resolutions.slice(-2), [claim("dp.31"), claim("dp.32")]);
  assert.equal(await pull(), 0);

  // Without secure randomness there is no proof of which tab claimed a copy.
  pending.add("dp.33");
  pending.add("dp.34");
  duringResolve = headers => { fetchItem(headers); throw new Error("timed out, still nominally online"); };
  assert.equal(await pull(), 0);
  duringResolve = fetchItem;
  assert.equal(await pull(), 1);
  assert.deepEqual(resolutions.slice(-2), [claim("dp.33"), claim("dp.34")]);
  // The original tab can prove its interrupted read once. Process it before
  // any newer same-tag entry. A failed OS handoff is never a lost read.
  crypto.randomUUID = () => "00000000-0000-4000-8000-000000000001";
  pending.add("dp.55");
  duringResolve = headers => { fetchItem(headers); throw new TypeError("lost response"); };
  assert.equal(await pull(), 0);
  const lost = resolutions.at(-1);
  pending.add("dp.56");
  duringResolve = headers => {
    if (headers["X-Orbit-Notice"] === "dp.55") {
      assert.deepEqual({ ...headers }, lost);
      return receipt;
    }
    return fetchItem(headers);
  };
  assert.equal(await pull(), 2);
  assert.deepEqual(resolutions.slice(-2).map(h => h["X-Orbit-Notice"]), ["dp.55", "dp.56"]);
  const handoff = reg.showNotification;
  reg.showNotification = () => { throw new Error("ambiguous OS handoff"); };
  pending.add("dp.57");
  assert.equal(await pull(), 0);
  const after = resolutions.length;
  reg.showNotification = handoff;
  assert.equal(await pull(), 0);
  assert.equal(resolutions.length, after);
  // The server may have committed the claim just as the network goes away.
  pending.add("dp.60");
  duringResolve = headers => {
    const item = fetchItem(headers);
    nav.onLine = false;
    return item;
  };
  assert.equal(await pull(), 0);
  const proof = resolutions.at(-1);
  nav.onLine = true;
  duringResolve = headers => {
    assert.deepEqual({ ...headers }, proof);
    return receipt;
  };
  assert.equal(await pull(), 1, "recover a claim interrupted before browser handoff");
  assert.equal(await pull(), 0);

  // The device has claimed an envelope but is still checking the OS tray.
  // A sync or network failure here must preserve the one-use proof and the
  // unclaimed tail of the batch. A newer visible alert always wins.
  const getVisible = reg.getNotifications;
  for (const [index, mode] of ["sync", "disconnect", "newer", "revoked"].entries()) {
    const first = "dp." + (200 + 2 * index), next = "dp." + (201 + 2 * index);
    const before = shown.length;
    let firstClaim;
    pending.add(first);
    pending.add(next);
    duringResolve = headers => {
      if (headers["X-Orbit-Notice"] !== first) return fetchItem(headers);
      if (pending.delete(first)) firstClaim = { ...headers };
      else assert.deepEqual({ ...headers }, firstClaim);
      return { ...receipt, tag: "orbit-trip-123" };
    };
    reg.getNotifications = async () => {
      if (mode === "disconnect") nav.onLine = false;
      if (mode === "revoked") Notification.permission = "denied";
      if (mode !== "disconnect") direct.recheckNotices();
      return mode === "newer" ? [{tag:"orbit-trip-123", data:{notice:next}}] : [];
    };
    const recoverable = mode === "sync" || mode === "disconnect";
    assert.equal(await pull(), mode === "newer" ? 1 : 0);
    if (recoverable) assert(pending.has(next));
    nav.onLine = true;
    Notification.permission = "granted";
    reg.getNotifications = getVisible;
    assert.equal(await pull(), recoverable ? 2 : mode === "revoked" ? 1 : 0);
    assert.deepEqual(shown.slice(before).map(n => n.data.notice), recoverable ? [first, next] : [next]);
    assert.equal(await pull(), 0);
  }

  // A handoff which succeeded while the network dropped must not be erased
  // or repeated. A revoked device is still removed immediately.
  duringResolve = fetchItem;
  for (const revoked of [false, true]) {
    pending.add(revoked ? "dp.62" : "dp.61");
    reg.showNotification = async (...args) => {
      await handoff(...args);
      if (revoked) Notification.permission = "denied";
      else nav.onLine = false;
    };
    assert.equal(await pull(), revoked ? 0 : 1);
    assert.equal(!!shown.at(-1).closed, revoked);
    Notification.permission = "granted";
    nav.onLine = true;
    reg.showNotification = handoff;
    assert.equal(await pull(), 0);
  }

  // Two tabs receive different deferred lists. The old response must not
  // overwrite a newer same-tag notice by completing out of order.
  const another = {};
  runInNewContext(compiled.outputText, {
    exports: another, require: name => modules[name], navigator: nav, window, Notification, localStorage, crypto,
  });
  another.setPushOwner(4);
  let queue = Promise.resolve();
  nav.locks = { request: (name, callback) => {
    const job = queue.then(() => callback({ name }));
    queue = job.catch(() => {});
    return job;
  }};
  pending.add("dp.63");
  let start, finish;
  const started = new Promise(done => { start = done; });
  const held = new Promise(done => { finish = done; });
  duringResolve = async headers => {
    const item = fetchItem(headers);
    if (headers["X-Orbit-Notice"] === "dp.63") { start(); await held; }
    return item;
  };
  const firstTab = pull();
  await started;
  pending.add("dp.64");
  const secondTab = another.pullDirectNotifications();
  await settle();
  finish();
  assert.deepEqual(await Promise.all([firstTab,secondTab]), [1,1]);
  assert.deepEqual(shown.slice(-2).map(n=>n.data.notice), ["dp.63","dp.64"]);
  for (const locks of [undefined, { request: async () => { throw new Error("denied"); } }]) {
    nav.locks = locks;
    const [old, next] = locks ? ["dp.101", "dp.102"] : ["dp.99", "dp.100"];
    let resume, reached;
    const ready = new Promise(done => { reached = done; });
    const delay = new Promise(done => { resume = done; });
    duringResolve = async headers => {
      const item = fetchItem(headers);
      if (headers["X-Orbit-Notice"] === old) { reached(); await delay; }
      return { ...item, tag: "orbit-test" };
    };
    const before = shown.length;
    pending.add(old);
    const first = pull();
    await ready;
    pending.add(next);
    assert.equal(await another.pullDirectNotifications(), 1);
    resume();
    assert.equal(await first, 0);
    assert.deepEqual(shown.slice(before).map(n => n.data.notice), [next]);
  }
  duringResolve = fetchItem;
  // A browser can expose Web Locks while refusing to grant one. Only
  // pre-callback failures may fall back to the server's per-item claim.
  pending.add("dp.65");
  nav.locks.request = async () => { throw new Error("locks disabled"); };
  assert.equal(await pull(), 1);
  nav.locks.request = (_name, callback) => callback();
  pending.add("dp.66");
  const beforeHandoff = resolutions.length;
  reg.showNotification = () => { throw new Error("ambiguous handoff"); };
  assert.equal(await pull(), 0);
  assert.equal(resolutions.length, beforeHandoff+1);
  reg.showNotification = handoff;
  delete nav.locks;
  delete crypto.randomUUID;
  pending.add("dp.40"); pending.add("dp.41");
  duringResolve = headers => { pending.delete("dp.40"); return fetchItem(headers); };
  assert.equal(await pull(), 1);
  assert.deepEqual(resolutions.slice(-2), [claim("dp.40"), claim("dp.41")]);

  // A state change while the display response is in flight invalidates its
  // contents. The follow-up is read-only, and cannot resurrect a withdrawal.
  const beforeChange = shown.length;
  pending.add("dp.35");
  duringResolve = headers => {
    if (!headers["X-Orbit-Display"]) throw new Error("withdrawn");
    direct.recheckNotices();
    nav.badge = 0;
    return fetchItem(headers);
  };
  assert.equal(await pull(), 0);
  assert.deepEqual(resolutions.slice(-2), [claim("dp.35"), read("dp.35")]);
  assert.equal(shown.length, beforeChange);
  assert.equal(nav.badge, 0);

  // A workspace refresh during OS display already supplied a newer badge.
  pending.add("dp.36");
  duringResolve = fetchItem;
  const show = reg.showNotification;
  reg.showNotification = async (...args) => { await show(...args); direct.recheckNotices(); };
  assert.equal(await pull(), 1);
  assert.equal(nav.badge, 0);
  reg.showNotification = show;

  // Without a worker, the latest click wins. The clicked item has been
  // closed, so a withdrawal must invalidate even an empty notification list.
  delete nav.serviceWorker;
  pending.add("dp.37"); pending.add("dp.38"); pending.add("dp.39");
  check = async () => ({ owner: receipt.owner, active: ["dp.37", "dp.38", "dp.39"] });
  assert.equal(await pull(), 3);
  const [slow, fast, revoked] = shown.slice(-3);
  let resume;
  duringResolve = headers => headers["X-Orbit-Notice"] === "dp.37"
    ? new Promise(done => { resume = () => done(fetchItem(headers)); }) : fetchItem(headers);
  slow.onclick();
  fast.onclick();
  await settle();
  resume();
  await settle();
  assert.deepEqual(resolutions.slice(-2), [read("dp.37"), read("dp.38")]);
  assert.deepEqual(selected, [receipt.url, "/?trip_reminder=38#trips"]);
  duringResolve = headers => {
    direct.recheckNotices();
    duringResolve = () => { throw new Error("withdrawn"); };
    return fetchItem(headers);
  };
  revoked.onclick();
  await settle();
  assert.deepEqual(resolutions.slice(-2), [read("dp.39"), read("dp.39")]);
  assert.deepEqual(selected, [receipt.url, "/?trip_reminder=38#trips"]);
  for (const headers of pickups) assert.deepEqual(headers, { "X-Orbit-Pickup": "deferred" });

  // Claiming an envelope never proves display. Report only the actual browser
  // handoff, bound to its original user and device. Legacy responses have no proof.
  assert.deepEqual(reports, []);
  const token = "a".repeat(43);
  const nonce = "00000000-0000-4000-8000-000000000002";
  crypto.randomUUID = () => nonce;
  const report = result => ({
    method: "POST", body: undefined, bounded: true,
    headers: { "X-Orbit-Handoff": token, "X-Orbit-Result": result },
  });
  const deliver = headers => ({
    ...fetchItem(headers), subscription_id: 22, ...(headers["X-Orbit-Display"] ? { handoff: { token } } : {}),
  });
  nav.serviceWorker = sw;
  for (const [i, mode] of [
    "ok", "reject", "lost", "offline", "switch", "replace", "revalidate", "wrong-device", "wrong-owner", "denied",
  ].entries()) {
    const notice = "dp." + (300 + i);
    pending.add(notice);
    const before = resolutions.length;
    const mismatch = mode === "wrong-owner" || mode === "wrong-device";
    const recheck = mode === "revalidate" || mismatch;
    duringResolve = headers => {
      const result = deliver(headers);
      if (recheck && headers["X-Orbit-Display"]) direct.recheckNotices();
      if (mode === "wrong-device" && !headers["X-Orbit-Display"]) result.subscription_id++;
      if (mode === "wrong-owner" && !headers["X-Orbit-Display"]) result.owner++;
      return result;
    };
    loseReport = mode === "lost";
    let attempts = 0;
    reg.showNotification = async (...args) => {
      attempts++;
      if (mode === "denied") Notification.permission = "denied";
      if (mode === "reject" || mode === "denied") throw new TypeError("browser refused");
      await handoff(...args);
      if (mode === "offline") nav.onLine = false;
      if (mode === "switch") direct.setPushOwner(5);
      if (mode === "replace") direct.rememberPushSubscription(23, epoch);
    };
    const displayed = await pull();
    await settle();
    if (mode === "denied") Notification.permission = "granted";
    nav.onLine = true;
    if (mode === "switch") direct.setPushOwner(4);
    if (mode === "replace") direct.rememberPushSubscription(22, epoch);
    assert.equal(await pull(), 0, mode);
    const take = { ...claim(notice), "X-Orbit-Pickup-Id": nonce };
    assert.deepEqual(resolutions.slice(before), recheck ? [take, read(notice)] : [take], mode);
    assert.equal(attempts, mismatch ? 0 : 1, mode);
    if (["ok", "lost", "revalidate"].includes(mode)) assert.equal(displayed, 1, mode);
    if (mode === "reject" || mode === "denied") assert.equal(displayed, 0);
    const expected = ["switch", "replace", "offline", "wrong-device", "wrong-owner"].includes(mode) ? []
      : [report(mode === "reject" || mode === "denied" ? "rejected" : "accepted")];
    assert.deepEqual(reports.splice(0), expected, mode);
  }
  reg.showNotification = handoff;
  loseReport = false;

  // The page constructor alone says nothing about success. Use only the first
  // browser event, and ignore a callback after the account has changed.
  delete nav.serviceWorker;
  duringResolve = deliver;
  check = async () => ({ owner: receipt.owner, active: ["dp.320", "dp.321", "dp.322"] });
  for (const [i, mode] of ["accepted", "rejected", "switch", "constructor"].entries()) {
    pending.add("dp." + (320 + i));
    rejectConstructor = mode === "constructor";
    const before = shown.length;
    await pull();
    if (!rejectConstructor) {
      assert.equal(shown.length, before + 1);
      const n = shown.at(-1);
      assert.deepEqual({ ...n.data }, { notice: "dp." + (320 + i) });
      assert.deepEqual(reports, []);
      if (mode === "switch") direct.setPushOwner(5);
      if (mode === "rejected") n.onerror?.();
      n.onshow?.();
      n.onerror?.();
    }
    await settle();
    if (mode === "switch") direct.setPushOwner(4);
    assert.equal(await pull(), 0);
    assert.deepEqual(reports.splice(0), mode === "switch" ? []
      : [report(mode === "constructor" ? "rejected" : mode)], mode);
  }

  direct.reconcileDirectFallback([primary], epoch);
  assert.equal(direct.getSavedDirectClientId(), "");
  assert.equal(direct.localSubscriptionId(), 22);
  const quietCalls = calls;
  assert.equal(await pull(), 0);
  assert.equal(calls, quietCalls);
  nav.serviceWorker = sw;
  await direct.forgetPushDevice();
  assert.equal(removed, 1);
  assert.equal(store.size, 0);
  assert.ok(shown.every(n => n.closed));
}

await workerTest();
await directTest();
console.log("Push display, click and account transition checks passed (mock only).");
