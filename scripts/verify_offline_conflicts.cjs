// Node with in-memory browser doubles. No real URLs, storage, accounts or network.
const {readFileSync} = require('node:fs');
const {createRequire} = require('node:module');
const vm = require('node:vm');
const {resolve} = require('node:path');
const web = createRequire(resolve('web/package.json'));
const js = web('esbuild').buildSync({entryPoints: ['web/src/offlineVault.ts'], write: false,
  platform:'browser', format:'cjs', bundle:true, external:['react']}).outputFiles[0].text;
const worker = readFileSync('web/public/sw.js','utf8');
const {before, after, today, paths, day, ids, local} = JSON.parse(readFileSync(0,'utf8'));
// When the selected date is today the server sends the same blocks twice.
before.day.today_schedule = structuredClone(before.day.schedule);
before.day.free_slots = [{start:'09:45', end:'10:45'}];
const failed = [], passed = [];
const origin = 'https://orbit.invalid';
function key(k) {return new URL(k?.url ?? k, origin).href;}
const data = new Map();
const bucket = {
  put:async(k,v)=>data.set(key(k),v.clone()), match:async k=>data.get(key(k))?.clone(),
  keys:async()=>[...data.keys()].map(url=>new Request(url)), delete:async k=>data.delete(key(k)),
};
const caches = {open: async()=>bucket,has:async name=>name==='orbit-offline-data-v1'};
const window={location:{origin},dispatchEvent(){},caches,addEventListener(){},removeEventListener(){}};
const api = {window, self:window, navigator:{}, localStorage:{getItem:()=>null}, btoa, TextEncoder, crypto,
  URL, Request,Response,Headers,CustomEvent,caches,performance,console,structuredClone,setTimeout,clearTimeout,
  fetch:async()=>{throw new Error('test offline')}};
const moduleRef = {exports:{}};
vm.runInNewContext(js,{...api, exports:moduleRef.exports,module:moduleRef,require:k=>{
  if (k==='react') return {};
  throw new Error('Unexpected dependency '+k);
}});
const vault = moduleRef.exports;
const sw = vm.runInNewContext(worker + '\n;({handleApiDataFetch,forgetGuestSnapshots})', {...api});
const check = (name,valid) => (valid?passed:failed).push(name);
function inspect(label, payload, legacy=false) {
  const row=payload?.days?.find(d=>d.date===day);
  const blocks=row?.blocks||payload?.schedule;
  if (!blocks || (!row && payload.schedule_date!==day)) {
    failed.push(label+'/missing');
    return;
  }
  if (!row) {
    check(label+'/free_slots', payload.free_slots?.length===0 && payload.free_slots_unchecked===true);
    if (payload.today_schedule?.some(b=>b.id===ids.google_only)) {
      check(label+'/today', payload.today_schedule.find(b=>b.id===ids.google_only).conflict===false);
    }
  }
  const wrong = [];
  for (const [name,id] of Object.entries(ids)) {
    if (legacy && name==='preference') continue; // rules are not present in old snapshots.
    const block = blocks.find(b=>b.id===id);
    if (!block || !!block.conflict!==local[name]) wrong.push(name);
  }
  if (wrong.length) failed.push(label+'/'+wrong.join(','));
  else passed.push(label);
  if (row && 'conflict_count' in row) {
    const total = blocks.filter(b=>b.track==='human' && !!b.conflict).length;
    check(label+'/month_count', row.conflict_count===total);
  }
}
function oldCopy(payload) {
  const old=structuredClone(payload);
  const blocks=old.schedule||old.days.flatMap(d=>d.blocks);
  for (const b of [...blocks,...(old.today_schedule||[])]) delete b.local_conflict;
  return old;
}
async function inject(path, source) {
  const old = await bucket.match(path);
  const headers = new Headers(old?.headers);
  for (const k of [...headers.keys()]) {
    if (!['content-type','x-orbit-cached-at','x-orbit-links-stripped','x-orbit-requested-at','x-orbit-calendar'].includes(k)) headers.delete(k);
  }
  headers.set('X-Orbit-Links-Stripped','1');
  await bucket.put(path,new Response(JSON.stringify(oldCopy(source)),{headers}));
}
async function run(legacy) {
  const tag=legacy?'legacy':'new';
  data.clear();
  const original = JSON.stringify(before);
  await vault.saveApiJsonSnapshot('/api/me',{user:before.day.user});
  let sequence = legacy ? 20000 : 10000;
  for (const [kind,path] of Object.entries(paths)) {
    await vault.saveApiJsonSnapshot(path,before[kind],++sequence);
  }
  check(tag+'/no_mutation',original===JSON.stringify(before));
  if (legacy) {
    await inject('/api/state',before.day);
    for (const [kind,path] of Object.entries(paths)) await inject(path,before[kind]);
  } else {
    for (const [which,path] of Object.entries({latest:'/api/state',...paths})) {
      inspect(tag+'/stored/'+which,await (await bucket.match(path))?.json(),false);
    }
  }
  inspect(tag+'/offline_latest', await vault.readApiJsonSnapshot('/api/state'),legacy);
  const req=new Request(key('/api/state'));
  const resp=await sw.handleApiDataFetch(req,new URL(req.url));
  inspect(tag+'/sw_fallback',await resp.json(),legacy);
  await vault.saveApiJsonSnapshot('/api/state',today,++sequence);
  for (const [kind,path] of Object.entries(paths)) {
    inspect(tag+'/after_remove/'+kind,await vault.readApiJsonSnapshot(path),legacy);
  }
  if (legacy) {
    await sw.forgetGuestSnapshots();
    for (const [kind,path] of Object.entries(paths)) {
      inspect(tag+'/after_worker_upgrade/'+kind,await (await bucket.match(path))?.json(),true);
    }
  }
}
(async()=>{
  await run(false);
  await run(true);
  const count = obj=>obj.month.days.find(d=>d.date===day).conflict_count;
  console.log(JSON.stringify({online_month_count:[count(before),count(after)],
    workspace_revisions:[before.day.revision,after.day.revision,today.revision],passed,failed}));
})().catch(error=>{console.error(error);process.exitCode=1});
