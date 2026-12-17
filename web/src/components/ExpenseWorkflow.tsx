import { useId, useRef, useState } from "react";
import { Check, Plus, StickyNote, Trash2 } from "lucide-react";
import { useApp } from "../ctx";
import { CATEGORIES } from "../ledgerFields";
import type { ExpenseStage, LedgerBook, LedgerEntryDetailsItem, LedgerEntryItem } from "../types";
import { Select } from "../ui";
import "../styles/expense-workflow.css";

const stageKeys = { posted: "expensePosted", itemizing: "expenseItemizing", estimate: "expenseEstimate" };
const actualStages: ExpenseStage[] = ["posted", "itemizing"];
const stages: ExpenseStage[] = [...actualStages, "estimate"];

export function StageChoice({ value, onChange, actualOnly = false }: {
  value: ExpenseStage; onChange: (stage: ExpenseStage) => void; actualOnly?: boolean;
}) {
  const { t } = useApp();
  return <div className="entry-stage" role="group" aria-label={t("expenseMode")}>
    {(actualOnly ? actualStages : stages).map(stage =>
      <button type="button" key={stage} data-stage={stage} aria-pressed={value === stage}
        onClick={() => onChange(stage)}>{t(stageKeys[stage])}</button>)}
  </div>;
}

export function DeferShares({ checked, change }: { checked: boolean; change: (value: boolean) => void }) {
  const { t } = useApp();
  return <label className="defer-shares"><input type="checkbox" checked={checked}
    onChange={e => change(e.target.checked)} />{t("expenseDefer")}</label>;
}

export interface ExpenseOptionDraft {
  stage: ExpenseStage;
  defer?: boolean;
  note: string;
  expanded: boolean;
}

export function useExpenseOptions(multiple: boolean, initial?: ExpenseOptionDraft) {
  const { t } = useApp();
  const [stage, setStage] = useState<ExpenseStage>(initial?.stage ?? "posted");
  const [defer, setDefer] = useState<boolean | undefined>(initial?.defer);
  const [note, setNote] = useState(initial?.note ?? "");
  const [expanded, setExpanded] = useState(initial?.expanded ?? false);
  function restore(saved: ExpenseOptionDraft) {
    setStage(saved.stage);
    setDefer(saved.defer);
    setNote(saved.note);
    setExpanded(saved.expanded);
  }
  const estimate = stage === "estimate";
  const pending = multiple && !estimate && (defer ?? stage === "itemizing");
  function reset() {
    setStage("posted"); setNote(""); setExpanded(false); setDefer(undefined);
  }
  return {
    stage, estimate, pending, deferred: estimate || pending, multiple, setStage, setDefer,
    expanded, setExpanded, setNote, note, reset, restore,
    snapshot: { stage, defer, note, expanded },
    payload: { stage, allocation_pending: pending, note: note.trim() },
    title: (text: string) => text.trim() || (stage === "posted" ? "" : t("expenseDefaultTitle")),
    action: (key: string) => t(estimate ? "expenseSaveEstimate" : stage === "itemizing" ? "expenseSaveTotal" : key),
  };
}

export function ExpenseNote({ value, onChange, showLabel = false }: {
  value: string; onChange: (note: string) => void; showLabel?: boolean;
}) {
  const { t } = useApp();
  const hint = useId();
  return <label className="field entry-note">
    {showLabel && t("entryNote")}
    <textarea className="area" rows={2} maxLength={300} value={value} aria-label={t("entryNote")}
      aria-describedby={hint} placeholder={t("expenseNoteHint")} onChange={e => onChange(e.target.value)} />
    <small id={hint} className="muted">{t("expenseNoteVisibility")}</small>
  </label>;
}

export function ExpenseOptions({ options: o, disabled }: { options: ReturnType<typeof useExpenseOptions>; disabled: boolean }) {
  const { t } = useApp();
  return <fieldset className="entry-workflow" disabled={disabled}>
    <div className="entry-options">
      <StageChoice value={o.stage} onChange={o.setStage} />
      <button type="button" className="entry-note-toggle btn sm ghost" aria-expanded={o.expanded}
        onClick={() => o.setExpanded(!o.expanded)}>
        <StickyNote size={15} />{t(o.note ? "entryNote" : "expenseAddNote")}{o.note && <Check size={13} />}
      </button>
    </div>
    {o.stage !== "posted" && <small className="muted" role="status">{t(o.estimate ? "expenseEstimateHint" : "expenseTotalHint")}</small>}
    {o.expanded && <ExpenseNote value={o.note} onChange={o.setNote} />}
    {!o.estimate && o.multiple && <DeferShares checked={o.pending} change={o.setDefer} />}
  </fieldset>;
}

export type EntryFilter = "all" | "itemizing" | "estimate" | "pending";
export function matchesFilter(entry: LedgerEntryItem | undefined, filter: EntryFilter) {
  return filter === "all" || (filter === "pending" ? !!entry?.allocation_pending : entry?.stage === filter);
}

export function EntryFilters({ book, value, onChange, showCounts = true }: {
  showCounts?: boolean;
  book: LedgerBook; value: EntryFilter; onChange: (filter: EntryFilter) => void;
}) {
  const { t } = useApp();
  const filters = (["itemizing", "pending", "estimate"] as const).map(filter =>
    ({ filter, count: book.entries.filter(entry => matchesFilter(entry, filter)).length }));
  if (value === "all" && !filters.some(f => f.count)) return null;
  return <div className="entry-filters">
    <div role="group" aria-label={t("expenseFilter")}>
      <button type="button" data-filter="all" aria-pressed={value === "all"} onClick={() => onChange("all")}>{t("expenseAll")}</button>
      {filters.filter(f => f.count || f.filter === value).map(({ filter, count }) =>
        <button type="button" key={filter} data-filter={filter} aria-pressed={value === filter} onClick={() => onChange(filter)}>
          {t(filter === "pending" ? "expenseUnallocated" : stageKeys[filter])}{showCounts && " · " + count}
        </button>)}
    </div>
    {showCounts && !!book.estimated_base && <small className="tnum">{t("expenseEstimatedTotal")} · {book.base_currency} {book.estimated_base.toFixed(2)}</small>}
  </div>;
}

export function ExpenseStatus({ entry, showNote = true }: { entry: LedgerEntryItem; showNote?: boolean }) {
  const { t } = useApp();
  return <div className="entry-status">
    {entry.stage === "estimate" && <span>{t("expenseEstimate")}</span>}
    {entry.stage === "itemizing" && <span>{t("expenseItemizing")} · {t("expenseRemaining")} {entry.currency} {(entry.remaining ?? entry.amount).toFixed(2)}</span>}
    {entry.stage === "posted" && !!entry.items?.length && <span>{t("expenseItemized")} · {entry.items.length}</span>}
    {entry.allocation_pending && <span>{t("expenseUnallocated")}</span>}
    {showNote && entry.note && <StickyNote size={14} aria-label={t("entryNote")} />}
  </div>;
}

type Line = { key: number; title: string; amount: string; category: string };
export function ItemEditor({ entry, save, cancel, busy, blocked }: {
  entry: LedgerEntryDetailsItem; save: (patch: Record<string, unknown>) => Promise<void>;
  cancel: () => void; busy: boolean; blocked: boolean;
}) {
  const { t, locale } = useApp();
  const [lines, setLines] = useState<Line[]>(() => (entry.items ?? []).map((item, key) => ({ ...item, key, amount: String(item.amount) })));
  const next = useRef(lines.length);
  const total = Math.round(entry.amount * 100);
  const validAmount = (str: string) => /^(?:\d+\.?\d{0,2}|\.\d{1,2})$/.test(str) && Number(str) > 0 && Number(str) <= 100_000_000;
  const used = lines.reduce((sum, line) => sum + (validAmount(line.amount) ? Math.round(Number(line.amount) * 100) : 0), 0);
  const remaining = total - used;
  const canSave = !busy && !blocked && remaining >= 0 && (lines.length > 0 || !!entry.items?.length) &&
    lines.every(line => validAmount(line.amount) && line.title.trim());
  const fmt = (cents: number) => (cents / 100).toFixed(2);
  function update(key: number, changes: Partial<Line>) {
    setLines(prev => prev.map(x => x.key === key ? { ...x, ...changes } : x));
  }
  return <form className="stack item-editor" onSubmit={e => {
    e.preventDefault();
    if (canSave) void save({ items: lines.map(line => ({ title: line.title.trim(), category: line.category, amount: Number(line.amount) })) });
  }}>
    <div className="entry-summary">
      <strong>{entry.title[locale]}</strong>
      <small className="tnum">{entry.currency} · {t("expenseItemTotal", { done: fmt(used), total: fmt(total) })}</small>
      <progress value={Math.min(used, total)} max={total} aria-label={t("expenseItemize")} />
      <strong className="tnum" role="status" data-over={remaining < 0}>{remaining === 0 ? t("expenseItemized") :
        t(remaining < 0 ? "entryOver" : "expenseRemaining") + " " + entry.currency + " " + fmt(Math.abs(remaining))}</strong>
    </div>
    <small className="muted">{t("expenseItemsHint")}</small>
    <fieldset className="entry-editor" disabled={busy || blocked}>
      {lines.map((line, index) => <div className="item-row" key={line.key}>
        <input className="item-name" required maxLength={100} aria-label={t("expenseItemTitle") + " " + (index + 1)}
          placeholder={t("expenseItemTitle")} value={line.title} onChange={e => update(line.key, { title: e.target.value })} />
        <Select value={line.category} ariaLabel={t("entryCategory") + " " + (index + 1)}
          onChange={category => update(line.key, { category })}
          options={CATEGORIES.map(value => ({ value, label: t(`ledgerCat_${value}`) }))} />
        <input className="tnum" required inputMode="decimal" aria-label={t("expenseItemAmount") + " " + (index + 1)}
          placeholder="0.00" value={line.amount} aria-invalid={!!line.amount && !validAmount(line.amount)}
          onChange={e => update(line.key, { amount: e.target.value.trim().replace(",", ".") })} />
        <button type="button" className="icon-btn" aria-label={t("expenseItemRemove", { n: index + 1 })}
          onClick={() => setLines(lines.filter(x => x.key !== line.key))}><Trash2 size={15} /></button>
        {!line.amount && remaining > 0 && <button type="button" className="btn ghost sm item-rest"
          onClick={() => update(line.key, { amount: fmt(remaining) })}>{t("expenseFillRest")} · {fmt(remaining)}</button>}
      </div>)}
      <button className="btn sm item-add" type="button" disabled={lines.length >= 100 || remaining <= 0}
        onClick={() => setLines([...lines, { key: next.current++, title: "", category: entry.category, amount: "" }])}>
        <Plus size={15} />{t("expenseItemAdd")}
      </button>
    </fieldset>
    <div className="row-gap end">
      <button type="button" className="btn" onClick={cancel} disabled={busy}>{t("cancel")}</button>
      <button type="submit" className="btn primary" disabled={!canSave}>{t(remaining === 0 ? "expenseFinish" : "expenseSaveProgress")}</button>
    </div>
  </form>;
}
