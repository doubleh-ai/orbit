import { useState } from "react";
import { ArrowUpRight, Check } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { MeetingReceipt, MeetingWindow } from "../types";
import { MeetingOptions } from "./MeetingOptions";
import { CalendarCheck } from "./CalendarCheck";
import "./meeting-status.css";

export function MeetingTimes({ proposal }: { proposal: MeetingWindow & { peer?: MeetingWindow; note?: string } }) {
  const { state, b, locale } = useApp();
  const slot = ({ date, start, end, timezone }: MeetingWindow) => {
    const city = state.timezones.catalog.find(item => item.tz === timezone)?.city_name;
    const day = new Date(date + "T12:00:00Z").toLocaleDateString(locale === "zh" ? "zh-CN" : "en-US", {
      timeZone: "UTC", month: "short", day: "numeric", weekday: "short",
      year: date.slice(0, 4) !== state.today.slice(0, 4) ? "numeric" : undefined,
    });
    return <div>
      <small>{city ? b(city) : timezone} · <time dateTime={date}>{day}</time></small>
      <strong className="tnum">{start}–{end}</strong>
    </div>;
  };
  return <>
    <div className="meeting-times">{slot(proposal)}{proposal.peer && proposal.peer.timezone !== proposal.timezone && slot(proposal.peer)}</div>
    {proposal.note && <p className="meeting-note">{proposal.note}</p>}
  </>;
}

type Props = { item: MeetingReceipt; onOpen?: () => void };

export function MeetingStatus({ item, onOpen }: Props) {
  const { t, reload, offline, openScheduleDay } = useApp();
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [issue, setIssue] = useState("");
  const { status, mine } = item;
  const canAdd = status === "accepted" && !mine && !item.removed;
  const waiting = status === "waiting" || status === "reschedule";
  const [changing, setChanging] = useState(false);
  const error = (canAdd || waiting) && issue;

  async function apply(action: "add" | "withdraw") {
    if (busy || offline) return;
    setBusy(true);
    setIssue("");
    try {
      await api("/api/delegation/meetings/" + item.ref + "/" + action, "POST", {});
    } catch (e) {
      setIssue(e instanceof ApiError && e.message === "occupied" ? "meetingOwnConflict"
        : e instanceof ApiError && e.message === "unchecked" ? "todaySlotReason_unchecked"
        : e instanceof ApiError && [403, 404, 409].includes(e.status) ? "meetingNoChange" : "meetingCheckWrite");
    } finally {
      // A response may be lost after commit. The same reference also makes a retry idempotent.
      await reload();
      setBusy(false);
      setConfirming(false);
    }
  }

  function view(date: string, block?: number) {
    onOpen?.();
    openScheduleDay(date, block);
  }

  if (offline) return <small>{t("meetingOffline")}</small>;
  return <div className="meeting-status" data-status={status} aria-busy={busy}>
    <span role="status">{status === "accepted" && <Check size={15} strokeWidth={1.65} aria-hidden />}
      {t(`meetingState_${status}`)}</span>
    {waiting && changing && item.can_replace ?
      <MeetingOptions item={item} close={() => setChanging(false)} />
      : waiting && (confirming ? <>
      <button className="btn sm ghost" type="button" disabled={busy} onClick={() => setConfirming(false)}>{t("cancel")}</button>
      <button type="button" className="btn sm" onClick={() => void apply("withdraw")} disabled={busy}>
        {t("meetingWithdrawConfirm")}
      </button>
    </> : <>
      {item.can_replace && <button type="button" className="btn sm meeting-replace" disabled={busy}
        onClick={() => { setIssue(""); setChanging(true); }}>{t("meetingReplace")}</button>}
      <button className="btn sm ghost meeting-withdraw" type="button" disabled={busy} onClick={() => setConfirming(true)}>{t("meetingWithdraw")}</button>
    </>)}
    {canAdd && <button className="btn sm" type="button" disabled={busy} onClick={() => void apply("add")}>{t("meetingAdd")}</button>}
    {mine && <button className="btn sm" type="button" onClick={() => view(mine.date, mine.id)}>
      {t(item.moved ? "meetingMoved" : "meetingAdded")} <ArrowUpRight size={14} aria-hidden /></button>}
    {item.removed && <small>{t("meetingRemoved")}</small>}
    {error === "todaySlotReason_unchecked" ? <CalendarCheck day={item.date} onChecked={() => setIssue("")} />
      : error && <small role="alert">{t(error)}</small>}
    {error === "meetingOwnConflict" && <button className="btn sm ghost" type="button"
      onClick={() => view(item.date)}>{t("todaySlotCheck")}</button>}
  </div>;
}

export function MeetingRequests() {
  const { state, t, offline } = useApp();
  const requests = state.delegation.meetings?.filter(item => item.status === "reschedule");
  if (offline || !requests?.length) return null;
  return <section className="today-section meeting-requests">
    <div className="today-section-heading"><h3>{t("meetingRequests")}</h3></div>
    <div className="today-decisions">{requests.map(item =>
      <article key={item.ref} className="today-decision card">
        <h4>{item.title} · @{item.username}</h4>
        <MeetingTimes proposal={item} />
        <MeetingStatus item={item} />
      </article>)}</div>
  </section>;
}

export function SentMeetings({ username }: { username: string }) {
  const { state, t, offline } = useApp();
  const recent = state.delegation.meetings?.filter(item => item.username === username);
  if (offline || !recent?.length) return null;
  const entry = (item: MeetingReceipt) => <div className="meeting-entry" key={item.ref}>
    <strong>{item.title}</strong>
    <MeetingTimes proposal={item} />
    <MeetingStatus key={item.status} item={item} />
  </div>;
  return <section className="sent-meetings">
    <strong>{t("meetingRecent")}</strong>
    {entry(recent[0])}
    {recent.length > 1 && <details>
      <summary>{t("meetingEarlier")} · {recent.length - 1}</summary>
      {recent.slice(1).map(entry)}
    </details>}
  </section>;
}
