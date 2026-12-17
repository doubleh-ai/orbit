// Exercise the actual browser helpers with synthetic, in-memory itineraries.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";

const requireWeb = createRequire(new URL("../web/package.json", import.meta.url));
const ts = requireWeb("typescript");
function load(file) {
  const source = readFileSync(new URL("../web/src/" + file, import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(source, {compilerOptions: {
    module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020, jsx: ts.JsxEmit.ReactJSX,
  }});
  const exports = {};
  runInNewContext(outputText, { exports, require: name => {
    if (name === "./time") return load("time.ts");
    if (name === "./components/SharedCalendarTime") return load("components/SharedCalendarTime.tsx");
    return requireWeb(name);
  }});
  return exports;
}
const { mailConnection } = load("mailFacts.ts");
const zone = "Asia/Tokyo", date = "2099-06-01";
const inbound = { id: 1, kind: "transit", project_id: 7, date, start: "09:15", end: "12:50",
  duration_min: 155, day_offset: 0, version: "v1", mail_flight_code: "QA812",
  origin_code: "PVG", dest_code: "KIX", origin_tz: "Asia/Shanghai", dest_tz: zone };
const train = { id: 2, kind: "transit", project_id: 7, date, start: "13:55", end: "15:15",
  day_offset: 0, version: "v2", transport_mode: "rail", origin_tz: zone, dest_tz: zone,
  title: {zh: "JR 关西机场 KIX → 京都", en: "KIX → Kyoto"}, badge: "Haruka" };
const mail = "QA812 · PVG → KIX\n12:50 → 14:20";
function check({flight = {}, leg = {}, extra = [], travelers = ["avery"], text = mail, status = "active"} = {}) {
  const item = {...inbound, ...flight};
  return mailConnection({user: {username:"avery"}, projects: [{id:7, status}],
    trip_items: [item, {...train, ...leg}, ...extra]}, item, travelers, text);
}

assert.equal(check().minutes, 65);
assert.equal(check().scenario.gap, -25);
assert.equal(check({text: mail.replace("14:20", "13:05")}).scenario.gap, 50);
assert.equal(check({text: mail.replace("14:20", "13:55")}).scenario.gap, 0);
assert.equal(check({flight:{day_offset:1},leg:{date:"2099-06-02"}}).scenario.gap, -25);
assert.equal(check({extra:[{...train, id:3, travelers:["other"]}]}).next.id, 2);
assert.equal(check({leg:{origin_code:"KIX", mail_flight_code:"QA813", transport_mode:undefined}}).next.id, 2);
for (const invalid of [
  {status:"archived"}, {travelers:["other"]}, {leg:{travelers:["other"]}},
  {leg:{version:""}}, {leg:{origin_code:"HND"}}, {leg:{origin_tz:"Europe/Paris"}},
  {leg:{date:"2099-06-02"}}, {leg:{start:"12:15"}}, {leg:{start:"19:00",end:"20:10"}},
  {leg:{title:{zh:"京都 → KIX",en:"Kyoto → KIX"}}}, {leg:{end:"13:50"}},
  {extra:[{...train,id:3}]}, {text:mail + " QA813"}, {text:mail.replace("PVG", "NRT")},
  {flight:{date:"2019-06-01"}, leg:{date:"2019-06-01"}},
]) assert.equal(check(invalid), undefined, JSON.stringify(invalid));

// No same-day projection for a range, unknown origin time, offsets or multiple clocks.
for (const text of [mail+" JST", mail+" +1", mail+" 次日", mail+" 15:10", "2099/06/03 "+mail,
  mail.replace("→ 14", "to 14"), mail.replace("12:50","12:15"), mail.replace("14:20","00:20")]) {
  assert.equal(check({text})?.scenario, undefined, text);
}
// At a clock change, an ambiguous arrival or invalid departure requires manual review.
for (const [date, arrival, departure] of [["2031-11-02", "01:30", "03:45"], ["2031-03-09","01:10","02:30"]]) {
  const zone = "America/New_York";
  assert.equal(check({flight:{date, dest_tz:zone, end:arrival}, leg:{date, start:departure, origin_tz:zone, dest_tz:zone}}),undefined);
}
console.log("MAIL_CONNECTION_OK");
