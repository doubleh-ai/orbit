import { useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { longDate, toMinutes } from "../time";
import { Empty } from "../ui";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { ClockIcon, GlobeIcon, ShieldIcon, TriageIcon } from "./Icons";

export function TriageView() {
  const { state, t, b, locale, run, go, openDock, openRitual, toast } = useApp();
  const [pulseOpen, setPulseOpen] = useState(false);
  const agents = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  const actions = state.triage.filter((i) => i.tier === "action");
  const briefs = state.triage.filter((i) => i.tier === "briefing");
  const pulses = state.triage.filter((i) => i.tier === "pulse");
  const { planned, limit } = state.capacity;
  const pct = Math.min(100, Math.round((planned / limit) * 100));
  const nowMin = toMinutes(state.timezones.home.local_time);
  const overlap = state.timezones.overlap_team[0] ?? state.timezones.overlap_secondary[0];
  const shield = state.travel_shield;
  const isQuiet = state.timezones.home.state === "quiet";
  const decide = (id: number, action: "approve" | "snooze" | "dismiss") =>
    run(() => api(`/api/triage/${id}/decide`, "POST", { action }));
  const syncPrism = async () => {
    const res = await run(() => api<{ message?: { zh: string; en: string } }>("/api/bridge/prism/sync", "POST"));
    if (res) toast(res.message ? res.message[locale] : t("prismSynced"));
  };

  return (
    <div className="stack-lg">
      <section className="triage-mast row-gap wrap">
        <div className="grow">
          <h2 className="greet">{t("greet", { name: state.user.display_name })}</h2>
          <p className="muted">{longDate(state.today, locale)} · {t("pendingN", { n: actions.length })}</p>
        </div>
        <div className="row-gap wrap">
          <button type="button" className="btn sm" data-ritual="kickoff" onClick={() => openRitual("kickoff")}>{t("morningKickoff")}</button>
          <button type="button" className="btn ghost sm" data-ritual="shutdown" onClick={() => openRitual("shutdown")}>{t("eveningShutdown")}</button>
        </div>
      </section>

      <section className="card metric-strip" aria-label={t("kpiLabel")}>
        <div className="metric-cell">
          <div className="metric-lbl"><TriageIcon size={14} /><span>{t("kpiApprovals")}</span></div>
          <div className="metric-val tnum">{actions.length}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><ClockIcon size={14} /><span>{t("kpiCapacity")}</span></div>
          <div className="metric-val tnum">{planned.toFixed(1)}<small> / {limit}{t("hrs")}</small></div>
          <div className="bar"><i data-over={planned > limit} style={{ width: `${pct}%` }} /></div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><GlobeIcon size={14} /><span>{t("kpiOverlap")} · {state.timezones.home.city}</span></div>
          <div className="metric-val tnum">{overlap ? `${overlap.start}–${overlap.end}` : "—"}</div>
        </div>
        <button type="button" className="metric-cell metric-btn" onClick={() => go("trips")}>
          <div className="metric-lbl"><ShieldIcon size={14} /><span>{shield ? b(shield.destination) : t("kpiShield")}</span></div>
          <div className="metric-val">{shield ? (shield.active ? t("shieldActive") : t("shieldIn", { n: shield.days_until })) : t("shieldNone")}</div>
        </button>
      </section>

      <section>
        <div className="sec-hd"><h3>{t("crew")}</h3><span className="muted small">{t("crewHint")}</span></div>
        <div className="crew-strip">
          {state.agents.map((a) => {
            const working = state.schedule.some((s) => s.agent === a.slug && toMinutes(s.start) <= nowMin && nowMin < toMinutes(s.end));
            return (
              <button type="button" key={a.id} className="crew-chip" data-agent={a.slug} onClick={() => openDock("direct", a.slug)}>
                <span className="crew-avatar">
                  <MascotAvatar url={a.avatar_url} name={a.name} size={38} status={isQuiet ? "resting" : actions.length === 0 && a.slug === "navi" ? "celebrate" : working ? "working" : "idle"} />
                </span>
                <span className="crew-meta">
                  <span className="crew-name"><strong>{a.name}</strong><em data-on={working}>{working ? t("statusWorking") : t(`gear_${a.gear}`)}</em></span>
                  <small>{b(a.role)}</small>
                </span>
              </button>
            );
          })}
        </div>
      </section>

      <section>
        <div className="sec-hd"><h3 className="warn">{t("actionReq")}</h3></div>
        <div className="grid-2 decision-grid">
          {actions.length === 0 && (
            <div className="decision-empty">
              <svg width="36" height="36" viewBox="0 0 36 36" fill="none" stroke="currentColor" strokeWidth="1.65"
                strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M8 16h6l2.5 3h3l2.5-3h6v9a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2zM8 16l4-7h12l4 7M15 23h6" />
                <path d="M18 4v2m-7 0 1.5 1.5M25 6l-1.5 1.5" />
              </svg>
              <p>{t("inboxZero")}</p>
            </div>
          )}
          {actions.map((i) => {
            const agent = agents[i.agent];
            return (
              <article key={i.id} className="card prep">
                <header className="prep-hd">
                  {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={32} ring={false} /> : <Monogram name={i.agent} size={32} />}
                  <strong className="grow">{agent?.name ?? i.agent.charAt(0).toUpperCase() + i.agent.slice(1)}</strong>
                  <span className="badge">{t(`kind_${i.kind}`)}</span>
                </header>
                <h4>{b(i.title)}</h4>
                <ul className="bullets">{i.bullets[locale].map((line) => <li key={line}>{line}</li>)}</ul>
                <div className="row-gap wrap prep-acts">
                  <button type="button" className="btn primary sm" onClick={() => decide(i.id, "approve")}>
                    {i.kind === "schedule_proposal" || i.kind === "meeting_proposal" || i.kind === "delegated_schedule" ? t("approveSlot") : t("approve")}
                  </button>
                  <button type="button" className="btn sm" onClick={() => decide(i.id, "snooze")}>{t("snooze")}</button>
                  <button type="button" className="btn ghost sm" onClick={() => decide(i.id, "dismiss")}>{t("dismiss")}</button>
                </div>
              </article>
            );
          })}
        </div>
      </section>

      <section>
        <div className="sec-hd">
          <h3>{t("briefings")}</h3>
          <div className="grow" />
          <button type="button" className="btn ghost sm" onClick={() => void syncPrism()}>{t("syncPrism")}</button>
        </div>
        <div className="card list">
          {briefs.length === 0 && <Empty>{t("nothingNew")}</Empty>}
          {briefs.map((i) => {
            const agent = agents[i.agent];
            return (
              <div key={i.id} className="list-row">
                {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={28} ring={false} /> : <Monogram name={i.agent} size={28} />}
                <span className="grow">{b(i.title)}</span>
                <button type="button" className="btn ghost sm" onClick={() => decide(i.id, "dismiss")}>{t("archive")}</button>
              </div>
            );
          })}
        </div>
      </section>

      <section>
        <button type="button" className="fold" aria-expanded={pulseOpen} onClick={() => setPulseOpen(!pulseOpen)}>
          <span className="chev" data-open={pulseOpen}>›</span> {t("pulse")}
          {pulses.map((p) => <span key={p.id} className="tnum badge">×{p.repeat}</span>)}
        </button>
        {pulseOpen && (
          <div className="card pad stack">
            <p className="muted">{t("pulseHint")}</p>
            <div className="chips">
              {state.channels.map((c) => <span key={c.id} className="chip" data-on={c.enabled}>{c.label}</span>)}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
