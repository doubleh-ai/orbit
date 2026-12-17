import { useEffect, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { MeetingOffer, MeetingReceipt } from "../types";
import { CalendarCheck } from "./CalendarCheck";
import "./meeting-offer.css";

type Slot = MeetingOffer["slots"][number] & { version: string };
type Options = { day: string; today: string; home_zone: string; peer_zone: string; slots: Slot[]; unchecked: string[] };

export function MeetingOptions({ item, close }: { item: MeetingReceipt; close: () => void }) {
  const { t, state, b, locale, reload, toast, offline } = useApp();
  const [day, setDay] = useState<string>();
  const [options, setOptions] = useState<Options>();
  const [selected, select] = useState<Slot>();
  const [retry, refresh] = useState(0);
  const [issue, setIssue] = useState("");
  const [busy, setBusy] = useState(false);
  const path = "/api/delegation/meetings/" + item.ref;
  const dual = item.timezone !== item.peer?.timezone;
  const city = (zone: string) => {
    const name = state.timezones.catalog.find(value => value.tz === zone)?.city_name;
    return name ? b(name) : zone;
  };
  const localDate = (date: string) => new Date(date + "T12:00:00Z").toLocaleDateString(
    locale === "zh" ? "zh-CN" : "en-US", { month: "short", day: "numeric", timeZone: "UTC",
      year: date.slice(0, 4) !== state.today.slice(0, 4) ? "numeric" : undefined });

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    void api<Options>(path + "/options" + (day ? "?day=" + day : ""), "GET", undefined, undefined, signal)
      .then(value => { if (!signal.aborted) setOptions(value); })
      .catch(error => {
        if (!signal.aborted) setIssue(error instanceof ApiError && [403, 404, 409].includes(error.status)
          ? "meetingChanged" : "viewRetryHelp");
      });
    return () => controller.abort();
  }, [path, day, retry]);

  function update(date?: string, warning = "") {
    setIssue(warning);
    select(undefined);
    setOptions(undefined);
    setDay(date);
    refresh(value => value + 1);
  }

  async function send() {
    if (!options || !selected || busy || offline) return;
    setBusy(true);
    try {
      await api(path + "/replace", "POST", {
        day: options.day, version: selected.version, utc_start: selected.utc_start,
      });
      toast(t("meetingSent", { name: item.username }));
      await reload();
      close();
    } catch (error) {
      if (error instanceof ApiError && error.message === "slot_changed") {
        update(options.day, "meetingTaken");
      } else {
        // A committed replacement rotates the receipt. Reload instead of writing again.
        await reload();
        setIssue(error instanceof ApiError && [403, 404, 409].includes(error.status) ? "meetingChanged" : "meetingCheckWrite");
      }
    } finally {
      setBusy(false);
    }
  }

  const peer = item.peer?.timezone ?? item.timezone;
  const blocked = issue === "meetingChanged";
  const commonDay = options?.slots.every(slot => slot.date === options.slots[0].date);
  return <div className="meeting-alternatives" aria-busy={busy || (!options && !issue)}>
    <label>{t("scheduleRetryDay", { zone: city(peer) })}
      <input type="date" required min={options?.today} value={day ?? options?.day ?? item.peer?.date}
        disabled={busy || blocked} onChange={event => {
          if (event.target.value && event.target.validity.valid) update(event.target.value);
        }} />
    </label>
    {issue && <small role="alert">{t(issue)}</small>}
    {issue === "viewRetryHelp" && <button type="button" className="btn sm" onClick={() => update(day)}>{t("viewRetry")}</button>}
    {!options && !blocked && issue !== "viewRetryHelp" && <small role="status">{t("loading")}</small>}
    {options && !blocked && <>
      {options.unchecked.map(date => <CalendarCheck key={date} day={date} disabled={busy} onChecked={() => update(options.day)} />)}
      {!!options.slots.length && <>
        <div className="meeting-columns">
          <small>{city(options.home_zone)}{dual && commonDay && " · " + localDate(options.slots[0].date)}</small>
          {dual && <small>{city(options.peer_zone)} · {localDate(options.day)}</small>}
        </div>
        <div className="meeting-choices">{options.slots.map(slot => (
          <button type="button" className="meeting-columns" key={slot.utc_start} aria-pressed={selected === slot}
            disabled={busy} onClick={() => { select(slot); setIssue(""); }}>
            <span>{dual && !commonDay && <small>{localDate(slot.date)}</small>}{slot.start}–{slot.end}</span>
            {dual && <span>{slot.peer.start}–{slot.peer.end}</span>}
          </button>
        ))}</div>
      </>}
      {!options.slots.length && !options.unchecked.length && <small>{t("meetingNoSlots")}</small>}
    </>}
    <div className="meeting-submit">
      <button className="btn sm ghost" type="button" disabled={busy} onClick={close}>{t("cancel")}</button>
      {selected && !blocked && <button className="btn sm primary" type="button" disabled={busy || offline}
        onClick={() => void send()}>{t("meetingReplaceSend", { name: item.username })}</button>}
    </div>
  </div>;
}
