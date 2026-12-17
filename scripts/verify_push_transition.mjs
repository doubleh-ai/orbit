// Isolated push navigation and device lifecycle. No browser profile or external service.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { MessageChannel } from "node:worker_threads";

const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
const source = path => readFileSync(new URL("../web/" + path, import.meta.url), "utf8");
const deferred = () => {
  let resolve;
  const waiting = new Promise(done => { resolve = done; });
  return { waiting, resolve };
};

async function workerTransitions() {
  const handlers = {}, windows = [], focused = [], opened = [], probes = [], destinations = [];
  const origin = "https://app.invalid";
  const self = {
    registration: { getNotifications: async () => [] },
    location: { origin },
    addEventListener: (type, fn) => { handlers[type] = fn; },
    clients: { matchAll: async () => windows, openWindow: url => opened.push(url) },
  };
  const caches = { open: async () => ({ match: async () => false }), delete: async () => true };
  let offline;
  const fetch = async (_, { headers }) => {
    const first = headers["X-Orbit-Notice"] === "dp.8";
    if (offline && first) await offline.waiting;
    return { ok: true, json: async () => ({ owner: 8, url: first ? "/?trip_reminder=8#trips" : "/#triage" }) };
  };
  runInNewContext(source("public/sw.js"), { MessageChannel, self, caches, fetch, URL, setTimeout, clearTimeout });

  function tab(path, reply) {
    return {
      url: origin + path,
      postMessage(message, ports) {
        if (message.type === "ORBIT_NAV_PROBE") {
          assert.deepEqual(Object.keys(message), ["type"]);
          probes.push(path);
          reply(ports[0]);
        } else {
          assert.equal(message.type, "ORBIT_NAV");
          destinations.push([path, message.url]);
        }
      },
      focus() { focused.push(path); },
    };
  }
  const run = (kind, fields) => {
    let waiting;
    handlers[kind]({ ...fields, waitUntil(p) { waiting = p; } });
    return waiting;
  };
  const click = (notice = "dp.8") => run("notificationclick", {
    notification: { data: { notice }, close() {} },
  });
  windows.push(tab("/?friend=private", () => {}), tab("/#ledger_report=guest", () => {}), tab("/ops", () => {}),
    tab("/#triage", port => port.postMessage(null)), tab("/#work", port => port.postMessage(7)),
    tab("/#life", port => port.postMessage(8)));
  await click();
  assert.deepEqual(probes, ["/#triage", "/#work", "/#life"]);
  assert.deepEqual(focused, ["/#life"]);
  assert.deepEqual(destinations, [["/#life", "/?trip_reminder=8#trips"]]);
  windows.pop();
  await click();
  assert.deepEqual(opened, ["/?trip_reminder=8#trips"]);
  const waiting = deferred();
  windows.push(tab("/#settings", port => waiting.resolve(port)));
  const pending = click();
  const port = await waiting.waiting;
  await run("message", {data: {type: "ORBIT_CLEAR_OFFLINE"}});
  port.postMessage(8);
  await pending;
  assert.equal(focused.length, 1);
  assert.equal(opened.length, 1);
  windows.pop();
  offline = deferred();
  const earlier = click();
  await click("dp.9");
  offline.resolve();
  await earlier;
  assert.deepEqual(opened, ["/?trip_reminder=8#trips", "/#triage"]);
}

async function directTransitions() {
  const store = new Map(), direct = {}, messages = [];
  const inFlight = deferred(), subscription = deferred();
  let closed = 0, removed = 0, shown = 0;
  const localStorage = {
    setItem: (key, value) => store.set(key, value), getItem: key => store.get(key) || null,
    removeItem: key => store.delete(key),
  };
  const reg = {
    showNotification() { shown++; },
    getNotifications: async () => [{ close() { closed++; } }],
    pushManager: { getSubscription: async () => {
      inFlight.resolve();
      await subscription.waiting;
      return { unsubscribe: () => { removed++; } };
    }},
  };
  const api = async path => {
    if (path.startsWith("/api/pwa/push/pull?")) return { items: [{ notice: "dp.7" }] };
    assert.equal(path, "/api/pwa/push/resolve");
    direct.rememberPushSubscription(43, "epoch");
    return { owner: 1, title: "Retired device route" };
  };
  const modules = {
    "./api": { api }, "./devicePrivacy": { isTemporaryDevice: () => false },
    "./offlineVault": { currentOfflineEpoch: () => "epoch" },
  };
  const compiled = ts.transpileModule(source("src/directPush.ts"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  });
  const Notification = { permission: "granted" };
  runInNewContext(compiled.outputText, {
    exports: direct, require: name => modules[name], window: { Notification }, Notification, localStorage,
    navigator: { serviceWorker: {
      controller: { postMessage: data => messages.push({ ...data }) }, getRegistration: async () => reg,
    } },
  });
  direct.setPushOwner(1);
  store.set(direct.DIRECT_PUSH_KEY, "first-browser");
  direct.rememberPushSubscription(41, "epoch");
  assert.equal(await direct.pullDirectNotifications(), 0);
  assert.equal(shown, 0);
  direct.setPushOwner(2);
  await direct.forgetPushDevice();
  assert.equal(closed, 0);
  direct.setPushOwner(1);
  await direct.forgetPushDevice(41); // DELETE completed after replacement with 43.
  assert.equal(direct.localSubscriptionId(), 43);
  assert.deepEqual(messages, []);
  const forgetting = direct.forgetPushDevice(43);
  assert.deepEqual(messages, [{ type: "ORBIT_RETIRE_PUSH", owner: 1, subscription: 43 }]);
  await inFlight.waiting;
  direct.setPushOwner(0);
  direct.setPushOwner(2);
  subscription.resolve();
  await forgetting;
  assert.equal(removed, 0);
}

await workerTransitions();
await directTransitions();
console.log("Guest, stale tab, late click, switched subscription and delayed cleanup checks passed.");
