import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { DebtSummary, LedgerBook, LedgerEntryItem, Locale } from "../types";
import { Modal, Select } from "../ui";

type Translate = (key: string, vars?: Record<string, string | number>) => string;
type Mode = LedgerEntryItem["entry_type"];
type Props = { book: LedgerBook; t: Translate; locale: Locale };

function member(book: LedgerBook, key: string) {
  return book.participants.find((person) => person.member_key === key)?.display_name || key;
}

function money(value: number, currency: string, locale: Locale) {
  return currency + " " + value.toLocaleString(locale === "zh" ? "zh-CN" : "en-US", {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  });
}

function requestId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (v) => v.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

function DebtBalances({ book, t, locale, summary }: Props & { summary: DebtSummary }) {
  return (
    <>
      <div className="debt-total-grid">
        {([["debtAdvanced", summary.advanced_base], ["debtRepaid", summary.repaid_base], ["debtOutstanding", summary.outstanding_base]] as const).map(([label, value]) => (
          <div className="ledger-kpi-card" key={label}>
            <span className="ledger-kpi-label">{t(label)}</span>
            <strong className="ledger-kpi-value tnum">{money(value, book.base_currency, locale)}</strong>
          </div>
        ))}
      </div>
      {summary.pairs.length > 0 && <div className="ledger-balance-list">
        {summary.pairs.map((pair) => (
          <div className="ledger-balance-row" key={pair.debtor_key + "/" + pair.creditor_key}>
            <strong>{t(pair.outstanding_base > 0 ? "debtPair" : "debtPairFull", {
              debtor: member(book, pair.debtor_key), creditor: member(book, pair.creditor_key),
            })}</strong>
            <span className="tnum">{money(pair.outstanding_base, book.base_currency, locale)}</span>
          </div>
        ))}
      </div>}
    </>
  );
}

export function DebtLedgerDetails({ book, t, locale, onDelete }: Props & { onDelete?: (id: number) => void }) {
  return (
    <section className="ledger-panel">
      <h3 className="ledger-panel-title">{t("debtHistory")}</h3>
      {!book.entries.length && <p className="small muted">{t("debtEmpty")}</p>}
      <div className="ledger-entry-list">
        {book.entries.map((entry) => {
          const other = entry.beneficiaries[0];
          return (
            <div className="ledger-entry-row" key={entry.id}>
              <div className="ledger-entry-main">
                <div className="ledger-entry-title">
                  <span className="badge">{t(entry.entry_type === "settlement" ? "debtRepay" : "debtAdvance")}</span>
                  <strong>{entry.title[locale]}</strong>
                </div>
                <span>{t(entry.entry_type === "settlement" ? "debtRepaymentFlow" : "debtAdvanceFlow", {
                  from: entry.payer_name || member(book, entry.payer_key), to: member(book, other),
                })}</span>
                <small className="muted">{entry.spent_date}{entry.note ? " · " + entry.note : ""}</small>
              </div>
              <div className="ledger-entry-amt">
                <strong className="tnum">{money(entry.amount_base, book.base_currency, locale)}</strong>
                {entry.currency !== book.base_currency && <small>{money(entry.amount, entry.currency, locale)}</small>}
                {onDelete && entry.can_delete && <button className="btn ghost sm" type="button" onClick={() => onDelete(entry.id)}>{t("delete")}</button>}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

export function DebtGuest({ book, t, locale }: Props) {
  return (
    <>
      <h2 className="ledger-panel-title">{t("ledgerKind_debt")}</h2>
      {book.debt_summary && <DebtBalances book={book} t={t} locale={locale} summary={book.debt_summary} />}
      <DebtLedgerDetails book={book} t={t} locale={locale} />
      <p className="small muted">{t("debtGuestReadOnly")} <a href="/#ledger">{t("signIn")}</a></p>
    </>
  );
}

export function DebtLedger({ book, onMembers }: { book: LedgerBook; onMembers: () => void }) {
  const { t, state, locale, reload, toast } = useApp();
  const [mode, setMode] = useState<Mode>("expense");
  const [fromKey, setFrom] = useState("");
  const [toKey, setTo] = useState("");
  const [amount, setAmount] = useState("");
  const [title, setTitle] = useState("");
  const [date, setDate] = useState(state.today);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [switchBack, setSwitchBack] = useState(false);
  const [switchError, setSwitchError] = useState("");
  const pendingEntry = useRef<{ fingerprint: string; id: string } | null>(null);
  const myRole = book.participants.find((p) => p.user_id === state.user.id)?.role;
  const canWrite = book.is_owner || myRole === "editor";
  const repay = mode === "settlement";
  const open = book.debt_summary?.pairs.filter((pair) => pair.outstanding_base > 0) ?? [];
  const payers = book.participants.filter((p) => !repay || open.some((pair) => pair.debtor_key === p.member_key));
  const from = payers.find((p) => p.member_key === fromKey) ?? payers.find((p) => p.user_id === state.user.id) ?? payers[0];
  const recipients = book.participants.filter((p) => p.member_key !== from?.member_key && (!repay || open.some((pair) =>
    pair.debtor_key === from?.member_key && pair.creditor_key === p.member_key)));
  const to = recipients.find((p) => p.member_key === toKey) ?? recipients[0];
  const remaining = open.find((p) => p.debtor_key === from?.member_key && p.creditor_key === to?.member_key)?.outstanding_base;

  function changeMode(next: Mode) {
    if (next === mode) return;
    setMode(next); setAmount(""); setTitle(""); setFrom(""); setTo(""); setError("");
  }

  async function save(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canWrite || busy || !from || !to) return;
    if (!/^\d+(?:\.\d{1,2})?$/.test(amount) || Number(amount) <= 0) { setError(t("debtBadAmount")); return; }
    if (repay && Number(amount) > (remaining ?? 0)) { setError(t("debtOverpaid")); return; }
    setBusy(true); setError("");
    try {
      const entry = {
        entry_type: mode, payer_key: from.member_key, beneficiaries: [to.member_key], amount: Number(amount),
        currency: book.base_currency, fx_rate_to_base: 1, split_mode: "reimburse",
        title: title.trim() || t(repay ? "debtRepay" : "debtAdvance"), spent_date: date,
      };
      const fingerprint = JSON.stringify(entry);
      if (pendingEntry.current?.fingerprint !== fingerprint) pendingEntry.current = { fingerprint, id: requestId() };
      await api(`/api/ledgers/${book.id}/entries`, "POST", { ...entry, request_id: pendingEntry.current.id });
      pendingEntry.current = null;
      setAmount(""); setTitle("");
      await reload(); toast(t("ledgerSavedToast"));
    } catch (e) { setError(e instanceof ApiError ? e.message : t("actionFailed")); }
    finally { setBusy(false); }
  }

  return (
    <>
      <div className="ledger-panel-head">
        <h2 className="ledger-panel-title">{t("ledgerKind_debt")}</h2>
        <div className="row-gap wrap">
          {book.is_owner && !book.project_id && <button type="button" className="btn sm" onClick={() => setSwitchBack(true)}>{t("debtToShared")}</button>}
          <a className="btn sm" href={`/api/ledgers/${book.id}/export.csv`} download>{t("ledgerExportCsv")}</a>
          <button type="button" className="btn sm" onClick={onMembers}>{t("ledgerMembersShare")}</button>
        </div>
      </div>
      {book.debt_summary && <DebtBalances book={book} t={t} locale={locale} summary={book.debt_summary} />}
      {canWrite && <form className="ledger-panel" onSubmit={save}>
        <div className="ledger-chip-row">
          {(["expense", "settlement"] as const).map((kind) => (
            <button type="button" className={`ledger-chip${mode === kind ? " is-active" : ""}`} key={kind}
              aria-pressed={mode === kind} onClick={() => changeMode(kind)}>{t(kind === "expense" ? "debtRecordAdvance" : "debtRecordRepay")}</button>
          ))}
        </div>
        {book.participants.length < 2 ? <p className="small muted">{t("debtNeedMember")}</p>
          : repay && !open.length ? <p className="small muted">{t("debtNoRepay")}</p>
          : <><div className="ledger-form-grid">
              <div className="ledger-field"><span>{t(repay ? "debtRepayer" : "debtCreditor")}</span>
                <Select ariaLabel={t(repay ? "debtRepayer" : "debtCreditor")} value={from?.member_key || ""}
                  onChange={(value) => { setFrom(value); setTo(""); setAmount(""); setError(""); }}
                  options={payers.map((person) => ({ value: person.member_key, label: person.display_name }))} />
              </div>
              <div className="ledger-field"><span>{t(repay ? "debtRecipient" : "debtDebtor")}</span>
                <Select ariaLabel={t(repay ? "debtRecipient" : "debtDebtor")} value={to?.member_key || ""}
                  onChange={(value) => { setTo(value); setAmount(""); setError(""); }}
                  options={recipients.map((person) => ({ value: person.member_key, label: person.display_name }))} />
              </div>
              <label className="ledger-field">{t("ledgerAmount")} ({book.base_currency})
                <input type="number" step="0.01" min="0.01" max={repay ? remaining : undefined} required value={amount} onChange={(e) => setAmount(e.target.value)} />
              </label>
              <label className="ledger-field">{t("debtAmountDate")}
                <input type="date" required value={date} onChange={(e) => setDate(e.target.value)} />
              </label>
              <label className="ledger-field span-2">{t("debtDescription")}
                <input maxLength={100} value={title} onChange={(e) => setTitle(e.target.value)} />
              </label>
            </div>
            <div className="row-gap wrap">
              {repay && remaining != null && <button type="button" className="btn sm" onClick={() => setAmount(remaining.toFixed(2))}>
                {t("debtAll")} · {money(remaining, book.base_currency, locale)}
              </button>}
              <button className="btn primary" type="submit" disabled={busy}>{t(repay ? "debtSaveRepay" : "debtSaveAdvance")}</button>
            </div></>}
        {error && <p role="alert">{error}</p>}
      </form>}
      <DebtLedgerDetails book={book} t={t} locale={locale} onDelete={canWrite ? async (id) => {
        try { await api(`/api/ledgers/${book.id}/entries/${id}`, "DELETE"); await reload(); }
        catch (e) { toast(e instanceof ApiError ? e.message : t("actionFailed")); }
      } : undefined} />
      {switchBack && <Modal title={t("debtToShared")} closeLabel={t("close")} onClose={() => { if (!busy) setSwitchBack(false); }}>
        <div className="stack"><p>{t("debtToSharedHint")}</p>{switchError && <p role="alert">{switchError}</p>}
          <div className="row-gap wrap"><button type="button" className="btn" disabled={busy} onClick={() => setSwitchBack(false)}>{t("cancel")}</button>
            <button type="button" className="btn primary" disabled={busy} onClick={async () => {
              setBusy(true); setSwitchError("");
              try { await api(`/api/ledgers/${book.id}/shared-conversion`, "POST"); setSwitchBack(false); await reload(); toast(t("debtToSharedDone")); }
              catch (e) { setSwitchError(e instanceof ApiError ? e.message : t("actionFailed")); } finally { setBusy(false); }
            }}>{t("debtToShared")}</button></div>
        </div>
      </Modal>}
    </>
  );
}

interface Choice { entry_type: Mode | ""; counterparty_key: string; }
interface Preview { debt_summary: DebtSummary; preview_token: string; }

export function DebtConversion({ book, onClose }: { book: LedgerBook; onClose: () => void }) {
  const { t, locale, reload } = useApp();
  const [entries, setEntries] = useState<LedgerEntryItem[] | null>(null);
  const [choices, setChoices] = useState<Record<number, Choice>>({});
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let active = true;
    setEntries(null);
    api<{ entries: LedgerEntryItem[] }>(`/api/ledgers/${book.id}/conversion-entries`)
      .then((result) => { if (active) setEntries(result.entries); })
      .catch((e) => { if (active) setError(e instanceof ApiError ? e.message : t("actionFailed")); });
    return () => { active = false; };
  }, [book.id, revision, t]);

  function update(id: number, value: Partial<Choice>) {
    setPreview(null); setError("");
    setChoices((old) => ({ ...old, [id]: { ...(old[id] ?? { entry_type: "", counterparty_key: "" }), ...value } }));
  }

  async function submit() {
    if (!entries || busy) return;
    setBusy(true); setError("");
    try {
      const result = await api<Preview>(`/api/ledgers/${book.id}/debt-conversion`, "POST", {
        entries: entries.map((entry) => ({ entry_id: entry.id, ...choices[entry.id] })),
        confirm: !!preview, ...(preview ? { preview_token: preview.preview_token } : {}),
      });
      if (preview) { onClose(); await reload(); } else setPreview(result);
    } catch (e) {
      setPreview(null);
      if (e instanceof ApiError && e.status === 409) {
        setChoices({}); setRevision((n) => n + 1); setError(t("debtStale"));
      } else setError(e instanceof ApiError ? e.message : t("actionFailed"));
    } finally { setBusy(false); }
  }

  const ready = entries && entries.every((entry) => choices[entry.id]?.entry_type && choices[entry.id]?.counterparty_key);
  return (
    <Modal title={t("debtConvert")} closeLabel={t("close")} onClose={() => { if (!busy) onClose(); }}>
      <div className="stack">
        <p className="muted small">{t("debtPreviewHint")}</p>
        {entries === null && !error && <p role="status">{t("loading")}</p>}
        {entries?.length === 0 && <p>{t("debtNoEntriesToConvert")}</p>}
        {entries?.map((entry) => {
          const choice = choices[entry.id];
          return <div className="ledger-panel debt-conversion-entry" key={entry.id}>
            <strong>{entry.title[locale]}</strong>
            <small>{entry.spent_date} · {entry.payer_name} · {money(entry.amount, entry.currency, locale)}
              {entry.currency !== book.base_currency && " · " + money(entry.amount_base, book.base_currency, locale)}</small>
            <div className="ledger-form-grid">
              <div className="ledger-field"><span>{t("debtChooseType")}</span>
                <Select ariaLabel={t("debtChooseType")} value={choice?.entry_type || ""} disabled={busy}
                  onChange={(value) => update(entry.id, { entry_type: value as Mode | "", counterparty_key: "" })}
                  options={[{ value: "", label: t("debtChooseType") }, { value: "expense", label: t("debtAdvance") }, { value: "settlement", label: t("debtRepay") }]} />
              </div>
              <div className="ledger-field"><span>{t(choice?.entry_type === "settlement" ? "debtRecipient" : "debtDebtor")}</span>
                <Select ariaLabel={t(choice?.entry_type === "settlement" ? "debtRecipient" : "debtDebtor")} value={choice?.counterparty_key || ""}
                  disabled={busy || !choice?.entry_type} onChange={(value) => update(entry.id, { counterparty_key: value })}
                  options={[{ value: "", label: t("debtChoosePerson") }, ...book.participants.filter((p) => p.member_key !== entry.payer_key)
                    .map((p) => ({ value: p.member_key, label: p.display_name }))]} />
              </div>
            </div>
            {choice?.counterparty_key && <span className="small">{t(choice.entry_type === "settlement" ? "debtRepaymentFlow" : "debtAdvanceFlow", {
              from: entry.payer_name, to: member(book, choice.counterparty_key),
            })}</span>}
          </div>;
        })}
        {preview && <><h3>{t("debtPreviewReady")}</h3><DebtBalances book={book} t={t} locale={locale} summary={preview.debt_summary} /></>}
        {error && <p role="alert">{error}</p>}
        <div className="row-gap end">
          <button type="button" className="btn" disabled={busy} onClick={onClose}>{t("cancel")}</button>
          <button type="button" className="btn primary" disabled={!ready || busy} onClick={() => void submit()}>{t(preview ? "debtConfirm" : "debtPreview")}</button>
        </div>
      </div>
    </Modal>
  );
}
