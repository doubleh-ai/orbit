import { useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { longDate, tzCity } from "../time";
import { useUiState } from "../uiCache";
import { Empty, useCountUp } from "../ui";
import { MascotAvatar, Monogram } from "./MascotAvatar";
import { ClockIcon, GlobeIcon, ShieldIcon, TriageIcon } from "./Icons";
import { TrashButton } from "./TrashModal";

export function TriageView() {
  const { state, t, b, locale, run, go, openRitual, openQuickImport, toast } = useApp();
  const [pulseOpen, setPulseOpen] = useUiState<boolean>(state.user.id, "triage.pulseOpen", false);
  const agents = Object.fromEntries(state.agents.map((a) => [a.slug, a]));
  const actions = state.triage.filter((i) => i.tier === "action");
  const briefs = state.triage.filter((i) => i.tier === "briefing");
  const pulses = state.triage.filter((i) => i.tier === "pulse");
  const { planned, limit } = state.capacity;
  const pct = Math.min(100, Math.round((planned / limit) * 100));
  const overlap = state.timezones.overlap_team[0] ?? state.timezones.overlap_secondary[0];
  const shield = state.travel_shield;
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const [leaving, setLeaving] = useState<Record<number, string>>({});
  const approvalsShown = Math.round(useCountUp(actions.length));
  const plannedShown = useCountUp(planned);
  const decide = async (id: number, action: "approve" | "snooze" | "dismiss") => {
    const reduce = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    setLeaving((prev) => ({ ...prev, [id]: action }));
    if (!reduce) await new Promise((resolve) => window.setTimeout(resolve, 170));
    const res = await run(() => api<{ status: string; trash_id?: number }>(`/api/triage/${id}/decide`, "POST", { action }));
    setLeaving((prev) => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
    if (action === "dismiss" && res?.trash_id) {
      toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    }
  };

  return (
    <div className="stack-lg">
      <section className="triage-mast row-gap wrap">
        <div className="grow">
          <h2 className="greet">{t("greet", { name: state.user.display_name })}</h2>
          <p className="muted">{longDate(state.today, locale)} · {t("pendingN", { n: actions.length })}</p>
        </div>
        <div className="row-gap wrap">
          <button type="button" className="btn primary sm" onClick={openQuickImport}>{t("pwaQuickImportBtn")}</button>
          <button type="button" className="btn sm" data-ritual="kickoff" onClick={() => openRitual("kickoff")}>{t("morningKickoff")}</button>
          <button type="button" className="btn ghost sm" data-ritual="shutdown" onClick={() => openRitual("shutdown")}>{t("eveningShutdown")}</button>
          <TrashButton cabin="triage" compact />
        </div>
      </section>

      <section className="card metric-strip" aria-label={t("kpiLabel")}>
        <div className="metric-cell">
          <div className="metric-lbl"><TriageIcon size={14} /><span>{t("kpiApprovals")}</span></div>
          <div className="metric-val tnum">{approvalsShown}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><ClockIcon size={14} /><span>{t("kpiCapacity")}</span></div>
          <div className="metric-val tnum">{plannedShown.toFixed(1)}<small> / {limit}{t("hrs")}</small></div>
          <div className="bar"><i data-over={planned > limit} style={{ width: `${pct}%` }} /></div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><GlobeIcon size={14} /><span>{t("kpiOverlap")} · {tzCity(state.timezones.home, locale)}</span></div>
          <div className="metric-val tnum">{overlap ? `${overlap.start}–${overlap.end}` : "—"}</div>
        </div>
        <button type="button" className="metric-cell metric-btn" onClick={() => go("trips")}>
          <div className="metric-lbl"><ShieldIcon size={14} /><span>{shield ? b(shield.destination) : t("kpiShield")}</span></div>
          <div className="metric-val">{shield ? (shield.active ? t("shieldActive") : t("shieldIn", { n: shield.days_until })) : t("shieldNone")}</div>
        </button>
      </section>

      <section>
        <div className="sec-hd"><h3 className="warn">{t("actionReq")}</h3>{actions.length > 0 && <span className="sec-count tnum">{actions.length}</span>}</div>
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
              <article key={i.id} className="card prep" data-leaving={leaving[i.id] || undefined}>
                <header className="prep-hd">
                  {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={32} ring={false} /> : <Monogram name={i.agent} size={32} />}
                  <strong className="grow">{agent?.name ?? i.agent.charAt(0).toUpperCase() + i.agent.slice(1)}</strong>
                  <span className="badge">{t(`kind_${i.kind}`)}</span>
                </header>
                <h4>{b(i.title)}</h4>
                <ul className="bullets">{i.bullets[locale].map((line) => <li key={line}>{line}</li>)}</ul>
                <div className="row-gap wrap prep-acts">
                  <button type="button" className="btn primary sm" onClick={() => void decide(i.id, "approve")}>
                    {i.kind === "friend_request"
                      ? t("connAcceptBtn")
                      : i.kind === "schedule_proposal" || i.kind === "meeting_proposal" || i.kind === "delegated_schedule"
                        ? t("approveSlot")
                        : t("approve")}
                  </button>
                  <button type="button" className="btn sm" onClick={() => void decide(i.id, "snooze")}>{t("snooze")}</button>
                  <button type="button" className="btn ghost sm" onClick={() => void decide(i.id, "dismiss")}>{t("dismiss")}</button>
                </div>
              </article>
            );
          })}
        </div>
      </section>

      <section>
        <div className="sec-hd">
          <h3>{t("briefings")}</h3>
          {briefs.length > 0 && <span className="sec-count tnum">{briefs.length}</span>}
        </div>
        <div className="card list">
          {briefs.length === 0 && <Empty>{t("nothingNew")}</Empty>}
          {briefs.map((i) => {
            const agent = agents[i.agent];
            return (
              <div key={i.id} className="list-row">
                {agent ? <MascotAvatar url={agent.avatar_url} name={agent.name} size={28} ring={false} /> : <Monogram name={i.agent} size={28} />}
                <span className="grow">{b(i.title)}</span>
                <button type="button" className="btn ghost sm" onClick={() => void decide(i.id, "dismiss")}>{t("archive")}</button>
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
