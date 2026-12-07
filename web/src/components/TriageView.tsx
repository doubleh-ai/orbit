import { useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { longDate, toMinutes } from "../time";
import { Empty } from "../ui";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { CheckIcon, ClockIcon, GlobeIcon, ShieldIcon, TriageIcon } from "./Icons";

export function TriageView() {
  const { state, t, b, locale, run, go, openDock } = useApp();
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
  const decide = (id: number, action: "approve" | "snooze" | "dismiss") =>
    run(() => api(`/api/triage/${id}/decide`, "POST", { action }));

  return (
    <div className="stack-lg">
      <section>
        <h2 className="greet">{t("greet", { name: state.user.display_name })}</h2>
        <p className="muted">{longDate(state.today, locale)} · {t("pendingN", { n: actions.length })}</p>
      </section>

      <section className="kpis" aria-label={t("kpiLabel")}>
        <div className="kpi">
          <span className="kpi-ic"><TriageIcon size={18} /></span>
          <div><div className="kpi-v tnum">{actions.length}</div><div className="kpi-l">{t("kpiApprovals")}</div></div>
        </div>
        <div className="kpi">
          <span className="kpi-ic"><ClockIcon size={18} /></span>
          <div className="grow">
            <div className="kpi-v tnum">{planned.toFixed(1)}<small> / {limit}{t("hrs")}</small></div>
            <div className="bar"><i data-over={planned > limit} style={{ width: `${pct}%` }} /></div>
            <div className="kpi-l">{t("kpiCapacity")}</div>
          </div>
        </div>
        <div className="kpi">
          <span className="kpi-ic"><GlobeIcon size={18} /></span>
          <div>
            <div className="kpi-v tnum">{overlap ? `${overlap.start}–${overlap.end}` : "—"}</div>
            <div className="kpi-l">{t("kpiOverlap")} · {state.timezones.home.city}</div>
          </div>
        </div>
        <button type="button" className="kpi kpi-btn" onClick={() => go("trips")}>
          <span className="kpi-ic"><ShieldIcon size={18} /></span>
          <div>
            <div className="kpi-v">{shield ? (shield.active ? t("shieldActive") : t("shieldIn", { n: shield.days_until })) : t("shieldNone")}</div>
            <div className="kpi-l">{shield ? b(shield.destination) : t("kpiShield")}</div>
          </div>
        </button>
      </section>

      <section>
        <div className="sec-hd"><h3>{t("crew")}</h3><span className="muted">{t("crewHint")}</span></div>
        <div className="crew-strip">
          {state.agents.map((a) => {
            const working = state.schedule.some((s) => s.agent === a.slug && toMinutes(s.start) <= nowMin && nowMin < toMinutes(s.end));
            return (
              <button type="button" key={a.id} className="crew-chip" onClick={() => openDock("direct")}>
                <MascotAvatar url={a.avatar_url} name={a.name} size={44} status={working ? "working" : "idle"} />
                <span className="crew-meta">
                  <strong>{a.name}</strong>
                  <small>{b(a.role)}</small>
                  <em data-on={working}>{working ? t("statusWorking") : t(`gear_${a.gear}`)}</em>
                </span>
              </button>
            );
          })}
        </div>
      </section>

      <section>
        <div className="sec-hd"><h3 className="warn">{t("actionReq")}</h3></div>
        <div className="grid-2">
          {actions.length === 0 && <Empty><CheckIcon size={18} /> {t("inboxZero")}</Empty>}
          {actions.map((i) => {
            const agent = agents[i.agent];
            return (
              <article key={i.id} className="card prep">
                <header className="prep-hd">
                  {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={34} ring={false} /> : <Monogram name={i.agent} size={34} />}
                  <div><strong>{agent?.name ?? i.agent.charAt(0).toUpperCase() + i.agent.slice(1)}</strong><small>{t(`kind_${i.kind}`)}</small></div>
                </header>
                <h4>{b(i.title)}</h4>
                <ul className="bullets">{i.bullets[locale].map((line) => <li key={line}>{line}</li>)}</ul>
                <div className="row-gap wrap">
                  <button type="button" className="btn primary" onClick={() => decide(i.id, "approve")}>
                    {i.kind === "milestone_approval" ? t("approve") : t("approveSlot")}
                  </button>
                  <button type="button" className="btn" onClick={() => decide(i.id, "snooze")}>{t("snooze")}</button>
                  <button type="button" className="btn ghost" onClick={() => decide(i.id, "dismiss")}>{t("dismiss")}</button>
                </div>
              </article>
            );
          })}
        </div>
      </section>

      <section>
        <div className="sec-hd"><h3>{t("briefings")}</h3></div>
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
