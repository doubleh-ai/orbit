// node scripts/verify_push_notice_lifecycle.mjs — real worker, synthetic notification centre only.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { runInNewContext } from "node:vm";
import { MessageChannel } from "node:worker_threads";

const source = readFileSync(new URL("../web/public/sw.js", import.meta.url), "utf8");
const wp = "wp." + "a".repeat(32), replacement = "wp." + "b".repeat(32), dp = "dp.21";
const origin = "https://local.invalid";
function pause() {
  let started, release;
  const waiting = new Promise(done => { started = done; });
  const held = new Promise(done => { release = done; });
  return { waiting, release, stop: () => { started(); return held; } };
}

const proof = id => id === wp ? "a".repeat(43) : "b".repeat(43);
const testCsrf = "c".repeat(43);

function worker() {
  const events = {}, windows = [], records = [], delivered = new Set();
  const s = {
    owner: 7, subscription: 17, badge: 4, active: new Set([wp, replacement, dp]), calls: [], opened: [], displayed: [], receipts: [], windows,
    visible: () => records.filter(n => !n.closed),
    ids: () => s.visible().map(n => n.data?.notice),
    add(notice, tag = notice) {
      const n = { tag, data: { notice }, title: "Private", close() { this.closed = true; } };
      records.push(n);
      return n;
    },
  };
  const self = {
    location: { origin }, addEventListener: (name, fn) => { events[name] = fn; },
    clients: { matchAll: async () => windows, openWindow: url => s.opened.push(url), claim() {} },
    registration: {
      async getNotifications() { await s.read?.(); return s.visible(); },
      async showNotification(title, options) {
        s.displayed.push(options.data.notice);
        await s.show?.();
        for (const n of s.visible()) if (n.tag === options.tag) n.close();
        Object.assign(s.add(options.data.notice), { title, ...options });
      },
    },
    navigator: { setAppBadge(value) { s.badge = value; }, clearAppBadge() { s.badge = 0; } },
  };
  const caches = {
    keys: async () => [], has: async () => false, delete: async () => true,
    open: async () => ({ match: async () => !!s.temporary }),
  };
  async function fetch(path, options) {
    const { headers } = options;
    const id = headers["X-Orbit-Notice"], display = headers["X-Orbit-Display"] === "1";
    const ids = headers["X-Orbit-Notices"]?.split(",");
    s.calls.push({ path, options, id, display, ids });
    if (path === "/api/pwa/push/handoff") {
      const notice = [wp, replacement].find(key => proof(key) === headers["X-Orbit-Handoff"]);
      s.receipts.push([notice, headers["X-Orbit-Result"]]);
      await s.report?.();
      return { ok: true, status: 204 };
    }
    if (s.offline) throw new Error("offline");
    const owner = s.owner, subscription_id = s.subscription;
    if (path === "/api/pwa/push/active") {
      const active = ids.filter(key => s.active.has(key));
      await s.review?.();
      return { ok: !s.failed, status: s.status, json: async () => s.response ?? { active, owner } };
    }
    const ok = s.active.has(id) && !(display && delivered.has(id));
    if (ok && display) delivered.add(id);
    await s.resolve?.(id, display);
    return { ok, status: ok ? 200 : 404, json: async () => ({
      handoff: !s.legacy && display && headers["X-Orbit-Handoff"] === "1"
        ? { token: proof(id), csrf: testCsrf } : undefined,
      owner, subscription_id, title: id === wp ? "Old" : "New", tag: "same", badge: owner, body: "Private",
      url: "/?trip_reminder=21#trips",
    }) };
  }
  s.permission = { permission: "granted" };
  const AbortSignal = {timeout: ms => ({ms})};
  runInNewContext(source, { self, caches, fetch, URL, MessageChannel, setTimeout, clearTimeout, Notification:s.permission, AbortSignal });
  function dispatch(kind, values) {
    let result;
    events[kind]({ ...values, waitUntil(p) { result = p; } });
    assert.ok(result, "No worker task for " + (values?.data?.type || kind));
    return result;
  }
  s.activate = () => dispatch("activate");
  s.message = type => dispatch("message", { data: { type, notices: ["dp.999"], owner: 99 } });
  s.check = () => s.message("ORBIT_RECHECK_NOTICES");
  s.retire = (owner = s.owner, subscription = s.subscription) =>
    events.message({ data: { type: "ORBIT_RETIRE_PUSH", owner, subscription } });
  s.push = (notice = wp) => dispatch("push", { data: { json: () => ({ notice, body: "Unverified" }) } });
  s.click = (notice = dp) => dispatch("notificationclick", { notification: s.add(notice) });
  return s;
}

for (const phase of ["resolve", "show", "click"]) {
  test("local unsubscribe followed by disconnect during " + phase + " leaves no text or destination", async () => {
    const s = worker(), gate = pause();
    s[phase === "show" ? "show" : "resolve"] = gate.stop;
    const pending = phase === "click" ? s.click() : s.push();
    await gate.waiting;
    s.active.clear();
    s.retire();
    s.offline = true;
    gate.release();
    await pending;
    assert.deepEqual(s.displayed, phase === "show" ? [wp] : []);
    assert.deepEqual(s.ids(), []);
    assert.deepEqual(s.opened, []);
    assert.equal(s.badge, 4);
  });
}

test("late removal from another account or a previous subscription never cancels the new one", async () => {
  const s = worker(), gate = pause();
  s.resolve = gate.stop;
  const pending = s.push();
  await gate.waiting;
  s.retire(s.owner - 1, s.subscription);
  s.retire(s.owner, s.subscription - 1);
  gate.release();
  await pending;
  assert.deepEqual(s.ids(), [wp]);
  assert.equal(s.badge, s.owner);
  assert.deepEqual({ ...s.visible()[0].data }, { notice: wp });
});

test("re-enrollment keeps the same-tag replacement even before the retired display finishes", async () => {
  const s = worker(), gate = pause();
  s.show = gate.stop;
  const old = s.push();
  await gate.waiting;
  s.retire();
  s.subscription++;
  const next = s.push(replacement);
  await new Promise(done => setImmediate(done));
  gate.release();
  await Promise.all([old, next]);
  assert.deepEqual(s.ids(), [replacement]);
  assert.equal(s.badge, s.owner);
});

test("a signed-out session clears its own visible notices, but leaves later arrivals alone", async () => {
  const s = worker(), gate = pause();
  s.add(dp);
  s.review = gate.stop;
  s.failed = true;
  s.status = 401;
  const current = s.check();
  await gate.waiting;
  s.add(replacement);
  gate.release();
  await current;
  assert.deepEqual(s.ids(), [replacement]);
});

test("missing worker permission introspection still lets the browser enforce access", async () => {
  const s = worker();
  delete s.permission.permission;
  await s.push();
  assert.deepEqual(s.ids(), [wp]);
});

test("revoked system permission prevents new claim, display or click", async () => {
  const s = worker();
  s.permission.permission = "denied";
  await s.push();
  await s.click();
  assert.equal(s.calls.length, 0);
  assert.deepEqual(s.opened, []);
  assert.deepEqual(s.displayed, []);
});

test("permission loss during a late display response cannot publish private text", async () => {
  const s = worker(), gate = pause();
  s.resolve = gate.stop;
  const request = s.push();
  await gate.waiting;
  s.permission.permission = "denied";
  gate.release();
  await request;
  assert.deepEqual(s.displayed, []);
});

test("a hung resolve is bounded for display and click", async () => {
  const s = worker();
  await s.push();
  await s.click();
  const reads = s.calls.filter(c=>c.path.endsWith("/resolve"));
  assert.equal(reads.length, 2);
  assert.ok(reads.every(c=>c.options.signal?.ms===15000));
});

test("activation removes withdrawn and legacy text, keeps live Direct notices and account badge", async () => {
  const s = worker();
  s.add(wp); s.add(dp); s.add("dp.0"); s.add("legacy"); s.add(undefined);
  s.active.delete(wp);
  await s.activate();
  assert.deepEqual(s.ids(), [dp]);
  assert.equal(s.badge, 4);
  assert.deepEqual(s.calls.map(c => c.ids), [[wp, dp]]);
});

test("check only displayed keys, once per batch, never re-display or cache private details", async () => {
  const s = worker();
  await s.check();
  assert.equal(s.calls.length, 0);
  const ids = [wp, ...Array.from({ length: 96 }, (_, i) => "dp." + (i + 1))];
  for (const id of ids) s.add(id);
  s.add("dp.1", "duplicate");
  await s.check();
  assert.deepEqual(s.ids(), [wp, dp]);
  assert.deepEqual(s.calls.flatMap(c => c.ids), ids);
  assert.equal(s.calls.length, 3);
  for (const { path, options, ids } of s.calls) {
    assert.equal(path, "/api/pwa/push/active");
    assert.ok(ids.length <= 48);
    assert.deepEqual(Object.keys(options.headers), ["X-Orbit-Notices"]);
    assert.equal(options.method || "GET", "GET");
    assert.equal(options.cache, "no-store");
    assert.equal(options.credentials, "same-origin");
    assert.equal(options.redirect, "error");
  }
});

test("offline, failed or invalid checks preserve notices, temporary mode clears locally", async () => {
  const s = worker();
  s.add(dp);
  s.active.clear();
  for (const problem of [{ offline: true }, { failed: true }, { response: { active: [] } },
    { response: { owner: 7, active: [wp] } }, { response: { owner: 7, active: null } }]) {
    Object.assign(s, { offline: false, failed: false, response: null }, problem);
    await s.check();
    assert.deepEqual(s.ids(), [dp]);
  }
  s.temporary = true;
  await s.check();
  assert.deepEqual(s.ids(), []);
  assert.equal(s.calls.length, 5);
});

test("concurrent checks share a single follow-up to observe withdrawal during a slow reply", async () => {
  const s = worker(), gate = pause();
  s.add(wp);
  s.review = gate.stop;
  const first = s.check();
  await gate.waiting;
  s.active.delete(wp);
  const updates = Array.from({ length: 20 }, s.check);
  gate.release();
  await Promise.all([first, ...updates]);
  assert.deepEqual(s.ids(), []);
  assert.equal(s.calls.length, 2);
});

test("late review cannot close another account's notification", async () => {
  const s = worker(), gate = pause();
  s.add(wp, "same");
  s.active.delete(wp);
  s.review = gate.stop;
  const first = s.check();
  await gate.waiting;
  await s.message("ORBIT_CLEAR_OFFLINE");
  s.owner++;
  s.active.add(wp);
  s.add(wp, "same");
  gate.release();
  await first;
  assert.deepEqual(s.ids(), [wp]);
});

test("a replacement with the same tag remains visible while an old receipt is retired", async () => {
  const s = worker(), gate = pause();
  const old = s.add(wp, "same");
  s.active.delete(wp);
  s.review = gate.stop;
  const first = s.check();
  await gate.waiting;
  old.close();
  s.add(replacement, "same");
  gate.release();
  await first;
  assert.deepEqual(s.ids(), [replacement]);
});

test("click rechecks after the tab probe, including a withdrawal before the probe returns", async () => {
  const s = worker();
  s.windows.push({ url: origin + "/#work", focus() { s.opened.push("focus"); },
    postMessage(message, ports) {
      if (!ports) { s.opened.push(message); return; }
      s.active.clear();
      ports[0].postMessage(s.owner);
    },
  });
  await s.click();
  assert.deepEqual(s.opened, []);
  assert.deepEqual(s.calls.map(c => [c.id, c.display]), [[dp, false]]);
});

test("a workspace change invalidates an in-flight click response even without an open tab", async () => {
  const s = worker(), gate = pause();
  s.resolve = gate.stop;
  const click = s.click();
  await gate.waiting;
  s.active.clear();
  await s.check();
  gate.release();
  await click;
  assert.deepEqual(s.opened, []);
});

test("a tab that disappears after withdrawal cannot reopen a stale destination", async () => {
  const s = worker(), gate = pause();
  s.windows.push({ url: origin + "/#work", postMessage(_, ports) { ports?.[0].postMessage(s.owner); },
    async focus() { await gate.stop(); throw new Error("closed"); },
  });
  const click = s.click();
  await gate.waiting;
  s.active.clear();
  await s.check();
  gate.release();
  await click;
  assert.deepEqual(s.opened, []);
});

test("a withdrawn reply during OS display cannot leave plain text in the notification centre", async () => {
  const s = worker(), gate = pause();
  s.show = gate.stop;
  const delivery = s.push();
  await gate.waiting;
  s.active.clear();
  gate.release();
  await delivery;
  assert.deepEqual(s.ids(), []);
});

test("account cleanup finishing late cannot erase a new notification and badge", async () => {
  const s = worker(), gate = pause();
  s.add(dp);
  s.read = gate.stop;
  const hiding = s.message("ORBIT_HIDE_NOTICES");
  await gate.waiting;
  s.owner++;
  const next = s.push(replacement);
  await new Promise(done => setImmediate(done));
  gate.release();
  await Promise.all([hiding, next]);
  assert.deepEqual(s.ids(), [replacement]);
  assert.equal(s.badge, s.owner);
});

test("withdrawal while a delivery waits behind an OS operation prevents even a brief display", async () => {
  const s = worker(), gate = pause();
  s.show = gate.stop;
  const first = s.push();
  await gate.waiting;
  const next = s.push(replacement);
  await new Promise(done => setImmediate(done));
  s.active.delete(replacement);
  await s.check();
  gate.release();
  await Promise.all([first, next]);
  assert.deepEqual(s.displayed, [wp]);
  assert.deepEqual(s.ids(), [wp]);
});

test("a late same-tag reply cannot overwrite the newer push, duplicate tokens claim only once", async () => {
  const s = worker(), gate = pause();
  s.resolve = id => id === wp && gate.stop();
  const first = s.push();
  await gate.waiting;
  const duplicate = s.push();
  await s.push(replacement);
  gate.release();
  await Promise.all([first, duplicate]);
  assert.deepEqual(s.ids(), [replacement]);
  assert.deepEqual(s.calls.filter(c => c.display).map(c => c.id), [wp, replacement]);
  assert.deepEqual(s.receipts, [[replacement, "accepted"]]);
  assert.deepEqual({ ...s.visible()[0].data }, { notice: replacement });
});

for (const reject of [false, true]) {
  const outcome = reject ? "rejected" : "accepted";
  test("one browser " + outcome + " receipt only after the OS handoff finishes", async () => {
    const s = worker(), gate = pause();
    s.show = async () => {
      await gate.stop();
      if (reject) throw new Error("Synthetic private failure detail");
    };
    const first = s.push();
    await gate.waiting;
    assert.equal(s.calls.filter(c => c.display).length, 1);
    assert.equal(s.receipts.length, 0);
    const duplicate = s.push();
    gate.release();
    await Promise.all([first, duplicate]);
    await s.push(); // The already claimed item cannot be handed off twice.
    await s.click();
    assert.deepEqual(s.displayed, [wp]);
    assert.deepEqual(s.ids(), reject ? [] : [wp]);
    assert.equal(s.badge, reject ? 4 : s.owner);
    assert.deepEqual(s.receipts, [[wp, outcome]]);
    const { options } = s.calls.find(c => c.path.endsWith("/handoff"));
    assert.equal(options.method, "POST");
    assert.equal(options.credentials, "same-origin");
    assert.equal(options.cache, "no-store");
    assert.equal(options.redirect, "error");
    assert.ok(options.signal?.ms > 0 && options.signal.ms <= 15000);
    assert.ok(options.body == null);
    assert.deepEqual({ ...options.headers }, {
      "X-Orbit-Handoff": proof(wp), "X-Orbit-CSRF": testCsrf, "X-Orbit-Result": outcome,
    });
  });
  for (const retire of [false, true]) {
    test("no " + outcome + " receipt crosses " + (retire ? "unsubscribe" : "account switch"), async () => {
      const s = worker(), gate = pause();
      s.show = async () => {
        await gate.stop();
        if (reject) throw new Error("late failure");
      };
      const first = s.push();
      await gate.waiting;
      const cleanup = retire ? s.retire() : s.message("ORBIT_HIDE_NOTICES");
      if (retire) s.subscription++; else s.owner++;
      gate.release();
      await Promise.all([first, cleanup]);
      assert.deepEqual(s.ids(), []);
      assert.deepEqual(s.receipts, []);
    });
  }
}

test("a lost receipt never causes a second display or a false rejection", async () => {
  const s = worker();
  s.report = () => { throw new Error("lost response"); };
  await s.push();
  await s.push();
  assert.deepEqual(s.ids(), [wp]);
  assert.deepEqual(s.displayed, [wp]);
  assert.deepEqual(s.receipts, [[wp, "accepted"]]);
  assert.ok(s.calls.some(c => c.path.endsWith("/active")));
});

test("a delayed browser receipt does not keep private text visible after sign out", async () => {
  const s = worker(), gate = pause();
  s.report = gate.stop;
  const first = s.push();
  await new Promise(done => setImmediate(done));
  const cleanup = s.message("ORBIT_HIDE_NOTICES");
  await new Promise(done => setImmediate(done));
  const visibleBeforeReply = s.ids();
  gate.release();
  await Promise.all([first, cleanup]);
  assert.deepEqual(visibleBeforeReply, []);
  assert.deepEqual(s.receipts, [[wp, "accepted"]]);
});

test("revalidation during pickup still records exactly one browser handoff", async () => {
  const s = worker(), gate = pause();
  s.resolve = (_, display) => display && gate.stop();
  const first = s.push();
  await gate.waiting;
  await s.check();
  gate.release();
  await first;
  assert.deepEqual(s.calls.filter(c => c.path.endsWith("/resolve")).map(c => c.display), [true, false]);
  assert.deepEqual(s.ids(), [wp]);
  assert.deepEqual(s.receipts, [[wp, "accepted"]]);
});

test("a delayed handoff behind another display reuses only its own original claim", async () => {
  const s = worker(), gate = pause();
  s.show = gate.stop;
  const first = s.push();
  await gate.waiting;
  const next = s.push(replacement);
  await new Promise(done => setImmediate(done));
  await s.check();
  gate.release();
  await Promise.all([first, next]);
  assert.deepEqual(s.calls.filter(c => c.path.endsWith("/resolve") && c.id === replacement)
    .map(c => c.display), [true, false]);
  assert.deepEqual(s.ids(), [replacement]);
  assert.deepEqual(s.receipts.filter(([id]) => id === replacement), [[replacement, "accepted"]]);
});

test("a legacy resolve without handoff proof can still display, never invents a receipt", async () => {
  const s = worker();
  s.legacy = true;
  await s.push();
  assert.deepEqual(s.displayed, [wp]);
  assert.deepEqual(s.ids(), [wp]);
  assert.deepEqual(s.receipts, []);
});

test("revalidation with a replaced device must not reuse a previous pickup proof", async () => {
  const s = worker(), gate = pause();
  s.resolve = (_, display) => display && gate.stop();
  const first = s.push();
  await gate.waiting;
  s.subscription++;
  await s.check();
  gate.release();
  await first;
  assert.deepEqual(s.receipts, []);
});
