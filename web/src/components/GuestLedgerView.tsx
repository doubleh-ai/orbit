import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import type { Locale, PublicLedgerData } from "../types";
import { OrbitMark } from "./Icons";
import { DebtGuest } from "./DebtLedger";
import "../styles/ledger.css";

const GUEST_CURRENCIES = ["CNY", "JPY", "USD", "EUR", "GBP", "HKD", "SGD", "TWD", "KRW", "THB"] as const;

interface GuestLedgerViewProps {
  token: string;
  locale: Locale;
  t: (k: string, v?: Record<string, string | number>) => string;
}

export function GuestLedgerView({ token, locale, t }: GuestLedgerViewProps) {
  const [data, setData] = useState<PublicLedgerData | null>(null);
  const [locked, setLocked] = useState(false);
  const [lockedTitle, setLockedTitle] = useState("");
  const [passcode, setPasscode] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  const [guestName, setGuestName] = useState("");
  const [title, setTitle] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("CNY");
  const [category, setCategory] = useState("dining");
  const [submitting, setSubmitting] = useState(false);

  const load = async (code = passcode) => {
    setLoading(true);
    setError("");
    try {
      const headers = code ? { "X-Ledger-Passcode": code } : undefined;
      const res = await api<PublicLedgerData>(`/api/public/ledger/${encodeURIComponent(token)}`, "GET", undefined, headers);
      if (res.locked) {
        setLocked(true);
        setLockedTitle(res.name?.[locale] || "");
        setData(null);
      } else {
        setLocked(false);
        setData(res);
        setCurrency(res.base_currency || "CNY");
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load shared ledger");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load("");
  }, [token]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!data || submitting) return;
    const amt = Number(amount);
    if (!title.trim() || !Number.isFinite(amt) || amt <= 0) return;
    setSubmitting(true);
    setError("");
    try {
      const headers = passcode ? { "X-Ledger-Passcode": passcode } : undefined;
      await api(
        `/api/public/ledger/${encodeURIComponent(token)}/entries`,
        "POST",
        {
          entry_type: "expense",
          guest_name: guestName.trim() || "Guest",
          payer_key: guestName.trim(),
          amount: amt,
          currency,
          category,
          split_mode: "equal",
          title: title.trim(),
        },
        headers,
      );
      setTitle("");
      setAmount("");
      await load(passcode);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save entry");
    } finally {
      setSubmitting(false);
    }
  };

  if (loading && !data && !locked) {
    return (
      <div className="guest-ledger-page">
        <div className="guest-ledger-shell">
          <div className="empty">Loading...</div>
        </div>
      </div>
    );
  }

  if (locked) {
    return (
      <div className="guest-ledger-page">
        <div className="guest-ledger-shell" style={{ maxWidth: 420, marginTop: 64 }}>
          <div className="ledger-panel">
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <OrbitMark size={22} />
              <strong>{lockedTitle || t("ledgerGuestBadge")}</strong>
            </div>
            <p style={{ margin: 0, fontSize: 13, color: "var(--ink-2)" }}>{t("ledgerGuestPasscodeTitle")}</p>
            <input
              type="password"
              value={passcode}
              onChange={(e) => setPasscode(e.target.value)}
              placeholder={t("ledgerSharePasscodePh")}
            />
            {error && <div style={{ color: "var(--danger)", fontSize: 12 }}>{error}</div>}
            <button type="button" className="btn primary" onClick={() => load(passcode)}>
              {t("ledgerGuestUnlock")}
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="guest-ledger-page">
        <div className="guest-ledger-shell">
          <div className="empty">{error || "Shared ledger not found"}</div>
        </div>
      </div>
    );
  }

  return (
    <div className="guest-ledger-page">
      <div className="guest-ledger-shell">
        <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <OrbitMark size={24} />
            <div>
              <h1 style={{ margin: 0, fontSize: 18 }}>{data.name[locale]}</h1>
              <div style={{ fontSize: 12, color: "var(--ink-3)" }}>{t("ledgerGuestBadge")} · {data.base_currency}</div>
            </div>
          </div>
          {data.kind !== "debt" && <div className="tnum" style={{ fontSize: 18, fontWeight: 700 }}>
            {data.base_currency} {data.total_base.toLocaleString(undefined, { minimumFractionDigits: 2 })}
          </div>}
        </header>

        {data.kind === "debt" ? <DebtGuest book={data} locale={locale} t={t} /> : <>
        {data.share_allow_write && (
          <form className="ledger-panel" onSubmit={handleSubmit}>
            <h3 className="ledger-panel-title">{t("ledgerQuickAdd")}</h3>
            <div className="ledger-form-grid">
              <input
                value={guestName}
                onChange={(e) => setGuestName(e.target.value)}
                placeholder={t("ledgerGuestNamePh")}
                required
              />
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={t("ledgerItemTitlePh")}
                required
              />
              <input
                className="tnum"
                type="number"
                step="0.01"
                min="0.01"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                placeholder={t("ledgerAmount")}
                required
              />
              <div className="ledger-chip-row">
                {GUEST_CURRENCIES.slice(0, 6).map((c) => (
                  <button
                    key={c}
                    type="button"
                    className={`ledger-chip tnum${currency === c ? " is-active" : ""}`}
                    onClick={() => setCurrency(c)}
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
                  onClick={() => setCategory(cat)}
                >
                  {t(`ledgerCat_${cat}`)}
                </button>
              ))}
            </div>
            {error && <div style={{ color: "var(--danger)", fontSize: 12 }}>{error}</div>}
            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <button type="submit" className="btn primary" disabled={submitting}>
                {t("ledgerQuickAdd")}
              </button>
            </div>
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
                    </div>
                  </div>
                  <div className="ledger-entry-amt">
                    <span className="ledger-entry-native tnum">{en.currency} {en.amount.toLocaleString()}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="ledger-panel">
            <h3 className="ledger-panel-title">{t("ledgerBalancesTitle")}</h3>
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
          </div>
        </div>
        </>}
      </div>
    </div>
  );
}
