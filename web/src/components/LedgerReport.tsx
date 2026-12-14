import { useEffect, useRef, useState } from "react";
import { Copy, FileText, Printer, Share2 } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp, type Ctx } from "../ctx";
import { makeT } from "../i18n/dictionary";
import type { Bi, LedgerBook, Locale } from "../types";
import { Modal, Select } from "../ui";
import { copyTripPassLink } from "./GuestTripView";
import "../styles/ledger-report.css";

type Amounts = {
  paid: number; owed: number; refunded: number; refund_share: number;
  settled_out: number; settled_in: number; net: number;
};
type Statement = {
  name: Bi; kind: string; base_currency: string; scope: "summary" | "member"; member_name: string | null;
  generated_at: number; start_date: string; end_date: string; entry_count: number;
  totals: Amounts; people: (Amounts & { name: string })[];
  by_category: Record<string, number>; by_currency: Record<string, Amounts>;
  settlements: { from_name: string; to_name: string; amount_base: number }[];
  entries: {
    spent_date: string; title: Bi; entry_type: "expense" | "refund" | "settlement"; category: string;
    currency: string; amount: number; amount_base: number; fx_rate_to_base: number; payer_name: string;
    shares: { name: string; amount: number; amount_base: number }[];
  }[];
};
type Preview = { report: Statement; preview_token: string; can_share: boolean; shared_at: number | null };
type T = Ctx["t"];

const timestamp = (seconds: number, locale: Locale) => new Date(seconds * 1000)
  .toLocaleString(locale === "zh" ? "zh-CN" : "en-US", { dateStyle: "medium", timeStyle: "short" });
const money = (n: number) => n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function Totals({ row, debt, t }: { row: Amounts; debt: boolean; t: T }) {
  const fields: [keyof Amounts, string][] = [
    ["paid", debt ? "reportLent" : "tripExpensePaid"], ["owed", debt ? "reportBorrowed" : "tripExpenseOwed"],
    ["refunded", "reportRefunded"], ["refund_share", "entryRefundSplit"],
    ["settled_out", debt ? "reportRepaid" : "reportOut"], ["settled_in", debt ? "reportRecovered" : "reportIn"],
  ];
  return <dl className="statement-totals">{fields.map(([key, label]) =>
    (row[key] || key === "paid" || key === "owed") ? <div key={key}>
      <dt>{t(label)}</dt><dd>{money(row[key])}</dd>
    </div> : null)}</dl>;
}

function StatementBody({ report: r, locale, t }: { report: Statement; locale: Locale; t: T }) {
  const debt = r.kind === "debt";
  const personal = r.scope === "member";
  const base = r.base_currency;
  const outstanding = r.settlements.reduce((sum, item) => sum + Math.round(item.amount_base * 100), 0) / 100;
  const balance = (value: number) => value === 0 ? t("ledgerAllSettled")
    : t(value > 0 ? "reportCollect" : "reportPay") + " " + money(Math.abs(value));
  return <article className="statement tnum">
    <header>
      <small>{r.name[locale]} · {t("ledgerShareRead")}</small>
      <h2>{personal ? t("reportFor", { name: r.member_name || "" }) : t("reportAll")}</h2>
      <small>{r.start_date && (r.start_date === r.end_date ? r.start_date : r.start_date + " – " + r.end_date) + " · "}
        {t("reportCount", { n: r.entry_count })}</small>
      <div className="statement-hero">
        <span>{t(debt ? "reportOutstanding" : "reportSpend")} · {base}</span>
        <strong>{money(debt ? outstanding : r.totals.owed - r.totals.refund_share)}</strong>
        {personal && !debt && <b>{balance(r.totals.net)}</b>}
      </div>
      {personal || debt ? <Totals row={r.totals} t={t} debt={debt} /> : <dl className="statement-totals">
        <div><dt>{t("tripExpensePaid")}</dt><dd>{money(r.totals.paid)}</dd></div>
        {!!r.totals.refunded && <div><dt>{t("reportRefunded")}</dt><dd>{money(r.totals.refunded)}</dd></div>}
        {!!r.totals.settled_out && <div><dt>{t("ledgerSettlementTag")}</dt><dd>{money(r.totals.settled_out)}</dd></div>}
        <div><dt>{t("reportPending")}</dt><dd>{money(outstanding)}</dd></div>
      </dl>}
    </header>
    <section>
      <h3>{t(debt ? "reportOutstanding" : "reportTransfers")} · {base}</h3>
      {!r.settlements.length && <p>{t("ledgerAllSettled")}</p>}
      {r.settlements.map((s, i) => <div className="statement-line" key={i}>
        <span>{s.from_name} → {s.to_name}</span><b>{money(s.amount_base)}</b>
      </div>)}
    </section>
    {!personal && <section>
      <h3>{t("reportPeople")} · {base}</h3>
      {r.people.map(p => <div className="statement-person" key={p.name}>
        <div className="statement-line"><strong>{p.name}</strong>{!debt && <b>{balance(p.net)}</b>}</div>
        <Totals row={p} t={t} debt={debt} />
      </div>)}
    </section>}
    {!debt && !!Object.keys(r.by_category).length && <section>
      <h3>{t("reportCategories")} · {base}</h3>
      {Object.entries(r.by_category).sort((a, b) => b[1] - a[1]).map(([key, value]) =>
        <div className="statement-line" key={key}><span>{t(`ledgerCat_${key}`)}</span><strong>{money(value)}</strong></div>)}
    </section>}
    {Object.keys(r.by_currency).some(cur => cur !== base) && <section>
      <h3>{t("ledgerNativeTotals")}</h3>
      {Object.entries(r.by_currency).map(([cur, values]) => <div className="statement-person" key={cur}>
        <b>{cur}</b><Totals row={values} t={t} debt={debt} />
      </div>)}
    </section>}
    <section>
      <h3>{t("ledgerEntriesTitle")}</h3>
      {personal && !debt && <p>{t("reportIndividualHint")}</p>}
      {r.entries.map((item, i) => {
        const transfer = item.entry_type === "settlement";
        const refund = item.entry_type === "refund";
        const portion = personal && item.payer_name !== r.member_name && !transfer && !debt;
        const type = transfer ? (debt ? "reportRepaid" : "ledgerSettlementTag")
          : refund ? "entryRefund" : debt ? "reportLent" : `ledgerCat_${item.category}`;
        const original = item.currency !== base;
        return <div key={i} className="statement-item">
          <small>{item.spent_date} · {t(type)} · {t(refund ? "entryRefundTo" : "ledgerPayer")} {item.payer_name}</small>
          <div className="statement-line">
            <strong>{item.title[locale]}</strong>
            <b>{portion && t(refund ? "entryRefundSplit" : "tripExpenseOwed") + " "}{refund && "−"}{item.currency} {money(item.amount)}</b>
          </div>
          {original && <small>{base} {money(item.amount_base)} · {t("ledgerFxRate")} {item.fx_rate_to_base}</small>}
          {!portion && item.shares.map(s => <div className="statement-line" key={s.name}>
            <span>{t(transfer ? "entryRecipient" : debt ? "reportBorrowed" : refund ? "entryRefundSplit" : "tripExpenseOwed")} · {s.name}</span>
            <span>{item.currency} {money(s.amount)}{original && " / " + base + " " + money(s.amount_base)}</span>
          </div>)}
        </div>;
      })}
    </section>
    <footer>Orbit · {t("reportGenerated")} {timestamp(r.generated_at, locale)}</footer>
  </article>;
}

export function LedgerReportButton({ book }: { book: LedgerBook }) {
  const { t } = useApp();
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="btn sm ledger-report-button" onClick={() => setOpen(true)}>
      <FileText size={14} /> {t("reportTitle")}
    </button>
    {open && <ReportDialog book={book} close={() => setOpen(false)} />}
  </>;
}

function ReportDialog({ book, close }: { book: LedgerBook; close: () => void }) {
  const { t, locale } = useApp();
  const [member, setMember] = useState("");
  const names = useRef<Record<string, string>>({});
  const [draftNames, setDraftNames] = useState<Record<string, string>>();
  const [nameError, setNameError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<Preview>();
  const [failure, setFailure] = useState("");
  const [notice, setNotice] = useState("");
  const [link, setLink] = useState("");
  const [refresh, setRefresh] = useState(0);
  const path = "/api/ledgers/" + book.id + "/report";
  const query = "?member_key=" + encodeURIComponent(member);

  function load(scope: string) {
    setMember(scope);
    setDraftNames(undefined);
    setNameError(false);
    setLink("");
    setPreview(undefined);
    setFailure("");
    setNotice("");
    setRefresh(n => n + 1);
  }
  useEffect(() => {
    let active = true;
    api<Preview>(path + "/preview", "POST", { member_key: member, public_names: names.current })
      .then(data => { if (active) setPreview(data); })
      .catch(() => { if (active) setFailure("actionFailed"); });
    return () => { active = false; };
  }, [path, member, refresh]);

  async function previewNames() {
    if (!draftNames || busy) return;
    setBusy(true);
    setNameError(false);
    try {
      const data = await api<Preview>(path + "/preview", "POST", { member_key: member, public_names: draftNames });
      setPreview(data);
      names.current = draftNames;
      setDraftNames(undefined);
      setNotice("");
      setFailure("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) setNameError(true);
      else setFailure("actionFailed");
    } finally {
      setBusy(false);
    }
  }

  async function updateLink(revoke: boolean) {
    if (!preview?.can_share || busy) return;
    setBusy(true);
    setFailure("");
    setNotice("");
    try {
      if (revoke) {
        await api(path + "/share" + query, "DELETE");
        setLink("");
        setPreview({ ...preview, shared_at: null });
        setNotice("reportRevoked");
      } else {
        const result = await api<{ token: string; shared_at: number }>(path + "/share", "POST", {
          member_key: member, public_names: names.current, preview_token: preview.preview_token,
        });
        setPreview({ ...preview, shared_at: result.shared_at, report: { ...preview.report, generated_at: result.shared_at } });
        setLink(location.origin + location.pathname + "#ledger_report=" + encodeURIComponent(result.token));
      }
    } catch (err) {
      setFailure(err instanceof ApiError && err.status === 409 ? "reportChanged" : "reportActionFailed");
    } finally {
      setBusy(false);
    }
  }

  return <Modal title={t("reportTitle")} closeLabel={t("close")} onClose={() => { if (!busy) close(); }}>
    <div className="stack report-dialog">
      <div className="field">{t("reportScope")}
        <Select ariaLabel={t("reportScope")} value={member} onChange={load} disabled={busy}
          options={[{ value: "", label: t("reportAll") }, ...book.participants.map(p => ({
            value: p.member_key, label: t("reportFor", { name: p.display_name }),
          }))]} />
      </div>
      {!preview && !failure && <p role="status">{t("loading")}</p>}
      {preview?.can_share && <div className="report-controls">
        {!link && (draftNames ? <form className="stack" onSubmit={event => { event.preventDefault(); void previewNames(); }}>
          <p>{t("reportNameHint")}</p>
          {book.participants.map(p => <label key={p.member_key} className="field">{p.display_name}
            <input maxLength={32} value={draftNames[p.member_key] ?? ""} disabled={busy} placeholder={t("reportNameDefault")}
              onChange={event => setDraftNames({ ...draftNames, [p.member_key]: event.target.value.trimStart() })} />
          </label>)}
          {nameError && <span role="alert">{t("reportNameError")}</span>}
          <div className="row-gap wrap">
            <button type="submit" className="btn sm primary" disabled={busy}>{t("reportApply")}</button>
            <button type="button" className="btn sm" disabled={busy} onClick={() => setDraftNames(undefined)}>{t("cancel")}</button>
          </div>
        </form> : <button type="button" className="btn sm ghost" disabled={busy} onClick={() => {
          setNameError(false);
          setDraftNames(names.current);
        }}>{t("reportNames")}</button>)}
        <p>{t(member ? "reportPersonalPrivacy" : "reportGroupPrivacy")} {t("reportPrivacy")}</p>
        {!!preview.shared_at && <p>{t("reportActive")} {timestamp(preview.shared_at, locale)}{!link && " · " + t("reportReplaceHint")}</p>}
        {link && <input aria-label={t("reportUrl")} value={link} readOnly onFocus={e => e.currentTarget.select()} />}
        <div className="row-gap wrap">
          {link ? <>
            <button type="button" className="btn primary sm" onClick={async () =>
              setNotice(await copyTripPassLink(link) ? "reportCopied" : "reportCopyManually")}><Copy size={14} /> {t("reportCopy")}</button>
            {typeof navigator.share === "function" && <button type="button" className="btn sm" onClick={async () => {
              try { await navigator.share({ title: preview.report.name[locale], url: link }); }
              catch (err) { if (!(err instanceof Error && err.name === "AbortError")) setNotice("reportCopyManually"); }
            }}><Share2 size={14} /> {t("reportShare")}</button>}
            <a className="btn sm" href={link} target="_blank" rel="noreferrer">{t("reportOpen")}</a>
          </> : <button type="button" className="btn primary sm" disabled={busy || !!failure || !!draftNames} onClick={() => void updateLink(false)}>
            {t(preview.shared_at ? "reportReplace" : "reportCreate")}</button>}
          {!!preview.shared_at && <button type="button" className="btn sm" disabled={busy} onClick={() => void updateLink(true)}>{t("reportRevoke")}</button>}
        </div>
        {notice && <span role="status">{t(notice)}</span>}
      </div>}
      {failure && <div className="notice warn" role="alert">{t(failure)}
        <button type="button" className="btn sm" onClick={() => load(member)}>{t("entryRefresh")}</button>
      </div>}
      {preview && <StatementBody report={preview.report} locale={locale} t={t} />}
    </div>
  </Modal>;
}

export function GuestLedgerReport({ token }: { token: string }) {
  const [locale, setLocale] = useState<Locale>(() => navigator.language.startsWith("zh") ? "zh" : "en");
  const [report, setReport] = useState<Statement>();
  const [failure, setFailure] = useState("");
  const [attempt, setAttempt] = useState(0);
  const t = makeT(locale);
  useEffect(() => {
    let active = true;
    const retry = (event: PageTransitionEvent) => { if (event.persisted) setAttempt(n => n + 1); };
    window.addEventListener("pageshow", retry);
    setReport(undefined);
    setFailure("");
    api<{ report: Statement }>("/api/public/ledger-report", "POST", { token })
      .then(data => { if (active) setReport(data.report); })
      .catch(err => { if (active) setFailure(err instanceof ApiError && [404, 422].includes(err.status) ? "reportGone" : "actionFailed"); });
    return () => { active = false; window.removeEventListener("pageshow", retry); };
  }, [token, attempt]);
  return <main className="guest-statement" lang={locale}>
    <div className="row-gap wrap">
      <strong>Orbit</strong>
      <button type="button" className="btn sm" onClick={() => setLocale(locale === "zh" ? "en" : "zh")}>{locale === "zh" ? "English" : "中文"}</button>
      {report && <button type="button" className="btn sm" onClick={() => window.print()}><Printer size={14} /> {t("tripPassPrint")}</button>}
    </div>
    {report && <StatementBody report={report} t={t} locale={locale} />}
    {!report && !failure && <p role="status">{t("loading")}</p>}
    {failure && <p role="alert">{t(failure)} {failure === "actionFailed" && <button type="button" className="btn" onClick={() => setAttempt(n => n + 1)}>{t("entryRefresh")}</button>}</p>}
  </main>;
}
