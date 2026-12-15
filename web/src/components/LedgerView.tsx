import { EntryLink, LedgerEntryDetails } from "./LedgerEntryDetails";
import { EntryFilters, ExpenseOptions, ExpenseStatus, matchesFilter, useExpenseOptions, type EntryFilter } from "./ExpenseWorkflow";
import { LedgerReportButton } from "./LedgerReport";
import { CURRENCIES, CATEGORIES, SPLIT_MODES, computeCross, requestId } from "../ledgerFields";
import { EntityPicker } from "./EntityPicker";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../api";
import { useAgentPage, useApp } from "../ctx";
import type {
  LedgerBook,
  LedgerDraft,
  LedgerEntryItem,
  LedgerKind,
  LedgerSplitMode,
} from "../types";
import { Modal, Select, DatePill } from "../ui";
import { BedDouble, ImageIcon, Shapes, ShoppingBag, ShoppingBasket, Ticket, TrainFront, Utensils, Zap, type LucideIcon } from "lucide-react";
import { useUiState } from "../uiCache";
import { CloseIcon, CopyIcon, PlusIcon, RefreshIcon, UsersIcon } from "./Icons";
import { VoiceMicButton } from "./VoiceMicButton";
import { DebtConversion, DebtLedger } from "./DebtLedger";
import "../styles/ledger.css";

function RefundModal({ entry, onClose }: { entry: LedgerEntryItem; onClose: () => void }) {
  const { reload, t, locale, toast } = useApp();
  const [amountText, setAmountText] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const refunded = entry.refunded ?? 0;
  const balance = Number((entry.amount - refunded).toFixed(2));
  const amount = Number(amountText);
  const valid = /^(?:[0-9]+(?:\.[0-9]{1,2})?|\.[0-9]{1,2})$/.test(amountText) && amount > 0 && amount <= balance;
  async function submit() {
    if (!valid || busy || failure) return;
    setBusy(true);
    try {
      await api("/api/ledgers/" + entry.ledger_id + "/entries/" + entry.id + "/refund", "POST", { amount, refunded });
      toast(t("ledgerRefundDone"));
      onClose();
    } catch (err) {
      setFailure(t(err instanceof ApiError && err.status === 409 ? "ledgerRefundChanged" : "ledgerRefundUnknown"));
    } finally {
      setBusy(false);
      await reload().catch(() => undefined);
    }
  }
  return <Modal title={t("ledgerRefund")} closeLabel={t("close")} onClose={() => { if (!busy) onClose(); }}>
    <form className="stack" onSubmit={e => { e.preventDefault(); void submit(); }}>
      <div className="ledger-refund-order">
        <strong>{t("ledgerRefundFrom")} #{entry.id} · {entry.title[locale]}</strong>
        <span className="small muted">{entry.spent_date} · {entry.payer_name} · {entry.currency} {entry.amount.toFixed(2)}</span>
        <span className="tnum">{t("ledgerRefunded")} {refunded.toFixed(2)} · {t("ledgerRefundRemaining")} {entry.currency} {balance.toFixed(2)}</span>
      </div>
      <label className="field">{t("ledgerRefundAmount")} · {entry.currency}
        <input type="text" inputMode="decimal" autoFocus required placeholder="0.00" value={amountText} disabled={busy || !!failure}
          onChange={e => setAmountText(e.target.value.trim().replace(",", "."))} aria-invalid={!!amountText && !valid} />
      </label>
      <p className="small muted">{t("ledgerRefundDesc")}</p>
      {failure && <p role="alert" className="notice warn">{failure}</p>}
      <div className="row-gap wrap end ledger-refund-actions">
        <button type="button" className="btn ghost sm" disabled={busy || !!failure} onClick={() => setAmountText(balance.toFixed(2))}>{t("ledgerRefundAll")}</button>
        <button type="button" className="btn sm" disabled={busy} onClick={onClose}>{t("cancel")}</button>
        <button type="submit" className="btn sm primary" disabled={busy || !valid || !!failure}>{t("ledgerRefund")}</button>
      </div>
    </form>
  </Modal>;
}

const COMMON_CURRENCIES = ["CNY", "JPY", "USD", "EUR", "HKD"] as const;

const CATEGORY_ICON: Record<string, LucideIcon> = {
  dining: Utensils, transit: TrainFront, stay: BedDouble, tickets: Ticket,
  shopping: ShoppingBag, groceries: ShoppingBasket, utilities: Zap, other: Shapes,
};

function CatIcon({ cat }: { cat: string }) {
  const Icon = CATEGORY_ICON[cat] ?? Shapes;
  return <Icon size={13} strokeWidth={1.8} />;
}

const LEDGER_KINDS: LedgerKind[] = ["personal", "shared", "debt", "household", "work"];

function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = () => reject(new Error("read failed"));
    reader.readAsDataURL(file);
  });
}

export function LedgerView() {
  const { state, locale, t, reload, toast } = useApp();
  const uid = state.user.id;
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const books = state.ledgers ?? [];
  const fxRates = state.fx_rates?.rates;

  const [activeId, setActiveId] = useUiState<number | null>(uid, "ledger.activeId", books[0]?.id ?? null);

  useEffect(() => {
    try {
      const saved = sessionStorage.getItem("orbit.focus_ledger_id");
      if (saved) {
        sessionStorage.removeItem("orbit.focus_ledger_id");
        const num = Number(saved);
        if (Number.isFinite(num) && num > 0) setActiveId(num);
      }
    } catch {
      /* ignore storage errors */
    }
  }, [setActiveId]);

  const book: LedgerBook | undefined = useMemo(
    () => books.find((b) => b.id === activeId) ?? books[0],
    [books, activeId],
  );


  useAgentPage({ ledger_id: book?.id });

  // Entry form state
  const [title, setTitle] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("CNY");
  const [fxInput, setFxInput] = useState("1");
  const [category, setCategory] = useState<string>("dining");
  const [payerKey, setPayerKey] = useState(state.user.username);
  const [splitMode, setSplitMode] = useUiState<LedgerSplitMode>(uid, "ledger.splitMode", "equal");
  const [beneficiaries, setBeneficiaries] = useState<string[]>([]);
  const [splits, setSplits] = useState<Record<string, string>>({});
  const [spentDate, setSpentDate] = useState(state.today);
  const activeMembers = useMemo(() => book?.participants.filter(p => !p.historical) ?? [], [book]);
  const options = useExpenseOptions(activeMembers.length > 1);
  const [stageFilter, setStageFilter] = useState<EntryFilter>("all");
  const [submitting, setSubmitting] = useState(false);
  const pendingEntry = useRef<{ fingerprint: string; id: string } | null>(null);
  const settlementLock = useRef(false);
  const [settling, setSettling] = useState(false);

  // AI Draft state (from voice or receipt camera/gallery)
  const [parsing, setParsing] = useState(false);
  const [draft, setDraft] = useState<LedgerDraft | null>(null);
  const [lastTranscript, setLastTranscript] = useState("");

  // Filters & modals
  const [catFilter, setCatFilter] = useUiState<string>(uid, "ledger.catFilter", "all");
  const [newBookOpen, setNewBookOpen] = useState(false);
  const [newBookName, setNewBookName] = useState("");
  const [newBookKind, setNewBookKind] = useState<LedgerKind>("shared");
  const [newBookBaseCur, setNewBookBaseCur] = useState("CNY");
  const [newBookBudget, setNewBookBudget] = useState("0");
  const [converting, setConverting] = useState<number | null>(null);

  const [detail, setDetail] = useState<{ bookId: number; entryId: number } | null>(null);
  useEffect(() => setDetail(null), [book?.id]);
  const [refund, setRefund] = useState<LedgerEntryItem | null>(null);
  const [shareModalOpen, setShareModalOpen] = useState(false);
  const [virtualName, setVirtualName] = useState("");
  const [orbitUsername, setOrbitUsername] = useState("");
  const [passcodeInput, setPasscodeInput] = useState("");

  const cameraRef = useRef<HTMLInputElement>(null);
  const galleryRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!book) return;
    options.reset();
    setStageFilter("all");
    setTitle("");
    setAmount("");
    setDraft(null);
    setLastTranscript("");
    pendingEntry.current = null;
    setCurrency(book.base_currency);
    setFxInput("1");
    const keys = activeMembers.map((p) => p.member_key);
    setBeneficiaries(keys);
    const me = keys.includes(state.user.username) ? state.user.username : keys[0] ?? "";
    setPayerKey(me);
    const initSplits: Record<string, string> = {};
    keys.forEach((k) => { initSplits[k] = "1"; });
    setSplits(initSplits);
  }, [book?.id]);

  useEffect(() => {
    if (!book) return;
    setFxInput(String(computeCross(currency, book.base_currency, fxRates)));
  }, [currency, book?.base_currency, fxRates]);

  // An older device can still have the editor open when a member leaves.
  useEffect(() => {
    const active = new Set(activeMembers.map(p => p.member_key));
    setBeneficiaries(prev => prev.every(k => active.has(k)) ? prev : prev.filter(k => active.has(k)));
    setPayerKey(prev => active.has(prev) ? prev : "");
  }, [activeMembers]);

  const applyDraftToForm = (d: LedgerDraft) => {
    setTitle(d.title || "");
    setAmount(d.amount > 0 ? String(d.amount) : "");
    setCurrency(d.currency || book?.base_currency || "CNY");
    setCategory(d.category || "other");
    setSplitMode(d.split_mode || "equal");
    if (d.spent_date) setSpentDate(d.spent_date);
    if (d.payer_key) setPayerKey(d.payer_key);
    if (d.beneficiaries && d.beneficiaries.length > 0) {
      setBeneficiaries(d.beneficiaries);
    }
    setDraft(d);
  };

  const handleVoiceTranscript = async (text: string) => {
    if (!book || !text.trim()) return;
    setLastTranscript(text);
    setParsing(true);
    try {
      const res = await api<{ draft: LedgerDraft }>(`/api/ledgers/${book.id}/parse`, "POST", { text });
      if (res.draft) applyDraftToForm(res.draft);
    } catch {
      setTitle(text.slice(0, 60));
    } finally {
      setParsing(false);
    }
  };

  const handleReceiptFile = async (file: File | undefined) => {
    if (!book || !file) return;
    setParsing(true);
    try {
      const dataUrl = await fileToDataUrl(file);
      const res = await api<{ draft: LedgerDraft }>(`/api/ledgers/${book.id}/parse`, "POST", {
        text: "",
        image_data_url: dataUrl,
      });
      if (res.draft) applyDraftToForm(res.draft);
    } catch {
      toast(t("voiceFailed"));
    } finally {
      setParsing(false);
    }
  };

  const handleAddEntry = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!book || submitting) return;
    const amtNum = Number(amount);
    if (!options.title(title) || !Number.isFinite(amtNum) || amtNum <= 0) return;
    if (!payerKey || (!options.deferred && !beneficiaries.length)) return toast(t("entrySelectMember"));
    const fxNum = Number(fxInput);
    const parsedSplits: Record<string, number> = {};
    if (!options.deferred && (splitMode === "shares" || splitMode === "exact")) {
      for (const k of beneficiaries) {
        const v = Number(splits[k] || "0");
        if (!Number.isFinite(v) || v <= 0) return toast(t("entryInvalid"));
        parsedSplits[k] = v;
      }
    }
    if (!options.deferred && splitMode === "exact" && Object.values(parsedSplits).reduce((sum, n) => sum + Math.round(n * 100), 0) !== Math.round(amtNum * 100)) {
      return toast(t("ledgerExactMismatch"));
    }
    setSubmitting(true);
    try {
      const entry = {
        entry_type: "expense",
        payer_key: payerKey,
        amount: amtNum,
        currency,
        fx_rate_to_base: Number.isFinite(fxNum) && fxNum > 0 ? fxNum : undefined,
        category,
        split_mode: options.deferred ? "equal" : splitMode,
        splits: parsedSplits,
        beneficiaries: options.deferred ? [] : beneficiaries,
        title: options.title(title),
        ...options.payload,
        spent_date: spentDate || state.today,
      };
      const fingerprint = JSON.stringify([book.id, entry]);
      if (pendingEntry.current?.fingerprint !== fingerprint) pendingEntry.current = { fingerprint, id: requestId() };
      await api(`/api/ledgers/${book.id}/entries`, "POST", { ...entry, request_id: pendingEntry.current.id });
      if (pendingEntry.current?.fingerprint !== fingerprint) { await reload(); return; }
      pendingEntry.current = null;
      options.reset();
      setCatFilter("all");
      setStageFilter("all");
      setTitle("");
      setAmount("");
      setDraft(null);
      setLastTranscript("");
      toast(t(options.estimate ? "expenseEstimateSaved" : "ledgerSavedToast"), { dismissOnAction: true });
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (err) {
      toast(t(err instanceof ApiError && err.status === 422 ? "entryInvalid" : "ledgerEntryUnconfirmed"));
    } finally {
      setSubmitting(false);
    }
  };

  const handleSettle = async (fromKey: string, fromName: string, toKey: string, toName: string, amtBase: number) => {
    if (!book || settlementLock.current) return;
    settlementLock.current = true;
    setSettling(true);
    try {
      await api(`/api/ledgers/${book.id}/entries`, "POST", {
        request_id: requestId(), settle_suggestion: true,
        entry_type: "settlement", payer_key: fromKey, amount: amtBase,
        currency: book.base_currency, fx_rate_to_base: 1, category: "other",
        split_mode: "reimburse", beneficiaries: [toKey],
        title: `${fromName} -> ${toName}`, spent_date: state.today,
      });
      toast(t("ledgerSettledToast"));
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (error) {
      toast(t(error instanceof ApiError && error.status === 409 ? "ledgerSettlementChanged" : "ledgerEntryUnconfirmed"));
      await reload().catch(() => {});
    } finally {
      settlementLock.current = false;
      setSettling(false);
    }
  };

  const handleDeleteEntry = async (entry: LedgerEntryItem) => {
    if (!book) return;
    try {
      const query = entry.version ? "?version=" + encodeURIComponent(entry.version) : "";
      await api(`/api/ledgers/${book.id}/entries/${entry.id}${query}`, "DELETE");
    } catch (error) {
      toast(t(error instanceof ApiError && error.status === 409 ? "entryConflict" : "actionFailed"));
    }
    await reload().catch(() => toast(t("entryReloadFailed")));
  };

  const handleRefreshFx = async () => {
    await api("/api/ledgers/fx/refresh", "POST");
    toast(t("ledgerFxUpdatedToast"));
    await reload();
  };

  const handleCreateBook = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newBookName.trim()) return;
    const res = await api<{ id: number }>("/api/ledgers", "POST", {
      name: newBookName.trim(),
      kind: newBookKind,
      base_currency: newBookBaseCur,
      monthly_budget: newBookKind === "debt" ? 0 : Math.max(0, Number(newBookBudget) || 0),
    });
    setNewBookName("");
    setNewBookBudget("0");
    setNewBookOpen(false);
    await reload();
    setActiveId(res.id);
  };

  const handleDeleteBook = async () => {
    if (!book || book.project_id !== null) return;
    const res = await api<{ ok: boolean; trash_id?: number }>(`/api/ledgers/${book.id}`, "DELETE");
    setShareModalOpen(false);
    setActiveId(null);
    await reload();
    toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res?.trash_id });
  };

  const handleAddParticipant = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanUser = orbitUsername.trim().replace(/^@/, "").trim();
    if (!book || (!virtualName.trim() && !cleanUser)) return;
    await api(`/api/ledgers/${book.id}/participants`, "POST", {
      username: cleanUser,
      display_name: virtualName.trim(),
      role: "editor",
    });
    setVirtualName("");
    setOrbitUsername("");
    await reload();
  };

  const handleQuickPickConnection = async (displayName: string, username = "") => {
    if (!book) return;
    await api(`/api/ledgers/${book.id}/participants`, "POST", {
      username,
      display_name: displayName,
      role: "editor",
    });
    await reload();
    toast(t("connAddedToLedgerToast", { name: displayName, ledger: book.name[locale] }));
  };

  const handleRemoveParticipant = async (memberKey: string) => {
    if (!book) return;
    await api(`/api/ledgers/${book.id}/participants/${encodeURIComponent(memberKey)}`, "DELETE");
    await reload();
  };

  const handlePatchShare = async (patch: Record<string, unknown>) => {
    if (!book) return;
    await api(`/api/ledgers/${book.id}`, "PATCH", patch);
    await reload();
  };

  const copyShareLink = async () => {
    if (!book?.share_token) return;
    const url = `${window.location.origin}/?ledger=${book.share_token}`;
    try {
      await navigator.clipboard.writeText(url);
      toast(t("ledgerShareCopied"));
    } catch {
      toast(url);
    }
  };

  const toggleBeneficiary = (key: string) => {
    setBeneficiaries((prev) =>
      prev.includes(key)
        ? (prev.length > 1 ? prev.filter((k) => k !== key) : prev)
        : [...prev, key],
    );
  };

  const categories = CATEGORIES.filter(c => book?.entries.some(e =>
    matchesFilter(e, stageFilter) && (e.stage === "estimate" || !e.category_base ? e.category === c : c in e.category_base)));
  const activeCategory = categories.some(cat => cat === catFilter) ? catFilter : "all";
  const filteredEntries = useMemo(() => {
    if (!book) return [];
    return book.entries.filter(en => matchesFilter(en, stageFilter) &&
      (activeCategory === "all" || (en.category_base && en.stage !== "estimate" ? activeCategory in en.category_base : en.category === activeCategory)));
  }, [book, activeCategory, stageFilter]);

  if (!book) {
    return (
      <section className="ledger-cabin">
        <div className="empty">{t("ledgerEmptyEntries")}</div>
      </section>
    );
  }

  const nativePairs = Object.entries(book.by_currency);
  const canEditMembers = book.is_owner || book.participants.some((p) => p.user_id === uid && p.role === "editor");

  return (
    <section className="ledger-cabin">
      <input
        ref={cameraRef}
        type="file"
        accept="image/*"
        capture="environment"
        style={{ display: "none" }}
        onChange={(e) => {
          void handleReceiptFile(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
      <input
        ref={galleryRef}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        style={{ display: "none" }}
        onChange={(e) => {
          void handleReceiptFile(e.target.files?.[0]);
          e.target.value = "";
        }}
      />

      <div className="ledger-book-toolbar">
        <EntityPicker label={t("navLedger")} activeId={book.id} onPick={setActiveId}
          beforeMore={<><LedgerReportButton key={book.id} book={book} />
            <button type="button" className="btn sm primary" onClick={() => setNewBookOpen(true)}><PlusIcon size={14} /> {t("ledgerNewBook")}</button></>}
          items={books.map((entry) => ({ id: entry.id, name: entry.name[locale], type: t(`ledgerKind_${entry.kind}`),
            detail: `${t(`ledgerKind_${entry.kind}`)} · ${entry.base_currency}`,
            date: entry.entries.map((row) => row.spent_date).filter(Boolean).sort().reverse()[0] }))} />
      </div>

      {detail?.bookId === book.id && <LedgerEntryDetails book={book} entryId={detail.entryId} onClose={() => setDetail(null)} />}
      {book.kind === "debt" ? <DebtLedger key={book.id} book={book} onMembers={() => setShareModalOpen(true)} /> : <>
      {book.kind === "shared" && book.is_owner && !book.project_id && (
        <div><button type="button" className="btn sm" onClick={() => setConverting(book.id)}>{t("debtConvert")}</button></div>
      )}
      <div className="ledger-kpi-grid">
        <div className="ledger-kpi-card">
          <div className="ledger-kpi-label">
            <span>{t("ledgerTotalSpend")}</span>
            <span className="tnum">{book.base_currency}</span>
          </div>
          <div className="ledger-kpi-value tnum">
            {book.base_currency} {book.total_base.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
          </div>
          <div className="ledger-kpi-sub">
            {nativePairs.length > 0 ? nativePairs.map(([cur, val]) => (
              <span key={cur} className="ledger-cur-pill tnum">{cur} {val.toLocaleString()}</span>
            )) : <span>{t("ledgerNativeTotals")}: 0</span>}
          </div>
        </div>

        <div className="ledger-kpi-card">
          <div className="ledger-kpi-label">
            <span>{t("ledgerMonthBudget")}</span>
            {book.monthly_budget > 0 && <span className="tnum">{book.budget_pct}%</span>}
          </div>
          <div className="ledger-kpi-value tnum">
            {book.monthly_budget > 0
              ? `${book.month_total_base.toLocaleString()} / ${book.monthly_budget.toLocaleString()}`
              : `${book.base_currency} ${book.month_total_base.toLocaleString()}`}
          </div>
          {book.monthly_budget > 0 ? (
            <div className="ledger-budget-bar">
              <div
                className={`ledger-budget-fill${book.budget_pct >= 100 ? " is-over" : book.budget_pct >= 80 ? " is-warn" : ""}`}
                style={{ width: `${Math.min(100, book.budget_pct)}%` }}
              />
            </div>
          ) : (
            <div className="ledger-kpi-sub">{t("ledgerNoBudget")}</div>
          )}
        </div>

        <div className="ledger-kpi-card">
          <div className="ledger-kpi-label">
            <span>{t("ledgerPendingSettle")}</span>
            <span className="tnum">{activeMembers.length}P</span>
          </div>
          <div className="ledger-kpi-value tnum">
            {book.settlements.length === 0 ? t(book.pending_base ? "expenseUnallocated" : "ledgerAllSettled") : `${book.settlements.length}`}
          </div>
          <div className="ledger-kpi-sub">
            {book.project_id ? t("ledgerTripSyncedHint") : `${book.entries.filter(e => e.stage !== "estimate").length} ${t("ledgerEntriesTitle")}`}
          </div>
        </div>

        <div className="ledger-kpi-card">
          <div className="ledger-kpi-label">
            <span>{t("ledgerFxRate")}</span>
            <button type="button" className="btn sm ghost ledger-fx-refresh" title={t("ledgerFxRefresh")} aria-label={t("ledgerFxRefresh")} onClick={() => void handleRefreshFx()}>
              <RefreshIcon size={14} /> <span>{t("ledgerFxRefresh")}</span>
            </button>
          </div>
          <div className="ledger-kpi-value tnum" style={{ fontSize: 15 }}>
            1 USD = {computeCross("USD", book.base_currency, fxRates)} {book.base_currency}
          </div>
          <div className="ledger-kpi-sub tnum">
            100 JPY = {(computeCross("JPY", book.base_currency, fxRates) * 100).toFixed(2)} {book.base_currency}
          </div>
        </div>
      </div>

      <div className="ledger-action-bar">
        <VoiceMicButton
          locale={locale}
          contextHint="ledger"
          label={t("ledgerVoiceLog")}
          t={t}
          onTranscript={(txt) => void handleVoiceTranscript(txt)}
          onError={(msg) => toast(msg)}
        />
        <button type="button" className="btn" onClick={() => cameraRef.current?.click()} disabled={parsing}>
          <svg viewBox="0 0 24 24" width={15} height={15} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M4 7h3l2-2h6l2 2h3a1.5 1.5 0 011.5 1.5v10A1.5 1.5 0 0120 20H4a1.5 1.5 0 01-1.5-1.5v-10A1.5 1.5 0 014 7z" />
            <circle cx="12" cy="13.5" r="3.2" />
          </svg>
          <span>{t("ledgerSnapReceipt")}</span>
        </button>
        <button type="button" className="btn" onClick={() => galleryRef.current?.click()} disabled={parsing}>
          <ImageIcon size={15} strokeWidth={1.8} aria-hidden="true" />
          <span>{t("ledgerGalleryReceipt")}</span>
        </button>
        <button type="button" className="btn" onClick={() => setShareModalOpen(true)}>
          <UsersIcon size={15} /> <span>{t("ledgerMembersShare")}</span>
        </button>
      </div>

      {(parsing || draft) && (
        <div className="ledger-draft-card">
          <div className="ledger-draft-head">
            <strong>{parsing ? t("ledgerParsing") : t("ledgerConfirmDraft")}</strong>
            {!parsing && (
              <button type="button" className="icon-btn" onClick={() => { setDraft(null); setLastTranscript(""); }} aria-label={t("close")}>
                <CloseIcon size={14} />
              </button>
            )}
          </div>
          {lastTranscript && <div className="ledger-entry-meta">“{lastTranscript}”</div>}
          {!parsing && draft && (
            <div className="ledger-chip-row">
              <span className="ledger-cur-pill">{draft.title}</span>
              <span className="ledger-cur-pill tnum">{draft.currency} {draft.amount}</span>
              <span className="ledger-cur-pill">{t(`ledgerCat_${draft.category}`)}</span>
              <span className="ledger-cur-pill">{t(`ledgerSplit_${draft.split_mode}`)}</span>
              <button type="button" className="btn sm primary" onClick={() => void handleAddEntry()}>
                {t("ledgerConfirmDraft")}
              </button>
            </div>
          )}
        </div>
      )}

      <div className="ledger-main-grid">
        <div style={{ display: "flex", flexDirection: "column", gap: 16, minWidth: 0 }}>
          <form className="ledger-panel" onSubmit={(e) => void handleAddEntry(e)}>
            <div className="ledger-panel-head">
              <h3 className="ledger-panel-title">{t("ledgerQuickAdd")}</h3>
              <a
                className="btn sm ghost"
                href={`/api/ledgers/${book.id}/export.csv`}
                download={`orbit-ledger-${book.id}.csv`}
              >
                {t("ledgerExportCsv")}
              </a>
            </div>

            <ExpenseOptions options={options} disabled={submitting} />
            <div className="ledger-form-grid">
              <div className="ledger-field span-2">
                <label>{t("ledgerItemTitle")}</label>
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={t("ledgerItemTitlePh")}
                  required={options.stage === "posted"}
                  maxLength={100}
                />
                {title.trim() && !amount && /[0-9]/.test(title) && <button type="button" className="btn sm"
                  disabled={parsing} onClick={() => void handleVoiceTranscript(title)}>
                  {t(parsing ? "parsing" : "receiptParseRun")}
                </button>}
              </div>

              <div className="ledger-field">
                <label>{t("ledgerAmount")}</label>
                <input
                  className="tnum"
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  placeholder="0.00"
                  required
                />
              </div>

              <div className="ledger-field">
                <label>{t("ledgerFxRate")} (1 {currency} = ? {book.base_currency})</label>
                <input
                  className="tnum"
                  type="number"
                  step="0.000001"
                  min="0.000001"
                  readOnly={currency === book.base_currency}
                  value={fxInput}
                  onChange={(e) => setFxInput(e.target.value)}
                />
              </div>

              <div className="ledger-field span-2">
                <label>{t("ledgerCurrency")}</label>
                <div className="ledger-chip-row">
                  {COMMON_CURRENCIES.map((cur) => (
                    <button
                      key={cur}
                      type="button"
                      className={`ledger-chip tnum${currency === cur ? " is-active" : ""}`}
                      onClick={() => setCurrency(cur)}
                    >
                      {cur}
                    </button>
                  ))}
                  <div className={`ledger-cur-more${(COMMON_CURRENCIES as readonly string[]).includes(currency) ? "" : " is-active"}`}>
                    <Select
                      variant="inline"
                      ariaLabel={t("ledgerMoreCurrency")}
                      value={(COMMON_CURRENCIES as readonly string[]).includes(currency) ? "" : currency}
                      onChange={(v) => { if (v) setCurrency(v); }}
                      options={[
                        { value: "", label: t("ledgerMoreCurrency") },
                        ...CURRENCIES.filter((c) => !(COMMON_CURRENCIES as readonly string[]).includes(c)).map((c) => ({ value: c, label: c })),
                      ]}
                    />
                  </div>
                </div>
              </div>

              <div className="ledger-field span-2">
                <label>{t("ledgerPayer")}</label>
                <div className="ledger-chip-row">
                  {activeMembers.map((p) => (
                    <button
                      key={p.member_key}
                      type="button"
                      className={`ledger-chip${payerKey === p.member_key ? " is-active" : ""}`}
                      onClick={() => setPayerKey(p.member_key)}
                    >
                      {p.display_name}
                    </button>
                  ))}
                </div>
              </div>

              {!options.deferred && <>
              <div className="ledger-field span-2">
                <label>{t("ledgerSplitMode")}</label>
                <div className="ledger-chip-row">
                  {SPLIT_MODES.map((mode) => (
                    <button
                      key={mode}
                      type="button"
                      className={`ledger-chip${splitMode === mode ? " is-active" : ""}`}
                      onClick={() => setSplitMode(mode)}
                    >
                      {t(`ledgerSplit_${mode}`)}
                    </button>
                  ))}
                </div>
              </div>

              <div className="ledger-field span-2">
                <label>{t("ledgerParticipants")}</label>
                <div className="ledger-chip-row">
                  {activeMembers.map((p) => (
                    <button
                      key={p.member_key}
                      type="button"
                      className={`ledger-chip${beneficiaries.includes(p.member_key) ? " is-active" : ""}`}
                      onClick={() => toggleBeneficiary(p.member_key)}
                    >
                      {p.display_name}
                    </button>
                  ))}
                </div>
              </div>

              {(splitMode === "shares" || splitMode === "exact") && (
                <div className="ledger-field span-2">
                  <div className="ledger-split-inputs">
                    {activeMembers
                      .filter((p) => beneficiaries.includes(p.member_key))
                      .map((p) => (
                        <div key={p.member_key} className="ledger-split-row">
                          <span>{p.display_name}</span>
                          <input
                            className="tnum"
                            type="number"
                            step={splitMode === "exact" ? "0.01" : "0.0001"}
                            min={splitMode === "exact" ? "0.01" : "0.0001"}
                            aria-label={p.display_name}
                            required
                            value={splits[p.member_key] ?? "1"}
                            onChange={(e) => setSplits((prev) => ({ ...prev, [p.member_key]: e.target.value }))}
                          />
                        </div>
                      ))}
                  </div>
                </div>
              )}

              </>}
              <div className="ledger-field span-2">
                <div className="ledger-chip-row">
                  {CATEGORIES.map((cat) => (
                    <button
                      key={cat}
                      type="button"
                      className={`ledger-chip${category === cat ? " is-active" : ""}`}
                      onClick={() => setCategory(cat)}
                    >
                      <CatIcon cat={cat} />
                      {t(`ledgerCat_${cat}`)}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="row-gap" style={{ justifyContent: "space-between" }}>
              <DatePill
                value={spentDate}
                onChange={setSpentDate}
                ariaLabel={t("ledgerSpentDate")}
                placeholder={t("datePick")}
                locale={locale}
              />
              <button type="submit" className="btn primary" disabled={submitting}>
                {options.action("ledgerQuickAdd")}
              </button>
            </div>
          </form>

          <div className="ledger-panel">
            <div className="ledger-panel-head">
              <h3 className="ledger-panel-title">{t("ledgerEntriesTitle")} ({filteredEntries.length})</h3>
              <div className="ledger-chip-row">
                <button
                  type="button"
                  className={`ledger-chip${activeCategory === "all" ? " is-active" : ""}`}
                  onClick={() => setCatFilter("all")}
                >
                  {t("ledgerAllCats")}
                </button>
                {categories.map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    className={`ledger-chip${activeCategory === cat ? " is-active" : ""}`}
                    onClick={() => setCatFilter(cat)}
                  >
                    <CatIcon cat={cat} />
                    {t(`ledgerCat_${cat}`)}
                  </button>
                ))}
              </div>
            </div>

            <EntryFilters book={book} value={stageFilter} onChange={filter => { setStageFilter(filter); setCatFilter("all"); }} />
            {filteredEntries.length === 0 ? (
              <div className="empty">{t("ledgerEmptyEntries")}</div>
            ) : (
              <div className="ledger-entry-list">
                {filteredEntries.map((en) => (
                  <div
                    key={en.id}
                    className={`ledger-entry-row${en.entry_type === "settlement" ? " is-settlement" : ""}`}
                  >
                    <div className="ledger-entry-main">
                      <div className="ledger-entry-title">
                        <EntryLink title={en.title[locale]} onOpen={() => setDetail({ bookId: book.id, entryId: en.id })} />
                        <span className="ledger-cur-pill">
                          {en.entry_type === "settlement" ? t("ledgerSettlementTag") : t(`ledgerCat_${en.category}`)}
                        </span>
                      </div>
                      <ExpenseStatus entry={en} />
                      <div className="ledger-entry-meta">
                        {en.refund_of && <span>{t("ledgerRefundFrom")} #{en.refund_of}</span>}
                        {!!en.refunded && <span className="tnum">{t("ledgerRefunded")} {en.currency} {en.refunded.toFixed(2)}</span>}
                        <span className="tnum">{en.spent_date}</span>
                        <span>· {en.payer_name}</span>
                        {!en.allocation_pending && en.stage !== "estimate" && <span>· {t(`ledgerSplit_${en.split_mode}`)}</span>}
                        {en.currency !== book.base_currency && (
                          <span className="tnum">· FX {en.fx_rate_to_base}</span>
                        )}
                      </div>
                    </div>
                    <div className="ledger-entry-amt">
                      <span className="ledger-entry-native tnum">
                        {en.stage === "estimate" && t("expenseApprox")}{en.currency} {en.amount.toLocaleString()}
                      </span>
                      {en.currency !== book.base_currency && (
                        <span className="ledger-entry-base tnum">
                          ≈ {book.base_currency} {en.amount_base.toLocaleString()}
                        </span>
                      )}
                      <div className="ledger-entry-actions">
                        {en.can_refund && en.entry_type === "expense" && !en.refund_of && en.amount > (en.refunded ?? 0) && (
                          <button type="button" className="btn sm ghost" onClick={() => setRefund(en)}>{t("ledgerRefund")}</button>
                        )}
                        {en.can_delete && en.stage !== "estimate" && (
                          <button
                            type="button"
                            className="icon-btn"
                            onClick={() => void handleDeleteEntry(en)}
                            aria-label={t("delete")}
                          >
                            <CloseIcon size={12} />
                          </button>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="ledger-panel">
          <div className="ledger-panel-head">
            <h3 className="ledger-panel-title">{t("ledgerBalancesTitle")}</h3>
            <span className="tnum muted small">{book.base_currency}</span>
          </div>

          {!!book.pending_base && <div className="workflow-hint">
            <strong>{t("expenseUnallocated")} · {book.base_currency} {book.pending_base.toFixed(2)}</strong>
            <small>{t("expenseDeferredHint")}</small>
          </div>}
          <div className="ledger-balance-list">
            {book.participants.map((p) => (
              <div key={p.member_key} className="ledger-balance-row">
                <div className="ledger-balance-name">
                  <span>{p.display_name}</span>
                  {p.historical ? <span className="ledger-book-kind">{t("expenseFormerMember")}</span> :
                    p.is_virtual && <span className="ledger-book-kind">Guest</span>}
                </div>
                <div style={{ textAlign: "right" }}>
                  <div className={`tnum ${p.net_base >= 0 ? "ledger-net-pos" : "ledger-net-neg"}`}>
                    {p.net_base >= 0 ? "+" : ""}{p.net_base.toFixed(2)}
                  </div>
                  <div className="ledger-entry-base tnum">
                    {p.paid_base.toFixed(2)} / {p.owed_base.toFixed(2)}
                  </div>
                </div>
              </div>
            ))}
          </div>

          {book.settlements.length > 0 && (
            <div className="stack" style={{ marginTop: 4 }}>
              {book.settlements.map((s) => (
                <div key={`${s.from_key}-${s.to_key}`} className="ledger-settle-card">
                  <div className="small">
                    <strong>{s.from_name}</strong> → <strong>{s.to_name}</strong>
                    <div className="tnum muted">
                      {book.base_currency} {s.amount_base.toFixed(2)}
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn sm primary"
                    disabled={settling}
                    onClick={() => void handleSettle(s.from_key, s.from_name, s.to_key, s.to_name, s.amount_base)}
                  >
                    {t("ledgerSettleNow")}
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      </>}
      {refund && refund.ledger_id === book.id && <RefundModal entry={refund} onClose={() => setRefund(null)} />}
      {converting === book.id && book.kind === "shared" && book.is_owner && !book.project_id &&
        <DebtConversion book={book} onClose={() => setConverting(null)} />}
      {newBookOpen && (
        <Modal title={t("ledgerNewBook")} closeLabel={t("close")} onClose={() => setNewBookOpen(false)}>
          <form className="stack" onSubmit={(e) => void handleCreateBook(e)}>
            <input
              value={newBookName}
              onChange={(e) => setNewBookName(e.target.value)}
              placeholder={t("ledgerBookNamePh")}
              required
            />
            <div className="ledger-chip-row">
              {LEDGER_KINDS.map((k) => (
                <button
                  key={k}
                  type="button"
                  className={`ledger-chip${newBookKind === k ? " is-active" : ""}`}
                  onClick={() => setNewBookKind(k)}
                >
                  {t(`ledgerKind_${k}`)}
                </button>
              ))}
            </div>
            <div className="ledger-field">
              <label>{t("ledgerBaseCurrency")}</label>
              <div className="ledger-chip-row">
                {CURRENCIES.slice(0, 10).map((cur) => (
                  <button
                    key={cur}
                    type="button"
                    className={`ledger-chip tnum${newBookBaseCur === cur ? " is-active" : ""}`}
                    onClick={() => setNewBookBaseCur(cur)}
                  >
                    {cur}
                  </button>
                ))}
              </div>
            </div>
            {newBookKind !== "debt" && <div className="ledger-field">
              <label>{t("ledgerMonthlyBudgetOpt")}</label>
              <input
                className="tnum"
                type="number"
                min="0"
                step="100"
                value={newBookBudget}
                onChange={(e) => setNewBookBudget(e.target.value)}
              />
            </div>}
            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => setNewBookOpen(false)}>{t("voiceCancel")}</button>
              <button type="submit" className="btn primary">{t("ledgerNewBook")}</button>
            </div>
          </form>
        </Modal>
      )}

      {shareModalOpen && (
        <Modal title={`${t("ledgerMembersShare")} · ${book.name[locale]}`} closeLabel={t("close")} onClose={() => setShareModalOpen(false)}>
          <div className="stack">
            {canEditMembers && <form className="stack" onSubmit={(e) => void handleAddParticipant(e)}>
              <input
                value={virtualName}
                onChange={(e) => setVirtualName(e.target.value)}
                placeholder={t("ledgerAddVirtualPh")}
              />
              <div className="row-gap">
                <input
                  value={orbitUsername}
                  onChange={(e) => setOrbitUsername(e.target.value)}
                  placeholder={t("ledgerAddOrbitPh")}
                />
                <button type="submit" className="btn primary" style={{ flex: "none" }}>{t("ledgerAddMemberBtn")}</button>
              </div>
            </form>}

            {(() => {
              const existingKeys = new Set(activeMembers.map((p) => p.member_key.toLowerCase()));
              const existingNames = new Set(activeMembers.map((p) => p.display_name.toLowerCase()));
              const availFriends = (state.connections?.friends ?? []).filter(
                (f) => !existingKeys.has(f.username.toLowerCase()),
              );
              const availExternal = (state.connections?.external_contacts ?? []).filter(
                (c) => !existingNames.has(c.display_name.toLowerCase()),
              );
              if (!canEditMembers || (!availFriends.length && !availExternal.length)) return null;
              return (
                <div className="conn-quick-picker">
                  <span className="conn-quick-picker-lbl">{t("connQuickPickFriends")}</span>
                  <div className="conn-quick-chips">
                    {availFriends.map((f) => (
                      <button
                        key={`lf-${f.friendship_id}`}
                        type="button"
                        className="conn-quick-chip"
                        onClick={() => void handleQuickPickConnection(f.alias || f.display_name, f.username)}
                      >
                        <PlusIcon size={11} />
                        <span>{f.alias || f.display_name}</span>
                        <small>@{f.username}</small>
                      </button>
                    ))}
                    {availExternal.map((c) => (
                      <button
                        key={`lc-${c.id}`}
                        type="button"
                        className="conn-quick-chip is-external"
                        onClick={() => void handleQuickPickConnection(c.display_name, "")}
                      >
                        <PlusIcon size={11} />
                        <span>{c.display_name}</span>
                        {c.handle && <small>{c.handle}</small>}
                      </button>
                    ))}
                  </div>
                </div>
              );
            })()}

            <div className="ledger-balance-list">
              {activeMembers.map((p) => (
                <div key={p.member_key} className="ledger-balance-row">
                  <span>{p.display_name} {p.is_virtual ? "(Guest)" : `(@${p.member_key})`}</span>
                  {book.is_owner && p.role !== "owner" && (
                    <button type="button" className="icon-btn" onClick={() => void handleRemoveParticipant(p.member_key)}
                      disabled={book.debt_summary?.pairs.some((pair) => pair.debtor_key === p.member_key || pair.creditor_key === p.member_key)}
                      aria-label={t("ledgerRemoveMember", { name: p.display_name })}>
                      <CloseIcon size={13} />
                    </button>
                  )}
                </div>
              ))}
            </div>

            {book.is_owner && (
              <div className="ledger-panel" style={{ padding: 12 }}>
                <strong>{t("ledgerShareLinkTitle")}</strong>
                <div className="ledger-share-preview small">
                  <strong>{t("ledgerSharePreview")}</strong>
                  <p>{t(book.share_has_passcode ? "ledgerShareGuarded" : "ledgerShareAudience")} · {t(book.kind !== "debt" && book.share_allow_write ? "ledgerShareWrite" : "ledgerShareRead")}</p>
                  <p>{t("ledgerShareEntries")}</p>
                  <p>{book.name[locale]} · {book.participants.map(person => person.display_name).join("、")} · {Math.min(200, book.entries.filter(e => e.stage !== "estimate").length)} {t("ledgerEntriesTitle")}</p>
                </div>
                <div className="ledger-chip-row">
                  <button
                    type="button"
                    className={`ledger-chip${book.share_enabled ? " is-active" : ""}`}
                    onClick={() => void handlePatchShare({ share_enabled: !book.share_enabled })}
                  >
                    {t("ledgerShareEnable")}: {book.share_enabled ? "ON" : "OFF"}
                  </button>
                  {book.kind !== "debt" && <button
                    type="button"
                    className={`ledger-chip${book.share_allow_write ? " is-active" : ""}`}
                    onClick={() => void handlePatchShare({ share_allow_write: !book.share_allow_write })}
                  >
                    {t("ledgerShareAllowWrite")}: {book.share_allow_write ? "ON" : "OFF"}
                  </button>}
                </div>
                <div className="row-gap">
                  <input
                    value={passcodeInput}
                    onChange={(e) => setPasscodeInput(e.target.value)}
                    placeholder={t("ledgerSharePasscodePh")}
                  />
                  <button
                    type="button"
                    className="btn sm"
                    style={{ flex: "none" }}
                    disabled={passcodeInput.trim().length < 4 && (!!passcodeInput.trim() || !book.share_has_passcode)}
                    onClick={() => {
                      if (passcodeInput.trim().length >= 4) {
                        void handlePatchShare({ passcode: passcodeInput.trim() });
                        setPasscodeInput("");
                      } else if (book.share_has_passcode) {
                        void handlePatchShare({ clear_passcode: true });
                      }
                    }}
                  >
                    {t(!passcodeInput.trim() && book.share_has_passcode ? "ledgerShareClear" : "ledgerShareSet")}
                  </button>
                </div>
                {book.share_enabled && book.share_token && (
                  <button type="button" className="btn primary" onClick={() => void copyShareLink()}>
                    <CopyIcon size={14} /> {t("ledgerShareCopy")}
                  </button>
                )}
              </div>
            )}

            {book.is_owner && book.project_id === null && books.length > 1 && (
              <div className="row-gap end">
                <button type="button" className="btn" style={{ color: "var(--danger)" }} onClick={() => void handleDeleteBook()}>
                  {t("ledgerDeleteBook")}
                </button>
              </div>
            )}
          </div>
        </Modal>
      )}
    </section>
  );
}
