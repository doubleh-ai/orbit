// Exercise the production upload lifetime with deterministic XHRs, storage and timers.
import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";

const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
const source = readFileSync(new URL("../web/src/api.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const tick = () => new Promise(resolve => setImmediate(resolve));
const MiB = 1024 * 1024;
const chat = "/api/chat/attachments";
const vault = "/api/trips/7/documents";
const stage = "/api/trips/7/ingest/stage";
const tiny = new Blob(["data"]);
const large = new Blob([new Uint8Array(MiB + 1)]);
const id = "a".repeat(32);
const receipt = { id, url: chat + "/" + id, byte_size: large.size };

function setup() {
  const calls = [], timers = new Map(), storage = new Map(), listeners = new Map();
  const flags = { epoch: "tab", temporary: false, onLine: true, elapsed: 0 };
  const api = {};
  let timer = 0;
  function setTimeout(run, delay) {
    timers.set(++timer, {run, delay});
    return timer;
  }
  const clearTimeout = key => timers.delete(key);
  const window = {
    location: { origin: "https://orbit.invalid" }, setTimeout, clearTimeout,
    addEventListener(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
    },
    removeEventListener(name, fn) { listeners.get(name)?.delete(fn); },
    emit(name) { listeners.get(name)?.forEach(fn => fn()); },
  };
  class Xhr {
    upload = {};
    headers = {};
    open(method, url) { Object.assign(this, { method, url }); }
    setRequestHeader(name, value) { this.headers[name] = value; }
    getResponseHeader() { return null; }
    send(body) { this.body = body; calls.push(this); }
    abort() { this.aborted = true; this.onabort(); this.onloadend(); }
    finish(data, status = 200) {
      this.status = status;
      this.responseText = JSON.stringify(data);
      this.upload.onload?.();
      this.onload();
      this.onloadend();
    }
  }
  const modules = {
    isTemporaryDevice: () => flags.temporary, temporaryHeaders: () => ({}),
    currentOfflineEpoch: () => flags.epoch, isCacheableApiGet: () => false,
  };
  runInNewContext(compiled.outputText, {
    exports: api, require: () => modules, window, XMLHttpRequest: Xhr,
    performance: { now: () => flags.elapsed },
    clearTimeout, setTimeout, navigator: flags, AbortController, AbortSignal, DOMException,
    URL, TypeError, TextEncoder, crypto: webcrypto,
    localStorage: {
      get length() { return storage.size; }, key: n => [...storage.keys()][n],
      setItem: (k,v) => storage.set(k,v), getItem: k => storage.get(k), removeItem: k => storage.delete(k),
    },
    fetch: async (_, {signal}) => ({
      ok: true, json: () => new Promise((_, reject) => {
        if (signal.aborted) reject(signal.reason);
        else signal.addEventListener("abort", () => reject(signal.reason), {once:true});
      }),
    }),
  });
  api.setCsrf("demo");
  function start(file = tiny, url = chat, signal) {
    return api.uploadFile(url, file, {}, api.newUploadId(), () => {}, "demo", "tab", signal);
  }
  async function advance(maxDelay) {
    await tick();
    assert.equal(timers.size, 1);
    const [key, {run, delay}] = timers.entries().next().value;
    assert.ok(delay > 0 && delay <= maxDelay, String(delay));
    timers.delete(key);
    run();
    await tick();
  }
  function clean() {
    assert.equal(timers.size, 0);
    for (const callbacks of listeners.values()) assert.equal(callbacks.size, 0);
  }
  return { api, flags, calls, start, advance, clean, window, storage };
}

async function nextCall(h) {
  for (let i = 0; i < 200 && !h.calls.length; i++) await new Promise(r => setTimeout(r, 2));
  assert.equal(h.calls.length, 1);
  return h.calls.shift();
}

for (const action of ["before", "hash", "put", "offline", "expired", "other-tab", "shared", "switch", "backoff"]) {
  const h = setup(), ctl = new AbortController();
  if (action === "before") ctl.abort();
  if (action === "shared") h.flags.temporary = true;
  const status = {expired:401, "other-tab":401, switch:403, shared:403}[action];
  const done = assert.rejects(h.start(action === "hash" ? large : tiny, chat, ctl.signal),
    status ? {status} : {name:action === "offline" ? "TypeError" : "AbortError"});
  const first = h.calls.shift();
  if (action === "offline") h.window.emit("offline");
  else if (action === "expired") h.window.emit(h.api.SESSION_INVALIDATED);
  else if (action === "other-tab" || action === "switch") {
    if (action === "switch") h.flags.temporary = true;
    else h.flags.epoch = "other";
    h.window.emit("storage");
  } else {
    if (action === "backoff") { first.finish({}, 503); await tick(); }
    ctl.abort();
  }
  await done;
  if (["before", "hash", "shared"].includes(action)) assert.equal(first, undefined);
  else if (action !== "backoff") assert.equal(first.aborted, true);
  h.window.emit("online");
  assert.equal(h.calls.length + h.storage.size, 0);
  h.clean();
}

for (const [url, bad] of [[chat, {}], [chat, receipt], [stage, {stage_id:"?"}],
  [vault, {document:{id, project_id:8, file_url:vault+"/"+id+"/file", byte_size:tiny.size}}]]) {
  const h = setup();
  const done = assert.rejects(h.start(tiny, url), {status:502});
  for (let n=0; n<=4; n++) {
    (await nextCall(h)).finish(bad);
    if (n < 4) await h.advance(3500);
  }
  await done;
  h.clean();
}

{
  const h = setup(), ctl = new AbortController();
  const done = assert.rejects(h.start(large, chat, ctl.signal), {name:"AbortError"});
  const first = await nextCall(h);
  first.finish({offset:large.size});
  const finalize = await nextCall(h);
  assert.ok(finalize.url.endsWith("/complete"));
  ctl.abort();
  await done;
  assert.equal(finalize.aborted, true);
  const resumed = h.start(large);
  const check = await nextCall(h);
  assert.equal(check.headers["X-Orbit-Upload-Id"], first.headers["X-Orbit-Upload-Id"]);
  check.finish({offset:large.size, result:{}});
  await h.advance(600);
  assert.equal(h.storage.size, 1);
  (await nextCall(h)).finish({offset:large.size, result:receipt});
  assert.equal((await resumed).id, id);
  assert.equal(h.storage.size + h.calls.length, 0);
  h.clean();
}
{
  // A server that repeatedly loses the first chunk cannot reset the retry limit.
  const h = setup();
  const done = assert.rejects(h.start(large), {status:503});
  for (let n=0; n<=4; n++) {
    (await nextCall(h)).finish({offset:0});
    (await nextCall(h)).finish({offset:MiB});
    (await nextCall(h)).finish({},503);
    if (n < 4) await h.advance(3500);
  }
  await done;
  assert.equal(h.storage.size, 1);
  h.clean();
}
{
  const h = setup();
  const done = h.start(tiny, stage);
  const stalled = await nextCall(h);
  await h.advance(30000);
  assert.equal(stalled.aborted, true);
  await h.advance(600);
  (await nextCall(h)).finish({stage_id:id});
  assert.equal((await done).stage_id, id);
  h.clean();
}
// XHR.timeout is measured from send(), including all time spent transmitting
// the body. A 1 MiB chunk at 4 KiB/s takes 256 seconds before its reply.
for (const chunked of [false, true]) {
  const h = setup();
  const done = h.start(chunked ? large : new Blob([large.slice(0, MiB)]), stage);
  if (chunked) (await nextCall(h)).finish({offset:0});
  const slow = await nextCall(h);
  for (let second = 1; second <= 256; second++) {
    h.flags.elapsed = second * 1000;
    assert.ok(!slow.timeout || slow.timeout > h.flags.elapsed, "active upload hit an absolute deadline");
    slow.upload.onprogress({ loaded: second * 4096 });
  }
  slow.upload.onload();
  assert.ok(!slow.timeout || slow.timeout >= h.flags.elapsed + (chunked ? 30000 : 180000));
  if (chunked) {
    slow.finish({offset:MiB});
    (await nextCall(h)).finish({offset:large.size});
    (await nextCall(h)).finish({offset:large.size, result:{stage_id:id}});
  } else slow.finish({stage_id:id});
  assert.equal((await done).stage_id, id);
  h.clean();
}
for (const mode of ["saved", "not-yet", "cancel", "first-wins", "chunked"]) {
  const h = setup(), ctl = new AbortController();
  const chunked = mode === "chunked";
  const file = chunked ? large : tiny;
  const done = h.api.uploadFile(chat, file, {mime_type:"image/png"}, id, () => {}, "demo", "tab", ctl.signal);
  if (chunked) (await nextCall(h)).finish({offset:file.size});
  const pending = await nextCall(h);
  if (chunked) {
    assert.ok(pending.url.endsWith("/complete"));
    assert.ok(pending.timeout > 0 && pending.timeout <= 10000);
    pending.ontimeout();
    pending.onloadend();
    await h.advance(600);
  } else {
    assert.equal(pending.timeout, 180000); // Body transmission retains its own budget.
    pending.upload.onload();
    await h.advance(2000);
    assert.ok(!pending.aborted);
  }
  const query = await nextCall(h);
  assert.equal(query.method, "POST");
  assert.ok(query.url.endsWith(chunked ? "/resumable" : "/receipt"));
  assert.equal(query.body, undefined);
  assert.equal(query.headers["X-Orbit-Upload-Id"], pending.headers["X-Orbit-Upload-Id"]);
  assert.equal(query.headers["X-Orbit-Upload-SHA256"].length, 64);
  if (mode === "cancel") {
    ctl.abort();
    await assert.rejects(done, {name:"AbortError"});
    assert.ok(query.aborted);
  } else {
    const result = {...receipt, byte_size:file.size};
    if (mode === "not-yet") {
      query.finish({result:null});
      await h.advance(8000);
      assert.ok(pending.aborted);
      await h.advance(600);
      const lastCheck = await nextCall(h);
      assert.equal(lastCheck.method, "POST");
      lastCheck.finish({result:null});
      const retry = await nextCall(h);
      assert.equal(retry.headers["X-Orbit-Upload-Id"], id);
      retry.finish(result);
    } else if (mode === "first-wins") {
      pending.finish(result);
      assert.ok(query.aborted);
    } else query.finish({offset:file.size, result});
    assert.equal((await done).id, id);
  }
  assert.equal(h.calls.length, 0);
  h.clean();
}
// A paused photo keeps proof that the browser finished the PUT, not a
// resumable chunk session. Only a definite miss can trigger a new body.
for (const mode of ["retry", "malformed", "miss", "other", "cancel"]) {
  const h = setup(), ctl = new AbortController();
  const start = (scope = "demo", signal) =>
    h.api.uploadFile(chat, tiny, {mime_type:"image/png"}, id, () => {}, scope, "tab", signal);
  const first = assert.rejects(start("demo", ctl.signal), {name:"AbortError"});
  const put = await nextCall(h);
  put.upload.onload();
  ctl.abort();
  await first;
  assert.equal(h.storage.size, 1);
  assert.equal(await h.api.hasPendingUpload("demo"), false);
  const result = {...receipt, byte_size:tiny.size};
  if (mode === "other") {
    const other = start("other");
    const next = await nextCall(h);
    assert.equal(next.method, "PUT");
    next.finish(result);
    await other;
    assert.equal(h.storage.size, 1);
  }
  const resume = new AbortController();
  const done = start("demo", resume.signal);
  const probe = await nextCall(h);
  assert.equal(probe.method, "POST");
  assert.equal(probe.body, undefined);
  assert.ok(probe.url.endsWith("/receipt"));
  if (mode === "cancel") {
    resume.abort();
    await assert.rejects(done, {name:"AbortError"});
    assert.ok(probe.aborted);
    await h.api.dismissPendingUpload("demo", id);
  } else {
    if (mode === "miss") {
      probe.finish({result:null});
      const retry = await nextCall(h);
      assert.equal(retry.method, "PUT");
      assert.equal(retry.headers["X-Orbit-Upload-Id"], id);
      retry.finish(result);
    } else if (mode === "retry" || mode === "malformed") {
      if (mode === "retry") probe.finish({}, 503);
      else probe.finish({result:receipt}); // wrong byte size
      await h.advance(600);
      const again = await nextCall(h);
      assert.equal(again.method, "POST");
      assert.equal(again.body, undefined);
      again.finish({result});
    } else probe.finish({result});
    assert.equal((await done).id, id);
  }
  assert.equal(h.storage.size + h.calls.length, 0);
  h.clean();
}

// A reselected vault document may reuse a lost receipt only with the same
// account, destination, content and visibility. A busy lookup is not a miss.
for (const mode of ["same", "account", "trip", "content", "audience"]) {
  const h = setup(), ctl = new AbortController();
  const meta = {mime_type:"application/pdf", filename:"ticket.pdf", visibility:"private"};
  const first = assert.rejects(h.api.uploadFile(vault, tiny, meta, id, () => {}, "demo", "tab", ctl.signal),
    {name:"AbortError"});
  const put = await nextCall(h);
  assert.equal(put.method, "PUT");
  // A fast upload can finish on the server before the page sees any progress.
  if (mode !== "same") put.upload.onload();
  ctl.abort();
  await first;
  assert.equal(h.storage.size, 1);
  assert.equal(await h.api.hasPendingUpload("demo", vault), true);
  assert.equal(await h.api.hasPendingUpload("other", vault), false);
  assert.equal(await h.api.hasPendingUpload("demo", "/api/trips/8/documents"), false);
  const path = mode === "trip" ? "/api/trips/8/documents" : vault;
  const file = mode === "content" ? new Blob(["abcd"]) : tiny;
  const options = mode === "audience" ? {...meta, visibility:"shared"} : meta;
  const match = await h.api.matchVaultUpload(mode === "account" ? "other" : "demo", path, file, [options]);
  assert.equal(match?.exact, mode === "same" ? true : undefined);
  const nextId = h.api.newUploadId();
  const done = h.api.uploadFile(path, file, options, nextId, () => {}, mode === "account" ? "other" : "demo", "tab");
  const call = await nextCall(h);
  const result = {document:{id, project_id:mode === "trip" ? 8 : 7, byte_size:file.size, file_url:path+"/"+id+"/file"}};
  if (mode === "same") {
    assert.equal(call.method, "POST");
    assert.equal(call.body, undefined);
    assert.equal(call.headers["X-Orbit-Upload-Id"], id);
    call.finish({result:null, processing:true});
    await h.advance(2000);
    const recheck = await nextCall(h);
    assert.equal(recheck.method, "POST");
    assert.equal(recheck.body, undefined);
    assert.equal(recheck.headers["X-Orbit-Upload-Id"], id);
    recheck.finish({result});
  } else {
    assert.equal(call.method, "PUT");
    assert.equal(call.headers["X-Orbit-Upload-Id"], nextId);
    call.finish(result);
  }
  assert.equal((await done).document.id, id);
  assert.equal(h.storage.size, mode === "same" ? 0 : 1);
  assert.equal(h.calls.length, 0);
  h.clean();
}

// Multiple interrupted attempts cannot widen either permission. A private
// file with extraction and a shared file without extraction are incomparable.
{
  const h = setup();
  const base = {mime_type:"application/pdf", filename:"ticket.pdf"};
  const choices = ["shared", "private"].flatMap(visibility =>
    [true, false].map(auto_parse => ({...base, visibility, auto_parse})));
  for (const meta of choices.slice(1)) {
    const ctl = new AbortController();
    const done = assert.rejects(h.api.uploadFile(vault, tiny, meta, h.api.newUploadId(),
      () => {}, "demo", "tab", ctl.signal), {name:"AbortError"});
    assert.equal((await nextCall(h)).method, "PUT");
    ctl.abort();
    await done;
    const match = await h.api.matchVaultUpload("demo", vault, tiny, choices);
    if (h.storage.size === 2) {
      assert.equal(match.exact, false);
      assert.equal(match.conflict, true);
    } else {
      assert.equal(match.exact, true);
      assert.equal(match.choice, meta);
    }
  }
  assert.equal(h.storage.size, 3);
  h.clean();
}

{
  const h = setup();
  const done = assert.rejects(h.api.api("/api/trips/7/hub", "GET", undefined, undefined,
    new AbortController().signal), {name:"TimeoutError"});
  await h.advance(15000);
  await done;
  h.clean();
}

for (const method of ["GET", "POST"]) {
  const h = setup(), ctl = new AbortController();
  const path = "/api/chat/requests/" + id + (method === "POST" ? "/cancel" : "");
  const done = assert.rejects(h.api.api(path, method, undefined, undefined, ctl.signal), {name:"TimeoutError"});
  await h.advance(15000);
  await done;
  h.clean();
}

for (const cancel of [true, false]) {
  const h = setup(), ctl = new AbortController();
  const done = assert.rejects(h.api.api("/api/trips/7/ingest/parse", "POST", {}, undefined, ctl.signal),
    {name:cancel ? "AbortError" : "TimeoutError"});
  await tick();
  if (cancel) ctl.abort();
  else await h.advance(90000);
  await done;
  h.clean();
}
console.log("Upload lifetimes, receipt validation, retry limits and parse deadlines passed.");
