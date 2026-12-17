export interface CallDraft {
  text: string;
  revision: number;
  amount?: { before: number; after: number; currency: string };
  cancelledMessage: boolean;
  needsReview: boolean;
}

export const emptyDraft: CallDraft = {
  text: "", revision: 0, cancelledMessage: false, needsReview: false,
};

const correction = /\b(?:wait|actually|correction|i meant|make (?:it|that)|change (?:it|the amount|the time) to|instead|sorry)\b|等一下|等等|改[成到为]|更正|说错|应该是|实际(?:车费|金额|费用)?(?:是|为)?|不是.{0,16}(?:是|而是)|[，,]\s*是|訂正|じゃなくて/i;
const cancelMessage = /\b(?:do not|don't|dont|never)\s+(?:send|tell|notify|message|text)\b|\b(?:cancel|skip|hold)\b.{0,25}\b(?:message|send|notification|text)\b|(?:别|不要|不用|取消|不必|先不|不(?=发了))(?:再|给[^，。,.]{1,12})?(?:发|发送|通知|告诉|转告)|(?:送らない|送信しない|連絡しない)/i;
const messageClause = /(?:[\s,，;；。.!?！？]*(?:and\s+(?:also\s+)?|also\s+|then\s+|顺便\s*|并且\s*|然后\s*|另外\s*|再\s*|同时\s*)?)(?:(?:(?:please|just)\s+)?\b(?:tell|notify|message|text)\b|\bsend\s+(?:(?:them|him|her|a|the|my|our)\s+)?(?:a\s+)?(?:message|text|notification)\b|告诉|通知|转告|发给|发(?:个|一条)?(?:消息|短信|通知)|(?:跟|对|和)[^，。,.]{1,16}说|给[^，。,.]{1,20}发(?:个|一条)?(?:消息|短信|通知))/i;
const digit = /(?<![\d.\-])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?(?!\d|\.\d)/g;
const eastAsian = /[零〇一二两兩三四五六七八九十百千万萬]+/g;
const smallNumbers: Record<string, number> = {
  zero: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9,
  ten: 10, eleven: 11, twelve: 12, thirteen: 13, fourteen: 14, fifteen: 15, sixteen: 16,
  seventeen: 17, eighteen: 18, nineteen: 19, twenty: 20, thirty: 30, forty: 40, fifty: 50,
  sixty: 60, seventy: 70, eighty: 80, ninety: 90,
};
const english = new RegExp(
  `\\b(?:${Object.keys(smallNumbers).filter((word) => word !== "zero").join("|")})` +
  `(?:[ -]+(?:${Object.keys(smallNumbers).join("|")}|hundred|thousand|and(?=[ -]+(?:${Object.keys(smallNumbers).join("|")}))))*\\b`, "gi",
);

type Amount = { start: number; end: number; value: number; currency?: string; includesUnit?: boolean };
const currencies: Record<string, string> = {
  日元: "JPY", 日圆: "JPY", 日圓: "JPY", 日币: "JPY", 日幣: "JPY", 円: "JPY", YEN: "JPY",
  元: "CNY", 块: "CNY", 人民币: "CNY", YUAN: "CNY", 泰铢: "THB", BAHT: "THB", 美元: "USD", 欧元: "EUR",
};
const iso = "JPY|CNY|USD|EUR|THB|GBP|HKD|SGD|TWD|KRW|AUD|CAD|CHF|MYR|NZD";
const afterAmount = new RegExp(`^\\s*[-–]?\\s*(${Object.keys(currencies).join("|")}|${iso})(?![a-z])`, "i");
const beforeAmount = new RegExp(`(?:^|[^a-z])(${iso})\\s*$`, "i");
const clock = /(?:\d{1,2}|[零一二两三四五六七八九十]{1,3})\s*点(?:半|\d{1,2}分?)?|\d{1,2}[:：]\d{2}(?:\s*[ap]m)?|\b\d{1,2}\s*[ap]m\b/gi;
const headcount = /(?:\d+|[一二两三四五六七八九十]{1,3})\s*(?:个)?人(?:平摊|均摊|分摊|分)|\b\d+\s+(?:people|ways)\b/gi;
const moneyContext = /\b(?:cost|expense|spent|paid|fare|receipt|log|record)\b|开销|支出|花了|记[一笔账一下]*|车费|付款|费用|領収|運賃|記録|料金/i;

function parseAsian(text: string): number {
  const digits = "零一二三四五六七八九";
  const units: Record<string, number> = { 十: 10, 百: 100, 千: 1000, 万: 10000 };
  const normalised = text.replace(/[两兩]/g, "二").replace(/〇/g, "零").replace(/萬/g, "万");
  if (!/[十百千万]/.test(normalised)) {
    return Number(Array.from(normalised, (chr) => digits.indexOf(chr)).join(""));
  }
  let total = 0;
  let section = 0;
  let pending: number | undefined;
  let lastUnit = 1;
  for (const chr of normalised) {
    const unit = units[chr];
    if (!unit) {
      if (chr === "零") lastUnit = 1;
      pending = digits.indexOf(chr);
    } else if (unit === 10000) {
      total += (section + (pending ?? (section ? 0 : 1))) * unit;
      section = 0;
      pending = undefined;
      lastUnit = unit;
    } else {
      section += (pending ?? 1) * unit;
      pending = undefined;
      lastUnit = unit;
    }
  }
  // 一千三 is the spoken form of 一千三百. 一千零三 is 1003.
  return total + section + (pending ?? 0) * Math.max(1, lastUnit / 10);
}

function parseEnglish(text: string): number {
  let total = 0;
  let section = 0;
  for (const word of text.toLowerCase().split(/[ -]+/)) {
    if (word === "hundred") section *= 100;
    else if (word === "thousand") {
      total += section * 1000;
      section = 0;
    } else section += smallNumbers[word] ?? 0;
  }
  return total + section;
}

function amounts(text: string, requireCurrency: boolean): Amount[] {
  const patterns: [RegExp, (raw: string) => number][] = [
    [digit, (raw) => Number(raw.replace(/,/g, ""))],
    [eastAsian, parseAsian],
    [english, parseEnglish],
  ];
  const found: Amount[] = [];
  // Keep spoken tenths and hundredths in one span, including their units.
  const fraction = /(?<![\d.\-])(\d+|[零〇一二两兩三四五六七八九十百千万萬]+)[元块]([\d零一二两三四五六七八九])(?:[角毛](?:([\d零一二两三四五六七八九])分)?|(分))?(?![\d十百千万点人日号个])/g;
  const number = (part: string) => /^\d+$/.test(part) ? Number(part) : parseAsian(part);
  for (const match of text.matchAll(fraction)) {
    const start = match.index!;
    const fen = number(match[1]) * 100 + number(match[2]) * (match[4] ? 1 : 10) + number(match[3] ?? "0");
    if (fen > 0 && fen < 10_000_000_000) {
      found.push({ start, end: start + match[0].length, value: fen / 100, currency: "CNY", includesUnit: true });
    }
  }
  for (const [pattern, parse] of patterns) {
    for (const match of text.matchAll(pattern)) {
      const start = match.index ?? 0;
      const end = start + match[0].length;
      if (found.some(item => start < item.end && item.start < end)) continue;
      const unit = (afterAmount.exec(text.slice(end))?.[1] ?? beforeAmount.exec(text.slice(0, start))?.[1])?.toUpperCase();
      if (!unit && (requireCurrency || pattern === eastAsian && match[0].length < 2)) continue;
      const value = parse(match[0]);
      if (Number.isFinite(value) && value > 0 && value < 100_000_000) {
        found.push({ start, end, value, currency: unit && (currencies[unit] ?? unit) });
      }
    }
  }
  return found.sort((a, b) => a.start - b.start);
}

// Apply a local edit only when the *entire* utterance can be accounted for.
// In particular, do not turn "10 km" into a price or drop a second instruction.
function hasRemainder(text: string, values: Amount[] = []): boolean {
  let rest = text;
  for (const item of [...values].reverse()) {
    const left = rest.slice(0, item.start);
    const right = rest.slice(item.end);
    rest = (item.currency ? left.replace(beforeAmount, "") : left) + " " +
      (item.includesUnit ? right : right.replace(afterAmount, ""));
  }
  return Boolean(rest
    .replace(cancelMessage, " ")
    .replace(/(?:消息|短信|通知)(?:给(?:酒店|同行|同事))?|只保留自己的提醒|\b(?:the )?(?:message|text|notification)\b/gi, " ")
    .replace(/等一下|等等|改[成到为]|更正为?|说错了?|应该是|实际(?:车费|金额|费用)?(?:是|为)?|不是|而是|车费|是|了|じゃなくて|訂正|\b(?:wait|actually|correction|i meant|make (?:it|that)|change (?:it|the amount|the time) to|instead|sorry|not)\b/gi, " ")
    .replace(/[\s.,，。;；!！:：]/g, ""));
}

// A partial cancellation must not leave a second instruction in a draft
// labelled "removed". Only retain independently understood local details.
const otherAction = /微信|发给|发一下|转发|发送|分享|共享|报个?平安|告知|给.{1,12}发|让.{1,12}知道|对外|报备|連絡|\b(?:send|ping|dm|post|share|slack|wechat|email)\b/i;
const nestedAction = /[“”「」"：:]|提醒我|、|和|以及|然后|顺便|另记|备注|\b(?:and|remind|then|log|record)\b/i;
function standaloneDetail(text: string): boolean {
  return text.split(/\.\s+|[，。；;\n]|,(?!\d)/).every(raw => {
    const part = raw.trim().replace(/[.!！]+$/, "");
    if (!part) return true;
    if (messageClause.test(part) || otherAction.test(part)) return false;
    if (/^(?:我|刚|我刚)?到[\p{L}]{1,10}了?$|^I (?:just )?arrived (?:in|at) [\p{L} -]+$/iu.test(part)) return true;
    if (/^(?:先)?(?:放|记在)?(?:待记|草稿)$|^(?:车费|费用|账单|票钱)(?:是)?我(?:支付|付|垫付)的$|^I (?:paid|covered) (?:the |my )?(?:fare|bill|expense)$/i.test(part)) return true;
    if (/^(?:明早|明晚|今天|明天|上午|下午|晚上)?(?:[\d零一二两三四五六七八九十]{1,3}点半?|\d{1,2}:\d\d)?提醒我.+|^remind me\b/i.test(part)) return true;
    if (part.replace(headcount, "") === "") return true;
    if (!moneyContext.test(part)) return false;
    const numbers = amounts(part, true);
    if (numbers.length !== 1) return false;
    const price = numbers[0];
    const end = part.slice(price.end);
    const trailing = price.includesUnit ? end : end.replace(afterAmount, "");
    return !trailing.trim() && !/[“”「」"：:]|\b(?:and|then)\b|然后|顺便/i.test(part);
  });
}

function cancelOutbound(text: string, change: string) {
  const kept: string[] = [];
  let removed = false;
  for (const line of text.split(/[，。；;\n]|,(?!\d)/)) {
    const match = messageClause.exec(line);
    if (match) {
      const action = line.slice(match.index + match[0].length);
      // Do not guess the target of a scoped or nested cancellation.
      if (removed || /消息给|短信给|通知给|给.{1,12}发/.test(change) ||
          nestedAction.test(action) || otherAction.test(action) ||
          amounts(action, true).length || messageClause.test(action)) return;
      removed = true;
    }
    const part = (match ? line.slice(0, match.index) : line).trim();
    if (!standaloneDetail(part)) return;
    if (part) kept.push(part);
  }
  return { text: kept.join("\n"), removed };
}

export function reviseDraft(draft: CallDraft, input: string): CallDraft {
  const speech = input.trim().replace(/’/g, "'");
  if (!speech) return draft;
  const next = { ...draft, revision: draft.revision + 1 };
  const review = { ...next, needsReview: true };
  const cancels = cancelMessage.test(speech);
  // Ambiguous negation or unsupported cancellation must never be appended
  // to the positive instruction as though both should be followed.
  const unsupported = !cancels && /(?:别|不必|不要|取消|不用|先不).{0,16}(?:微信|发|短信|传给|消息|共享|分享|报个?平安|联络|联系)|\b(?:do not|don't|dont|never|cancel)\b.{0,20}\b(?:ping|dm|post|share|slack|wechat|email|contact)\b/i.test(speech);
  if (unsupported || /(?:不要|不用|别|不必|不)\s*(?:不|别|取消).{0,20}(?:发|通知|告诉|联系|消息)|\b(?:do not|don't|dont|not|never)\s+(?:cancel|skip|hold|not)\b.{0,30}\b(?:send|text|notify|message|tell)\b/i.test(speech)) {
    return { ...review, text: draft.text || speech };
  }
  if (!draft.text.trim() && (cancels || speech.search(correction) > 0)) {
    // Recognition can deliver the original expense and its correction as
    // one final transcript. Apply the same rules as two separate utterances.
    const boundary = Math.min(...[speech.search(correction), speech.search(cancelMessage)].filter(i => i >= 0));
    const original = speech.slice(0, boundary).replace(/[，,;；。.!！\s]+$/, "");
    if (moneyContext.test(original) && amounts(original, true).length === 1) {
      const revised = reviseDraft({ ...draft, text: original }, speech.slice(boundary));
      if (revised.text && !revised.needsReview) return revised;
    }
    // Ambiguous boundaries need a manual edit before any handoff.
    if (cancels || amounts(original, true).length) {
      return { ...next, text: speech, needsReview: true };
    }
  }
  const corrects = correction.test(speech) || (cancels && amounts(speech, true).length > 0);
  if (cancels) {
    const result = cancelOutbound(draft.text, speech);
    if (!result || (!corrects && hasRemainder(speech))) return review;
    next.text = result.text;
    next.cancelledMessage ||= result.removed;
  }
  if (corrects && next.text) {
    // Bind units before looking for an implicit amount. A time or a split count
    // must never become the price, even if the previous draft has one fare.
    const times = speech.match(clock) ?? [];
    const splits = speech.match(headcount) ?? [];
    const rest = speech.replace(clock, " ").replace(headcount, " ");
    if (times.length || splits.length) {
      let revised = next.text;
      if (times.length) {
        if (times.length !== 1 || revised.match(clock)?.length !== 1 || !/提醒我|remind me/i.test(revised) ||
            /明晚|明早|明天|后天|上午|下午|晚上|tomorrow|tonight/i.test(speech)) return review;
        revised = revised.replace(clock, times[0]);
      }
      if (splits.length) {
        if (splits.length !== 1 || (revised.match(headcount)?.length ?? 0) > 1 ||
            amounts(revised, true).length !== 1 || !moneyContext.test(revised)) return review;
        revised = revised.match(headcount) ? revised.replace(headcount, splits[0]) : revised + "\n" + splits[0];
      }
      if (hasRemainder(rest)) return review;
      return { ...next, text: revised };
    }
    const previous = amounts(next.text, true);
    const spoken = amounts(speech, false);
    const currencyConflict = spoken.some(a => a.currency && a.currency !== previous[0]?.currency) ||
      hasRemainder(speech, spoken) ||
      (spoken.some(a => !a.currency) && Boolean(next.text.match(clock) || next.text.match(headcount)) && !moneyContext.test(speech));
    const correctionPair = spoken.length === 2 && spoken[0].value === previous[0]?.value &&
      /\bnot\b|不是|じゃなくて/i.test(speech);
    // A bare correction after a different turn might refer to the later
    // item. Never reach back past that turn solely because it lacks a price.
    const sameTurn = amounts(draft.text.slice(draft.text.lastIndexOf("\n") + 1), true).length === 1;
    if (previous.length === 1 && (correctionPair || (sameTurn && spoken.length === 1)) && !currencyConflict && moneyContext.test(next.text)) {
      const [old] = previous;
      const replacement = spoken[spoken.length - 1];
      next.text = next.text.slice(0, old.start) + replacement.value + (old.includesUnit ? "元" : "") + next.text.slice(old.end);
      next.amount = { before: old.value, after: replacement.value, currency: old.currency! };
      return next;
    }
    // Preserve the reviewed baseline, require a manual edit, and expose the actual new turn in the transcript.
    return review;
  }
  if (cancels) return next;
  if (next.cancelledMessage && !standaloneDetail(speech)) return review;
  next.text = [next.text, speech].filter(Boolean).join("\n");
  return next;
}
