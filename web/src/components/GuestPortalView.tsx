import { useCallback, useEffect, useState } from "react";
import { CalendarDays, ChevronLeft, ChevronRight, Lock, MapPin, Send, ShieldCheck } from "lucide-react";
import { api, ApiError } from "../api";
import { liveTzSnap, tzCity, useNowTick } from "../time";
import type { Bi, Locale, SharedScheduleData, Theme } from "../types";
import { Empty, Seg, Select, TzDot } from "../ui";
import { CheckIcon, GlobeIcon, MoonIcon, OrbitMark, SunIcon } from "./Icons";
import "../styles/week-focus.css";

function shiftDate(iso: string, delta: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
}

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
  const [activeCode, setActiveCode] = useState("");
  const [lockedHost, setLockedHost] = useState<string | null>(null);
  const [data, setData] = useState<SharedScheduleData | null>(null);
  const [unavailable, setUnavailable] = useState(false);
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
  const nowMs = useNowTick();
  const hostTz = data ? liveTzSnap(data.host.timezone, nowMs) : null;

  const bi = (v: Bi) => v[locale] || v[locale === "zh" ? "en" : "zh"];

  const loadPortal = useCallback(async (codeToUse: string, tzOverride: string, startOverride: string) => {
    const params = new URLSearchParams();
    if (tzOverride) params.set("guest_tz", tzOverride);
    if (startOverride) params.set("start_date", startOverride);
    const qs = params.toString() ? `?${params.toString()}` : "";
    const headers = codeToUse ? { "X-Orbit-Portal-Code": codeToUse } : undefined;
    try {
      const res = await api<SharedScheduleData>(`/api/public/portal/${encodeURIComponent(token)}${qs}`, "GET", undefined, headers);
      setUnavailable(false);
      setCodeError("");
      if (res.locked) {
        setLockedHost(res.host_name || "Orbit");
        setData(null);
      } else {
        setLockedHost(null);
        setData(res);
        setDateVal((prev) => prev || res.host.timezone.date || res.start_date);
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        setCodeError("portalInvalidCode");
      } else if (e instanceof ApiError && e.status === 429) {
        setCodeError("actionFailed");
      } else {
        setUnavailable(true);
        setData(null);
        setLockedHost(null);
      }
    }
  }, [token]);

  useEffect(() => {
    if (!token) {
      setUnavailable(true);
      return;
    }
    void loadPortal(activeCode, guestTz, weekStart);
  }, [token, activeCode, guestTz, weekStart, loadPortal]);

  async function submitProposal() {
    if (!data || !proposerName.trim() || !title.trim()) return;
    if (kind === "schedule" && (!dateVal || !startVal || !endVal)) return;
    setBusy(true);
    setSubmitErr("");
    try {
      const headers = activeCode ? { "X-Orbit-Portal-Code": activeCode } : undefined;
      await api(`/api/public/portal/${encodeURIComponent(token)}/propose`, "POST", {
        kind,
        title: title.trim(),
        proposer_name: proposerName.trim(),
        note: note.trim(),
        date: kind === "schedule" ? dateVal : "",
        start: kind === "schedule" ? startVal : "",
        end: kind === "schedule" ? endVal : "",
        proposer_tz: kind === "schedule" ? (guestTz || data.viewer_tz) : "",
        priority,
        due_date: kind === "task" ? dueDate : "",
        estimate_min: Number(estimateMin) || 30,
      }, headers);
      setSent(true);
      setTitle("");
      setNote("");
    } catch {
      setSubmitErr("actionFailed");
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
        {unavailable && (
          <section className="card pad stack">
            <h1>{t("portalUnavailable")}</h1>
            <div><a className="btn" href="/">{t("backToOrbit")}</a></div>
          </section>
        )}

        {!unavailable && !data && !lockedHost && (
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
                setActiveCode(passcode.trim());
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
                      <TzDot state={hostTz.state} /> {tzCity(hostTz, locale)} · {hostTz.local_time} · {hostTz.offset}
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
                  <div className="row-gap wrap grow">
                    <button type="button" className="btn sm ghost" aria-label={t("previousWeek")} onClick={() => setWeekStart(shiftDate(data.start_date, -7))}>
                      <ChevronLeft size={15} strokeWidth={1.65} />
                    </button>
                    <button type="button" className="btn sm" onClick={() => setWeekStart("")}>{t("thisWeek")}</button>
                    <button type="button" className="btn sm ghost" aria-label={t("nextWeek")} onClick={() => setWeekStart(shiftDate(data.start_date, 7))}>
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
                        onChange={setGuestTz}
                        options={data.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.offset}` }))}
                      />
                    </div>
                  )}
                </div>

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
                                <span className="tnum">{blk.viewer_start}–{blk.viewer_end} {data.viewer_city}</span>
                                <strong>{bi(blk.title)}</strong>
                                {data.viewer_tz !== data.host.timezone.tz && (
                                  <small className="tnum muted">{blk.start}–{blk.end} {data.host.timezone.city}</small>
                                )}
                              </li>
                            ))}
                          </ul>
                        ) : (
                          <div className="muted small">{t("weekNoBlocks")}</div>
                        )}
                        {data.permissions.allow_propose && day.free_slots.length > 0 && (
                          <div className="shared-free-wrap">
                            <span className="muted small">{t("peerFreeSlots")}</span>
                            <div className="chips">
                              {day.free_slots.slice(0, 3).map((sl) => (
                                <button
                                  key={sl.start}
                                  type="button"
                                  className="chip pick tnum"
                                  onClick={() => {
                                    setKind("schedule");
                                    setDateVal(day.date);
                                    setStartVal(sl.viewer_start);
                                    setEndVal(sl.viewer_end);
                                    setSent(false);
                                  }}
                                >
                                  {sl.viewer_start}–{sl.viewer_end}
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
                  <h2 className="grow">{t("proposeSectionTitle", { name: data.host.display_name })}</h2>
                  <Seg
                    value={kind}
                    label={t("proposeSectionTitle", { name: data.host.display_name })}
                    onChange={(next) => { setKind(next); setSent(false); }}
                    options={[
                      { id: "schedule", label: t("proposeKindSchedule") },
                      { id: "task", label: t("proposeKindTask") },
                    ]}
                  />
                </div>
                {submitErr && <div className="notice warn" role="status">{t(submitErr)}</div>}
                {sent ? (
                  <div className="stack">
                    <div className="notice"><CheckIcon size={16} /> {t("portalDone", { name: data.host.display_name })}</div>
                    <div>
                      <button type="button" className="btn sm" onClick={() => setSent(false)}>{t("portalSendAnother")}</button>
                    </div>
                  </div>
                ) : (
                  <form
                    className="stack"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void submitProposal();
                    }}
                  >
                    <div className="delegation-form-grid">
                      <input
                        value={proposerName}
                        onChange={(e) => setProposerName(e.target.value)}
                        placeholder={t("guestNamePh")}
                        aria-label={t("guestNamePh")}
                        maxLength={40}
                        required
                      />
                      <input
                        value={title}
                        onChange={(e) => setTitle(e.target.value)}
                        placeholder={t("proposeTitlePh")}
                        aria-label={t("proposeTitlePh")}
                        maxLength={120}
                        required
                      />
                    </div>
                    {kind === "schedule" ? (
                      <div className="delegation-time-grid">
                        <label className="field">
                          <span>{t("proposeDateLabel")}</span>
                          <input type="date" value={dateVal} onChange={(e) => setDateVal(e.target.value)} required />
                        </label>
                        <label className="field">
                          <span>{t("start")}</span>
                          <input type="time" value={startVal} onChange={(e) => setStartVal(e.target.value)} required />
                        </label>
                        <label className="field">
                          <span>{t("end")}</span>
                          <input type="time" value={endVal} onChange={(e) => setEndVal(e.target.value)} required />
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
                    <input
                      value={note}
                      onChange={(e) => setNote(e.target.value)}
                      placeholder={t("proposeNotePh")}
                      aria-label={t("proposeNotePh")}
                      maxLength={240}
                    />
                    <div className="row-gap wrap end">
                      <button
                        className="btn primary"
                        disabled={busy || !proposerName.trim() || !title.trim() || (kind === "schedule" && (!dateVal || !startVal || !endVal))}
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
