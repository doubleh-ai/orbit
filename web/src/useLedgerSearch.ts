import { useEffect, useState } from "react";
import { api } from "./api";
import { isRecordQuery, type HistoryHit } from "./searchRecords";
import type { AppState } from "./types";

type Cursor = Pick<HistoryHit, "id" | "spent_date" | "rank">;
type Page = { items: HistoryHit[]; next: Cursor | null };
type Result = Page & { key: string; failed?: boolean };

export function useLedgerSearch(needle: string, state: AppState, offline: boolean, limit: number) {
  const books = state.ledgers?.filter(book => (book.entry_count ?? 0) > book.entries.length);
  const enabled = !!books?.length && isRecordQuery(needle) && Array.from(needle).length <= 600;
  const key = enabled && !offline ? JSON.stringify([state.user.id, needle,
    books.map(book => [book.id, book.history_version ?? state.revision])]) : "";
  const [result, setResult] = useState<Result>();
  const page = result?.key === key ? result : undefined;
  const pending = !!key && (!page || (!page.failed && !!page.next && limit > page.items.length));

  useEffect(() => {
    if (!key) { setResult(undefined); return; }
    if (!pending) return;
    const controller = new AbortController();
    let disposed = false;
    let timeout: number | undefined;
    const start = window.setTimeout(async () => {
      timeout = window.setTimeout(() => controller.abort(), 6000);
      try {
        const data = await api<Page>("/api/ledgers/search", "POST",
          { query: needle, before: page?.next }, undefined, controller.signal);
        if (!disposed) setResult({ key, items: [...(page?.items ?? []), ...data.items], next: data.next });
      } catch {
        if (!disposed) setResult({ key, items: page?.items ?? [], next: page?.next ?? null, failed: true });
      } finally {
        window.clearTimeout(timeout);
      }
    }, page ? 0 : 220);
    return () => {
      disposed = true;
      window.clearTimeout(start);
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [key, needle, page, pending]);

  return {
    items: page?.items,
    more: !!page?.next && !page.failed,
    pending,
    offline: enabled && offline,
    failed: page?.failed,
    retry: () => setResult(page?.next ? { ...page, failed: false } : undefined),
  };
}
