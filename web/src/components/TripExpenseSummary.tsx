import { useEffect, useRef, useState } from "react";
import { memberValue } from "../ledgerPeople";
import { useApp } from "../ctx";
import { Copy, ExternalLink, Link2, Unlink } from "lucide-react";
import { api, ApiError } from "../api";
import { useGuestRefresh, useGuestStatement } from "../useGuestRefresh";
import type { Bi, ExpenseSummary, Locale } from "../types";
import { Modal } from "../ui";
import { copyTripPassLink } from "./copyTripPassLink";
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
      {settlements.length ? <ul>{settlements.map((item, index) => <li key={index}>
        <span>{item.from_user} → {item.to_user}</span>
        <Amount value={item.amount_cny} />
      </li>)}</ul> : <span>{t(pending ? "expenseNoSettlements" : "ledgerSettled")}</span>}
    </div>
  </section>;
}

export function TripExpensePeople({ summary, label, t }: { summary: ExpenseSummary; label: (key: string) => string; t: Translate }) {
  const people = Object.entries(summary.paid_cny).map(([key, paid]) => ({
    name: label(key), paid_cny: paid, owed_cny: memberValue(summary.owed_cny, key) ?? 0, balance_cny: memberValue(summary.balance_cny, key) ?? 0,
  }));
  const settlements = summary.settlements.map((item) => ({ ...item, from_user: label(item.from_user), to_user: label(item.to_user) }));
  return <ExpenseSummaryCard people={people} total={summary.total_cny} pending={summary.pending_cny} mean={summary.fair_share_cny} settlements={settlements} t={t} />;
}

export function ExpenseShareModal({ tripId, tripName, t, onClose }: { tripName: string; tripId: number; t: Translate; onClose: () => void }) {
  const endpoint = `/api/trips/${tripId}/expense-summary-share`;
  type Status = { share_path?: string; version?: string; preview?: SharedExpenseSummary };
  const { offline } = useApp();
  const { attempt, retry } = useGuestRefresh();
  const [status, setStatus] = useState<Status>();
  const path = status?.share_path;
  const summary = status?.preview;
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const [message, setMessage] = useState("");
  const pending = useRef(false);
  const sequence = useRef(0);

  useEffect(() => {
    if (offline) { setStatus(undefined); setMessage(""); return; }
    if (failure) return;
    let reading = false;
    async function read() {
      if (document.hidden || pending.current || reading) return;
      const id = ++sequence.current;
      reading = true;
      try {
        const next = await api<Status>(endpoint);
        if (id !== sequence.current) return;
        if (next.share_path && !next.version) throw new Error("Missing share version");
        setStatus(next);
        setMessage("");
      } catch {
        if (id === sequence.current) {
          setStatus(undefined);
          setFailure("actionFailed");
        }
      } finally { reading = false; }
    }
    void read();
    const timer = window.setInterval(read, 30_000);
    window.addEventListener("focus", read);
    return () => {
      ++sequence.current;
      window.clearInterval(timer);
      window.removeEventListener("focus", read);
    };
  }, [endpoint, offline, attempt, failure]);

  async function change(method: "POST" | "DELETE") {
    if (!status || pending.current || offline) return;
    pending.current = true;
    ++sequence.current;
    setBusy(true);
    setMessage("");
    try {
      const suffix = method === "DELETE" ? "?version=" + encodeURIComponent(status.version ?? "") : "";
      const result = await api<Status>(endpoint + suffix, method);
      if (method === "POST" && (!result.share_path || !result.version)) throw new Error("Incomplete link");
      setStatus(result);
      if (method === "DELETE") setMessage("reportRevoked");
    } catch (err) {
      setStatus(undefined);
      setFailure(err instanceof ApiError && err.status === 409 ? "reportLinkChanged" : "reportActionFailed");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }
  return <Modal title={t("tripExpenseShareTitle")} closeLabel={t("close")} onClose={() => { if (!pending.current) onClose(); }}>
    <div className="stack trip-summary-share"><p className="small muted">{t("tripExpenseShareHint")}</p>
      {summary && <details className="trip-expense-preview" open>
        <summary>{t("ledgerSharePreview")} · {t("ledgerShareRead")} · {tripName}</summary>
        <ExpenseSummaryCard people={summary.people} total={summary.total_cny} pending={summary.pending_cny} settlements={summary.settlements} t={t} />
      </details>}
      {offline ? <p role="status">{t("searchOffline")}</p> : failure ? <div className="notice warn" role="alert">
        {t(failure)} <button type="button" className="btn sm" onClick={() => { setFailure(""); retry(); }}>{t("entryRefresh")}</button>
      </div> : !status ? <p role="status">{t("loading")}</p> : path ? <>
        <input readOnly onFocus={e => e.currentTarget.select()} value={`${window.location.origin}${path}`} aria-label={t("tripSummaryLink")} />
        <div className="row-gap wrap">
          <button className="btn primary sm" disabled={busy} onClick={async () => setMessage(await copyTripPassLink(`${window.location.origin}${path}`) ? "tripPassCopied" : "reportCopyManually")}><Copy size={14} /> {t("tripPassCopy")}</button>
          <a className="btn sm" href={path} target="_blank" rel="noopener noreferrer"><ExternalLink size={14} /> {t("previewTripPass")}</a>
          <button className="btn sm trip-danger" disabled={busy} onClick={() => void change("DELETE")}><Unlink size={14} /> {t("revokeTripPass")}</button>
        </div></> : <div><button className="btn primary" disabled={busy} onClick={() => void change("POST")}><Link2 size={14} /> {t("tripExpenseCreateLink")}</button></div>}
      {!offline && message && <p role="status" className="small">{t(message)}</p>}
    </div>
  </Modal>;
}

function readSummary(token: string, signal: AbortSignal) {
  return api<SharedExpenseSummary>(`/api/public/trip-expense-summary/${encodeURIComponent(token)}`,
    "GET", undefined, undefined, signal);
}

export function GuestTripExpenseSummary({ token, locale, t }: { token: string; locale: Locale; t: Translate }) {
  const { data, failure, retry } = useGuestStatement(token, readSummary);
  return <main className="trip-expense-guest">
    <div className="trip-expense-guest-brand">Orbit</div>
    {failure ? <p role="alert">{failure === "gone" ? t("tripExpenseLinkUnavailable") : <>
      {t(failure === "offline" ? "searchOffline" : "actionFailed")} <button type="button" className="btn sm" disabled={failure === "offline"} onClick={retry}>{t("entryRefresh")}</button>
    </>}</p> : !data ? <p role="status">{t("loading")}</p> : <>
      <h1>{data.title[locale] || data.title.zh}</h1>
      <p className="muted">{t("tripExpenseShareTitle")}</p>
      <p className="small muted">{t("tripExpenseOriginalSplit")}</p>
      <ExpenseSummaryCard people={data.people} total={data.total_cny} pending={data.pending_cny} settlements={data.settlements} t={t} />
    </>}
  </main>;
}
