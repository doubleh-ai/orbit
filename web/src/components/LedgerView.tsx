import { ledgerPeople, foldedName, memberValue } from "../ledgerPeople";
import { useExpenseDeletion } from "./useExpenseDeletion";
import { EntryLink, LedgerEntryDetails, RefundModal } from "./LedgerEntryDetails";
import { ExpenseOptions, ExpenseStatus } from "./ExpenseWorkflow";
import { LedgerHistory } from "./LedgerHistory";
import { useLedgerEntryDraft } from "./useLedgerEntryDraft";
import { LedgerReportButton } from "./LedgerReport";
import { CURRENCIES, CATEGORIES, SPLIT_MODES, canWriteLedger, computeCross, requestId } from "../ledgerFields";
import { EntityPicker } from "./EntityPicker";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { ApiError, api } from "../api";
import { currentOfflineEpoch } from "../offlineVault";
import { CreationError, writeWithReceipt } from "../creation";
import { useAgentPage, useApp, useRecordTarget } from "../ctx";
import type {
  FxRatesInfo,
  LedgerBook,
  LedgerDraft,
  LedgerSettlement,
  LedgerEntryItem,
  LedgerKind,
} from "../types";
import { Modal, Seg, Select, DatePill, Switch } from "../ui";
import { Check, ArrowUpRight, BedDouble, ImageIcon, Shapes, ShoppingBag, ShoppingBasket, StickyNote, Ticket, TrainFront, Utensils, Zap, type LucideIcon } from "lucide-react";
import { useUiState } from "../uiCache";
import { CloseIcon, CopyIcon, PlusIcon, RefreshIcon, UsersIcon } from "./Icons";
import { IMAGE_TYPES, normalizeImage } from "../normalizeImage";
import { VoiceMicButton } from "./VoiceMicButton";
import { DebtConversion, DebtLedger } from "./DebtLedger";
import "../styles/ledger.css";

// LedgerParseReq accepts 4.5 million characters including the data URL prefix.
const RECEIPT_BYTES = Math.floor((4_500_000 - 32) / 4) * 3;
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

function LedgerMembers({ book }: { book: LedgerBook }) {
  const { state, t, locale, reload, toast, offline } = useApp();
  const linked = book.project_id !== null;
  const trip = linked ? state.projects.find(p => p.id === book.project_id) : undefined;
  const members = book.participants.filter(p => !p.historical);
  const people = ledgerPeople(book.participants, t);
  const editable = book.is_owner || (linked ? trip?.role === "editor"
    : members.some(p => p.user_id === state.user.id && p.role === "editor"));
  const canInvite = book.is_owner && !linked;
  const [wantsAccount, setAccount] = useState(canInvite);
  const account = canInvite && wantsAccount;
  const [removal, setRemoval] = useState<{ id: number; version?: string }>();
  const [value, setValue] = useState("");
  const [friendId, setFriendId] = useState<number>();
  const [role, setRole] = useState("viewer");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const friends = state.connections?.friends ?? [];
  const contacts = state.connections?.external_contacts ?? [];
  const name = account ? value.trim().replace(/^@/, "").trim() : value.trim();
  const norm = foldedName;
  const matchingMember = (s: string) => members.find(p => norm(p.member_key) === norm(s));
  const duplicate = (s: string) => book.participants.some(p => norm(p.display_name) === norm(s) || norm(p.member_key) === norm(s));
  const stale = friendId !== undefined && !friends.some(f => f.friendship_id === friendId && f.username === name.toLowerCase());
  const conflict = account && name ? matchingMember(name) : undefined;
  const warning = stale ? t("connReviewMissing")
    : conflict ? t(conflict.user_id ? "connReviewIncluded" : "ledgerAccountNameTaken")
    : !account && name && duplicate(name) ? t("connReviewDuplicate") : "";

  function choose(isAccount: boolean, input = "", id?: number) {
    if (busy || (!canInvite && isAccount)) return;
    setRemoval(undefined);
    setAccount(isAccount);
    setValue(input);
    setFriendId(isAccount ? id ?? friends.find(f => f.username === input.trim().replace(/^@/, "").toLowerCase())?.friendship_id : undefined);
    setRole("viewer");
    setError("");
  }

  async function change(remove?: LedgerBook["participants"][number]) {
    const removeKey = remove?.member_key;
    if (busy || offline || !editable) return;
    if (remove && (removal?.id !== remove.id || removal.version !== book.members_version || !book.is_owner)) return;
    if (!removeKey && (!name || warning || removal)) return;
    setBusy(true);
    setError("");
    const path = "/api/ledgers/" + book.id + "/participants";
    try {
      if (remove) {
        const query = new URLSearchParams({ participant_id: String(remove.id) });
        if (removal?.version) query.set("members_version", removal.version);
        await api(path + "/" + encodeURIComponent(remove.member_key) + "?" + query, "DELETE");
        toast(t("accessRemoved", { name: !remove.is_virtual ? "@" + remove.member_key : people.label(remove.member_key) }), { dismissOnAction: true });
      } else {
        const payload = account ? { username: name, friendship_id: friendId, role }
          : { display_name: name, role: "viewer", require_new: true };
        const saved = await api<{ display_name: string }>(path, "POST", { ...payload, members_version: book.members_version });
        setValue("");
        setFriendId(undefined);
        setRole("viewer");
        toast(t("connAddedToLedgerToast", { name: saved.display_name, ledger: book.name[locale] }), { dismissOnAction: true });
      }
    } catch (err) {
      const status = err instanceof ApiError ? err.status : 0;
      setError(t(status === 404 && account && !friendId && !removeKey ? "ledgerAccountMissing"
        : status === 409 && !removeKey && err instanceof ApiError && err.message === "ledger participants changed" ? "memberRosterChanged"
        : status === 409 && !account && !removeKey ? "connReviewDuplicate"
        : status === 409 && removeKey && err instanceof ApiError && err.message === "remove this person from the trip first" ? "ledgerTripMember"
        : status === 409 && removeKey && err instanceof ApiError && err.message === "ledger participants changed" ? "ledgerMemberChanged"
        : status === 409 && removeKey && book.kind === "debt" ? "ledgerDebtMemberInUse"
        : [403, 404, 409].includes(status) ? "connReviewMissing"
        : status === 422 ? "actionFailed" : "gUnknown"));
      setRole("viewer");
    } finally {
      setRemoval(undefined);
      await reload();
      setBusy(false);
    }
  }

  const choices = account ? friends.filter(f => !matchingMember(f.username)?.user_id) : [];
  const guests = !account ? contacts.filter(c => !duplicate(c.display_name)) : [];
  return <div className="stack ledger-members">
    {linked && <p className="small muted">{t("connReviewTripBook")}</p>}
    {editable && <form className="stack" onSubmit={e => { e.preventDefault(); void change(); }}>
      {!linked && !canInvite && <p className="small muted">{t("ledgerOnlyOwnerShares")}</p>}
      {canInvite && <Seg label={t("ledgerMembersShare")} value={account ? "account" : "virtual"}
        options={[{ id: "account", label: t("ledgerMemberAccount") }, { id: "virtual", label: t("ledgerMemberVirtual") }]}
        onChange={mode => { if (account !== (mode === "account")) choose(mode === "account"); }} />}
      <div className="ledger-member-fields">
        <label className="field">
          <span>{t(account ? "connUsernameLabel" : "connReviewName")}</span>
          <input required autoComplete="off" maxLength={60} value={value} disabled={busy}
            placeholder={t(account ? "ledgerAddOrbitPh" : "ledgerAddVirtualPh")}
            onChange={e => choose(account, e.target.value)} />
        </label>
        {account && <label className="field">
          <span>{t("connReviewRole")}</span>
          <Select ariaLabel={t("connReviewRole")} value={role} disabled={busy}
            options={[{ value: "viewer", label: t("role_viewer") }, { value: "editor", label: t("role_editor") }]}
            onChange={setRole} />
        </label>}
      </div>
      {(choices.length > 0 || guests.length > 0) && <div className="conn-quick-chips">
        {choices.map(f => <button key={f.friendship_id} type="button" className="conn-quick-chip"
          disabled={busy} aria-pressed={friendId === f.friendship_id}
          onClick={() => choose(true, f.username, f.friendship_id)}>
          {friendId === f.friendship_id && <Check size={14} aria-hidden="true" />}
          <span>{f.alias || f.display_name}</span><small>@{f.username}</small>
        </button>)}
        {guests.map(c => <button key={c.id} type="button" className="conn-quick-chip is-external"
          disabled={busy} onClick={() => choose(false, c.display_name)}>
          <span>{c.display_name}</span>{c.handle && <small>{c.handle}</small>}
        </button>)}
      </div>}
      <p className="small muted access-preview">
        {account && name && <strong>@{name} · {t(`role_${role}`)} · </strong>}
        {t(account ? "connReviewLedger" : "connReviewVirtual")} {account && role === "editor" && t("connReviewEdit")}</p>
      {warning && <p role="alert" className="small">{warning}</p>}
      <button type="submit" className="btn primary" disabled={busy || offline || !name || !!warning || !!removal}>
        {t(account ? "connReviewAdd" : "connReviewRegister")}
      </button>
    </form>}
    {error && !warning && <p role="alert" className="notice warn">{error}</p>}
    {removal && (removal.version !== book.members_version || !members.some(m => m.id === removal.id)) &&
      <div className="access-review" role="alert">
        <p>{t("ledgerMemberChanged")}</p>
        <button type="button" className="btn" onClick={() => setRemoval(undefined)}>{t("cancel")}</button>
      </div>}
    <div className="ledger-balance-list">
      {members.map(p => {
        const inherited = linked && (!p.is_virtual || trip?.travelers?.some(m => m.username === p.member_key));
        const active = removal?.id === p.id && removal.version === book.members_version && book.is_owner && !inherited;
        return <div key={p.member_key}>
          <div className="ledger-balance-row">
          <span>{people.label(p.member_key)}{!p.is_virtual && p.user_id && !people.needsReview(p.member_key)
            && <> <small>@{p.member_key}</small></>}</span>
          {(!p.is_virtual || !people.needsReview(p.member_key)) && (
            <small className="muted">{t(p.is_virtual || !p.user_id ? "ledgerMemberVirtual" : `role_${p.role}`)}</small>
          )}
          {book.is_owner && p.role !== "owner" && !inherited && !active && (
            <button type="button" className="icon-btn" onClick={() => { setRemoval({ id: p.id, version: book.members_version }); setError(""); }}
              disabled={busy || offline || book.debt_summary?.pairs.some(pair => pair.debtor_key === p.member_key || pair.creditor_key === p.member_key)}
              aria-label={t("ledgerRemoveMember", { name: people.label(p.member_key) })}>
              <CloseIcon size={13} />
            </button>
          )}
          </div>
          {active && <div className="access-review">
            <p className="small">{t(p.is_virtual ? "accessRemoveGuest" : "accessRemoveLedger")}</p>
            <div className="row-gap wrap end">
              <button type="button" className="btn sm" disabled={busy} onClick={() => setRemoval(undefined)}>{t("cancel")}</button>
              <button type="button" className="btn sm danger" disabled={busy || offline}
                onClick={() => void change(p)}>{t("accessRemoveConfirm")}</button>
            </div>
          </div>}
        </div>;
      })}
    </div>
  </div>;
}

function LedgerRemoval({ book, onDeleted }: { book: LedgerBook; onDeleted: () => void }) {
  const { t, locale, state, toast, reload, offline } = useApp();
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const days = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;

  async function remove() {
    if (!review || busy || offline) return;
    setBusy(true);
    setError(false);
    try {
      const res = await api<{ trash_id?: number }>(`/api/ledgers/${book.id}`, "DELETE");
      onDeleted();
      await reload();
      toast(t("trashMovedToast", { n: days }), { undoTrashId: res.trash_id });
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  if (!review) return <div className="row-gap end">
    <button type="button" className="btn ghost" style={{ color: "var(--danger)" }}
      disabled={offline} onClick={() => { setReview(true); setError(false); }}>
      {t("ledgerDeleteBook")}
    </button>
  </div>;

  return <div className="ledger-panel ledger-link" role="group" aria-label={t("ledgerDeleteBook")}>
    <strong>{t("ledgerRemoveQuestion", { name: book.name[locale] })}</strong>
    <p className="small muted">{t("ledgerRemoveScope", { days })}</p>
    {error && <p role="alert">{t("actionFailed")}</p>}
    <div className="row-gap end">
      <button type="button" className="btn" autoFocus disabled={busy} onClick={() => setReview(false)}>{t("cancel")}</button>
      <button type="button" className="btn danger" disabled={busy || offline} onClick={() => void remove()}>
        {t("ledgerMoveToTrash")}
      </button>
    </div>
  </div>;
}

function LedgerSharing({ book }: { book: LedgerBook }) {
  const { t, locale, reload, toast, offline } = useApp();
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [fallback, setFallback] = useState("");
  const enabled = book.share_enabled;
  const locked = busy || offline;
  const url = enabled && book.share_token ? `${window.location.origin}/?ledger=${book.share_token}` : "";
  const preview = book.guest_preview;

  async function patch(changes: Record<string, unknown>) {
    if (locked) return;
    setBusy(true);
    setError("");
    setFallback("");
    try {
      await api(`/api/ledgers/${book.id}`, "PATCH", { ...changes, expected_share_token: book.share_token });
      setCode("");
      await reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setCode("");
        await reload();
        setError(t("ledgerShareStale"));
      } else setError(t("actionFailed"));
    } finally { setBusy(false); }
  }

  async function copy() {
    if (!url || locked || code.trim()) return;
    try {
      await navigator.clipboard.writeText(url);
      setFallback("");
      toast(t("ledgerShareCopied"), { dismissOnAction: true });
    } catch {
      setFallback(url);
    }
  }

  return (
    <section className="ledger-panel ledger-link" aria-label={t("ledgerShareLinkTitle")}>
      <strong>{t("ledgerShareLinkTitle")}</strong>
      <label className="ledger-link-toggle">
        <span>{t("ledgerShareEnable")}</span>
        <Switch checked={enabled} disabled={locked || (!enabled && !!code.trim())}
          label={t("ledgerShareEnable")} onChange={next => void patch({ share_enabled: next, share_allow_write: false })} />
      </label>
      <p className="muted small">{t(enabled ? "ledgerShareEnd" : "ledgerShareOff")}</p>
      <div className="ledger-share-preview small">
        <strong>{t("ledgerSharePreview")}</strong>
        {enabled && <p>{t(book.share_has_passcode ? "ledgerShareGuarded" : "ledgerShareAudience")} · {t(book.share_allow_write ? "ledgerShareWrite" : "ledgerShareRead")}</p>}
        <p>{t("ledgerSharePublicScope")}</p>
        {preview && <p>{preview.name[locale]} · {preview.members.join(locale === "zh" ? "、" : ", ")} · {preview.count} {t("ledgerEntriesTitle")}</p>}
      </div>
      {enabled && book.kind !== "debt" && <label className="ledger-link-toggle">
        <span>{t("ledgerShareAllowWrite")}</span>
        <Switch checked={book.share_allow_write} disabled={locked || !!code.trim()} label={t("ledgerShareAllowWrite")}
          onChange={next => void patch({ share_allow_write: next })} />
      </label>}
      <div className="row-gap">
        <input value={code} onChange={e => setCode(e.target.value)} type="password" autoComplete="new-password"
          aria-label={t("ledgerSharePasscodePh")} placeholder={t("ledgerSharePasscodePh")} maxLength={40} disabled={locked} />
        <button type="button" className="btn sm" disabled={locked || (code.trim() ? code.trim().length < 4 : !book.share_has_passcode)}
          onClick={() => void patch(code.trim() ? { passcode: code.trim() } : { clear_passcode: true })}>
          {t(!code.trim() && book.share_has_passcode ? "ledgerShareClear" : "ledgerShareSet")}
        </button>
      </div>
      {code.trim() && <p className="muted small">{t("ledgerShareEditCode")}</p>}
      {error && <p role="alert">{error}</p>}
      {url && <button type="button" className="btn primary" onClick={() => void copy()} disabled={locked || !!code.trim()}>
        <CopyIcon size={14} /> {t("ledgerShareCopy")}
      </button>}
      {url && fallback === url && !code.trim() && <label className="field">
        <span>{t("connReviewCopy")}</span>
        <input readOnly autoFocus value={url} onFocus={e => e.currentTarget.select()} />
      </label>}
    </section>
  );
}

function BookPicker({ activeId, onPick, children }: {
  activeId?: number; onPick: (id: number) => void; children?: ReactNode;
}) {
  const { state, t, locale } = useApp();
  return <div className="ledger-book-toolbar">
    <EntityPicker label={t("navLedger")} activeId={activeId} onPick={onPick} beforeMore={children}
      items={(state.ledgers ?? []).map(entry => ({ id: entry.id, name: entry.name[locale], type: t(`ledgerKind_${entry.kind}`),
        detail: `${t(`ledgerKind_${entry.kind}`)} · ${entry.base_currency}`,
        date: entry.entries.find(row => row.spent_date)?.spent_date }))} />
  </div>;
}

export function LedgerView() {
  const { state, t } = useApp();
  const uid = state.user.id;
  const books = state.ledgers ?? [];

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

  // Losing a shared book must never redirect the next write to another one.
  const book = activeId == null ? books[0] : books.find(b => b.id === activeId);

  useAgentPage({ ledger_id: book?.id });

  const [detail, setDetail] = useState<EntryTarget>(null);
  useEffect(() => {
    setDetail(current => current?.bookId === book?.id ? current : null);
  }, [book?.id]);
  useRecordTarget("ledger", target => {
    const next = books.find(row => row.id === target.id);
    // Older records can be outside the workspace preview. Details fetch the
    // specific entry with current permissions and handle an unavailable ID.
    if (!next) return null;
    setActiveId(target.id);
    setDetail(target.entryId == null ? null : { bookId: target.id, entryId: target.entryId });
    if (target.entryId == null) return ".ledger-book-toolbar";
  });
  if (!book) return <section className="ledger-cabin ledger-reselect">
    <div role="status">
      <h2>{t("ledgerUnavailable")}</h2>
      {books.length > 0 && <p className="muted">{t("ledgerChooseAgain")}</p>}
    </div>
    {books.length > 0 && <BookPicker onPick={setActiveId} />}
  </section>;
  return <BookWorkspace key={uid + ":" + book.id} book={book} setActiveId={setActiveId}
    detail={detail} setDetail={setDetail} />;
}

type EntryTarget = { bookId: number; entryId: number } | null;

function BookWorkspace({ book, setActiveId, detail, setDetail }: {
  book: LedgerBook;
  setActiveId: (id: number | null) => void;
  detail: EntryTarget;
  setDetail: (next: EntryTarget) => void;
}) {
  const { drafts, state, locale, t, reload, toast, offline } = useApp();
  const fields = useId();
  const people = ledgerPeople(book.participants, t);
  const books = state.ledgers ?? [];
  const fxRates = state.fx_rates?.rates;
  const [refreshingFx, setRefreshingFx] = useState(false);
  const [fxResult, setFxResult] = useState<FxRatesInfo | "failed">();
  useEffect(() => {
    if (!fxResult) return;
    const timer = window.setTimeout(() => setFxResult(undefined), 5000);
    return () => window.clearTimeout(timer);
  }, [fxResult]);
  // A provider response does not guarantee that the workspace reloaded.
  const fxVisible = fxResult && fxResult !== "failed" && state.fx_rates &&
    state.fx_rates.source !== "reference" && state.fx_rates.updated_at >= fxResult.updated_at;
  const fxLabel = refreshingFx ? "ledgerFxBusy" : !fxResult ? "ledgerReferenceFx"
    : fxVisible ? "ledgerFxUpdated" : "ledgerFxNoUpdate";
  const { form, options, activeMembers, update, startRecognition, cancelRecognition, acceptPrice,
    money, canStart, canSubmit, finishSave, verifySave, temporary } = useLedgerEntryDraft(book);
  const { title, amount, currency, fxInput, category, payerKey, splitMode, beneficiaries, splits, spentDate, recognition } = form;
  const [dictating, setDictating] = useState(false);
  const parsing = form.busy === "parse";
  const busy = !!form.busy;
  const blocked = offline || busy || dictating || recognition?.state === "offer";
  const inputLocked = blocked || !!form.pending;
  const retryOnly = !!form.pending && !form.pending.reviewed;
  const fieldsLocked = busy || retryOnly;
  const { removing, removeExpense } = useExpenseDeletion();
  const [historyKey, setHistoryKey] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);
  const settlementLock = useRef(false);
  const [review, setReview] = useState<{
    payment: LedgerSettlement; version: LedgerBook["settlement_version"]; currency: string; from: string; to: string;
  } | null>(null);
  const reviewChanged = review && (
    review.version !== book.settlement_version || review.currency !== book.base_currency ||
    review.from !== people.label(review.payment.from_key, review.payment.from_name) ||
    review.to !== people.label(review.payment.to_key, review.payment.to_name) ||
    !book.settlements.some(s => s.from_key === review.payment.from_key && s.to_key === review.payment.to_key
      && s.amount_base === review.payment.amount_base)
  );
  const [settling, setSettling] = useState<string | null>(null);
  const canWrite = canWriteLedger(book, state);
  useEffect(() => {
    if (!canWrite) {
      setDictating(false);
      setRefund(null);
    }
  }, [canWrite]);

  // Filters & modals
  const [newBookOpen, setNewBookOpen] = useState(false);
  const [newBookName, setNewBookName] = useState("");
  const [newBookKind, setNewBookKind] = useState<LedgerKind>("shared");
  const [newBookBaseCur, setNewBookBaseCur] = useState("CNY");
  const [newBookBudget, setNewBookBudget] = useState("");
  const creating = useRef(false);
  const [savingBook, setSavingBook] = useState(false);
  const [bookFailure, setBookFailure] = useState("");
  const [converting, setConverting] = useState<number | null>(null);
  const [refund, setRefund] = useState<LedgerEntryItem | null>(null);
  const [shareBookId, setShareBookId] = useState<number | null>(null);
  const cameraRef = useRef<HTMLInputElement>(null);
  const galleryRef = useRef<HTMLInputElement>(null);

  const parseEntry = async (text: string, file?: File) => {
    if (offline || !navigator.onLine || !canWrite || (dictating && file) || (!file && !text.trim())) return;
    const request = startRecognition(text, file);
    if (!request) return;
    const epoch = currentOfflineEpoch();
    const current = () => request.current() && epoch === currentOfflineEpoch();
    const timeout = window.setTimeout(() => {
      if (!current()) return;
      request.fail("ledgerReadRetry", true);
      request.controller.abort();
    }, 60_000);
    try {
      let image_data_url: string | undefined;
      if (file) {
        const image = await normalizeImage(file, RECEIPT_BYTES);
        if (!image.size || image.size > RECEIPT_BYTES || !IMAGE_TYPES.includes(image.type)) {
          if (current()) request.fail("ledgerPhotoFormat", false);
          return;
        }
        image_data_url = await fileToDataUrl(image);
      }
      if (!current()) return;
      const { draft } = await api<{ draft: LedgerDraft | null }>(`/api/ledgers/${book.id}/parse`, "POST",
        { text, image_data_url }, undefined, request.controller.signal);
      if (!current()) return;
      if (!draft || !(draft.amount > 0 && draft.amount <= 100_000_000)
          || Number(draft.amount.toFixed(2)) !== draft.amount || !CURRENCIES.some(code => code === draft.currency)) {
        request.fail(file ? "ledgerPhotoEmpty" : "ledgerUnclear", !!file);
        return;
      }
      request.accept(draft);
    } catch (error) {
      if (!current()) return;
      if (error instanceof ApiError && error.status === 403) request.fail("readOnly", false);
      else if (file && error instanceof ApiError && [413, 415, 422].includes(error.status)) request.fail("ledgerPhotoFormat", false);
      else request.fail("ledgerReadRetry", true);
    } finally {
      window.clearTimeout(timeout);
    }
  };

  const handleAddEntry = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (offline || !navigator.onLine || !canWrite || dictating || !canStart() || form.review) return;
    const amtNum = Number(amount);
    if (!options.title(title) || !Number.isFinite(amtNum) || amtNum <= 0) return;
    if (!payerKey || (!options.deferred && !beneficiaries.length)) return toast(t("entrySelectMember"));
    const fxNum = Number(fxInput);
    const parsedSplits: Record<string, number> = Object.create(null);
    if (!options.deferred && (splitMode === "shares" || splitMode === "exact")) {
      for (const k of beneficiaries) {
        const v = Number(memberValue(splits, k) || "0");
        if (!Number.isFinite(v) || v <= 0) return toast(t("entryInvalid"));
        parsedSplits[k] = v;
      }
    }
    if (!options.deferred && splitMode === "exact" && Object.values(parsedSplits).reduce((sum, n) => sum + Math.round(n * 100), 0) !== Math.round(amtNum * 100)) {
      return toast(t("ledgerExactMismatch"));
    }
    // Retrying an untitled estimate after switching languages must still
    // match the content (and receipt) originally sent to the server.
    const defaultTitle = title.trim() ? undefined : form.pending?.defaultTitle || options.title(title);
    const entry = {
      entry_type: "expense",
      participant_ids: form.members,
      payer_key: payerKey,
      amount: amtNum,
      currency,
      fx_rate_to_base: Number.isFinite(fxNum) && fxNum > 0 ? fxNum : undefined,
      category,
      split_mode: options.deferred ? "equal" : splitMode,
      splits: parsedSplits,
      beneficiaries: options.deferred ? [] : beneficiaries,
      title: defaultTitle ?? title.trim(),
      ...options.payload,
      spent_date: spentDate || state.today,
    };
    const fingerprint = JSON.stringify([book.id, entry]);
    // A retry must not turn into a second purchase if the roster or exchange rate changed.
    if (retryOnly && form.pending?.fingerprint !== fingerprint) return toast(t("ledgerDraftRetry"));
    const epoch = currentOfflineEpoch();
    let id = form.pending?.fingerprint === fingerprint ? form.pending.id : requestId();
    const checkpoint = update({ pending: { fingerprint, id, defaultTitle }, busy: "save", restored: false });
    if (checkpoint) {
      await checkpoint;
      if (epoch !== currentOfflineEpoch() || !canSubmit(id)) return;
    }
    try {
      await writeWithReceipt(`/api/ledgers/${book.id}/entries`, entry, id, async prior => {
        if (epoch !== currentOfflineEpoch() || !canSubmit(id)) return false;
        id = prior;
        await update({ pending: { fingerprint, id, defaultTitle } });
        return canSubmit(id);
      });
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.message === "ledger participants changed") {
        if (finishSave(id, "invalid")) update({ review: true });
        await reload();
        return;
      }
      const failure = err instanceof CreationError && err.key === "creationMoved" ? err.key
        : err instanceof ApiError && err.status === 403 ? "readOnly"
        : err instanceof ApiError && err.status === 422 ? "entryInvalid"
        : err instanceof ApiError && err.status >= 400 && err.status < 500 && err.status !== 408 ? "actionFailed" : null;
      if (finishSave(id, failure ? "invalid" : "unknown") && failure) toast(t(failure), { dismissOnAction: true });
      return;
    }
    if (finishSave(id, "confirmed")) {
      setHistoryKey(n => n + 1);
      toast(t(options.estimate ? "expenseEstimateSaved" : "ledgerSavedToast"), { dismissOnAction: true });
    }
    await reload().catch(() => toast(t("entryReloadFailed")));
  };

  const handleSettle = async (payment: LedgerSettlement) => {
    if (offline || !canWrite || settlementLock.current || reviewChanged) return;
    const { from_key: fromKey, to_key: toKey, amount_base: amtBase } = payment;
    if (!review && (people.needsReview(fromKey) || people.needsReview(toKey))) {
      setReview({ payment, version: book.settlement_version, currency: book.base_currency,
        from: people.label(fromKey, payment.from_name), to: people.label(toKey, payment.to_name) });
      return;
    }
    settlementLock.current = true;
    setSettling(fromKey + "/" + toKey);
    try {
      await drafts.creations.submit(`/api/ledgers/${book.id}/entries`, {
        settle_suggestion: true, settlement_version: book.settlement_version,
        entry_type: "settlement", payer_key: fromKey, amount: amtBase,
        currency: book.base_currency, fx_rate_to_base: 1, category: "other",
        split_mode: "reimburse", beneficiaries: [toKey],
        title: "Settlement", spent_date: state.today,
      });
      toast(t("ledgerSettledToast"));
      await reload().catch(() => toast(t("entryReloadFailed")));
    } catch (error) {
      toast(t(error instanceof CreationError && error.key === "creationMoved" ? error.key
        : error instanceof ApiError && error.status === 409 ? "ledgerSettlementChanged"
        : error instanceof ApiError && error.status === 403 ? "readOnly" : "ledgerEntryUnconfirmed"),
        { dismissOnAction: true });
      await reload().catch(() => {});
    } finally {
      setReview(null);
      settlementLock.current = false;
      setSettling(null);
    }
  };

  const handleDeleteEntry = (entry: LedgerEntryItem) => {
    if (book) return removeExpense(`/api/ledgers/${book.id}/entries/${entry.id}`, entry.version);
  };

  const handleRefreshFx = async () => {
    if (refreshingFx) return;
    setFxResult(undefined);
    setRefreshingFx(true);
    try {
      const result = await api<FxRatesInfo>("/api/ledgers/fx/refresh", "POST");
      if (result.source === "live") {
        await reload();
        setFxResult(result);
      } else setFxResult("failed");
    } catch {
      setFxResult("failed");
    } finally {
      setRefreshingFx(false);
    }
  };

  const handleCreateBook = async (e: React.FormEvent) => {
    e.preventDefault();
    if (creating.current || offline || !newBookName.trim()) return;
    const epoch = currentOfflineEpoch();
    creating.current = true;
    setSavingBook(true);
    setBookFailure("");
    try {
      const res = await drafts.creations.submit("/api/ledgers", {
        name: newBookName.trim(),
        kind: newBookKind,
        base_currency: newBookBaseCur,
        monthly_budget: newBookKind === "debt" ? 0 : Number(newBookBudget),
      });
      if (epoch !== currentOfflineEpoch()) return;
      setNewBookName("");
      setNewBookBudget("");
      await reload().catch(() => toast(t("entryReloadFailed")));
      if (epoch !== currentOfflineEpoch()) return;
      setNewBookOpen(false);
      setActiveId(res.id);
    } catch (err) {
      if (epoch === currentOfflineEpoch()) setBookFailure(err instanceof CreationError ? err.key : "ledgerCreateFailed");
    } finally {
      creating.current = false;
      setSavingBook(false);
    }
  };

  const toggleBeneficiary = (key: string) => {
    update({ beneficiaries: beneficiaries.includes(key)
      ? (beneficiaries.length > 1 ? beneficiaries.filter(k => k !== key) : beneficiaries)
      : [...beneficiaries, key] });
  };

  const currencies = Object.keys(book.by_currency).filter(cur => cur !== book.base_currency);
  const nativePairs = currencies.length ? Object.entries(book.by_currency) : [];
  const baseAmount = (value: number) => book.base_currency + " " +
    value.toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const quotes = [...new Set([...currencies, "USD", "JPY", "CNY"])]
    .filter(cur => cur !== book.base_currency && fxRates && fxRates[cur] > 0 && fxRates[book.base_currency] > 0)
    .slice(0, 2);
  const quote = (cur: string) => {
    const unit = cur === "JPY" || cur === "KRW" ? 100 : 1;
    const amount = unit * computeCross(cur, book.base_currency, fxRates);
    return unit + " " + cur + " ≈ " + amount.toLocaleString(locale, { maximumSignificantDigits: 5 }) + " " + book.base_currency;
  };

  return (
    <section className="ledger-cabin">
      {canWrite && <>
      <input
        ref={cameraRef}
        disabled={inputLocked}
        type="file"
        accept="image/*"
        capture="environment"
        style={{ display: "none" }}
        onChange={(e) => {
          void parseEntry("", e.target.files?.[0]);
          e.target.value = "";
        }}
      />
      <input
        ref={galleryRef}
        disabled={inputLocked}
        type="file"
        accept="image/png,image/jpeg,image/webp"
        style={{ display: "none" }}
        onChange={(e) => {
          void parseEntry("", e.target.files?.[0]);
          e.target.value = "";
        }}
      />

      </>}
      <BookPicker activeId={book.id} onPick={setActiveId}>
        <LedgerReportButton book={book} />
        <button type="button" className="btn sm primary" disabled={savingBook || offline}
          onClick={() => setNewBookOpen(true)}><PlusIcon size={14} /> {t("ledgerNewBook")}</button>
      </BookPicker>

      {detail?.bookId === book.id && <LedgerEntryDetails key={`entry:${detail.entryId}`} book={book} entryId={detail.entryId}
        onRefund={entry => { setDetail(null); setRefund(entry); }} onClose={() => setDetail(null)} />}
      {book.kind === "debt" ? <DebtLedger book={book} onMembers={() => setShareBookId(book.id)}
        onOpen={entryId => setDetail({ bookId: book.id, entryId })} /> : <>
      {book.kind === "shared" && book.is_owner && !book.project_id && (
        <div><button type="button" className="btn sm" onClick={() => setConverting(book.id)}>{t("debtConvert")}</button></div>
      )}
      <div className="ledger-kpi-grid">
        <div className="ledger-kpi-card">
          <div className="ledger-kpi-label">{t("ledgerTotalSpend")}</div>
          <div className="ledger-kpi-value tnum">{baseAmount(book.total_base)}</div>
          <div className="ledger-kpi-sub">
            {nativePairs.length ? nativePairs.map(([cur, val]) => (
              <span key={cur} className="ledger-cur-pill tnum">{cur} {val.toLocaleString(locale)}</span>
            )) : book.posted_count != null && t("ledgerPostedCount", { n: book.posted_count })}
          </div>
        </div>

        <div className="ledger-kpi-card">
          <div className="ledger-kpi-label">
            <span>{t("ledgerMonthNet")}</span>
            {book.monthly_budget > 0 && <span className="tnum">{book.budget_pct}%</span>}
          </div>
          <div className="ledger-kpi-value tnum">{baseAmount(book.month_total_base)}</div>
          <div className="ledger-kpi-sub tnum">
            {book.monthly_budget > 0 ? t("ledgerBudgetAmount", { amount: baseAmount(book.monthly_budget) }) : t("ledgerNoBudget")}
          </div>
          {book.monthly_budget > 0 && <div className="ledger-budget-bar" aria-hidden="true">
            <div className={"ledger-budget-fill" + (book.budget_pct >= 100 ? " is-over" : book.budget_pct >= 80 ? " is-warn" : "")}
              style={{ width: Math.max(0, Math.min(100, book.budget_pct)) + "%" }} />
          </div>}
        </div>

        <div className="ledger-kpi-card">
          <div className="ledger-kpi-label">
            <span>{t("ledgerSettlementStatus")}</span>
            <span className="tnum ledger-member-count" role="img" aria-label={t("ledgerParticipants") + " " + activeMembers.length}>
              <UsersIcon size={13} /> {activeMembers.length}
            </span>
          </div>
          <div className="ledger-kpi-value tnum">
            {book.settlements.length ? t("ledgerOpenCount", { n: book.settlements.length })
              : t(book.pending_base ? "expenseUnallocated" : "ledgerAllSettled")}
          </div>
          <div className="ledger-kpi-sub">
            {book.project_id ? t("ledgerTripSyncedHint") : nativePairs.length && book.posted_count != null
              ? t("ledgerPostedCount", { n: book.posted_count }) : t("ledgerBaseHint", { currency: book.base_currency })}
          </div>
        </div>

        <div className="ledger-kpi-card">
          <div className="ledger-kpi-label">
            <span role="status" className="ledger-fx-status">{t(fxLabel)}</span>
            <button type="button" className="btn sm ghost ledger-fx-refresh" disabled={refreshingFx}
              title={t("ledgerFxRefresh")} aria-label={t("ledgerFxRefresh")} aria-busy={refreshingFx}
              onClick={() => void handleRefreshFx()}>
              <RefreshIcon size={14} /> <span>{t("ledgerFxRefresh")}</span>
            </button>
          </div>
          {quotes.map((cur, i) => <div key={cur} className={i ? "ledger-kpi-sub tnum" : "ledger-kpi-value ledger-quote tnum"}>
            {quote(cur)}
          </div>)}
          {!quotes.length && <div className="ledger-kpi-sub">{t("ledgerFxUnavailable")}</div>}
        </div>
      </div>

      <div className="ledger-action-bar">
        {canWrite ? <>
        <VoiceMicButton
          key={book.id}
          locale={locale}
          contextHint="ledger"
          onActivity={setDictating}
          disabled={offline || busy || !!form.pending || recognition?.state === "offer"}
          label={t("ledgerVoiceLog")}
          t={t}
          onTranscript={(txt) => void parseEntry(txt)}
          onError={(msg) => toast(msg)}
        />
        <button type="button" className="btn" onClick={() => cameraRef.current?.click()} disabled={inputLocked}>
          <svg viewBox="0 0 24 24" width={15} height={15} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M4 7h3l2-2h6l2 2h3a1.5 1.5 0 011.5 1.5v10A1.5 1.5 0 0120 20H4a1.5 1.5 0 01-1.5-1.5v-10A1.5 1.5 0 014 7z" />
            <circle cx="12" cy="13.5" r="3.2" />
          </svg>
          <span>{t("ledgerSnapReceipt")}</span>
        </button>
        <button type="button" className="btn" onClick={() => galleryRef.current?.click()} disabled={inputLocked}>
          <ImageIcon size={15} strokeWidth={1.8} aria-hidden="true" />
          <span>{t("ledgerGalleryReceipt")}</span>
        </button>
        </> : <>
          <span className="muted small ledger-view-only">{t("ledgerReadOnly")}</span>
          <a className="btn sm" href={`/api/ledgers/${book.id}/export.csv`} download>{t("ledgerExportCsv")}</a>
        </>}
        <button type="button" className="btn" onClick={() => setShareBookId(book.id)}>
          <UsersIcon size={15} /> <span>{t("ledgerMembersShare")}</span>
        </button>
      </div>

      {canWrite && recognition && (
        <section className="ledger-draft-card" data-state={recognition.state} aria-live="polite">
          <div className="ledger-draft-head">
            <strong>{t(recognition.state === "reading" ? "ledgerParsing" :
              recognition.state === "failed" ? recognition.message :
              recognition.state === "offer" ? "ledgerCompare" : "ledgerFilled")}</strong>
            {recognition.state === "reading" ?
              <button type="button" className="btn sm receipt-cancel" onClick={cancelRecognition}>{t("cancel")}</button> :
              <button type="button" className="icon-btn" disabled={busy} onClick={cancelRecognition} aria-label={t("close")}>
                <CloseIcon size={14} />
              </button>}
          </div>
          {recognition.state === "offer" && <>
            <div className="receipt-prices">
              <span>{t("ledgerExisting")}<strong className="tnum">{currency} {amount && Number.isFinite(Number(amount)) ? Number(amount).toFixed(2) : "—"}</strong></span>
              <span>{t("ledgerRecognized")}<strong className="tnum">
                {recognition.draft.currency} {recognition.draft.amount.toFixed(2)}
              </strong></span>
            </div>
            <div className="ledger-chip-row">
              <button type="button" className="btn sm receipt-apply" onClick={acceptPrice}>{t("ledgerUsePrice")}</button>
              <button type="button" className="btn sm ghost receipt-keep" onClick={cancelRecognition}>{t("ledgerKeep")}</button>
            </div>
          </>}
          {recognition.state === "failed" && recognition.retry && (
            <button type="button" className="btn sm receipt-retry" disabled={inputLocked}
              onClick={() => void parseEntry(recognition.text, recognition.file)}>{t("ledgerReadAgain")}</button>
          )}
          {"draft" in recognition ? <details className="receipt-original">
            <summary>{t("ledgerOriginal")}</summary>
            <div>{recognition.text || recognition.draft.title}</div>
            <div className="tnum">{recognition.draft.currency} {recognition.draft.amount.toFixed(2)}</div>
          </details> : recognition.text && <div className="receipt-original">{recognition.text}</div>}
        </section>
      )}

      <div className="ledger-main-grid">
        <div style={{ display: "flex", flexDirection: "column", gap: 16, minWidth: 0 }}>
          {canWrite && <form className="ledger-panel" onSubmit={(e) => void handleAddEntry(e)}>
            <div className="ledger-panel-head">
              <h3 className="ledger-panel-title">{t("ledgerQuickAdd")}</h3>
              {book.entries.length > 0 && <button type="button" className="btn sm ghost history-jump" style={{ marginInlineStart: "auto" }}
                onClick={() => {
                  searchRef.current?.focus({ preventScroll: true });
                  searchRef.current?.closest(".ledger-history")?.scrollIntoView({ block: "start" });
                }}>{t("historyJump")}</button>}
              <a
                className="btn sm ghost"
                href={`/api/ledgers/${book.id}/export.csv`}
                download={`orbit-ledger-${book.id}.csv`}
              >
                {t("ledgerExportCsv")}
              </a>
            </div>

            {form.busy === "check" && <p className="muted small" role="status">{t("saveChecking")}</p>}
            {form.pending && !busy && <div className="workflow-hint" role="status">
              <span>{t(retryOnly ? "ledgerDraftRetry" : "ledgerDraftEdited")}</span>
              {retryOnly && <button type="button" className="btn sm ledger-recheck" disabled={offline}
                onClick={() => void verifySave()}>{t("saveRecheck")}</button>}
              {retryOnly && <button type="button" className="btn sm" onClick={() => {
                if (form.pending) update({ pending: { ...form.pending, reviewed: true } });
              }}>{t("ledgerDraftUnlock")}</button>}
            </div>}
            <ExpenseOptions options={options} disabled={fieldsLocked} />
            {form.review && <div className="workflow-hint" role="status">
              <span>{t(form.review === "recognition" ? "ledgerReviewSplit" : "expenseDraftMembersChanged")}</span>
              <button type="button" className="btn sm" disabled={busy || !payerKey || (!options.deferred && !beneficiaries.length)}
                onClick={() => update({ review: false })}>{t("expenseDraftCheck")}</button>
            </div>}
            <fieldset className="ledger-form-grid" disabled={fieldsLocked} style={{ border: 0, margin: 0, padding: 0, minWidth: 0 }}>
              <div className="ledger-field span-2">
                <label htmlFor={fields + "-title"}>{t("ledgerItemTitle")}</label>
                <input
                  id={fields + "-title"}
                  value={title}
                  onChange={(e) => update({ title: e.target.value })}
                  placeholder={t("ledgerItemTitlePh")}
                  required={options.stage === "posted"}
                  maxLength={100}
                />
                {title.trim() && !amount && /[0-9]/.test(title) && <button type="button" className="btn sm"
                  disabled={inputLocked} onClick={() => void parseEntry(title)}>
                  {t(parsing ? "parsing" : "receiptParseRun")}
                </button>}
              </div>

              <div className={currency === book.base_currency ? "ledger-field span-2" : "ledger-field"}>
                <label htmlFor={fields + "-amount"}>{t("ledgerAmount")} · {currency}</label>
                <input
                  id={fields + "-amount"}
                  className="tnum"
                  type="number"
                  step="0.01"
                  min="0.01"
                  value={amount}
                  onChange={(e) => update({ amount: e.target.value })}
                  placeholder="0.00"
                  required
                />
              </div>

              {currency !== book.base_currency && <div className="ledger-field">
                <label htmlFor={fields + "-rate"}>{t("ledgerFxRate")} · {currency} → {book.base_currency}</label>
                <input
                  id={fields + "-rate"}
                  className="tnum"
                  type="number"
                  step="0.000001"
                  min="0.000001"
                  value={fxInput}
                  onChange={(e) => update({ fxInput: e.target.value, fxManual: true })}
                />
              </div>}

              <div className="ledger-field span-2">
                <label>{t("ledgerCurrency")}</label>
                <div className="ledger-chip-row">
                  {COMMON_CURRENCIES.map((cur) => (
                    <button
                      key={cur}
                      type="button"
                      className={`ledger-chip tnum${currency === cur ? " is-active" : ""}`}
                      onClick={() => { if (currency !== cur) update(money(cur)); }}
                    >
                      {cur}
                    </button>
                  ))}
                  <div className={`ledger-cur-more${(COMMON_CURRENCIES as readonly string[]).includes(currency) ? "" : " is-active"}`}>
                    <Select
                      variant="inline"
                      disabled={busy}
                      ariaLabel={t("ledgerMoreCurrency")}
                      value={(COMMON_CURRENCIES as readonly string[]).includes(currency) ? "" : currency}
                      onChange={(v) => { if (v) update(money(v)); }}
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
                      aria-pressed={payerKey === p.member_key}
                      onClick={() => update({ payerKey: p.member_key })}
                    >
                      {people.label(p.member_key)}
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
                      onClick={() => update({ splitMode: mode })}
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
                      aria-pressed={beneficiaries.includes(p.member_key)}
                      onClick={() => toggleBeneficiary(p.member_key)}
                    >
                      {people.label(p.member_key)}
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
                          <span>{people.label(p.member_key)}</span>
                          <input
                            className="tnum"
                            type="number"
                            step={splitMode === "exact" ? "0.01" : "0.0001"}
                            min={splitMode === "exact" ? "0.01" : "0.0001"}
                            aria-label={people.label(p.member_key)}
                            required
                            value={memberValue(splits, p.member_key) ?? "1"}
                            onChange={(e) => update({ splits: { ...splits, [p.member_key]: e.target.value } })}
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
                      onClick={() => update({ category: cat })}
                    >
                      <CatIcon cat={cat} />
                      {t(`ledgerCat_${cat}`)}
                    </button>
                  ))}
                </div>
              </div>
            </fieldset>

            {offline && <div className="small muted" role="status">{t("ledgerOfflineDraft")}</div>}
            {!temporary && (form.tab || title || amount || options.note) && <div className="ledger-tab">
              <label className="ledger-tab-choice">
                <input type="checkbox" checked={!!form.tab} disabled={busy}
                  onChange={e => update({ tab: e.target.checked ? "writing" : undefined, restored: false })} />
                {t("ledgerTabKeep")}
              </label>
              {form.tab && <small className="muted" data-tab={form.tab} role="status">
                {t(form.tab === "error" ? "ledgerTabError" : form.tab === "writing" ? "ledgerTabWriting"
                  : form.restored ? "ledgerTabRestored" : "ledgerTabSaved")}
              </small>}
            </div>}
            <div className="row-gap" style={{ justifyContent: "space-between" }}>
              <DatePill
                value={spentDate}
                readOnly={fieldsLocked}
                onChange={spentDate => update({ spentDate })}
                ariaLabel={t("ledgerSpentDate")}
                placeholder={t("datePick")}
                locale={locale}
              />
              <button type="submit" className="btn primary ledger-save" disabled={blocked || !!form.review}>
                {retryOnly ? t("inputRetrySave") : options.action("ledgerPost")}
                {Number(amount) > 0 && Number(amount) <= 100_000_000 && Number(amount) === Number(Number(amount).toFixed(2)) &&
                  <span className="tnum ledger-save-amount">{currency} {Number(amount).toFixed(2)}</span>}
              </button>
            </div>
          </form>}

          <LedgerHistory key={historyKey} book={book} searchRef={searchRef}>
            {entries => (
              <div className="ledger-entry-list">
                {entries.map((en) => (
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
                        {en.note && <StickyNote size={14} className="muted" aria-label={t("entryNote")} />}
                      </div>
                      <ExpenseStatus entry={en} showNote={false} />
                      <div className="ledger-entry-meta">
                        {en.refund_of && <button type="button" className="history-source"
                          aria-label={t("historyViewSource") + " #" + en.refund_of}
                          onClick={() => setDetail({ bookId: book.id, entryId: en.refund_of! })}>
                          {t("ledgerRefundFrom")} #{en.refund_of} <ArrowUpRight size={13} />
                        </button>}
                        {!!en.refunded && <span className="tnum">{t("ledgerRefunded")} {en.currency} {en.refunded.toFixed(2)}</span>}
                        <span className="tnum">{en.spent_date}</span>
                        <span>{people.label(en.payer_key, en.payer_name)}
                          {en.entry_type === "settlement" && en.beneficiaries[0] && <> → {people.label(en.beneficiaries[0])}</>}</span>
                        {en.entry_type !== "settlement" && !en.allocation_pending && en.stage !== "estimate" && <span>{t(`ledgerSplit_${en.split_mode}`)}</span>}
                        {en.currency !== book.base_currency && (
                          <span className="tnum">FX {en.fx_rate_to_base}</span>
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
                            disabled={removing}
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
          </LedgerHistory>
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
              <div key={p.member_key} className="ledger-balance-row" style={{ flexWrap: "wrap", rowGap: 5 }}>
                <div className="ledger-balance-name" style={{ maxWidth: "100%" }}>
                  <span style={{ overflowWrap: "anywhere" }}>{people.label(p.member_key)}</span>
                  {!people.needsReview(p.member_key) && p.is_virtual && <span className="ledger-book-kind">{t("ledgerMemberVirtual")}</span>}
                </div>
                <div style={{ textAlign: "right", marginInlineStart: "auto", overflowWrap: "anywhere" }}>
                  <div className={`tnum ${p.net_base >= 0 ? "ledger-net-pos" : "ledger-net-neg"}`}>
                    {p.net_base ? t(p.net_base > 0 ? "reportCollect" : "reportPay") + " " + Math.abs(p.net_base).toFixed(2)
                      : t(p.pending_base ? "expenseUnallocated" : "ledgerSettled")}
                  </div>
                  <div className="ledger-entry-base tnum">
                    {t("ledgerSettleTotals", { paid: p.paid_base.toFixed(2), owed: p.owed_base.toFixed(2) })}
                    {!!p.pending_base && <span> · {t("expenseUnallocated")} {p.pending_base.toFixed(2)}</span>}
                  </div>
                </div>
              </div>
            ))}
          </div>

          {book.settlements.length > 0 && (
            <div className="stack" style={{ marginTop: 4 }}>
              {canWrite && <div className="small muted">{t("ledgerSettleHint")}</div>}
              {book.settlements.map((s) => {
                const from = people.label(s.from_key, s.from_name);
                const to = people.label(s.to_key, s.to_name);
                const amount = book.base_currency + " " + s.amount_base.toFixed(2);
                const longFlow = from.length + to.length > 24;
                return <div key={JSON.stringify([s.from_key, s.to_key])} className={"ledger-settle-card" + (longFlow ? " long-flow" : "")}>
                  <div className="small">
                    <strong>{from}</strong> <span>→ <strong>{to}</strong></span>
                    {!longFlow && <div className="tnum muted">{amount}</div>}
                  </div>
                  {longFlow && <div className="tnum">{amount}</div>}
                  {canWrite && <button
                    type="button"
                    className="btn sm primary"
                    disabled={offline || settling !== null}
                    aria-label={t("ledgerSettleNow") + " · " + from + " → " + to + " · " + amount}
                    onClick={() => void handleSettle(s)}
                  >
                    {t(settling === s.from_key + "/" + s.to_key ? "searchSaving" : "ledgerSettleNow")}
                  </button>}
                </div>;
              })}
            </div>
          )}
        </div>
      </div>

      </>}
      {review && <Modal title={t("ledgerCheckParties")} closeLabel={t("close")}
        onClose={() => { if (!settlementLock.current) setReview(null); }}>
        <div className="stack ledger-settle-review" aria-busy={!!settling}>
          <div className="entry-line"><span>{t("reportSender")}</span><strong>{review.from}</strong></div>
          <div className="entry-line"><span>{t("entryRecipient")}</span><strong>{review.to}</strong></div>
          <strong className="tnum">{review.currency} {review.payment.amount_base.toFixed(2)}</strong>
          {reviewChanged || !canWrite ? <p role="alert">{t(reviewChanged ? "ledgerSettlementChanged" : "readOnly")}</p>
            : <p className="small muted">{t("ledgerSettleHint")}</p>}
          <div className="row-gap">
            <button type="button" className="btn" autoFocus disabled={!!settling} onClick={() => setReview(null)}>{t("cancel")}</button>
            <button type="button" className="btn primary" disabled={offline || !!settling || !!reviewChanged || !canWrite}
              onClick={() => void handleSettle(review.payment)}>{t(settling ? "searchSaving" : "ledgerSettleNow")}</button>
          </div>
        </div>
      </Modal>}
      {canWrite && refund && refund.ledger_id === book.id && <RefundModal book={book} entry={refund} onClose={() => setRefund(null)} />}
      {converting === book.id && book.kind === "shared" && book.is_owner && !book.project_id &&
        <DebtConversion book={book} onClose={() => setConverting(null)} />}
      {newBookOpen && (
        <Modal title={t("ledgerNewBook")} closeLabel={t("close")} onClose={() => { if (!creating.current) setNewBookOpen(false); }}>
          <form className="stack ledger-create" onSubmit={handleCreateBook} aria-busy={savingBook} onChange={() => setBookFailure("")}>
            <label className="field">{t("ledgerBookName")}
              <input value={newBookName} maxLength={80} required disabled={savingBook}
                onChange={e => setNewBookName(e.target.value)} placeholder={t("ledgerBookNamePh")} />
            </label>
            <div className="field">
              {t("ledgerBookType")}
              <div className="ledger-chip-row" role="group" aria-label={t("ledgerBookType")}>
                {LEDGER_KINDS.map(k => (
                  <button key={k} type="button" className={`ledger-chip${newBookKind === k ? " is-active" : ""}`}
                    aria-pressed={newBookKind === k} disabled={savingBook}
                    onClick={() => { setNewBookKind(k); setBookFailure(""); }}>
                    {t(`ledgerKind_${k}`)}
                  </button>
                ))}
              </div>
            </div>
            <div className="field">
              {t("ledgerBaseCurrency")}
              <Select ariaLabel={t("ledgerBaseCurrency")} value={newBookBaseCur} disabled={savingBook}
                onChange={value => { setNewBookBaseCur(value); setBookFailure(""); }}
                options={CURRENCIES.map(value => ({ value, label: value }))} />
            </div>
            {newBookKind !== "debt" && <label className="field">{t("ledgerMonthlyBudgetOpt")}
              <input className="tnum" type="number" min="0" max="100000000" step="0.01" inputMode="decimal"
                disabled={savingBook} value={newBookBudget} placeholder="0.00" onChange={e => setNewBookBudget(e.target.value)} />
            </label>}
            {bookFailure && <div className="notice warn" role="alert">{t(bookFailure)}</div>}
            <div className="row-gap end">
              <button type="button" className="btn" disabled={savingBook} onClick={() => setNewBookOpen(false)}>{t("voiceCancel")}</button>
              <button type="submit" className="btn primary" disabled={savingBook || offline || !newBookName.trim()}>
                {t(savingBook ? "searchSaving" : bookFailure === "creationUnconfirmed" ? "viewRetry" : "ledgerNewBook")}
              </button>
            </div>
          </form>
        </Modal>
      )}

      {shareBookId === book.id && (
        <Modal title={`${t("ledgerMembersShare")} · ${book.name[locale]}`} closeLabel={t("close")} onClose={() => setShareBookId(null)}>
          <div className="stack">
            <LedgerMembers key={book.id + ":" + book.is_owner} book={book} />

            {book.is_owner && <LedgerSharing book={book} />}

            {book.is_owner && book.project_id === null && books.length > 1 && (
              <LedgerRemoval book={book} onDeleted={() => { setShareBookId(null); setActiveId(books.find(b => b.id !== book.id)?.id ?? null); }} />
            )}
          </div>
        </Modal>
      )}
    </section>
  );
}
