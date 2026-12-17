import { useRef, useState, type FormEvent } from "react";
import { useApp } from "../ctx";
import { CreationError } from "../creation";
import { currentOfflineEpoch } from "../offlineVault";
import type { VaultItem } from "../types";
import { Modal, Select } from "../ui";
import "../styles/vault-review.css";

export type BillingCycle = NonNullable<VaultItem["billing_cycle"]>;
export const VAULT_CURRENCIES = ["CNY", "USD", "JPY", "EUR", "GBP", "HKD", "SGD"];
export const VAULT_CYCLES = ["once", "monthly", "quarterly", "yearly"] as const;
export const cycleDays = { once: 0, monthly: 30, quarterly: 90, yearly: 365 };

export type ParsedVault = {
  title_zh: string; title_en: string; kind: VaultItem["kind"]; expiry_date: string;
  amount: number; currency: string; billing_cycle: BillingCycle | ""; price_uncertain?: boolean;
};
type Fields = {
  title: string; kind: VaultItem["kind"]; expiry: string; note: string;
  amount: string; currency: string; cycle: BillingCycle | "";
};
type Review = {
  key: string; source: string; parsed: ParsedVault; complete: () => void;
};

// Keep the source and corrections together while the user checks the original.
// They never replace the ordinary manual form, or survive a session change.
export function useVaultReview() {
  const { locale, drafts, t, offline, reload, openRecord, toast } = useApp();
  const [review, setReview] = useState<Review>();
  const last = useRef<Review>();
  const [fields, setFields] = useState<Fields>();
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const pending = useRef(false);

  function start(next: Review) {
    if (last.current?.key !== next.key || last.current?.source !== next.source) {
      const item = next.parsed;
      setFields({
        title: locale === "en" ? item.title_en : item.title_zh, kind: item.kind, expiry: item.expiry_date,
        cycle: item.billing_cycle, amount: item.amount > 0 ? item.amount.toFixed(2) : "",
        currency: item.currency || "", note: "",
      });
    }
    setError("");
    setReview(next);
    last.current = next;
  }
  function reset() {
    last.current = undefined;
    setReview(undefined);
    setFields(undefined);
  }
  function back() {
    if (!pending.current) setReview(undefined);
  }
  if (!review || !fields) return { start, reset, dialog: null };

  const { title, kind, expiry, note, currency, cycle, amount } = fields;
  const validAmount = Number.isFinite(Number(amount)) && Number(amount) >= 0 && Number(amount) <= 10000000
    && Math.abs(Number(amount) * 100 - Math.round(Number(amount) * 100)) < 1e-6;
  const needsCurrency = !!amount && !currency;
  const valid = !!title.trim() && !!expiry && !!cycle && validAmount && !needsCurrency && !offline;
  const change = (patch: Partial<Fields>) => {
    if (!pending.current) {
      setError("");
      setFields({ ...fields, ...patch });
    }
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!valid || !cycle || pending.current) return;
    const epoch = currentOfflineEpoch();
    pending.current = true;
    setSaving(true);
    setError("");
    try {
      const saved = await drafts.creations.submit("/api/life/vault", {
        title: title.trim(), kind, expiry_date: expiry, note: note.trim(), billing_cycle: cycle,
        cadence_days: cycleDays[cycle], amount: Number(amount), currency: currency || "CNY",
      });
      if (epoch !== currentOfflineEpoch()) return;
      await reload();
      if (epoch !== currentOfflineEpoch()) return;
      reset();
      review.complete();
      openRecord({ cabin: "life", kind: "vault", id: saved.id });
      toast(t("vaultAdded"), { dismissOnAction: true });
    } catch (e) {
      if (epoch === currentOfflineEpoch()) setError(t(e instanceof CreationError ? e.key : "vaultSaveFailed"));
    } finally {
      pending.current = false;
      setSaving(false);
    }
  };

  const dateLabel = t(kind === "subscription" ? "vaultNextCharge" : kind === "routine" ? "vaultNextDate" : "vaultExpiryDate");
  const dialog = <Modal key="vault-review" title={t("vaultReview")} closeLabel={t("close")} onClose={back}>
    <form className="stack quick-vault-review" onSubmit={submit}>
      <details className="vault-source">
        <summary>{t("quickReceiptSource")}</summary>
        <p>{review.source}</p>
      </details>
      <fieldset className="stack" disabled={saving}>
        <label className="field">
          <span>{t("vaultReviewTitle")}</span>
          <input type="text" value={title} maxLength={100} required onChange={e => change({ title: e.target.value })} />
        </label>
        <div className="vault-pair">
          <div className="field">
            <span>{t("vaultReviewKind")}</span>
            <Select ariaLabel={t("vaultReviewKind")} value={kind} disabled={saving}
              onChange={v => change({ kind: v as VaultItem["kind"], cycle: v === "subscription" ? "" : "once" })}
              options={[
                { value: "document", label: t("vaultKindDoc") },
                { value: "subscription", label: t("vaultKindSub") },
                { value: "routine", label: t("vaultKindRoutine") },
              ]} />
          </div>
          <label className="field">
            <span>{dateLabel}</span>
            <input type="date" value={expiry} min="0001-01-01" max="9999-12-31" required
              onChange={e => change({ expiry: e.target.value })} />
          </label>
        </div>
        {!expiry && <small className="vault-review-hint">{t("vaultNeedDate")}</small>}
        {kind !== "document" && <div className="field">
          <span>{t("vaultCycleLabel")}</span>
          <Select value={cycle} ariaLabel={t("vaultCycleLabel")} disabled={saving}
            onChange={v => change({ cycle: v as BillingCycle })}
            options={[...(!cycle ? [{ value: "", label: t("vaultChooseCycle") }] : []),
              ...VAULT_CYCLES.map(value => ({ value, label: t(`vaultCycle_${value}`) }))]} />
        </div>}
        {(kind === "subscription" || !!amount || review.parsed.price_uncertain) && <>
          <div className="vault-pair">
            <label className="field">
              <span>{t("vaultAmountPh")}</span>
              <input type="number" inputMode="decimal" step="0.01" min="0" max="10000000" value={amount}
                onChange={e => change({ amount: e.target.value })} />
            </label>
            <div className="field">
              <span>{t("expenseCurrency")}</span>
              <Select ariaLabel={t("expenseCurrency")} value={currency} onChange={v => change({ currency: v })}
                disabled={saving} options={[...(!currency ? [{ value: "", label: t("vaultChooseCurrency") }] : []),
                  ...VAULT_CURRENCIES.map(value => ({ value, label: value }))]} />
            </div>
          </div>
          {(needsCurrency || (!amount && review.parsed.price_uncertain)) && <small className="vault-review-hint">
            {t(needsCurrency ? "vaultChooseCurrency" : "vaultNeedPrice")}
          </small>}
        </>}
        <label className="field">
          <span>{t("vaultReviewNote")}</span>
          <input value={note} onChange={e => change({ note: e.target.value })} maxLength={160} placeholder={t("vaultNotePh")} />
        </label>
      </fieldset>
      {(offline || error) && <p role="alert" className="notice warn small">{offline ? t("offlineBadge") : error}</p>}
      <div className="vault-review-actions">
        <button type="button" className="btn ghost" disabled={saving} onClick={back}>{t("quickReceiptBack")}</button>
        <button type="submit" className="btn primary" aria-busy={saving} disabled={!valid || saving}>
          {t(saving ? "quickReceiptSaving" : "vaultAddBtn")}
        </button>
      </div>
    </form>
  </Modal>;
  return { start, reset, dialog };
}
