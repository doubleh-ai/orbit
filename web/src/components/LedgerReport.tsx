import { ledgerPeople, memberValue } from "../ledgerPeople";
import { useEffect, useRef, useState } from "react";
import { Copy, Download, FileText, Printer, Share2, UserRound } from "lucide-react";
import { api, ApiError } from "../api";
import { useGuestStatement } from "../useGuestRefresh";
import { useApp, type Ctx } from "../ctx";
import { makeT } from "../i18n/dictionary";
import type { Bi, LedgerBook, Locale } from "../types";
import { Modal, Select } from "../ui";
import { copyTripPassLink } from "./copyTripPassLink";
import "../styles/ledger-report.css";

type Amounts = {
  pending?: number; paid: number; owed: number; refunded: number; refund_share: number;
  settled_out: number; settled_in: number; net: number;
};
type StatementEntry = {
  spent_date: string; title: Bi; entry_type: "expense" | "refund" | "settlement"; category: string;
  currency: string; amount: number; amount_base: number; fx_rate_to_base: number; payer_name: string;
  allocation_pending?: boolean;
  split_method?: "equal" | "shares" | "exact" | "reimburse" | null;
  shares: { name: string; amount: number; amount_base: number; weight?: number }[];
};
type Statement = {
  name: Bi; kind: string; base_currency: string; scope: "summary" | "member"; member_name: string | null;
  generated_at: number; start_date: string; end_date: string; entry_count: number;
  totals: Amounts; people: (Amounts & { name: string })[];
  by_category: Record<string, number>; by_currency: Record<string, Amounts>;
  settlements_partial?: boolean;
  settlements: { from_name: string; to_name: string; amount_base: number }[];
  entries: StatementEntry[];
};
type PurchaseContext = {
  index: number; amount: number; amount_base: number; count: number;
  own_weight?: number; total_weight?: number;
};
type ReportLink = { member_key: string; version: string; shared_at: number };
type Preview = { report: Statement; shares?: ReportLink[]; preview_token: string; can_share: boolean; shared_at: number | null; purchase_context?: PurchaseContext[] };
type T = Ctx["t"];

const timestamp = (seconds: number, locale: Locale) => new Date(seconds * 1000)
  .toLocaleString(locale === "zh" ? "zh-CN" : "en-US", { dateStyle: "medium", timeStyle: "short" });
const money = (n: number) => n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const cents = (n: number) => Math.round(n * 100);

function Chart({ values }: { values: { label: string; value: number }[] }) {
  const min = values.reduce((limit, row) => Math.min(limit, row.value), 0);
  const max = values.reduce((limit, row) => Math.max(limit, row.value), 0);
  const range = max - min || 1;
  return <div className="statement-chart">{values.map(({ label, value }) => {
    const start = (Math.min(0, value) - min) / range;
    const width = Math.abs(value) / range;
    return <div className="statement-chart-row" key={label}>
      <div className="statement-line"><span>{label}</span><strong>{money(value)}</strong></div>
      <div className="statement-track" aria-hidden="true" data-chart-start={start} data-chart-width={width} data-negative={value < 0}>
        <i style={{ insetInlineStart: `${start * 100}%`, width: `${width * 100}%` }} />
      </div>
    </div>;
  })}</div>;
}

function Entry({ item, report: r, t, locale }: { item: StatementEntry; report: Statement; t: T; locale: Locale }) {
  const transfer = item.entry_type === "settlement";
  const refund = item.entry_type === "refund";
  const debt = r.kind === "debt";
  const portion = r.scope === "member" && item.payer_name !== r.member_name && !transfer && !debt;
  const type = transfer ? (debt ? "reportRepaid" : "ledgerSettlementTag")
    : refund ? "entryRefund" : debt ? "reportLent" : item.split_method === "reimburse" ? "reportAdvance" : "reportExpense";
  const original = item.currency !== r.base_currency;
  return <div className="statement-item">
    <small>{t(type)}{!transfer && !debt && ` · ${t(`ledgerCat_${item.category}`)}`} · {t(refund ? "entryRefundTo" : transfer ? "reportSender" : "ledgerPayer")} {item.payer_name}</small>
    <div className="statement-line">
      <strong>{item.title[locale]}</strong>
      <b>{portion && t(refund ? "entryRefundSplit" : "reportOwnShare") + " "}{refund && "−"}{item.currency} {money(item.amount)}</b>
    </div>
    {original && <small>{r.base_currency} {money(item.amount_base)} · {t("ledgerFxRate")} {item.fx_rate_to_base}</small>}
    {!transfer && !debt && <small className="statement-split">
      {item.allocation_pending ? t("expenseUnallocated") : refund ? t("reportRefundMethod") : item.split_method ? `${t("ledgerSplitMode")} · ${t(`ledgerSplit_${item.split_method}`)}` : t("reportRecordedSplit")}
    </small>}
    {!portion && !!item.shares.length && item.shares.map(s => <div className="statement-line" key={s.name}>
      <span>{t(transfer ? "entryRecipient" : debt ? "reportBorrowed" : refund ? "entryRefundSplit" : r.scope === "member" ? "reportOwnShare" : "tripExpenseOwed")} · {s.name}
        {s.weight !== undefined && ` · ${t("reportWeight", { n: s.weight })}`}</span>
      <span>{item.currency} {money(s.amount)}{original && ` / ${r.base_currency} ${money(s.amount_base)}`}</span>
    </div>)}
  </div>;
}

function Totals({ row, debt, t }: { row: Amounts; debt: boolean; t: T }) {
  const fields: [keyof Amounts, string][] = [
    ["paid", debt ? "reportLent" : "tripExpensePaid"], ["owed", debt ? "reportBorrowed" : "tripExpenseOwed"],
    ["pending", "expenseUnallocated"], ["refunded", "reportRefunded"], ["refund_share", "entryRefundSplit"],
    ["settled_out", debt ? "reportRepaid" : "reportOut"], ["settled_in", debt ? "reportRecovered" : "reportIn"],
  ];
  return <dl className="statement-totals">{fields.map(([key, label]) =>
    (row[key] || key === "paid" || key === "owed") ? <div key={key}>
      <dt>{t(label)}</dt><dd>{money(row[key] ?? 0)}</dd>
    </div> : null)}</dl>;
}

function StatementBody({ report: r, locale, t }: { report: Statement; locale: Locale; t: T }) {
  const debt = r.kind === "debt";
  const personal = r.scope === "member";
  const base = r.base_currency;
  const outstanding = r.settlements.reduce((sum, item) => sum + cents(item.amount_base), 0) / 100;
  const totals = r.totals;
  const pending = totals.pending ?? 0;
  const settledLabel = t(pending ? "expenseNoSettlements" : "ledgerAllSettled");
  const title = personal ? t("reportFor", { name: r.member_name || "" }) : t("reportAll");
  // An empty selection is not evidence of a settlement. Keep its identity and
  // timestamp visible in print and export without publishing a row of zeroes.
  if (!r.entry_count && !r.settlements.length && !Object.values(totals).some(Boolean)) {
    return <article className="statement statement-empty tnum">
      <header>
        <small>{r.name[locale]} · {t("ledgerShareRead")}</small>
        <h2>{title}</h2>
        <p>{t(personal ? "reportMemberEmpty" : "reportEmpty")}</p>
      </header>
      <footer>Orbit · {t("reportGenerated")} {timestamp(r.generated_at, locale)}</footer>
    </article>;
  }
  const cost = (cents(totals.owed) - cents(totals.refund_share) + (personal ? 0 : cents(pending))) / 100;
  const days = new Map<string, { rows: StatementEntry[]; net: number }>();
  for (const item of r.entries) {
    const day = days.get(item.spent_date) ?? { rows: [], net: 0 };
    day.rows.push(item);
    if (debt) {
      const sent = item.payer_name === r.member_name;
      day.net += cents(item.amount_base) * (personal ? (sent ? 1 : -1) : (item.entry_type === "settlement" ? -1 : 1));
    } else if (item.entry_type !== "settlement") {
      const allocated = item.shares.reduce((sum, share) => sum + cents(share.amount_base), 0);
      day.net += item.entry_type === "refund" ? -allocated
        : !personal && item.allocation_pending ? cents(item.amount_base) : allocated;
    }
    days.set(item.spent_date, day);
  }
  const dated = [...days].sort(([a], [b]) => b.localeCompare(a));
  const balance = (value: number) => value === 0 ? settledLabel
    : t(value > 0 ? "reportCollect" : "reportPay") + " " + money(Math.abs(value));
  return <article className="statement tnum">
    <header>
      <small>{r.name[locale]} · {t("ledgerShareRead")}</small>
      <h2>{title}</h2>
      <small>{r.start_date && (r.start_date === r.end_date ? r.start_date : r.start_date + " – " + r.end_date) + " · "}
        {t("reportCount", { n: r.entry_count })}</small>
      <div className="statement-hero">
        <span>{t(debt ? "reportOutstanding" : "reportSpend")} · {base}</span>
        <strong>{money(debt ? outstanding : cost)}</strong>
        {personal && !debt && <b>{balance(r.totals.net)}</b>}
      </div>
      {personal || debt ? <Totals row={totals} t={t} debt={debt} /> : <dl className="statement-totals">
        <div><dt>{t("tripExpensePaid")}</dt><dd>{money(totals.paid)}</dd></div>
        {!!pending && <div><dt>{t("expenseUnallocated")}</dt><dd>{money(pending)}</dd></div>}
        {!!totals.refunded && <div><dt>{t("reportRefunded")}</dt><dd>{money(totals.refunded)}</dd></div>}
        {!!totals.settled_out && <div><dt>{t("ledgerSettlementTag")}</dt><dd>{money(totals.settled_out)}</dd></div>}
        <div><dt>{t("reportPending")}</dt><dd>{money(outstanding)}</dd></div>
      </dl>}
    </header>
    <section className="statement-reconciliation">
      <h3>{t("reportReconciliation")} · {base}</h3>
      {!debt && <p>{t(!personal && pending ? "expenseBookCost" : "reportCostFormula", { pending: money(pending), owed: money(totals.owed), refund: money(totals.refund_share), net: money(cost) })}</p>}
      {personal && <p>{t(debt ? "reportDebtFormula" : pending ? "expensePersonBalance" : "reportBalanceFormula", {
        pending: money(pending),
        paid: money(totals.paid), refunded: money(totals.refunded), cost: money(debt ? totals.owed : cost),
        sent: money(totals.settled_out), received: money(totals.settled_in), net: money(totals.net),
      })}</p>}
      {!personal && debt && <p>{t("reportPrincipalFormula", { paid: money(totals.paid), received: money(totals.settled_in), net: money(outstanding) })}</p>}
    </section>
    <section>
      <h3>{t(debt ? "reportOutstanding" : "reportTransfers")} · {base}</h3>
      {!!pending && <p>{t("expenseDeferredHint")}</p>}
      {!r.settlements.length && !r.settlements_partial && <p>{settledLabel}</p>}
      {r.settlements.map((s, i) => <div className="statement-line" key={i}>
        <span>{s.from_name} → {s.to_name}</span><b>{money(s.amount_base)}</b>
      </div>)}
      {r.settlements_partial && <p>{t("reportConfirmTransfers")}</p>}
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
      <Chart values={Object.entries(r.by_category).sort((a, b) => b[1] - a[1])
        .map(([key, value]) => ({ label: t(`ledgerCat_${key}`), value }))} />
    </section>}
    {dated.some(([date]) => date) && <section>
      <h3>{t(debt ? "reportDailyDebtTrend" : "reportDailyTrend")} · {base}</h3>
      <Chart values={dated.filter(([date]) => date).reverse().map(([date, day]) => ({ label: date, value: day.net / 100 }))} />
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
      {!dated.length && <p>{t("reportEmpty")}</p>}
      {dated.map(([date, day]) => <div className="statement-day" key={date}>
        <div className="statement-line statement-day-heading">
          <h4>{date || t("reportUndated")}</h4>
          <b>{t(debt ? "reportDailyDebtSubtotal" : "reportDailySubtotal")} · {base} {money(day.net / 100)}</b>
        </div>
        {day.rows.map((item, i) => <Entry key={i} item={item} report={r} t={t} locale={locale} />)}
      </div>)}
    </section>
    <footer>Orbit · {t("reportGenerated")} {timestamp(r.generated_at, locale)}</footer>
  </article>;
}

type ImageLine = { text: string; size: number; strong: boolean; track?: { start: number; width: number; negative: boolean } };

function imageLines(element: HTMLElement): ImageLine[] {
  if (element.classList.contains("statement-track")) {
    return [{ text: "", size: 10, strong: false, track: {
      start: Number(element.dataset.chartStart), width: Number(element.dataset.chartWidth),
      negative: element.dataset.negative === "true",
    } }];
  }
  if (element.matches(".statement-line, .statement-hero, dl")) {
    if (element.matches("dl")) return Array.from(element.children).map(child => ({
      text: Array.from(child.children).map(node => (node as HTMLElement).innerText).join("  "), size: 15, strong: false,
    }));
    const text = Array.from(element.children).map(child => (child as HTMLElement).innerText.trim()).join("  ·  ");
    return [{ text, size: element.matches(".statement-hero") ? 23 : 16, strong: !!element.querySelector("strong, h4") }];
  }
  if (!element.children.length) {
    const strong = element.matches("h2, h3, h4, strong");
    return [{ text: element.innerText, size: element.matches("h2") ? 30 : strong ? 21 : 15, strong }];
  }
  const lines = Array.from(element.children).flatMap(child => child instanceof HTMLElement ? imageLines(child) : []);
  if (element.matches("header, section, .statement-item, .statement-day-heading")) lines.push({ text: "", size: 10, strong: false });
  return lines;
}

async function makeStatementImages(article: HTMLElement) {
  await document.fonts.ready;
  const width = 760;
  const gutter = 30;
  const scale = 2;
  const maxHeight = 4800;
  const canvas = document.createElement("canvas");
  const pen = canvas.getContext("2d");
  if (!pen) throw new Error("Canvas unavailable");
  const font = (line: ImageLine) => `${line.strong ? 650 : 400} ${line.size}px system-ui, sans-serif`;
  const pages: (ImageLine & { y: number })[][] = [[]];
  let y = gutter;
  for (const line of imageLines(article)) {
    pen.font = font(line);
    const wrapped: string[] = [];
    let row = "";
    for (const word of line.text.match(/\s+|[^\s]+/gu) ?? []) {
      if (pen.measureText(row + word).width > width - 2 * gutter) {
        if (row.trim()) wrapped.push(row.trimEnd());
        row = "";
        for (const char of word.trimStart()) {
          if (pen.measureText(row + char).width > width - 2 * gutter) { wrapped.push(row); row = ""; }
          row += char;
        }
      } else if (row || word.trim()) row += word;
    }
    wrapped.push(row.trimEnd());
    for (const text of wrapped) {
      if (y + line.size * 1.5 > maxHeight - gutter) { pages.push([]); y = gutter; }
      pages[pages.length - 1].push({ ...line, text, y });
      y += Math.ceil(line.size * 1.5);
    }
  }
  const images: Blob[] = [];
  for (const page of pages) {
    const last = page[page.length - 1];
    canvas.width = width * scale;
    canvas.height = (last.y + last.size * 2 + gutter) * scale;
    pen.scale(scale, scale);
    pen.fillStyle = "#f7f8f4";
    pen.fillRect(0, 0, width, canvas.height / scale);
    pen.textBaseline = "top";
    for (const line of page) {
      const track = line.track;
      if (track) {
        const inner = width - 2 * gutter;
        pen.fillStyle = "#dfe8df";
        pen.fillRect(gutter, line.y, inner, 6);
        pen.fillStyle = track.negative ? "#9c654e" : "#2d6b58";
        pen.fillRect(gutter + track.start * inner, line.y, track.width * inner, 6);
      } else {
        pen.font = font(line);
        pen.fillStyle = line.strong ? "#234d41" : "#242d28";
        pen.fillText(line.text, gutter, line.y);
      }
    }
    images.push(await new Promise<Blob>((resolve, reject) => canvas.toBlob(blob => {
      if (blob) resolve(blob); else reject(new Error("PNG unavailable"));
    }, "image/png")));
  }
  return images;
}

function ExportableStatement({ report, locale, t }: { report: Statement; locale: Locale; t: T }) {
  const view = useRef<HTMLDivElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [images, setImages] = useState<string[]>([]);
  const urls = useRef<string[]>([]);
  const revision = useRef(0);
  useEffect(() => {
    setImages([]);
    setBusy(false);
    setError(false);
    return () => {
      revision.current++;
      urls.current.forEach(url => URL.revokeObjectURL(url));
      urls.current = [];
    };
  }, [report, locale]);

  async function save() {
    const article = view.current?.querySelector<HTMLElement>(".statement");
    if (!article || busy) return;
    const current = revision.current;
    setBusy(true);
    setError(false);
    try {
      const blobs = await makeStatementImages(article);
      if (current !== revision.current) return;
      urls.current.forEach(url => URL.revokeObjectURL(url));
      urls.current = blobs.map(blob => URL.createObjectURL(blob));
      setImages(urls.current);
      if (urls.current.length === 1) {
        const link = document.createElement("a");
        link.href = urls.current[0];
        link.download = "orbit-ledger-report.png";
        link.click();
      }
    } catch {
      if (current === revision.current) setError(true);
    } finally {
      if (current === revision.current) setBusy(false);
    }
  }

  return <div className="statement-export" ref={view}>
    <div className="statement-actions row-gap wrap">
      <button type="button" className="btn sm" onClick={() => window.print()}><Printer size={14} /> {t("tripPassPrint")}</button>
      <button type="button" className="btn sm" disabled={busy} onClick={() => void save()}><Download size={14} /> {t(busy ? "reportImageBusy" : "reportImage")}</button>
      {images.length > 0 && <div className="statement-downloads row-gap wrap">
        {images.map((url, index) => <a className="btn sm" href={url} download={`orbit-ledger-report-${index + 1}.png`} key={url}>
          {t(images.length === 1 ? "reportImageAgain" : "reportImagePart", { n: index + 1 })}</a>)}
      </div>}
      {error && <span role="alert">{t("reportImageFailed")}</span>}
    </div>
    <StatementBody report={report} locale={locale} t={t} />
  </div>;
}

export function LedgerReportButton({ book }: { book: LedgerBook }) {
  const { t, state } = useApp();
  const [scope, setScope] = useState<string>();
  const own = book.participants.find(p => p.user_id === state.user?.id);
  return <>
    <button type="button" className="btn sm ledger-report-button" onClick={() => setScope("")}>
      <FileText size={14} /> {t("reportAll")}
    </button>
    {own && <button type="button" className="btn sm" onClick={() => setScope(own.member_key)}>
      <UserRound size={14} /> {t("reportMine")}
    </button>}
    {scope !== undefined && <ReportDialog key={book.id} book={book} initialScope={scope} close={() => setScope(undefined)} />}
  </>;
}

function ReportDialog({ book, initialScope, close }: { book: LedgerBook; initialScope: string; close: () => void }) {
  const { t, locale, offline } = useApp();
  const people = book.participants;
  const personId = (key: string) => people.find(p => p.member_key === key)?.id;
  const [member, setMember] = useState(initialScope);
  const [selectedId, setSelectedId] = useState(() => personId(initialScope));
  const names = useRef<Record<string, string>>({});
  const nicknameOwners = useRef(new Map<string, number>());
  const [draftNames, setDraftNames] = useState<Record<string, string>>();
  const [nameError, setNameError] = useState(false);
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const [preview, setPreview] = useState<Preview>();
  const [failure, setFailure] = useState("");
  const [notice, setNotice] = useState("");
  const [link, setLink] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [rechecking, setRechecking] = useState(false);
  const [showContext, setShowContext] = useState(false);
  const path = "/api/ledgers/" + book.id + "/report";
  const revision = JSON.stringify([book.name, book.base_currency, book.is_owner,
    people.map(p => [p.member_key, p.id, p.display_name]),
    book.history_version ?? book.entries.filter(e => e.stage !== "estimate").map(e => [e.id, e.version])]);
  const [reviewedRevision, setReviewedRevision] = useState(revision);
  const lost = !!member && (selectedId == null || personId(member) !== selectedId);
  const changed = lost || reviewedRevision !== revision || failure === "reportChanged" || failure === "reportLinkChanged";
  const selected = preview?.shares?.find(s => s.member_key === member);
  const others = preview?.shares?.filter(s => s.member_key !== member) ?? [];
  const labels = ledgerPeople(people, t);
  const scopeLabel = (key: string) => key
    ? t("reportFor", { name: labels.label(key, t("reportFormer", { name: key })) }) : t("reportAll");

  function load(scope: string, message = "") {
    if (scope && personId(scope) == null) return;
    setReviewedRevision(revision);
    setMember(scope);
    setSelectedId(personId(scope));
    // A removed nickname must neither break refresh nor follow a reused key.
    names.current = Object.fromEntries(Object.entries(names.current).filter(([key]) =>
      nicknameOwners.current.has(key) && nicknameOwners.current.get(key) === personId(key)));
    setDraftNames(undefined);
    setNameError(false);
    setLink("");
    setPreview(undefined);
    setRechecking(false);
    setFailure("");
    setNotice(message);
    setShowContext(false);
    setRefresh(n => n + 1);
  }

  const selection = { member_key: member, participant_id: selectedId };
  useEffect(() => {
    if (lost) return;
    let active = true;
    api<Preview>(path + "/preview", "POST", { ...selection, public_names: names.current })
      .then(data => { if (active) setPreview(data); })
      .catch(err => {
        if (active) setFailure(err instanceof ApiError && err.status === 409 ? "reportChanged" : "actionFailed");
      });
    return () => { active = false; };
  }, [path, member, refresh, lost]);

  // A second device can rotate a link without changing a single ledger row.
  // Recheck just the owner metadata. Never auto-create a replacement.
  useEffect(() => {
    if (!preview?.can_share || !book.is_owner || busy || changed) return;
    // A reconnect confirms the workspace, but not a link changed by another device.
    if (offline) { setRechecking(true); return; }
    let active = true, checking = false;
    async function sync() {
      if (checking || document.hidden || pending.current) return;
      checking = true;
      try {
        const { shares } = await api<{ shares: ReportLink[] }>(path + "/shares");
        if (!active || pending.current) return;
        if (shares.find(s => s.member_key === member)?.version !== selected?.version) {
          setLink("");
          setNotice("");
          setFailure("reportLinkChanged");
        } else {
          setPreview(prev => prev && { ...prev, shares });
        }
      } catch (e) {
        if (!active || pending.current) return;
        if (rechecking || selected || (e instanceof ApiError && [403, 404].includes(e.status))) {
          setLink("");
          setFailure("reportLinkChanged");
        }
      } finally {
        checking = false;
        if (active && !pending.current) setRechecking(false);
      }
    }
    if (rechecking) void sync();
    const interval = window.setInterval(sync, 30000);
    document.addEventListener("visibilitychange", sync);
    window.addEventListener("focus", sync);
    window.addEventListener("pageshow", sync);
    return () => {
      active = false;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", sync);
      window.removeEventListener("focus", sync);
      window.removeEventListener("pageshow", sync);
    };
  }, [preview?.can_share, selected?.version, member, path, book.is_owner, busy, offline, changed, rechecking]);

  async function previewNames() {
    if (!draftNames || busy) return;
    setBusy(true);
    setNameError(false);
    try {
      const data = await api<Preview>(path + "/preview", "POST", { ...selection, public_names: draftNames });
      setPreview(data);
      names.current = draftNames;
      nicknameOwners.current = new Map(people.map(p => [p.member_key, p.id]));
      setDraftNames(undefined);
      setNotice("");
      setFailure("");
      setShowContext(false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 422) setNameError(true);
      else setFailure("actionFailed");
    } finally {
      setBusy(false);
    }
  }

  async function toggleContext() {
    if (!preview?.can_share || !member || busy) return;
    if (showContext) { setShowContext(false); return; }
    setBusy(true);
    setFailure("");
    try {
      const data = await api<Preview>(path + "/preview", "POST", {
        ...selection, public_names: names.current, include_purchase_context: true,
      });
      if (data.preview_token !== preview.preview_token) {
        setFailure("reportChanged");
        return;
      }
      setPreview({ ...preview, purchase_context: data.purchase_context });
      setShowContext(true);
    } catch {
      setFailure("actionFailed");
    } finally {
      setBusy(false);
    }
  }

  async function updateLink(remove?: ReportLink) {
    if (!preview?.can_share || !book.is_owner || busy || pending.current || offline || rechecking || (!remove && changed)) return;
    pending.current = true;
    setBusy(true);
    setNotice("");
    try {
      if (remove) {
        const query = new URLSearchParams({ member_key: remove.member_key, version: remove.version });
        const result = await api<{ shares: ReportLink[] }>(path + "/share?" + query, "DELETE");
        if (remove.member_key === member) {
          setLink("");
          if (!changed) load(member, "reportRevoked");
          else {
            setPreview({ ...preview, shared_at: null, shares: result.shares });
            setNotice("reportRevoked");
          }
        } else {
          if (result.shares.find(s => s.member_key === member)?.version !== selected?.version) {
            setLink("");
            setFailure("reportLinkChanged");
            return;
          }
          setPreview({ ...preview, shares: result.shares });
          setNotice("reportOtherRevoked");
        }
      } else {
        const result = await api<{ token: string; shared_at: number; shares: ReportLink[]; preview_token: string }>(path + "/share", "POST", {
          member_key: member, public_names: names.current, preview_token: preview.preview_token,
        });
        setPreview({ ...preview, shared_at: result.shared_at, shares: result.shares, preview_token: result.preview_token,
          report: { ...preview.report, generated_at: result.shared_at } });
        setLink(location.origin + location.pathname + "#ledger_report=" + encodeURIComponent(result.token));
      }
      setFailure("");
    } catch (err) {
      if (err instanceof ApiError && [403, 404, 409].includes(err.status)) {
        setLink("");
        setFailure(remove ? "reportLinkChanged" : "reportChanged");
      } else {
        setLink("");
        setFailure("reportActionFailed");
      }
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return <Modal title={t("reportTitle")} closeLabel={t("close")} onClose={() => { if (!busy) close(); }}>
    <div className="stack report-dialog">
      <div className="field">{t("reportScope")}
        <Select wrapLabels ariaLabel={t("reportScope")} value={lost ? ":lost" : member}
          onChange={key => load(key)} disabled={busy}
          options={[...(lost ? [{ value: ":lost", label: t("reportPickScope") }] : []),
            { value: "", label: t("reportAll") },
            ...people.map(p => ({ value: p.member_key, label: scopeLabel(p.member_key) }))]} />
      </div>
      {!preview && !failure && !changed && <p role="status">{t("loading")}</p>}
      {changed && <div className="notice warn stack" role="alert">
        {t(lost ? "reportMemberChanged" : failure === "reportLinkChanged" ? failure : "reportChanged")}
        {!lost && <div className="row-gap wrap">
          <button type="button" className="btn sm" disabled={busy || offline} onClick={() => load(member)}>{t("entryRefresh")}</button>
          {selected && preview?.can_share && book.is_owner && failure !== "reportLinkChanged" &&
            <button type="button" className="btn sm" disabled={busy || offline} onClick={() => void updateLink(selected)}>{t("reportRevoke")}</button>}
        </div>}
        {notice === "reportRevoked" && <span role="status">{t(notice)}</span>}
        {failure === "reportActionFailed" && <span>{t(failure)}</span>}
      </div>}
      {!changed && preview?.can_share && book.is_owner && offline && <p role="status" className="muted small">{t("reportOffline")}</p>}
      {!changed && !offline && rechecking && <p role="status" className="muted small">{t("reportChecking")}</p>}
      {!changed && preview?.can_share && book.is_owner && !offline && !rechecking && <div className="report-controls">
        {others.length > 0 && <details className="report-shares">
          <summary>{t("reportSharedOther", { n: others.length })}</summary>
          {others.map(s => <div key={s.version} className="report-share-row">
            <div><strong>{scopeLabel(s.member_key)}</strong><small>{timestamp(s.shared_at, locale)}</small></div>
            <button type="button" className="btn sm" disabled={busy}
              aria-label={t("reportRevokeOther", { name: scopeLabel(s.member_key) })}
              onClick={() => void updateLink(s)}>{t("reportRevoke")}</button>
          </div>)}
        </details>}
        {!link && (draftNames ? <form className="stack" onSubmit={event => { event.preventDefault(); void previewNames(); }}>
          <p>{t("reportNameHint")}</p>
          {book.participants.map(p => <label key={p.member_key} className="field">{labels.label(p.member_key)}
            <input maxLength={32} value={memberValue(draftNames, p.member_key) ?? ""} disabled={busy} placeholder={t("reportNameDefault")}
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
        <p>{!preview.report.entry_count ? t("reportEmptyPrivacy") :
          t(member ? "reportPersonalPrivacy" : "reportGroupPrivacy") + " " + t("reportPrivacy")}</p>
        {!!preview.shared_at && <p>{t("reportActive")} {timestamp(preview.shared_at, locale)}{!link && " · " + t("reportReplaceHint")}</p>}
        {link && <input aria-label={t("reportUrl")} value={link} readOnly onFocus={e => e.currentTarget.select()} />}
        <div className="row-gap wrap report-link-actions">
          {link ? <>
            <button type="button" className="btn primary sm" onClick={async () =>
              setNotice(await copyTripPassLink(link) ? "reportCopied" : "reportCopyManually")}><Copy size={14} /> {t("reportCopy")}</button>
            {typeof navigator.share === "function" && <button type="button" className="btn sm" onClick={async () => {
              try { await navigator.share({ title: preview.report.name[locale], url: link }); }
              catch (err) { if (!(err instanceof Error && err.name === "AbortError")) setNotice("reportCopyManually"); }
            }}><Share2 size={14} /> {t("reportShare")}</button>}
            <a className="btn sm" href={link} target="_blank" rel="noreferrer">{t("reportOpen")}</a>
          </> : <button type="button" className="btn primary sm" disabled={busy || !!failure || !!draftNames} onClick={() => void updateLink()}>
            {t(preview.shared_at ? "reportReplace" : "reportCreate")}</button>}
          {selected && <button type="button" className="btn sm" disabled={busy} onClick={() => void updateLink(selected)}>{t("reportRevoke")}</button>}
        </div>
        {notice && <span role="status">{t(notice)}</span>}
        {member && preview.report.entry_count > 0 && preview.report.kind !== "debt" && <div className="report-owner-context">
          <button type="button" className="btn sm" disabled={busy} aria-expanded={showContext} onClick={() => void toggleContext()}>
            {t("reportOwnerContext")}
          </button>
          {showContext && <div>
            <p>{t("reportOwnerContextHint")}</p>
            {!preview.purchase_context?.length && <p>{t("reportNoOwnerContext")}</p>}
            {preview.purchase_context?.map(row => {
              const entry = preview.report.entries[row.index];
              if (!entry) return null;
              const own = entry.shares[0];
              const base = preview.report.base_currency;
              const fx = entry.currency !== base;
              return <div className="report-audit-line" key={row.index}>
                <small>{entry.spent_date} · {t("ledgerPayer")} {entry.payer_name}</small>
                <strong>{entry.title[locale]}</strong>
                <span>{t("reportOriginalAmount", { currency: entry.currency, amount: money(row.amount), n: row.count })}
                  {fx && row.amount_base != null && ` · ${base} ${money(row.amount_base)}`}
                </span>
                <div className="statement-line">
                  <span>{entry.split_method ? t(`ledgerSplit_${entry.split_method}`) : t("reportRecordedSplit")}
                    {row.own_weight != null && row.total_weight != null &&
                      ` · ${t("reportWeight", { n: row.own_weight + " / " + row.total_weight })}`}
                  </span>
                  <b>{t("reportOwnShare")} {entry.currency} {money(own?.amount ?? 0)}
                    {fx && <small>{base} {money(own?.amount_base ?? 0)}</small>}
                  </b>
                </div>
              </div>;
            })}
          </div>}
        </div>}
      </div>}
      {!changed && failure && <div className="notice warn" role="alert">{t(failure)}
        <button type="button" className="btn sm" onClick={() => load(member)}>{t("entryRefresh")}</button>
      </div>}
      {!changed && preview && <ExportableStatement report={preview.report} locale={locale} t={t} />}
    </div>
  </Modal>;
}

async function readStatement(token: string, signal: AbortSignal, checkOnly: boolean) {
  const data = await api<{ report?: Statement; active?: boolean }>("/api/public/ledger-report", "POST",
    checkOnly ? { token, check_only: true } : { token }, undefined, signal);
  if (checkOnly ? !data.active : !data.report) throw new Error("Unavailable statement");
  return checkOnly ? undefined : data.report;
}

export function GuestLedgerReport({ token }: { token: string }) {
  const [locale, setLocale] = useState<Locale>(() => navigator.language.startsWith("zh") ? "zh" : "en");
  const { data: report, failure, retry } = useGuestStatement(token, readStatement);
  const t = makeT(locale);
  const message = failure === "gone" ? "reportGone" : failure === "offline" ? "searchOffline" : "guestCoopOffline";
  return <main className="guest-statement" lang={locale}>
    <div className="row-gap wrap">
      <strong>Orbit</strong>
      <button type="button" className="btn sm" onClick={() => setLocale(locale === "zh" ? "en" : "zh")}>{locale === "zh" ? "English" : "中文"}</button>
    </div>
    {report && <ExportableStatement report={report} t={t} locale={locale} />}
    {!report && !failure && <p role="status">{t("loading")}</p>}
    {failure && <p role="alert">{t(message)} {failure !== "gone" && <button type="button" className="btn"
      disabled={failure === "offline"} onClick={retry}>{t("entryRefresh")}</button>}</p>}
  </main>;
}
