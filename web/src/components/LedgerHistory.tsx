import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { CATEGORIES } from "../ledgerFields";
import type { LedgerBook, LedgerEntryItem } from "../types";
import { Select } from "../ui";
import { CloseIcon, SearchIcon } from "./Icons";
import { EntryFilters, matchesFilter, type EntryFilter } from "./ExpenseWorkflow";
import "../styles/ledger-history.css";

const PAGE = 25;
type Cursor = Pick<LedgerEntryItem, "id" | "spent_date">;
type Page = { entries: LedgerEntryItem[]; total: number; has_more: boolean; version: string };
type Result = { key: string; page?: Page; error?: string };

function inCategory(entry: LedgerEntryItem, category: string) {
  return category === "all" || (entry.stage === "estimate" || !entry.category_base
    ? entry.category === category : category in entry.category_base);
}

function matchesText(entry: LedgerEntryItem, needle: string) {
  if (!needle) return true;
  if (/^#\d+$/.test(needle)) return Number(needle.slice(1)) === entry.id;
  return [entry.title.zh, entry.title.en, entry.note, entry.spent_date].some(s => s?.toLowerCase().includes(needle));
}

export function LedgerHistory({ book, searchRef, children }: {
  book: LedgerBook;
  searchRef?: RefObject<HTMLInputElement>;
  children: (rows: LedgerEntryItem[]) => ReactNode;
}) {
  const { offline, t, reload } = useApp();
  const debt = book.kind === "debt";
  const heading = useRef<HTMLHeadingElement>(null);
  const ownRef = useRef<HTMLInputElement>(null);
  const input = searchRef ?? ownRef;
  const [text, setText] = useState("");
  const [composing, setComposing] = useState(false);
  const [category, setCategory] = useState("all");
  const [stage, setStage] = useState<EntryFilter>("all");
  const [result, setResult] = useState<Result>();
  const [retry, setRetry] = useState(0);
  const [trail, setTrail] = useState<{ scope: string; cursors: Cursor[] }>({ scope: "", cursors: [] });
  const query = text.trim().toLowerCase();
  const filtered = !!query || category !== "all" || stage !== "all";
  const count = book.entry_count ?? book.entries.length;
  const version = book.history_version;
  const scope = JSON.stringify([book.id, version, query, category, stage]);
  const cursors = scope === trail.scope ? trail.cursors : [];
  const start = cursors.length * PAGE;
  const before = cursors[cursors.length - 1];
  const key = JSON.stringify([scope, before, retry, offline]);

  // The preview includes older unfinished work, so a cursor must come from
  // a contiguous page, never from the last exception in the preview.
  const incomplete = count > book.entries.length && stage === "all";
  const contiguous = book.history_window ?? Math.min(book.entries.length, PAGE);
  const remote = incomplete && (filtered || start + PAGE > contiguous);
  const current = remote && result?.key === key ? result : undefined;
  const error = remote && offline ? "historyOffline" : current?.error;
  const pending = remote && !error && !current?.page;
  useEffect(() => {
    if (!remote || offline || composing) return;
    const controller = new AbortController();
    let current = true;
    let timeout: number | undefined;
    const timer = window.setTimeout(async () => {
      timeout = window.setTimeout(() => controller.abort(), 12_000);
      try {
        const page = await api<Page>("/api/ledgers/" + book.id + "/history", "POST", {
          category, stage, query, before, limit: PAGE, version,
        }, undefined, controller.signal);
        if (current) setResult(version && page.version !== version
          ? { key, error: "historyChanged" } : { key, page });
      } catch (e) {
        if (!current) return;
        const status = e instanceof ApiError ? e.status : 0;
        setResult({ key, error: status === 409 ? "historyChanged"
          : status === 401 || status === 403 || status === 404 ? "historyDenied" : "historyFailed" });
      } finally { window.clearTimeout(timeout); }
    }, query && !before ? 220 : 0);
    return () => {
      current = false;
      window.clearTimeout(timer);
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, [remote, offline, composing, key, book.id, query, stage, category, before, version]);

  const staged = book.entries.filter(e => matchesFilter(e, stage));
  const categories = CATEGORIES.filter(c => (stage === "all" && c in book.by_category)
    || c === category || staged.some(e => inCategory(e, c)));
  const local = staged.filter(e => inCategory(e, category) && matchesText(e, query));
  const page = current?.page;
  const total = page?.total ?? (filtered ? local.length : count);
  // Only fall back to the loaded preview on an interrupted first search.
  // Never substitute cached rows for a rejected or outdated snapshot.
  const partial = !before && filtered && (error === "historyOffline" || error === "historyFailed");
  const rows = page?.entries ?? (remote && !partial ? [] : local.slice(start, start + PAGE));
  const next = page?.has_more ?? (!remote && start + rows.length < total);
  const showPages = !!before || next;
  const searchLabel = t(debt ? "debtHistory" : "ledgerEntriesTitle");
  function go(back: boolean) {
    const last = rows[rows.length - 1];
    if (!back && !last) return;
    setTrail({ scope, cursors: back ? cursors.slice(0, -1) :
      [...cursors, { spent_date: last.spent_date, id: last.id }] });
    heading.current?.focus({ preventScroll: true });
    heading.current?.parentElement?.scrollIntoView({ block: "start" });
  }
  function clear() {
    setText("");
    setComposing(false);
    input.current?.focus();
  }
  function pagination() {
    return <div className="ledger-pagination">
      <button type="button" aria-label={t("historyNewer")} className="icon-btn history-newer"
        disabled={!before} onClick={() => go(true)}><ChevronLeft size={16} /></button>
      <span className="tnum">{rows.length ? (start + 1) + "–" + (start + rows.length) + " / " + total : "…"}</span>
      <button type="button" aria-label={t("historyOlder")} className="icon-btn history-older"
        disabled={!next} onClick={() => go(false)}><ChevronRight size={16} /></button>
    </div>;
  }
  return <section className="ledger-panel ledger-history" aria-busy={pending} aria-label={searchLabel}>
    <div className="ledger-panel-head">
      <h3 className="ledger-panel-title" ref={heading} tabIndex={-1}>
        {searchLabel}{!showPages && !pending && !error && <span className="tnum">{t("historyTotal", { n: total })}</span>}
      </h3>
      {showPages && pagination()}
    </div>
    {(count > 0 || filtered) && <div className="history-controls">
      <div className="history-search">
        <SearchIcon size={16} />
        <input ref={input} value={text} autoComplete="off" spellCheck={false} maxLength={100}
          placeholder={t("historySearch")} aria-label={t("historySearch")}
          onChange={e => setText(e.target.value)}
          onCompositionStart={() => setComposing(true)} onCompositionEnd={() => setComposing(false)}
          onKeyDown={e => {
            if (e.key === "Escape" && text && !e.nativeEvent.isComposing) {
              e.preventDefault(); e.stopPropagation(); clear();
            }
          }} />
        {text && <button className="icon-btn" type="button" aria-label={t("historyClear")} onClick={clear}><CloseIcon size={15} /></button>}
      </div>
      {!debt && categories.length > 0 && <Select variant="inline" value={category}
        ariaLabel={t("historyCategory")} onChange={setCategory}
        options={[{ value: "all", label: t("historyCategory") }, ...categories.map(c => ({ value: c, label: t(`ledgerCat_${c}`) }))]} />}
    </div>}
    {!debt && <EntryFilters book={book} showCounts={!query && category === "all"} value={stage} onChange={filter => { setStage(filter); setCategory("all"); }} />}
    {error && <div className="history-error">
      <span role="status">{t(error)}</span>
      {error !== "historyOffline" && <button type="button" className="btn sm" onClick={() => {
        if (error === "historyChanged" || error === "historyDenied") void reload();
        setRetry(n => n + 1);
      }}>{t("entryRefresh")}</button>}
    </div>}
    {partial && rows.length > 0 && <small className="muted">{t("historyPartial", { n: rows.length })}</small>}
    {pending ? <p className="small muted" role="status">{t("loading")}</p>
      : rows.length ? children(rows)
        : !error && <div className="empty" role="status">{t(filtered ? "historyNone" : debt ? "debtEmpty" : "ledgerEmptyEntries")}</div>}
    {showPages && rows.length > 5 && <div className="history-bottom">{pagination()}</div>}
  </section>;
}
