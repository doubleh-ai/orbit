import { useLayoutEffect, useRef, useState } from "react";
import { useGuestRefresh } from "../useGuestRefresh";
import { CalendarDays, ChevronLeft, ChevronRight, Lock, MapPin, Send, ShieldCheck } from "lucide-react";
import { api, ApiError, newUploadId } from "../api";
import { clockIn, dateIn, liveTzSnap, ianaCity, useNowTick, wallTimeSeconds } from "../time";
import type { Bi, Locale, SharedScheduleData, Theme } from "../types";
import { Empty, Seg, Select, TzDot } from "../ui";
import { CheckIcon, GlobeIcon, MoonIcon, OrbitMark, SunIcon } from "./Icons";
import { SharedCalendarTime, shiftDate } from "./SharedCalendarTime";
import "../styles/week-focus.css";
import "./GuestPortalView.css";

const ESTIMATE_OPTIONS = [
  { value: "15", label: "15 min" },
  { value: "30", label: "30 min" },
  { value: "45", label: "45 min" },
  { value: "60", label: "60 min" },
  { value: "90", label: "90 min" },
  { value: "120", label: "120 min" },
];

export function GuestPortalView({
  token,
  t,
  locale,
  theme,
  toggleLang,
  toggleTheme,
}: {
  token: string;
  t: (k: string, vars?: Record<string, string | number>) => string;
  locale: Locale;
  theme: Theme;
  toggleLang: () => void;
  toggleTheme: () => void;
}) {
  const [passcode, setPasscode] = useState("");
  const activeCode = useRef("");
  const { attempt, retry } = useGuestRefresh();
  const [lockedHost, setLockedHost] = useState<string | null>(null);
  const [data, setData] = useState<SharedScheduleData | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [readFailed, setReadFailed] = useState(false);
  const [codeError, setCodeError] = useState("");
  const [guestTz, setGuestTz] = useState("");
  const [weekStart, setWeekStart] = useState("");

  // Proposal form state
  const [kind, setKind] = useState<"schedule" | "task">("schedule");
  const [proposerName, setProposerName] = useState("");
  const [title, setTitle] = useState("");
  const [dateVal, setDateVal] = useState("");
  const [startVal, setStartVal] = useState("10:00");
  const [endVal, setEndVal] = useState("11:00");
  const [priority, setPriority] = useState<"P0" | "P1" | "P2">("P1");
  const [dueDate, setDueDate] = useState("");
  const [estimateMin, setEstimateMin] = useState("30");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState(false);
  const [submitErr, setSubmitErr] = useState("");
  const [selected, setSelected] = useState<{ day: string; start: string; end: string; tz: string } | null>(null);
  const operation = useRef<{ key: string; id: string } | null>(null);
  const proposal = useRef<HTMLHeadingElement>(null);
  const week = useRef<HTMLDivElement>(null);
  const returnToForm = useRef(false);
  const nowMs = useNowTick();
  const hostTz = data ? liveTzSnap(data.host.timezone, nowMs) : null;

  const bi = (v: Bi) => v[locale] || v[locale === "zh" ? "en" : "zh"];

  const viewerCity = data ? ianaCity(data.viewer_tz, locale) : "";
  const hostCity = data ? ianaCity(data.host.timezone.tz, locale) : "";
  const selectedSlot = data && selected && selected.tz === data.host.timezone.tz && data.permissions.allow_view_schedule
    ? data.days.find(d => d.date === selected.day)?.free_slots.find(sl => sl.start === selected.start && sl.end === selected.end)
    : undefined;
  const expired = Boolean(selected && !selectedSlot && kind === "schedule");
  const invalid = expired || submitErr === "portalSlotGone";

  function reveal(anchor: HTMLElement | null) {
    anchor?.focus({ preventScroll: true });
    anchor?.scrollIntoView({ block: "start" });
  }

  function manual() {
    setSelected(null);
    setSubmitErr("");
  }

  function changeZone(next: string) {
    if (!data || next === data.viewer_tz || busy) return;
    const from = wallTimeSeconds(dateVal + "T" + startVal, data.viewer_tz);
    const to = wallTimeSeconds(dateVal + "T" + endVal, data.viewer_tz);
    if (from !== null && to !== null && from < to && dateIn(from * 1000, next) === dateIn(to * 1000, next)
        && clockIn(from * 1000, next) < clockIn(to * 1000, next)) {
      setDateVal(dateIn(from * 1000, next));
      setStartVal(clockIn(from * 1000, next));
      setEndVal(clockIn(to * 1000, next));
    } else {
      setStartVal("");
      setEndVal("");
      setSubmitErr("proposeTimeWindow");
    }
    setGuestTz(next);
  }

  function changeWeek(day: string) {
    if (!data || busy || day === weekStart) return;
    if (selected) {
      manual();
      setStartVal("");
      setEndVal("");
    }
    setWeekStart(day);
  }

  useLayoutEffect(() => {
    if (data && returnToForm.current && proposal.current) {
      returnToForm.current = false;
      reveal(proposal.current);
    }
  });

  useLayoutEffect(() => {
    activeCode.current = "";
    setPasscode("");
  }, [token]);

  useLayoutEffect(() => {
    let active = true;
    setData(null);
    setLockedHost(null);
    setUnavailable(!token);
    setReadFailed(false);
    setCodeError("");
    if (!token) return;
    const params = new URLSearchParams();
    if (guestTz) params.set("guest_tz", guestTz);
    if (weekStart) params.set("start_date", weekStart);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const headers = activeCode.current ? { "X-Orbit-Portal-Code": activeCode.current } : undefined;
    api<SharedScheduleData>(`/api/public/portal/${encodeURIComponent(token)}${qs}`, "GET", undefined, headers)
      .then(res => {
        if (!active) return;
        if (res.locked) {
          activeCode.current = "";
          setLockedHost(res.host_name || "Orbit");
        } else {
          setData(res);
          setDateVal((prev) => prev || res.host.timezone.date || res.start_date);
        }
      })
      .catch(err => {
        if (!active) return;
        if (err instanceof ApiError && [401, 429].includes(err.status)) {
          activeCode.current = "";
          setLockedHost("Orbit");
          setCodeError(err.status === 401 ? "portalInvalidCode" : "actionFailed");
        } else {
          if (err instanceof ApiError && [403, 404, 410].includes(err.status)) setUnavailable(true);
          else setReadFailed(true);
        }
      });
    return () => { active = false; };
  }, [token, guestTz, weekStart, attempt]);

  async function submitProposal() {
    if (busy || !data?.permissions.allow_propose || !proposerName.trim() || !title.trim()) return;
    if (kind === "schedule" && (invalid || !dateVal || !startVal || !endVal)) return;
    setBusy(true);
    setSubmitErr("");
    try {
      const headers = activeCode.current ? { "X-Orbit-Portal-Code": activeCode.current } : undefined;
      const body = {
        require_free: kind === "schedule" && !!selected,
        kind,
        title: title.trim(),
        proposer_name: proposerName.trim(),
        note: note.trim(),
        date: kind === "schedule" ? dateVal : "",
        start: kind === "schedule" ? startVal : "",
        end: kind === "schedule" ? endVal : "",
        proposer_tz: kind === "schedule" ? data.viewer_tz : "",
        priority,
        due_date: kind === "task" ? dueDate : "",
        estimate_min: Number(estimateMin) || 30,
      };
      const key = JSON.stringify(body);
      if (operation.current?.key !== key) operation.current = { key, id: newUploadId() };
      await api(`/api/public/portal/${encodeURIComponent(token)}/propose`, "POST", {
        ...body, request_id: operation.current.id,
      }, headers);
      operation.current = null;
      returnToForm.current = true;
      setSent(true);
      setTitle("");
      setNote("");
    } catch (err) {
      returnToForm.current = true;
      if (err instanceof ApiError && err.message === "slot_changed") {
        setSubmitErr("portalSlotGone");
        retry();
      } else {
        setSubmitErr(err instanceof ApiError && err.message === "proposal-time-window" ? "proposeTimeWindow"
          : !(err instanceof ApiError) || err.status >= 500 ? "portalRetrySend" : "actionFailed");
      }
      if (err instanceof ApiError && [401, 403, 404, 410].includes(err.status)) retry();
    } finally {
      setBusy(false);
    }
  }

  const weekdayFmt = new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" });
  const dateFmt = new Intl.DateTimeFormat(locale, { month: "short", day: "numeric", timeZone: "UTC" });

  return (
    <div className="portal-screen">
      <header className="portal-header">
        <a href="/" className="portal-brand" aria-label={t("backToOrbit")}><OrbitMark size={22} /> <strong>Orbit</strong></a>
        <div className="row-gap wrap">
          <button type="button" className="top-pill" onClick={toggleLang} aria-label={t("language")}>{locale === "zh" ? "中 / EN" : "EN / 中"}</button>
          <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>
            {theme === "dark" ? <SunIcon size={16} /> : <MoonIcon size={16} />}
          </button>
        </div>
      </header>

      <main className="portal-main stack-lg">
        {(unavailable || readFailed) && (
          <section className="card pad stack">
            <h1 role="alert">{t(readFailed ? "portalReadFailed" : "portalUnavailable")}</h1>
            <div className="row-gap wrap">
              <button className="btn" type="button" onClick={retry}>{t("entryRefresh")}</button>
              <a className="btn" href="/">{t("backToOrbit")}</a>
            </div>
          </section>
        )}

        {!unavailable && !readFailed && !data && !lockedHost && (
          <section className="card pad" role="status">{t("portalLoading")}</section>
        )}

        {lockedHost && (
          <section className="card pad stack portal-lock-card">
            <div className="row-gap wrap">
              <Lock size={18} strokeWidth={1.65} />
              <h1 className="grow">{t("portalLockedTitle", { name: lockedHost })}</h1>
            </div>
            <p className="muted small">{t("portalLockedHint")}</p>
            {codeError && <div className="notice warn" role="status">{t(codeError)}</div>}
            <form
              className="form-row"
              onSubmit={(e) => {
                e.preventDefault();
                if (!passcode.trim()) return;
                activeCode.current = passcode.trim();
                setPasscode("");
                retry();
              }}
            >
              <input
                type="password"
                value={passcode}
                onChange={(e) => setPasscode(e.target.value)}
                placeholder={t("delegationPasscodePh")}
                aria-label={t("delegationPasscodeLabel")}
                maxLength={64}
              />
              <button className="btn primary" disabled={!passcode.trim()}>{t("portalUnlockBtn")}</button>
            </form>
          </section>
        )}

        {data && (
          <>
            <section className="card pad stack">
              <div className="row-gap wrap">
                <div className="grow portal-hero-copy">
                  <h1>{t("portalTitle", { name: data.host.display_name })}</h1>
                  <p className="muted small">{t("portalSubtitle")}</p>
                </div>
                <div className="row-gap wrap">
                  {hostTz && (
                    <span className="badge tnum">
                      <TzDot state={hostTz.state} /> {hostCity} · {hostTz.local_time} · {hostTz.offset}
                    </span>
                  )}
                  {data.permissions.allow_view_schedule && (
                    <span className="badge shield">
                      <ShieldCheck size={13} strokeWidth={1.65} /> {data.permissions.schedule_detail_tier === "full" ? t("delegationTierFull") : t("delegationTierBusy")}
                    </span>
                  )}
                </div>
              </div>

              {data.trips.length > 0 && (
                <div className="portal-trips stack">
                  <div className="row-gap wrap">
                    <MapPin size={15} strokeWidth={1.65} />
                    <strong>{t("peerTripWhereabouts")}</strong>
                  </div>
                  <div className="portal-trip-grid">
                    {data.trips.map((tr) => (
                      <article key={tr.id} className="portal-trip-card stack">
                        <div className="row-gap wrap">
                          <strong className="grow">{bi(tr.destination)}</strong>
                          <span className={`badge ${tr.active ? "shield" : ""}`}>
                            {tr.active ? t("peerTripActive") : t("peerTripUpcoming")}
                          </span>
                        </div>
                        <div className="muted small tnum">
                          <CalendarDays size={13} strokeWidth={1.65} /> {tr.start_date} – {tr.end_date} · {tr.city} ({tr.offset})
                        </div>
                        {tr.items.length > 0 && (
                          <ul className="portal-trip-items">
                            {tr.items.slice(0, 6).map((it, idx) => (
                              <li key={idx} className="small">
                                <span className="tnum muted">{it.date} {it.start}</span> · <span>{bi(it.title)}</span>
                              </li>
                            ))}
                          </ul>
                        )}
                      </article>
                    ))}
                  </div>
                </div>
              )}
            </section>

            {data.permissions.allow_view_schedule ? (
              <section className="card pad stack">
                <div className="row-gap wrap">
                  <div className="row-gap wrap grow portal-weeks" ref={week} tabIndex={-1}>
                    <button type="button" className="btn sm ghost" disabled={busy} aria-label={t("previousWeek")} onClick={() => changeWeek(shiftDate(data.start_date, -7))}>
                      <ChevronLeft size={15} strokeWidth={1.65} />
                    </button>
                    <button type="button" className="btn sm" disabled={busy} onClick={() => changeWeek("")}>{t("thisWeek")}</button>
                    <button type="button" className="btn sm ghost" aria-label={t("nextWeek")} disabled={busy} onClick={() => changeWeek(shiftDate(data.start_date, 7))}>
                      <ChevronRight size={15} strokeWidth={1.65} />
                    </button>
                  </div>
                  {data.catalog && data.catalog.length > 0 && (
                    <div className="row-gap wrap">
                      <GlobeIcon size={14} />
                      <Select
                        variant="inline"
                        ariaLabel={t("guestYourTz")}
                        value={guestTz || data.viewer_tz}
                        disabled={busy}
                        onChange={changeZone}
                        options={data.catalog.map((c) => ({ value: c.tz, label: `${ianaCity(c.tz, locale)} (${c.city}) · ${c.offset}` }))}
                      />
                    </div>
                  )}
                </div>

                {data.viewer_tz !== data.host.timezone.tz && (
                  <p className="small muted">{t("portalWeekZones", { host: hostCity, viewer: viewerCity })}</p>
                )}
                <div className="shared-week-grid">
                  {data.days.map((day) => {
                    const dt = new Date(`${day.date}T00:00:00Z`);
                    return (
                      <article key={day.date} className="shared-day-card">
                        <header className="shared-day-head">
                          <strong>{weekdayFmt.format(dt)}</strong>
                          <time dateTime={day.date} className="tnum muted small">{dateFmt.format(dt)}</time>
                        </header>
                        {day.blocks.length > 0 ? (
                          <ul className="shared-blocks">
                            {day.blocks.map((blk) => (
                              <li key={blk.id} className="shared-block" data-kind={blk.kind}>
                                <SharedCalendarTime date={day.date} slot={blk} city={viewerCity} />
                                <strong>{bi(blk.title)}</strong>
                                {data.viewer_tz !== data.host.timezone.tz && (
                                  <small className="tnum muted">{blk.start}–{blk.end} {hostCity}</small>
                                )}
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <div className="muted small">{t("weekNoBlocks")}</div>
                        )}
                        {data.permissions.allow_propose && day.free_slots.length > 0 && (
                          <div className="shared-free-wrap">
                            <span className="muted small">{t("portalOpenSlots")}</span>
                            <div className="chips">
                              {day.free_slots.slice(0, 3).map((sl) => (
                                <button
                                  key={sl.start}
                                  type="button"
                                  className="chip pick tnum"
                                  aria-pressed={kind === "schedule" && !sent && selectedSlot === sl}
                                  disabled={busy}
                                  onClick={() => {
                                    returnToForm.current = true;
                                    setSelected({ day: day.date, start: sl.start, end: sl.end, tz: data.host.timezone.tz });
                                    setKind("schedule");
                                    setDateVal(shiftDate(day.date, sl.day_delta));
                                    setStartVal(sl.viewer_start);
                                    setEndVal(sl.viewer_end);
                                    setSubmitErr("");
                                    setSent(false);
                                  }}
                                >
                                  <SharedCalendarTime date={day.date} slot={sl} />
                                </button>
                              ))}
                            </div>
                          </div>
                        )}
                      </article>
                    );
                  })}
                </div>
              </section>
            ) : (
              <div className="notice">{t("peerViewDisabled")}</div>
            )}

            {data.permissions.allow_propose && (
              <section className="card pad stack">
                <div className="row-gap wrap">
                  <h2 className="grow portal-proposal" ref={proposal} tabIndex={-1}>{t("proposeSectionTitle", { name: data.host.display_name })}</h2>
                  <Seg
                    value={kind}
                    label={t("proposeSectionTitle", { name: data.host.display_name })}
                    onChange={(next) => { if (!busy) { setKind(next); setSent(false); setSubmitErr(""); } }}
                    options={[
                      { id: "schedule", label: t("proposeKindSchedule") },
                      { id: "task", label: t("proposeKindTask") },
                    ]}
                  />
                </div>
                {!sent && (invalid || submitErr) && <div className="notice warn row-gap wrap" role="alert">
                  <span className="grow">{t(invalid ? "portalSlotGone" : submitErr)}</span>
                  {invalid && data.permissions.allow_view_schedule && <button className="btn sm" type="button"
                    onClick={() => reveal(week.current)}>{t("portalPickAgain")}</button>}
                </div>}
                {sent ? (
                  <div className="stack">
                    <div className="notice" role="status"><CheckIcon size={16} /> {t("portalDone", { name: data.host.display_name })}</div>
                    <div>
                      <button type="button" className="btn sm" onClick={() => setSent(false)}>{t("portalSendAnother")}</button>
                    </div>
                  </div>
                ) : (
                  <form
                    className="stack"
                    aria-busy={busy}
                    ref={form => { if (form) form.inert = busy; }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      void submitProposal();
                    }}
                  >
                    {kind === "schedule" && selected && selectedSlot && !invalid && (
                      <div className="portal-choice tnum" role="status">
                        <div><span>{t("portalYourTime")} · {viewerCity}</span>
                          <strong>{dateVal}　{startVal}–{endVal}</strong></div>
                        {data.viewer_tz !== selected.tz && <div><span>{t("portalHostTime", { name: data.host.display_name })} · {hostCity}</span>
                          <strong>{selected.day}　{selected.start}–{selected.end}</strong></div>}
                        <button className="btn ghost sm" type="button" disabled={busy} onClick={() => reveal(week.current)}>
                          {t("portalPickAgain")}
                        </button>
                      </div>
                    )}
                    <div className="delegation-form-grid">
                      <label className="field">
                        <span>{t("guestNamePh")}</span>
                        <input value={proposerName} onChange={(e) => setProposerName(e.target.value)}
                          autoComplete="name" maxLength={40} required />
                      </label>
                      <label className="field">
                        <span>{t("portalMatter")}</span>
                        <input value={title} onChange={(e) => setTitle(e.target.value)}
                          placeholder={t("portalExample")} maxLength={120} required />
                      </label>
                    </div>
                    {kind === "schedule" ? (
                      <div className="delegation-time-grid">
                        <label className="field">
                          <span>{t("proposeDateLabel")} · {viewerCity}</span>
                          <input type="date" value={dateVal} onChange={(e) => { manual(); setDateVal(e.target.value); }} required />
                        </label>
                        <label className="field">
                          <span>{t("start")}</span>
                          <input type="time" value={startVal} onChange={(e) => { manual(); setStartVal(e.target.value); }} required />
                        </label>
                        <label className="field">
                          <span>{t("end")}</span>
                          <input type="time" value={endVal} onChange={(e) => { manual(); setEndVal(e.target.value); }} required />
                        </label>
                      </div>
                    ) : (
                      <div className="delegation-time-grid">
                        <div className="field">
                          <span>{t("priority")}</span>
                          <Select
                            ariaLabel={t("priority")}
                            value={priority}
                            onChange={(v) => setPriority(v as "P0" | "P1" | "P2")}
                            options={[
                              { value: "P0", label: "P0" },
                              { value: "P1", label: "P1" },
                              { value: "P2", label: "P2" },
                            ]}
                          />
                        </div>
                        <div className="field">
                          <span>{t("proposeEstimateLabel")}</span>
                          <Select
                            ariaLabel={t("proposeEstimateLabel")}
                            value={estimateMin}
                            onChange={setEstimateMin}
                            options={ESTIMATE_OPTIONS}
                          />
                        </div>
                        <label className="field">
                          <span>{t("proposeDueLabel")}</span>
                          <input type="date" value={dueDate} onChange={(e) => setDueDate(e.target.value)} />
                        </label>
                      </div>
                    )}
                    <label className="field">
                      <span>{t("portalNote")}</span>
                      <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={240} />
                    </label>
                    <div className="row-gap wrap end">
                      <button
                        className="btn primary"
                        disabled={busy || !proposerName.trim() || !title.trim() || (kind === "schedule" && (invalid || !dateVal || !startVal || !endVal))}
                      >
                        <Send size={14} strokeWidth={1.65} /> {t("proposeSubmit")}
                      </button>
                    </div>
                  </form>
                )}
              </section>
            )}
            {!data.permissions.allow_view_schedule && !data.permissions.allow_propose && (
              <Empty>{t("portalUnavailable")}</Empty>
            )}
          </>
        )}
      </main>
    </div>
  );
}
