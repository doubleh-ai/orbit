import type { AppState, LedgerBook, LedgerSplitMode } from "./types";

export function canWriteLedger(book: LedgerBook, state: AppState): boolean {
  const role = book.project_id != null ? state.projects.find(p => p.id === book.project_id)?.role
    : book.is_owner ? "owner" : book.participants.find(p => !p.historical && p.user_id === state.user.id)?.role;
  return role === "owner" || role === "editor";
}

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

export function requestId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (v) => v.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}
