import type { LedgerSplitMode } from "./types";

export const CURRENCIES = [
  "CNY", "JPY", "USD", "EUR", "GBP", "HKD", "SGD",
  "TWD", "KRW", "THB", "AUD", "CAD", "CHF", "MYR", "NZD",
] as const;

export const CATEGORIES = [
  "dining", "transit", "stay", "tickets", "shopping", "groceries", "utilities", "other",
] as const;

export const SPLIT_MODES: LedgerSplitMode[] = ["equal", "shares", "exact", "reimburse"];

export function computeCross(fromCur: string, toCur: string, rates?: Record<string, number>): number {
  const fc = (fromCur || "CNY").toUpperCase();
  const tc = (toCur || "CNY").toUpperCase();
  if (fc === tc) return 1;
  const f = rates?.[fc] ?? 1;
  const to = rates?.[tc] ?? 1;
  return to > 0 ? Number((f / to).toFixed(6)) : 1;
}
