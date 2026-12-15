export interface CallDraft {
  text: string;
  revision: number;
  amount?: { before: number; after: number };
  cancelledMessage: boolean;
  needsReview: boolean;
}

export const emptyDraft: CallDraft = {
  text: "", revision: 0, cancelledMessage: false, needsReview: false,
};

const correction = /\b(?:wait|actually|correction|i meant|make (?:it|that)|change (?:it|the amount) to|instead|sorry)\b|等一下|等等|改成|更正|说错|应该是|不是.{0,16}(?:是|而是)|[，,]\s*是|訂正|じゃなくて/i;
const cancelMessage = /\b(?:do not|don't|dont|never)\s+(?:send|tell|notify|message|text)\b|\b(?:cancel|skip|hold)\b.{0,25}\b(?:message|send|notification|text)\b|(?:别|不要|不用|取消|不必|先不)(?:再|给[^，。,.]{1,12})?(?:发|发送|通知|告诉|转告)|(?:送らない|送信しない|連絡しない)/i;
const messageClause = /(?:[\s,，;；。.!?！？]*(?:and\s+(?:also\s+)?|also\s+|then\s+|顺便\s*|并且\s*|然后\s*|另外\s*|再\s*|同时\s*)?)(?:(?:(?:please|just)\s+)?\b(?:tell|notify|message|text)\b|\bsend\s+(?:(?:them|him|her|a|the|my|our)\s+)?(?:a\s+)?(?:message|text|notification)\b|告诉|通知|转告|给[^，。,.]{1,20}发(?:个|一条)?(?:消息|短信|通知))/i;
const digit = /(?<![\d.])(?:\d{1,3}(?:,\d{3})+|\d+)(?![\d.])/g;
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

type Amount = { start: number; end: number; value: number };
const yen = /(?:jpy\b|yen\b|日[元圆圓幣币]|円|[¥￥])/i;
const yenAfter = /^(?:\s*[-–]?\s*)(?:jpy\b|yen\b|日[元圆圓幣币]|円)/i;
const yenBefore = /(?:\bjpy|[¥￥])\s*$/i;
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
  for (const [pattern, parse] of patterns) {
    for (const match of text.matchAll(pattern)) {
      const start = match.index ?? 0;
      const end = start + match[0].length;
      const hasCurrency = yenBefore.test(text.slice(0, start)) || yenAfter.test(text.slice(end));
      if (!hasCurrency && (requireCurrency || pattern === eastAsian && match[0].length < 2)) continue;
      const value = parse(match[0]);
      if (Number.isSafeInteger(value) && value > 0) found.push({ start, end, value });
    }
  }
  return found.sort((a, b) => a.start - b.start);
}

export function reviseDraft(draft: CallDraft, input: string): CallDraft {
  const speech = input.trim().replace(/’/g, "'");
  if (!speech) return draft;
  const next = { ...draft, revision: draft.revision + 1 };
  const cancels = cancelMessage.test(speech);
  if (!draft.text.trim() && cancels) {
    // Recognition can deliver the original expense and its correction as
    // one final transcript. Apply the same rules as two separate utterances.
    const boundary = Math.min(...[speech.search(correction), speech.search(cancelMessage)].filter(i => i >= 0));
    const original = speech.slice(0, boundary).replace(/[，,;；。.!！\s]+$/, "");
    if (moneyContext.test(original) && amounts(original, true).length === 1) {
      const revised = reviseDraft({ ...draft, text: original }, speech.slice(boundary));
      if (revised.text && !revised.needsReview) return revised;
    }
    // Ambiguous boundaries need a manual edit before any handoff.
    return { ...next, text: speech, cancelledMessage: true, needsReview: true };
  }
  const corrects = correction.test(speech) || (cancels && yen.test(draft.text) && amounts(speech, false).length > 0);
  const removeMessage = (text: string) => text.split("\n").map((line) => {
    const clause = messageClause.exec(line);
    // Retain only the clearly independent prefix. Leave unclear boundaries to the editor.
    if (clause) {
      if (yen.test(line.slice(clause.index))) next.needsReview = true;
      return line.slice(0, clause.index).trim();
    }
    if (/\b(?:send|sharing|let .{1,30} know)\b|发消息|发短信|对外|报备|告知|連絡/i.test(line)) {
      next.needsReview = true;
    }
    return line;
  }).filter(Boolean).join("\n");

  if (cancels) {
    next.cancelledMessage = true;
    next.text = removeMessage(next.text);
  }
  if (corrects && next.text) {
    const previous = amounts(next.text, true);
    const spoken = amounts(speech, false);
    const currencyConflict = /\b(?:usd|eur|cny|dollars?|euros?|yuan)\b|人民币|美元|欧元/i.test(speech);
    const correctionPair = spoken.length === 2 && spoken[0].value === previous[0]?.value &&
      /\bnot\b|不是|じゃなくて/i.test(speech);
    if (previous.length === 1 && (spoken.length === 1 || correctionPair) && !currencyConflict && moneyContext.test(next.text)) {
      const [old] = previous;
      const replacement = spoken[spoken.length - 1];
      next.text = next.text.slice(0, old.start) + replacement.value + next.text.slice(old.end);
      next.amount = { before: old.value, after: replacement.value };
      return next;
    }
    // Preserve the reviewed baseline, require a manual edit, and expose the actual new turn in the transcript.
    next.needsReview = true;
    return next;
  }
  if (cancels) return next;
  if (next.cancelledMessage && (messageClause.test(speech) || /\bsend\b|发消息|告知|报备|連絡/i.test(speech))) {
    next.needsReview = true;
    return next;
  }
  next.text = [next.text, speech].filter(Boolean).join("\n");
  return next;
}
