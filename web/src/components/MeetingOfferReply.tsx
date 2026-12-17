import { useRef, useState } from "react";
import { ArrowUpRight } from "lucide-react";
import { MeetingStatus, MeetingTimes } from "./MeetingStatus";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { MeetingOffer, Message } from "../types";
import "./meeting-offer.css";

type Receipt = NonNullable<MeetingOffer["sent"]>;
type Props = { messageId: number; offer: MeetingOffer; onOpen: () => void; onSent: (receipt: Receipt) => void };

export function MeetingOfferReply({ messageId, offer, onOpen, onSent }: Props) {
  const { t, b, state, locale, offline, reload, openPeerSchedule } = useApp();
  const [selected, select] = useState<number>();
  const [title, setTitle] = useState("");
  const [sending, setSending] = useState(false);
  const [received, setReceived] = useState<Receipt>();
  const [rejected, setRejected] = useState<number[]>([]);
  const [issue, setIssue] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const receipt = offer.sent ?? received;
  const update = receipt && state.delegation.meetings?.find(item => item.message_id === messageId);
  const peer = state.delegation.shared_with_me.find(item => item.username === offer.username);
  const changed = issue === "meetingChanged" || !peer?.allow_propose || !peer.allow_view_schedule ||
    peer.version !== offer.grant_version || peer.display_name !== offer.display_name ||
    state.timezones.home.tz !== offer.home_zone || peer.timezone.tz !== offer.peer_zone;
  const unknown = issue === "meetingUnknown";
  const disabled = sending || offline || unknown;
  const dual = offer.home_zone !== offer.peer_zone;
  const busy = (index: number) => rejected.includes(index) || offer.slots[index].utc_start * 1000 <= Date.now();
  const expired = offer.slots.every((_, index) => busy(index));
  const path = "/api/chat/messages/" + messageId;

  function confirm(sent: Receipt) {
    setReceived(sent);
    onSent(sent);
    void reload();
  }

  async function check() {
    setSending(true);
    try {
      const latest = await api<Message>(path);
      const prior = latest.meta?.meeting_offer?.sent;
      if (prior) confirm(prior);
      else setIssue("meetingUnsent");
    } catch {
      setIssue("meetingUnknown");
    } finally {
      setSending(false);
    }
  }

  async function send() {
    if (disabled || selected === undefined || changed || !title.trim()) return;
    setSending(true);
    try {
      confirm(await api<Receipt>(path + "/meeting-proposal", "POST", { slot_index: selected, title: title.trim() }));
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && error.message === "slot_changed") {
        setRejected(list => [...list, selected]);
        setIssue("meetingTaken");
      } else if (error instanceof ApiError && (error.status === 403 || error.status === 404 ||
          ["calendar_changed", "delegation_changed"].includes(error.message))) {
        setIssue("meetingChanged");
        void reload();
      } else {
        // Lost acknowledgement or another device sent first. Never retry a write on its own.
        await check();
      }
    } finally {
      setSending(false);
    }
  }

  function city(zone: string) {
    const snapshot = state.timezones.catalog.find(item => item.tz === zone);
    return snapshot?.city_name ? b(snapshot.city_name) : zone;
  }
  function day(date: string) {
    return new Date(date + "T12:00:00Z").toLocaleDateString(locale === "zh" ? "zh-CN" : "en-US",
      { timeZone: "UTC", month: "short", day: "numeric", ...(date.slice(0, 4) !== state.today.slice(0, 4) && { year: "numeric" }) });
  }

  const { slots, username: name } = offer;
  const singleDay = slots.every(s => s.date === slots[0].date && s.peer.date === slots[0].peer.date);
  const time = (i: number) => {
    const s = slots[i];
    return <>
      <span>{!singleDay && <small>{day(s.date)}</small>}{s.start}–{s.end}</span>
      {dual && <span>{!singleDay && <small>{day(s.peer.date)}</small>}{s.peer.start}–{s.peer.end}</span>}
    </>;
  };

  if (changed && !receipt && !unknown) return <div role="status">{t("meetingChanged")}</div>;
  return <section className="meeting-offer" aria-busy={sending}>
    {receipt ? <div role="status" className="meeting-result">
      <span>{t("meetingSent", { name })}</span>
      <strong>{receipt.title}</strong>
    </div> : <>
      <div className="meeting-person">
        <button className="meeting-calendar" type="button"
          aria-label={t("meetingPeerCalendar", {name})} title={t("meetingPeerCalendar", {name})}
          disabled={disabled || changed || !offer.grant_version || selected !== undefined}
          onClick={() => {
            openPeerSchedule({ username: name, version: offer.grant_version, day: slots[0].peer.date, viewerDay: slots[0].date });
            onOpen();
          }}>
          <strong>{offer.display_name === name ? "@" + name : offer.display_name}</strong>
          {offer.display_name !== name && <small>@{name}</small>}
          <ArrowUpRight size={15} strokeWidth={1.65} aria-hidden="true" />
        </button>
        <small>{t("meetingBoth")}</small>
      </div>
      {offer.unavailable && <span>{t("meetingUnavailable", { time: offer.unavailable, city: city(offer.search_zone) })}</span>}
    </>}
    {!update && <div className="meeting-columns">
      <small>{city(offer.home_zone)}{singleDay && " · " + day(slots[0].date)}</small>
      {dual && <small>{city(offer.peer_zone)}{singleDay && " · " + day(slots[0].peer.date)}</small>}
    </div>}
    {receipt ? <>
      {update ? <MeetingTimes proposal={update} /> : <strong className="meeting-columns">{time(receipt.slot_index)}</strong>}
      {update ? <MeetingStatus key={update.ref + update.status} item={update} onOpen={onOpen} />
        : <small>{t(offline ? "meetingOffline" : "meetingSentDetail")}</small>}
    </> : <>
      <div className="meeting-choices" data-compact={!dual && singleDay}>
        {slots.map((s, index) => <button className="meeting-columns" key={s.utc_start} type="button"
          disabled={disabled || busy(index)} data-taken={busy(index)} aria-pressed={selected === index}
          aria-label={[city(offer.home_zone), day(s.date), s.start + "–" + s.end,
            ...(dual ? [city(offer.peer_zone), day(s.peer.date), s.peer.start + "–" + s.peer.end] : [])].join(" ")}
          onClick={() => {
            select(selected === index ? undefined : index);
            setIssue("");
            if (selected !== index) input.current?.focus();
          }}>{time(index)}</button>)}
      </div>
      {selected !== undefined && <div className="meeting-compose">
        <input ref={input} autoFocus type="text" value={title} maxLength={120} readOnly={disabled}
          aria-label={t("meetingTopic")} placeholder={t("meetingTopic")}
          onChange={event => setTitle(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Escape" && !event.nativeEvent.isComposing) {
              event.stopPropagation();
              select(undefined);
            }
          }} />
        <div className="meeting-submit">
          <small>{t("meetingScope")}</small>
          <button type="button" className="btn primary" disabled={disabled || !title.trim() || busy(selected)}
            onClick={send}>{t("meetingSend", { name })}</button>
        </div>
      </div>}
      {(issue || expired) && <small role="alert">{t(expired && !unknown ? "meetingExpired" : issue)}</small>}
      {unknown && <button type="button" className="btn sm" disabled={sending || offline} onClick={check}>{t("saveRecheck")}</button>}
    </>}
  </section>;
}
