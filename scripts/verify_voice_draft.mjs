// Replay local draft edits, without speech capture or a network.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import test from "node:test";

const ts = createRequire(new URL("../web/package.json", import.meta.url))("typescript");
const src = readFileSync(new URL("../web/src/voice/draft.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(src, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
});
const core = {};
runInNewContext(outputText, { exports: core });
const revise = (...parts) => parts.reduce(core.reviseDraft, core.emptyDraft);

for (const [initial, change, value] of [
  ["车费80元，发给小王", "不用发了，改成75元", "车费75元"],
  ["车费80元，跟同行说我到了", "别发消息", "车费80元"],
  ["车费80元，通知同事", "改成七十八块五，别发消息", "车费78.5元"],
  ["车费80元，发消息给同行", "改成78元5角2分，不发了", "车费78.52元"],
  ["Log the fare at 80 CNY and tell Alex", "Make that 75, don't send the message.", "Log the fare at 75 CNY"],
]) {
  for (const parts of [[initial, change], [initial + "。 " + change]]) {
    test(parts.join(" / "), () => {
      const result = revise(...parts);
      assert.equal(result.needsReview, false);
      assert.equal(result.cancelledMessage, true);
      assert.equal(result.text, value);
    });
  }
}

for (const [initial, change, value] of [
  ["车费80元", "改成七十八块五", "车费78.5元"],
  ["车费80元", "改成78块5毛2分", "车费78.52元"],
  ["车费七十八块五", "更正为八十元", "车费80元"],
  ["车费80元", "不是八十元，是七十五元", "车费75元"],
  ["车费80元", "改为三元五角", "车费3.5元"],
  ["车费1500日元", "改成一千三", "车费1300日元"],
  ["车费80元，明早8点提醒我", "改成九点半", "车费80元，明早九点半提醒我"],
  ["车费80元", "改成三人分", "车费80元\n三人分"],
]) {
  test(change, () => {
    const result = revise(initial, change);
    assert.equal(result.needsReview, false);
    assert.equal(result.text, value);
  });
}

for (const change of ["改成10公里", "改成三百五十，提醒我买票", "改成七十元，明早叫车", "改成9点，顺便买票",
  "改成10kg", "改成30%", "改成10箱", "改成四十块钱，明天出发", "改成70美元", "改成-42", "改成1.234",
  "改成七十八块五百", "改成七十五，发给小王", "改成三人分，外加两张票", "改成10或12", "改成80元或70元",
  "make it 100 km", "make it 10, add a reminder", "actually 10 minutes"]) {
  test("preserve for review: " + change, () => {
    const draft = revise("车费80元", change);
    assert.equal(draft.needsReview, true);
    assert.equal(draft.text, "车费80元");
    assert.equal(draft.amount, undefined);
  });
}

test("cancellation cannot remove an expense hidden inside a message", () => {
  const start = "发给小王车费80元";
  const draft = revise(start, "不用发了");
  assert.equal(draft.needsReview, true);
  assert.equal(draft.cancelledMessage, false);
  assert.equal(draft.text, start);
});
test("a later notification needs an explicit review", () => {
  const draft = revise("车费80元，通知同行", "别发消息", "发给小王");
  assert.equal(draft.needsReview, true);
});

// Cancelling one instruction must not leave a second external action in
// a draft which claims it is now private. Keep both turns for review.
for (const [initial, change] of [
  ["车费1500日元，告诉同行我到了，给妈妈发个微信", "改成1300日元，别发消息"],
  ["车费1500日元，给同事发一下定位", "别发消息"],
  ["车费1500日元，给妈妈发个微信", "别微信她了"],
  ["车费1500日元，通知同行", "别报平安了"],
  ["Log the fare at 80 CNY, ping Dave", "Don't ping Dave"],
  ["Log the fare at 80 CNY, post to the team", "Do not share on Slack"],
  ["车费1500日元，给家人报个平安", "改成1300日元，别发消息"],
  ["车费1500日元，告诉同行我到了，叫小王来接我", "别发消息"],
  ["车费1500日元，告诉同行，明早七点接我", "别发消息"],
  ["车费1500日元，通知同行和酒店", "别发消息给酒店"],
  ["车费1500日元，告诉酒店我到了，通知同行", "别发消息给酒店"],
  ["车费1500日元，提醒我通知同行", "别发消息"],
  ["车费1500日元，备注“告诉同行我到了”", "别发消息"],
  ["车费1500日元，通知同行", "不要取消通知"],
  ["车费1500日元，告诉同行我到了", "不要不发消息"],
  ["Log the bus fare at 1500 JPY, tell Sandra I arrived, ping Dave on Slack", "Make it 1300 JPY, don't send the message"],
  ["Log the fare at 80 CNY, DM Dana on Slack", "Don't send the message"],
  ["Log the fare at 80 CNY and tell Alex", "Don't cancel the message"],
  ["Log the fare at 80 CNY and tell Alex to remind me", "Don't send the message"],
]) {
  test("require review for ambiguous cancellation: " + initial + " / " + change, () => {
    const draft = revise(initial, change);
    assert.equal(draft.needsReview, true);
    assert.equal(draft.cancelledMessage, false);
    assert.equal(draft.text, initial);
    assert.equal(draft.amount, undefined);
    const together = initial + "。 " + change;
    const single = revise(together);
    assert.equal(single.needsReview, true);
    assert.equal(single.cancelledMessage, false);
    assert.equal(single.text, together);
  });
}

test("a private reminder can be corrected without claiming a message was removed", () => {
  const draft = revise("车费1500日元，明早8点提醒我联系酒店，先放待记。", "改成9点，别发消息给酒店。");
  assert.equal(draft.needsReview, false);
  assert.equal(draft.cancelledMessage, false);
  assert.equal(draft.text, "车费1500日元\n明早9点提醒我联系酒店\n先放待记");
});

test("keep the split and spoken reminder when removing a single message", () => {
  const draft = revise("车费1500日元，两人分，明早八点提醒我联系酒店，通知同行", "别发消息");
  assert.equal(draft.needsReview, false);
  assert.equal(draft.cancelledMessage, true);
  assert.equal(draft.text, "车费1500日元\n两人分\n明早八点提醒我联系酒店");
});

for (const later of ["给妈妈发个微信", "让小王知道", "ping Dave on Slack", "post to the team"]) {
  test("a later unknown action cannot silently override a cancellation: " + later, () => {
    const draft = revise("车费80元，通知同行", "别发消息", later);
    assert.equal(draft.needsReview, true);
    assert.equal(draft.text, "车费80元");
  });
}
