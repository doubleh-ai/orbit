// Run against the browser parser, without opening Drive or sending any links.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";

const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
const source = readFileSync(new URL("../web/src/googleFileLink.ts", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const exports = {};
runInNewContext(compiled.outputText, { exports, URL, URLSearchParams });
const parse = value => {
  const target = exports.driveTarget(value);
  return target && { ...target };
};
const id = "local-fixture";
const prefix = "https://docs.google.com/spreadsheets";
const link = prefix + "/d/" + id + "/edit";
for (const raw of [id, link, prefix + "/u/0/d/" + id + "/preview",
  "https://drive.google.com/open?id=" + id, "https://drive.google.com/file/d/" + id + "/view",
  "https://docs.google.com/document/d/" + id + "/edit#heading=h.x"]) {
  assert.deepEqual(parse(raw), { id });
}
assert.deepEqual(parse(link + "?gid=0#gid=0&range=G17"), {id, gid:0, area:"G17"});
assert.deepEqual(parse(link + "#gid=999&range=%24A%241%3A%24D%2412"), {id, gid:999, area:"A1:D12"});
assert.deepEqual(parse(link + "#gid=199"), {id, gid:199});
assert.deepEqual(parse(link + "?range=%27Trip%20costs%27!B2"), {id, area:"'Trip costs'!B2"});
for (const raw of [link + "?gid=1#gid=2", link + "#gid=-1", link + "#gid=", link + "?gid=2147483648",
  link + "?range=A1#range=B2", link + "#range=", link + "#range=Named", link + "#rangeid=123",
  link + "?id=some-other-file", "https://docs.google.com.invalid/spreadsheets/d/abcde",
  "https://drive.google.com/open?id=abcde&id=other", "https://docs.google.com/spreadsheets/d/e/published"]) {
  assert.equal(parse(raw), undefined, raw);
}
console.log("Drive links, worksheet IDs, ranges and invalid targets passed.");
