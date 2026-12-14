import { useEffect, useState } from "react";
import { ChevronRight, Pencil } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { CATEGORIES, CURRENCIES, SPLIT_MODES, computeCross } from "../ledgerFields";
import type { LedgerBook, LedgerEntryDetailsItem, LedgerSplitMode } from "../types";
import { DatePill, Modal, Select } from "../ui";
import "../styles/ledger-details.css";

export function EntryLink({ title, onOpen }: { title: string; onOpen: () => void }) {
  const { t } = useApp();
  return <button type="button" className="ledger-entry-link" onClick={onOpen} aria-label={t("entryDetails") + " · " + title}>
    {title || t("entryDetails")} <ChevronRight size={14} aria-hidden="true" />
  </button>;
}

type Entry = LedgerEntryDetailsItem;
const entryPath = (ledger: number, entry: number) => "/api/ledgers/" + ledger + "/entries/" + entry;

export function LedgerEntryDetails({ book, entryId, onClose }: { book: LedgerBook; entryId: number; onClose: () => void }) {
  const { locale, t, reload, toast } = useApp();
  const [entry, setEntry] = useState<Entry>();
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const [attempt, setAttempt] = useState(0);
  const path = entryPath(book.id, entryId);
  useEffect(() => {
    let active = true;
    api<Entry>(path).then(data => { if (active) setEntry(data); })
      .catch(() => { if (active) setFailure("entryUnavailable"); });
    return () => { active = false; };
  }, [path, attempt]);

  function refresh() {
    setEditing(false);
    setFailure("");
    setEntry(undefined);
    setAttempt(n => n + 1);
    void reload().catch(() => undefined);
  }

  async function save(patch: Record<string, unknown>) {
    if (busy || !entry) return;
    setBusy(true);
    setFailure("");
    try {
      const updated = await api<Entry>(path, "PATCH", { ...patch, base_version: entry.version });
      setEntry(updated);
      setEditing(false);
      toast(t("entrySaved"));
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (err) {
      setFailure(err instanceof ApiError && err.status === 409 ? "entryConflict"
        : err instanceof ApiError && [403, 404].includes(err.status) ? "entryUnavailable"
        : err instanceof ApiError && [400, 422].includes(err.status) ? "entryInvalid" : "ledgerEntryUnconfirmed");
    } finally {
      setBusy(false);
    }
  }

  const payment = entry?.entry_type === "settlement";
  const refund = !!entry?.refund_of;
  const original = entry?.currency !== book.base_currency;
  const blocked = ["entryConflict", "entryUnavailable", "ledgerEntryUnconfirmed"].includes(failure);
  return <Modal title={t(editing ? "ledgerEditExpense" : "entryDetails")} closeLabel={t("close")} onClose={() => { if (!busy) onClose(); }}>
    <div className="stack ledger-detail">
      {!entry && !failure && <p role="status">{t("loading")}</p>}
      {entry && !editing && <>
        <div className="entry-summary">
          <small>{entry.spent_date} · {t(payment ? "ledgerSettlementTag" : refund ? "entryRefund" : `ledgerCat_${entry.category}`)}</small>
          <strong>{entry.title[locale]}</strong>
          <b className="tnum">{entry.currency} {entry.amount.toFixed(2)}</b>
          {original && <small className="tnum">{book.base_currency} {entry.amount_base.toFixed(2)} · {t("ledgerFxRate")} {entry.fx_rate_to_base}</small>}
          {!!entry.refunded && <small>{t("ledgerRefunded")} {entry.currency} {entry.refunded.toFixed(2)}</small>}
        </div>
        <div className="entry-line"><span>{t(refund ? "entryRefundTo" : "ledgerPayer")}</span><strong>{entry.payer_name}</strong></div>
        <div className="entry-line"><strong>{t(payment ? "entryRecipient" : refund ? "entryRefundSplit" : "tripExpenseOwed")}</strong>
          {!payment && <span className="muted small">{t(`ledgerSplit_${entry.split_mode}`)}</span>}
        </div>
        {Object.entries(entry.owed).map(([key, amount]) =>
          <div key={key} className="entry-line">
            <span>{book.participants.find(person => person.member_key === key)?.display_name ?? key}</span>
            <span className="tnum">{entry.currency} {amount.toFixed(2)}
              {original && <small>{book.base_currency} {entry.owed_base[key].toFixed(2)}</small>}
            </span>
          </div>)}
        {entry.note && <p className="small">{entry.note}</p>}
        {entry.can_edit ? <button type="button" className="btn primary" disabled={busy} onClick={() => setEditing(true)}>
          <Pencil size={15} /> {t("ledgerEditExpense")}
        </button> : <p className="muted small">{t(refund || entry.refunded || payment ? "entryLocked" : "entryReadOnly")}</p>}
      </>}
      {entry && editing && <EntryEditor book={book} entry={entry} busy={busy} blocked={blocked} save={save}
        cancel={() => { setEditing(false); if (!blocked) setFailure(""); }} />}
      {failure && <div className="notice warn" role="alert">{t(failure)}
        {blocked && <button type="button" className="btn sm" onClick={refresh}>{t("entryRefresh")}</button>}
      </div>}
    </div>
  </Modal>;
}

const positive = (text: string, decimals: number) => /^(?:\d+\.?\d*|\.\d+)$/.test(text)
  && (text.split(".")[1]?.length ?? 0) <= decimals && +text > 0 && +text <= 100_000_000;
const decimal = (value: string) => value.trim().replace(",", ".");

function EntryEditor({ book, entry, save, cancel, busy, blocked }: {
  book: LedgerBook; entry: Entry; save: (patch: Record<string, unknown>) => Promise<void>;
  cancel: () => void; busy: boolean; blocked: boolean;
}) {
  const { t, locale, state } = useApp();
  const [initialTitle] = useState(entry.title[locale]);
  const [title, setTitle] = useState(initialTitle);
  const [date, setDate] = useState(entry.spent_date);
  const [note, setNote] = useState(entry.note);
  const [amount, setAmount] = useState(String(entry.amount));
  const [currency, setCurrency] = useState(entry.currency);
  const [rate, setRate] = useState(String(entry.fx_rate_to_base));
  const [category, setCategory] = useState(entry.category);
  const [payer, setPayer] = useState(entry.payer_key);
  const [mode, setMode] = useState(entry.split_mode);
  const [selected, setSelected] = useState(entry.beneficiaries);
  const [exact, setExact] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(entry.owed).map(([key, value]) => [key, String(value)])));
  const [shares, setShares] = useState<Record<string, string>>(() =>
    Object.fromEntries(book.participants.map(({ member_key: key }) => [key, String(entry.split_mode === "shares" ? entry.splits[key] ?? 1 : 1)])));
  const weighted = mode === "exact" || mode === "shares";
  const values = mode === "shares" ? shares : exact;
  const splits = weighted ? Object.fromEntries(selected.map(key => [key, Number(values[key])])) : {};
  const left = Math.round(+amount * 100) - selected.reduce((sum, key) => sum + Math.round(Number(exact[key] || 0) * 100), 0);
  const valid = title.trim() && date && payer && positive(amount, 2) && positive(rate, 12) && +rate <= 1_000_000
    && selected.length && (!weighted || selected.every(key => positive(values[key] ?? "", mode === "exact" ? 2 : 4)))
    && (mode !== "exact" || left === 0);

  function changeCurrency(next: string) {
    setCurrency(next);
    const rates = state.fx_rates?.rates;
    const base = book.base_currency;
    setRate(next === entry.currency ? String(entry.fx_rate_to_base) : next === base ? "1"
      : rates?.[next] && rates[base] ? String(computeCross(next, base, rates)) : "");
  }

  // Preserve both translations and legacy split rules when only unrelated fields changed.
  const patch: Record<string, unknown> = {};
  if (title.trim() !== initialTitle.trim()) patch.title = title.trim();
  if (note !== entry.note) patch.note = note;
  if (date !== entry.spent_date) patch.spent_date = date;
  if (payer !== entry.payer_key) patch.payer_key = payer;
  if (category !== entry.category) patch.category = category;
  if (+amount !== entry.amount) patch.amount = +amount;
  if (currency !== entry.currency) patch.currency = currency;
  if (currency !== entry.currency || +rate !== entry.fx_rate_to_base) patch.fx_rate_to_base = +rate;
  if (mode !== entry.split_mode || selected.length !== entry.beneficiaries.length ||
      selected.some(key => !entry.beneficiaries.includes(key) ||
        (weighted && splits[key] !== (mode === "exact" ? entry.owed[key] : entry.splits[key]))) ||
      (mode === "exact" && +amount !== entry.amount)) {
    Object.assign(patch, { split_mode: mode, beneficiaries: selected, splits });
  }
  const canSave = !!valid && !busy && !blocked && Object.keys(patch).length > 0;
  return <form className="stack" onSubmit={e => { e.preventDefault(); if (canSave) void save(patch); }}>
    <fieldset className="entry-editor" disabled={busy}>
      <label className="field">{t("ledgerItemTitle")}
        <input required maxLength={100} value={title} onChange={e => setTitle(e.target.value)} />
      </label>
      <div className="entry-pair">
        <label className="field">{t("ledgerAmount")}
          <input required inputMode="decimal" value={amount} onChange={e => setAmount(decimal(e.target.value))} aria-invalid={!positive(amount, 2)} />
        </label>
        <div className="field">{t("ledgerCurrency")}
          <Select ariaLabel={t("ledgerCurrency")} value={currency} onChange={changeCurrency} options={CURRENCIES.map(cur => ({ value: cur, label: cur }))} />
        </div>
      </div>
      {currency !== book.base_currency && <label className="field">{t("ledgerFxRate")} · 1 {currency} → {book.base_currency}
        <input required inputMode="decimal" value={rate} onChange={e => setRate(decimal(e.target.value))} />
      </label>}
      <div className="entry-pair">
        <div className="field">{t("ledgerSpentDate")}
          <DatePill value={date} onChange={setDate} ariaLabel={t("ledgerSpentDate")} placeholder={t("datePick")} locale={locale} />
        </div>
        <div className="field">{t("entryCategory")}
          <Select ariaLabel={t("entryCategory")} value={category} onChange={setCategory} options={CATEGORIES.map(cat => ({ value: cat, label: t(`ledgerCat_${cat}`) }))} />
        </div>
        <div className="field">{t("ledgerPayer")}
          <Select ariaLabel={t("ledgerPayer")} value={payer} onChange={setPayer}
            options={book.participants.map(p => ({ value: p.member_key, label: p.display_name }))} />
        </div>
        <div className="field">{t("ledgerSplitMode")}
          <Select ariaLabel={t("ledgerSplitMode")} value={mode} options={SPLIT_MODES.map(value => ({ value, label: t(`ledgerSplit_${value}`) }))}
            onChange={value => {
              setMode(value as LedgerSplitMode);
              if (value === "reimburse") setSelected(keys => keys.filter(k => k !== payer));
            }} />
        </div>
      </div>
      <div>
        <strong className="small">{t("ledgerParticipants")}</strong>
        {book.participants.map(({ member_key: key, display_name: name }) => <div className="entry-line" key={key}>
          <label><input type="checkbox" checked={selected.includes(key)} onChange={e =>
            setSelected(e.target.checked ? [...selected, key] : selected.filter(k => k !== key))} /> {name}</label>
          {weighted && selected.includes(key) && <input aria-label={name + " · " + (mode === "shares" ? t("ledgerSplit_shares") : currency)}
            inputMode="decimal" required value={values[key] ?? ""} placeholder={mode === "shares" ? t("ledgerSplit_shares") : currency}
            onChange={e => (mode === "exact" ? setExact : setShares)({ ...values, [key]: decimal(e.target.value) })} />}
        </div>)}
        {!selected.length && <p className="small" role="status">{t("entrySelectMember")}</p>}
        {mode === "exact" && Number.isFinite(left) && <p className="small tnum" role="status">
          {t(left < 0 ? "entryOver" : "entryRemaining")} {currency} {(Math.abs(left) / 100).toFixed(2)}</p>}
      </div>
      <label className="field">{t("entryNote")}<textarea rows={2} maxLength={300} value={note} onChange={e => setNote(e.target.value)} /></label>
    </fieldset>
    <div className="row-gap end">
      <button type="button" className="btn" onClick={cancel} disabled={busy}>{t("cancel")}</button>
      <button type="submit" className="btn primary" disabled={!canSave}>{t("save")}</button>
    </div>
  </form>;
}
