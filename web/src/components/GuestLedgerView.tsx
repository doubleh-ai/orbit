import { useEffect, useRef, useState } from "react";
import { api, ApiError, newUploadId } from "../api";
import type { Locale, PublicLedgerData } from "../types";
import { useGuestRefresh } from "../useGuestRefresh";
import { OrbitMark } from "./Icons";
import { DebtGuest } from "./DebtLedger";
import "../styles/ledger.css";

const GUEST_CURRENCIES = ["CNY", "JPY", "USD", "EUR", "GBP", "HKD", "SGD", "TWD", "KRW", "THB"] as const;

interface GuestLedgerViewProps {
  token: string;
  locale: Locale;
  t: (k: string, v?: Record<string, string | number>) => string;
}

type GuestAccess =
  | { state: "open"; data: PublicLedgerData }
  | { state: "locked"; message?: string }
  | { state: "error"; message: string };

type GuestSubmission = {
  id: string;
  payload: { title: string; amount: number; currency: string; category: string; guest_name: string };
  check: boolean;
};

export function GuestLedgerView(props: GuestLedgerViewProps) {
  // Never carry a passcode or an unfinished expense to a different link.
  return <SharedLedger key={props.token} {...props} />;
}

function SharedLedger({ token, locale, t }: GuestLedgerViewProps) {
  const path = "/api/public/ledger/" + encodeURIComponent(token);
  const { attempt, retry } = useGuestRefresh();
  const [result, setResult] = useState<(GuestAccess & { attempt: number }) | null>(null);
  const access = result?.attempt === attempt ? result : null;
  const [passcode, setPasscode] = useState("");
  const credential = useRef("");
  const [guestName, setGuestName] = useState("");
  const [title, setTitle] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("");
  const [category, setCategory] = useState("dining");
  const [submitting, setSubmitting] = useState(false);
  const [outcome, setOutcome] = useState<{ savedAt: number } | "unknown" | "invalid" | "limited" | null>(null);
  const saved = typeof outcome === "object" && outcome?.savedAt === attempt;
  const lastSubmission = useRef<GuestSubmission | null>(null);
  const savedPayer = useRef<{ name: string; key: string } | null>(null);
  const draft = !!(title || amount);
  const headers = () => credential.current ? { "X-Ledger-Passcode": credential.current } : undefined;

  function markSaved(savedAt: number, name: string, key?: string) {
    // Use only the original request's confirmed identity. A later edit can change the payer.
    savedPayer.current = key ? { name, key } : null;
    lastSubmission.current = null;
    setTitle("");
    setAmount("");
    setOutcome({ savedAt });
  }

  useEffect(() => {
    let active = true;
    const suspend = () => {
      active = false;
      setResult(null);
    };
    const visibility = () => { if (document.visibilityState === "hidden") suspend(); };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("pagehide", suspend);
    // Hide the previous response even if validation hangs or a restored tab is offline.
    setResult(null);
    // Check an ambiguous write on the next read only. A later refresh must not
    // clear a draft the guest has since changed.
    const check = lastSubmission.current?.check ? lastSubmission.current : null;
    if (check) check.check = false;
    const readHeaders = check ? { ...headers(), "X-Orbit-Check-Request": check.id } : headers();
    api<PublicLedgerData | { locked: true }>(path, "GET", undefined, readHeaders).then((data) => {
      if (!active) return;
      if (data.locked) {
        credential.current = "";
        setResult({ attempt, state: "locked" });
      } else {
        if (check && lastSubmission.current === check && data.confirmed_entry_id) {
          markSaved(attempt, check.payload.guest_name, data.confirmed_payer_key);
        }
        if (savedPayer.current && !data.participants.some(p => p.is_virtual && p.member_key === savedPayer.current?.key)) {
          savedPayer.current = null;
        }
        setCurrency(previous => previous || data.base_currency || "CNY");
        setResult({ attempt, state: "open", data });
      }
    }).catch((error) => {
      if (!active) return;
      const status = error instanceof ApiError ? error.status : 0;
      if (status === 401 || status === 429) {
        credential.current = "";
        setResult({ attempt, state: "locked", message: status === 429 ? "tooMany" : "ledgerGuestBadCode" });
      } else {
        const gone = [403, 404, 410, 422].includes(status);
        if (gone) credential.current = "";
        setResult({ attempt, state: "error", message: gone ? "ledgerGuestGone" : "ledgerGuestUnavailable" });
      }
    });
    return () => {
      active = false;
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pagehide", suspend);
    };
  }, [path, attempt]);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (access?.state !== "open" || !access.data.share_allow_write || submitting) return;
    const amt = Number(amount);
    if (!guestName.trim() || !title.trim() || !Number.isFinite(amt) || amt <= 0) return;
    setSubmitting(true);
    setOutcome(null);
    try {
      const payload = {
        entry_type: "expense",
        guest_name: guestName.trim(),
        payer_key: savedPayer.current?.name === guestName.trim() && savedPayer.current.key
          ? savedPayer.current.key : guestName.trim(),
        amount: amt,
        currency,
        category,
        split_mode: "equal",
        title: title.trim(),
      };
      if (!lastSubmission.current || JSON.stringify(lastSubmission.current.payload) !== JSON.stringify(payload)) {
        lastSubmission.current = { payload, id: newUploadId(), check: false };
      }
      const receipt = await api<{ id: number; confirmed_payer_key?: string }>(path + "/entries", "POST", {
        ...payload, request_id: lastSubmission.current.id,
      }, headers());
      if (receipt?.id) {
        // A later tab restore is a separate access check, not a new confirmation.
        markSaved(attempt + 1, payload.guest_name, receipt.confirmed_payer_key);
      } else {
        lastSubmission.current.check = true;
        setOutcome("unknown");
      }
      retry();
    } catch (error) {
      const status = error instanceof ApiError ? error.status : 0;
      if (status === 422) setOutcome("invalid");
      else {
        if ([401, 404, 410].includes(status)) credential.current = "";
        if (status === 429) setOutcome("limited");
        // A lost response may follow a committed write. Only re-read, never replay a guest POST.
        else if (![401, 403, 404, 410].includes(status)) {
          if (lastSubmission.current && (!status || status === 408 || status >= 500)) {
            lastSubmission.current.check = true;
          }
          setOutcome("unknown");
        }
        retry();
      }
    } finally {
      setSubmitting(false);
    }
  }

  if (!access || access.state !== "open") {
    return (
      <main className="guest-ledger-page">
        <div className="guest-ledger-shell guest-ledger-access">
          {!access ? <div className="empty" role="status">{t("loading")}</div> :
            <div className="ledger-panel">
              <div className="row-gap"><OrbitMark size={22} /><strong>{t("ledgerGuestBadge")}</strong></div>
              {access.state === "locked" ? (
                <form className="stack" onSubmit={(e) => {
                  e.preventDefault();
                  if (!passcode.trim()) return;
                  credential.current = passcode.trim();
                  setPasscode("");
                  retry();
                }}>
                  <label className="field">
                    <span>{t("ledgerGuestPasscodeTitle")}</span>
                    <input type="password" autoComplete="off" required autoFocus maxLength={40}
                      value={passcode} onChange={(e) => setPasscode(e.target.value)} placeholder={t("ledgerSharePasscodePh")} />
                  </label>
                  {access.message && <p className="guest-ledger-error" role="alert">{t(access.message)}</p>}
                  <button type="submit" className="btn primary" disabled={!passcode.trim()}>{t("ledgerGuestUnlock")}</button>
                </form>
              ) : (
                <>
                  <p role="alert">{t(access.message)}</p>
                  <button type="button" className="btn" onClick={retry}>{t("entryRefresh")}</button>
                </>
              )}
              {saved && access.state === "error" && access.message === "ledgerGuestUnavailable" &&
                <p role="status">{t("entryReloadFailed")}</p>}
              {draft && <p className="small muted">{t(outcome === "unknown" ? "ledgerEntryUnconfirmed" : "ledgerGuestDraft")}</p>}
            </div>}
        </div>
      </main>
    );
  }

  const { data } = access;
  return (
    <div className="guest-ledger-page">
      <div className="guest-ledger-shell">
        <header className="guest-ledger-head">
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <OrbitMark size={24} />
            <div>
              <h1 style={{ margin: 0, fontSize: 18 }}>{data.name[locale]}</h1>
              <div className="muted small">{t("ledgerGuestBadge")} · {data.base_currency} · {t(data.share_allow_write ? "ledgerShareWrite" : "ledgerShareRead")}</div>
            </div>
          </div>
          {data.kind !== "debt" && <div className="tnum" style={{ fontSize: 18, fontWeight: 700 }}>
            {data.base_currency} {data.total_base.toLocaleString(undefined, { minimumFractionDigits: 2 })}
          </div>}
        </header>

        {data.truncated && <p className="small muted">{t("ledgerGuestRecent", { n: data.entries.length })}</p>}
        {saved && <p role="status">{t("ledgerGuestSaved")}</p>}
        {typeof outcome === "string" && <p className="guest-ledger-error" role="alert">
          {t(outcome === "unknown" ? "ledgerGuestUnknown" : outcome === "limited" ? "tooMany" : "entryInvalid")}
        </p>}
        {!data.share_allow_write && draft && <div className="ledger-panel">
          <p role="status">{t("ledgerGuestDraftReadOnly")}</p>
          <button type="button" className="btn" onClick={retry}>{t("entryRefresh")}</button>
        </div>}

        {data.kind === "debt" ? <DebtGuest book={data} locale={locale} t={t} /> : <>
        {data.share_allow_write && (
          <form onSubmit={handleSubmit} onChange={() => setOutcome(null)}>
            <fieldset className="ledger-panel" disabled={submitting}>
              <h3 className="ledger-panel-title">{t("ledgerQuickAdd")}</h3>
              <div className="ledger-form-grid">
                <input
                  value={guestName}
                  onChange={(e) => setGuestName(e.target.value)}
                  placeholder={t("ledgerGuestNamePh")}
                  aria-label={t("ledgerGuestNamePh")}
                  maxLength={48}
                  required
                />
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder={t("ledgerItemTitlePh")}
                  aria-label={t("ledgerItemTitlePh")}
                  maxLength={100}
                  required
                />
                <input
                  className="tnum"
                  type="number"
                  step="0.01"
                  min="0.01"
                  max={100000000}
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  placeholder={t("ledgerAmount")}
                  aria-label={t("ledgerAmount")}
                  required
                />
                <div className="ledger-chip-row">
                  {Array.from(new Set([data.base_currency, ...GUEST_CURRENCIES])).map((c) => (
                    <button
                      key={c}
                      type="button"
                      className={`ledger-chip tnum${currency === c ? " is-active" : ""}`}
                      aria-pressed={currency === c} onClick={() => { setCurrency(c); setOutcome(null); }}
                    >
                      {c}
                    </button>
                  ))}
                </div>
              </div>
              <div className="ledger-chip-row">
                {(["dining", "transit", "stay", "shopping", "other"] as const).map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    className={`ledger-chip${category === cat ? " is-active" : ""}`}
                    aria-pressed={category === cat} onClick={() => { setCategory(cat); setOutcome(null); }}
                  >
                    {t(`ledgerCat_${cat}`)}
                  </button>
                ))}
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end" }}>
                <button type="submit" className="btn primary" disabled={submitting || !guestName.trim() || !title.trim() || !amount}>
                  {t(outcome === "unknown" ? "inputRetrySave" : "ledgerQuickAdd")}
                </button>
              </div>
            </fieldset>
          </form>
        )}

        <div className="ledger-main-grid">
          <div className="ledger-panel">
            <h3 className="ledger-panel-title">{t("ledgerEntriesTitle")} ({data.entries.length})</h3>
            <div className="ledger-entry-list">
              {data.entries.map((en) => (
                <div key={en.id} className="ledger-entry-row">
                  <div className="ledger-entry-main">
                    <div className="ledger-entry-title">{en.title[locale]}</div>
                    <div className="ledger-entry-meta">
                      <span className="tnum">{en.spent_date}</span>
                      <span>· {en.payer_name}</span>
                      {en.entry_type === "settlement" ? <span>· {t("ledgerSettlementTag")}</span>
                        : en.allocation_pending && <span>· {t("expenseUnallocated")}</span>}
                    </div>
                  </div>
                  <div className="ledger-entry-amt">
                    <span className="ledger-entry-native tnum">{en.currency} {en.amount.toLocaleString()}</span>
                    {en.currency !== data.base_currency && (
                      <span className="ledger-entry-base tnum">≈ {data.base_currency} {en.amount_base.toLocaleString()}</span>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </div>

          <details className="ledger-panel guest-ledger-balances" open>
            <summary className="ledger-panel-title">{t("ledgerGuestBalances")}</summary>
            <div className="ledger-balance-list">
              {data.participants.map((p) => (
                <div key={p.member_key} className="ledger-balance-row">
                  <span>{p.display_name}</span>
                  <span className={`tnum ${p.net_base >= 0 ? "ledger-net-pos" : "ledger-net-neg"}`}>
                    {p.net_base >= 0 ? "+" : ""}{p.net_base.toFixed(2)} {data.base_currency}
                  </span>
                </div>
              ))}
            </div>
          </details>
        </div>
        </>}
      </div>
    </div>
  );
}
