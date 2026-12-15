import { useEffect, useState } from "react";
import { Copy, ExternalLink, Link2, Unlink } from "lucide-react";
import { api } from "../api";
import type { Bi, ExpenseSummary, Locale, TripTraveler } from "../types";
import { Modal } from "../ui";
import { copyTripPassLink } from "./GuestTripView";
import "../styles/trip-expense-summary.css";

type Translate = (key: string, vars?: Record<string, string | number>) => string;
export type SharedExpenseSummary = {
  title: Bi; pending_cny?: number; total_cny: number;
  people: { name: string; paid_cny: number; owed_cny: number; balance_cny: number }[];
  settlements: { from_user: string; to_user: string; amount_cny: number }[];
};

function Amount({ value }: { value: number }) {
  return <span className="tnum">¥{value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>;
}

export function ExpenseSummaryCard({ people, total, mean, pending = 0, settlements, t }: {
  people: SharedExpenseSummary["people"]; total: number; mean?: number; pending?: number;
  settlements: SharedExpenseSummary["settlements"]; t: Translate;
}) {
  return <section className="card pad trip-expense-summary">
    <div className="trip-expense-summary-head"><div><h3>{t("tripExpensePeopleTitle")}</h3><p className="small muted">{t("tripExpenseRateHint")}</p></div><div className="trip-expense-totals"><strong><Amount value={total} /></strong>
      {mean !== undefined && <small className="muted">{t("ledgerPerPerson")} <Amount value={mean} /></small>}</div></div>
    {!!pending && <p className="small"><strong>{t("expenseUnallocated")} <Amount value={pending} /></strong> · {t("expenseDeferredHint")}</p>}
    <div className="trip-expense-person-list">
      {people.map((person, index) => <div className="trip-expense-person" key={index}>
        <strong>{person.name}</strong>
        <div><span>{t("tripExpensePaid")}</span><b><Amount value={person.paid_cny} /></b></div>
        <div><span>{t("tripExpenseOwed")}</span><b><Amount value={person.owed_cny} /></b></div>
        <div><span>{t("tripExpenseNet")}</span><b className={person.balance_cny < 0 ? "trip-expense-negative" : ""}>{person.balance_cny > 0 ? "+" : person.balance_cny < 0 ? "−" : ""}<Amount value={Math.abs(person.balance_cny)} /></b></div>
      </div>)}
    </div>
    <div className="trip-expense-settle"><strong>{t("ledgerSettle")}</strong>
      {settlements.length ? settlements.map((item, index) => <div key={index}>{item.from_user} → {item.to_user}　<Amount value={item.amount_cny} /></div>) : <span>{t(pending ? "expenseNoSettlements" : "ledgerSettled")}</span>}
    </div>
  </section>;
}

export function TripExpensePeople({ summary, roster, t }: { summary: ExpenseSummary; roster: TripTraveler[]; t: Translate }) {
  const names = new Map(roster.map((person) => [person.username, person.display_name]));
  const people = Object.entries(summary.paid_cny).map(([key, paid]) => ({
    name: names.get(key) || key, paid_cny: paid, owed_cny: summary.owed_cny?.[key] ?? 0, balance_cny: summary.balance_cny?.[key] ?? 0,
  }));
  const settlements = summary.settlements.map((item) => ({ ...item, from_user: names.get(item.from_user) || item.from_user, to_user: names.get(item.to_user) || item.to_user }));
  return <ExpenseSummaryCard people={people} total={summary.total_cny} pending={summary.pending_cny} mean={summary.fair_share_cny} settlements={settlements} t={t} />;
}

export function ExpenseShareModal({ tripId, tripName, t, onClose }: { tripName: string; tripId: number; t: Translate; onClose: () => void }) {
  const endpoint = `/api/trips/${tripId}/expense-summary-share`;
  const [summary, setSummary] = useState<SharedExpenseSummary>();
  const [path, setPath] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    let current = true;
    api<{ share_path: string; preview: SharedExpenseSummary }>(endpoint).then((data) => {
      if (current) { setPath(data.share_path); setSummary(data.preview); }
    }).catch(() => { if (current) setMessage(t("actionFailed")); });
    return () => { current = false; };
  }, [endpoint, t]);
  async function change(method: "POST" | "DELETE") {
    setBusy(true); setMessage("");
    try { const result = await api<{ share_path?: string }>(endpoint, method); setPath(result.share_path ?? ""); }
    catch { setMessage(t("actionFailed")); }
    finally { setBusy(false); }
  }
  return <Modal title={t("tripExpenseShareTitle")} closeLabel={t("close")} onClose={onClose}>
    <div className="stack"><p className="small muted">{t("tripExpenseShareHint")}</p>
      {summary && <details className="trip-expense-preview" open>
        <summary>{t("ledgerSharePreview")} · {t("ledgerShareRead")} · {tripName}</summary>
        <ExpenseSummaryCard people={summary.people} total={summary.total_cny} pending={summary.pending_cny} settlements={summary.settlements} t={t} />
      </details>}
      {path === null && !message && <p role="status">{t("loading")}</p>}
      {path !== null && (path ? <>
        <input readOnly value={`${window.location.origin}${path}`} aria-label={t("tripShareUrl")} />
        <div className="row-gap wrap">
          <button className="btn primary sm" disabled={busy} onClick={async () => setMessage(t(await copyTripPassLink(`${window.location.origin}${path}`) ? "tripPassCopied" : "actionFailed"))}><Copy size={14} /> {t("tripPassCopy")}</button>
          <a className="btn sm" href={path} target="_blank" rel="noopener noreferrer"><ExternalLink size={14} /> {t("previewTripPass")}</a>
          <button className="btn sm trip-danger" disabled={busy} onClick={() => void change("DELETE")}><Unlink size={14} /> {t("revokeTripPass")}</button>
        </div></> : <div><button className="btn primary" disabled={busy} onClick={() => void change("POST")}><Link2 size={14} /> {t("tripExpenseCreateLink")}</button></div>)}
      {message && <p role="status" className="small">{message}</p>}
    </div>
  </Modal>;
}

export function GuestTripExpenseSummary({ token, locale, t }: { token: string; locale: Locale; t: Translate }) {
  const [data, setData] = useState<SharedExpenseSummary | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => { let active = true; api<SharedExpenseSummary>(`/api/public/trip-expense-summary/${encodeURIComponent(token)}`).then((value) => { if (active) setData(value); }).catch(() => { if (active) setFailed(true); }); return () => { active = false; }; }, [token]);
  return <main className="trip-expense-guest">
    <div className="trip-expense-guest-brand">Orbit</div>
    {failed ? <p role="alert">{t("tripExpenseLinkUnavailable")}</p> : !data ? <p role="status">{t("loading")}</p> : <>
      <h1>{data.title[locale] || data.title.zh}</h1>
      <p className="muted">{t("tripExpenseShareTitle")}</p>
      <p className="small muted">{t("tripExpenseOriginalSplit")}</p>
      <ExpenseSummaryCard people={data.people} total={data.total_cny} pending={data.pending_cny} settlements={data.settlements} t={t} />
    </>}
  </main>;
}
