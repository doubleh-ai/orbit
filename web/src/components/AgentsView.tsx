import { CabinSectionNav } from "./CabinSectionNav";
import { useEffect, useState, type FormEvent } from "react";
import { ArrowUpRight, Check, ChevronLeft, ChevronRight, Download, Pencil, ZoomIn } from "lucide-react";
import { api } from "../api";
import { useAgentPage, useApp } from "../ctx";
import { GoogleConnections } from "./GoogleConnections";
import { TripVisibilityPreference } from "./TripFileVisibility";
import { tzCity } from "../time";
import type { Agent } from "../types";
import { Modal, Seg, Select, Switch } from "../ui";
import { useUiState } from "../uiCache";
import { setCompanionEdition, useCompanionEdition } from "../companionEdition";
import { getCompanionMotion } from "./CompanionMotion";
import { CompanionThumbnail, MascotAvatar } from "./MascotAvatar";
import { ChevronDownIcon, CopyIcon } from "./Icons";
import { MemoryDuty } from "./MemoryDuty";
import { PwaCenterCard } from "./PwaCenterCard";
import { useActionBus } from "./OrbitActionBus";
import "./ConversationPicker.css";

type Tab = "seats" | "finops" | "time" | "memory";

function IllustratedPicker({ agent, onClose }: { agent: Agent; onClose: () => void }) {
  const { state, t, b, run } = useApp();
  const animals = state.mascots.animals;
  const [preview, setPreview] = useState(agent.animal_id);
  const [saving, setSaving] = useState(false);
  const index = Math.max(0, animals.findIndex((item) => item.id === preview));
  const selected = animals[index];
  if (!selected) return null;
  const current = selected.id === agent.animal_id;
  const step = (by: number) => {
    if (!saving) setPreview(animals[(index + by + animals.length) % animals.length].id);
  };
  async function apply() {
    if (saving || current) return;
    setSaving(true);
    const success = await run(async () => {
      await api(`/api/agents/${agent.id}`, "PATCH", { animal_id: selected.id });
      return true;
    });
    setSaving(false);
    if (success) onClose();
  }
  return (
    <Modal title={t("illustratedPick", { name: agent.name })} closeLabel={t("close")} onClose={onClose}>
      <div className="illustrated-picker" onKeyDown={(event) => {
        if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
        event.preventDefault();
        step(event.key === "ArrowRight" ? 1 : -1);
      }}>
        <div className="illustrated-stage">
          <button type="button" className="icon-btn" aria-label={t("previousAnimal")} disabled={saving} onClick={() => step(-1)}><ChevronLeft size={18} /></button>
          <div className="companion-closeup">
            <MascotAvatar key={selected.id} animal={selected.id} name={b(selected.name)} variant="full"
              shape="floating" size={320} ring={false} motionMode="closeup" />
          </div>
          <button type="button" className="icon-btn" aria-label={t("nextAnimal")} disabled={saving} onClick={() => step(1)}><ChevronRight size={18} /></button>
        </div>
        <div className="illustrated-caption" aria-live="polite" aria-atomic="true">
          <strong>{b(selected.name)}</strong>
          <span>{String(index + 1).padStart(2, "0")} / {animals.length}</span>
        </div>
        <div className="animals" role="group" aria-label={t("pickAnimal")}>
          {animals.map((a) => (
            <button key={a.id} type="button" className="animal" title={b(a.name)} disabled={saving}
              aria-pressed={selected.id === a.id} data-on={selected.id === a.id} onClick={() => setPreview(a.id)}>
              <CompanionThumbnail animal={a.id} alt={b(a.name)} width={40} height={40} />
            </button>
          ))}
        </div>
        <div className="illustrated-actions">
          <button type="button" className="btn" onClick={onClose}>{t("close")}</button>
          <button type="button" className={current ? "btn" : "btn primary"} onClick={apply} disabled={saving || current}>
            <Check size={15} />{current ? t("currentAnimal") : t("applyAnimal", { name: agent.name })}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function Seat({ agent, expanded, onToggle }: { agent: Agent; expanded: boolean; onToggle: () => void }) {
  const { state, t, b, run, skin } = useApp();
  const patch = (body: Record<string, string>) => run(() => api(`/api/agents/${agent.id}`, "PATCH", body));
  const [closeup, setCloseup] = useState(false);
  const curAnimal = state.mascots.animals.find((a) => a.id === agent.animal_id);
  const minimal = skin === "minimal";
  const edition = useCompanionEdition();
  const motion = getCompanionMotion(agent.animal_id);
  const closeupLabel = edition === "story" ? t("storyCloseup", { name: curAnimal ? b(curAnimal.name) : agent.name })
    : motion && t(motion.closeupLabel);
  const portrait = (
    <MascotAvatar
      url={agent.avatar_url}
      animal={agent.animal_id}
      artStyle="cel"
      variant="full"
      pose="sit"
      motionMode="still"
      shape="medallion"
      name={agent.name}
      size={minimal ? 42 : 82}
      status="idle"
    />
  );
  return (
    <article className="card seat" data-edition={minimal ? undefined : edition}>
      <header>
        {closeupLabel && !minimal ? (
          <button type="button" className="seat-portrait" aria-label={closeupLabel} title={closeupLabel}
            aria-haspopup="dialog" onClick={() => setCloseup(true)}>
            {portrait}
            <span><ZoomIn size={13} aria-hidden="true" /></span>
          </button>
        ) : portrait}
        <div className="grow seat-meta">
          <div className="row-gap wrap">
            <h3>{agent.name}</h3>
            {!minimal && curAnimal && <span className="badge">{b(curAnimal.name)}</span>}
          </div>
          <p className="muted small">{b(agent.role)}</p>
          <p className="small">{b(agent.charter)}</p>
          <div className="chips">{agent.connectors.map((c) => <span key={c} className="chip">{c}</span>)}</div>
        </div>
      </header>
      <div className="field">{t("gear")}
        <Seg value={agent.gear} label={t("gear")} onChange={(g) => patch({ autonomy_gear: g })}
          options={(["shadow", "copilot", "autopilot"] as const).map((g) => ({ id: g, label: t(`gear_${g}`) }))} />
      </div>
      {!minimal && edition === "story" && (
        <button type="button" className="seat-toggle" aria-haspopup="dialog" onClick={() => setCloseup(true)}>
          <span>{t("browseIllustrations")}</span><ArrowUpRight size={15} />
        </button>
      )}
      {!minimal && edition === "classic" && (
        <>
          <button type="button" className="seat-toggle" aria-expanded={expanded} onClick={onToggle}>
            <span>{expanded ? t("collapseMascot") : t("customizeMascot")}</span>
            <span className="select-chev"><ChevronDownIcon size={14} /></span>
          </button>
          {expanded && (
            <div className="seat-drawer stack">
              <div className="field">{t("pickAnimal")}
                <div className="animals" role="listbox" aria-label={t("pickAnimal")}>
                  {state.mascots.animals.map((a) => (
                    <button type="button" key={a.id} role="option" aria-selected={agent.animal_id === a.id} title={b(a.name)} className="animal" data-on={agent.animal_id === a.id}
                      onClick={() => patch({ animal_id: a.id })}>
                      <CompanionThumbnail animal={a.id} alt={b(a.name)} width={40} height={40} loading="lazy" />
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}
        </>
      )}
      {closeup && !minimal && edition === "story" && <IllustratedPicker agent={agent} onClose={() => setCloseup(false)} />}
      {closeup && !minimal && edition === "classic" && closeupLabel && (
        <Modal title={closeupLabel} closeLabel={t("close")} onClose={() => setCloseup(false)}>
          <div className="companion-closeup">
            <MascotAvatar animal={agent.animal_id} name={curAnimal ? b(curAnimal.name) : agent.name} variant="full"
              shape="floating" size={edition === "classic" && agent.animal_id === "westie" ? 240 : 320} ring={false} motionMode="closeup" />
          </div>
        </Modal>
      )}
    </article>
  );
}

export function AgentsView() {
  const { state, t, b, locale, run, offline, setHome, setSecondary, openQuickImport, toast, skin, setSkin, minimalTone, setMinimalTone, deviceSkinPin, setDeviceSkinPin } = useApp();
  const actionBus = useActionBus();
  const [tab, setTab] = useUiState<Tab>(state.user.id, "agents.tab", "seats");
  useAgentPage({ tab });
  const policy = state.notification_policy;
  const savePolicy = (patch: Partial<NonNullable<typeof policy>>) =>
    run(() => api("/api/notifications/policy", "PATCH", {...policy,...patch}));
  const edition = useCompanionEdition();
  const [openSeat, setOpenSeat] = useState<number | null>(null);
  const [editRouteSeat, setEditRouteSeat] = useState<Agent | null>(null);
  const [webhooks, setWebhooks] = useState<Record<number, string>>({});

  useEffect(() => {
    const open = () => setTab("time");
    window.addEventListener("orbit:google", open);
    return () => window.removeEventListener("orbit:google", open);
  }, [setTab]);

  useEffect(() => {
    try {
      const f = sessionStorage.getItem("orbit.focus_agents_tab") as Tab | null;
      if (f && ["seats", "finops", "time", "memory"].includes(f)) {
        sessionStorage.removeItem("orbit.focus_agents_tab");
        setTab(f);
      }
    } catch { /* ignore */ }
  }, []);
  const tz = state.timezones;
  const icsUrl = `${window.location.origin}${state.user.ics_path}`;
  const totalToday = state.agents.reduce((acc, a) => acc + a.today_cost_cny, 0);
  const totalBudget = state.agents.reduce((acc, a) => acc + a.monthly_budget_cny, 0);
  const testBriefing = async () => {
    const ok = await run(() => api("/api/notifications/test-briefing", "POST"));
    if (ok) toast(t("briefingSent"));
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(icsUrl);
      toast(t("copied"));
    } catch {
      toast(icsUrl);
    }
  };
  return (
    <div className="stack-lg">
      <div className="agents-nav row-gap wrap">
        <CabinSectionNav><div className="agent-section-list"><Seg value={tab} label={t("navAgents")} onChange={setTab} options={[
          { id: "seats", label: t("tabSeats"), shortLabel: t("agentSeatsCompact") },
          { id: "time", label: t("tabTime"), shortLabel: t("agentTimeCompact") },
          { id: "memory", label: t("tabMemoryDuty"), shortLabel: t("agentMemoryCompact") },
          { id: "finops", label: t("agentAdvancedTab") },
        ]} /></div></CabinSectionNav>
      </div>

      {tab === "memory" && <MemoryDuty />}

      {tab === "seats" && skin !== "minimal" && (
        <div className="companion-edition" data-edition={edition}>
          <div>
            <strong>{t("companionEdition")}</strong>
            <p className="small muted">{t(edition === "story" ? "companionStoryHint" : "companionClassicHint")}</p>
          </div>
          <Seg label={t("companionEdition")} value={edition} onChange={setCompanionEdition} options={[
            { id: "story", label: t("companionStory") }, { id: "classic", label: t("companionClassic") },
          ]} />
        </div>
      )}
      {tab === "seats" && (
        <div className="grid-2 seats">
          {state.agents.map((a) => (
            <Seat key={a.id} agent={a} expanded={openSeat === a.id} onToggle={() => setOpenSeat(openSeat === a.id ? null : a.id)} />
          ))}
        </div>
      )}

      {tab === "finops" && (
        <div className="stack-lg">
          <section className="card pad stack">
            <div className="row-gap wrap">
              <h3 className="grow">{t("agentActionMode")}</h3>
              <Seg value={actionBus.execMode} label={t("agentActionMode")} onChange={actionBus.setExecMode}
                options={[{ id: "fast", label: t("execFast") }, { id: "guided", label: t("execGuided") }]} />
            </div>
            <p className="small muted">{t(actionBus.execMode === "guided" ? "execGuidedHint" : "execFastHint")}</p>
            {actionBus.execMode === "guided" && <p className="small muted">{t("agentActionNote")}</p>}
          </section>
          <section className="card metric-strip metric-strip-3">
            <div className="metric-cell">
              <div className="metric-lbl"><span>{t("finopsActiveSeats")}</span></div>
              <div className="metric-val tnum">{state.agents.length}</div>
            </div>
            <div className="metric-cell">
              <div className="metric-lbl"><span>{t("finopsTotalToday")}</span></div>
              <div className="metric-val tnum">¥{totalToday.toFixed(2)}</div>
            </div>
            <div className="metric-cell">
              <div className="metric-lbl"><span>{t("finopsTotalBudget")}</span></div>
              <div className="metric-val tnum">¥{totalBudget.toFixed(0)}</div>
            </div>
          </section>
          <section className="card pad stack">
            <div className="row-gap wrap">
              <div className="grow">
                <h3>{t("finops")}</h3>
                <p className="muted small">{b(state.llm_gateway.label)}</p>
              </div>
              <span className={`badge ${state.llm_gateway.mode === "live_gateway" ? "shield" : ""}`}>{state.llm_gateway.provider}</span>
            </div>
            <div className="table-wrap finops-wrap">
              <table className="finops-table">
                <thead><tr><th>{t("seat")}</th><th>{t("route")}</th><th>{t("costToday")}</th><th>{t("budgetMonth")}</th><th /></tr></thead>
                <tbody>
                  {state.agents.map((a) => (
                    <tr key={a.id}>
                      <td><span className="who"><MascotAvatar url={a.avatar_url} name={a.name} size={24} ring={false} /> {a.name}</span></td>
                      <td className="tnum">
                        <span>{a.effective_model || a.primary_model}</span>
                        {a.primary_model && a.effective_model && a.primary_model !== a.effective_model && (
                          <small className="muted finops-route-sub">({a.primary_model})</small>
                        )}
                      </td>
                      <td className="tnum"><span className="finops-label" aria-hidden="true">{t("costToday")}</span>¥{a.today_cost_cny.toFixed(3)}</td>
                      <td className="tnum"><span className="finops-label" aria-hidden="true">{t("budgetMonth")}</span>¥{a.monthly_budget_cny.toFixed(0)}</td>
                      <td>
                        <button type="button" className="icon-btn" title={t("seatEditRoute")} aria-label={t("seatEditRoute")} onClick={() => setEditRouteSeat(a)}>
                          <Pencil size={14} strokeWidth={1.65} aria-hidden="true" />
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {editRouteSeat && <SeatRouteModal agent={editRouteSeat} onClose={() => setEditRouteSeat(null)} />}
            {state.llm_ledger.length > 0 && (
              <div className="stack">
                <h4 className="small muted">{t("recentLedger")}</h4>
                <div className="list">
                  {state.llm_ledger.slice(0, 6).map((r) => (
                    <div key={r.id} className="list-row">
                      <span className="badge">{r.agent_slug}</span>
                      <span className="small tnum muted">{r.model}</span>
                      <span className="grow small">{r.summary}</span>
                      <span className="small tnum">¥{r.cost_cny.toFixed(4)}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      {tab === "time" && <GoogleConnections key={state.user.id}/>}
      {tab === "time" && (
        <div className="grid-2">
          <div className="stack-lg">
            <section className="card pad stack">
              <h3>{t("skinSyncTitle")}</h3>
              <p className="muted small">{t("skinSyncHint")}</p>
              <div className="field"><span>{t("skinLabel")}</span>
                <Seg
                  value={skin}
                  label={t("skinLabel")}
                  onChange={setSkin}
                  options={[
                    { id: "companion", label: t("skinCompanion") },
                    { id: "minimal", label: t("skinMinimal") },
                  ]}
                />
              </div>
              {skin === "minimal" && (
                <div className="field"><span>{t("minimalToneLabel")}</span>
                  <Seg
                    value={minimalTone}
                    label={t("minimalToneLabel")}
                    onChange={setMinimalTone}
                    options={[
                      { id: "graphite", label: t("minimalToneGraphite") },
                      { id: "stone", label: t("minimalToneStone") },
                    ]}
                  />
                </div>
              )}
              <div className="field"><span>{t("skinScopeLabel")}</span>
                <Seg
                  value={deviceSkinPin ? "device" : "account"}
                  label={t("skinScopeLabel")}
                  onChange={(scope) => setDeviceSkinPin(scope === "device" ? skin : null)}
                  options={[
                    { id: "account", label: t("skinScopeAccount") },
                    { id: "device", label: t("skinScopeDevice") },
                  ]}
                />
              </div>
            </section>
            <section className="card pad stack">
              <h3>{t("zonesTitle")}</h3>
              <div className="field"><span>{t("homeZone")}</span>
                <Select ariaLabel={t("homeZone")} value={tz.home.tz} onChange={setHome} options={tz.catalog.map((c) => ({ value: c.tz, label: `${tzCity(c, locale)} · ${c.tz} · ${c.offset}` }))} />
              </div>
              <div className="field"><span>{t("secondaryZone")}</span>
                <Select ariaLabel={t("secondaryZone")} value={tz.secondary.tz} onChange={setSecondary} options={tz.catalog.map((c) => ({ value: c.tz, label: `${tzCity(c, locale)} · ${c.tz} · ${c.offset}` }))} />
              </div>
              <p className="muted small">{t("quietHint", { range: state.user.quiet_hours })}</p>
              <div className="field">{t("icsTitle")}
                <div className="copy-row"><code>{icsUrl}</code><button type="button" className="btn sm" onClick={copy}><CopyIcon size={14} /> {t("copy")}</button></div>
                <small className="muted">{t("icsHint")}</small>
              </div>
            </section>
            <section className="card pad stack">
              <h3>{t("dataSovereignty")}</h3>
              <TripVisibilityPreference />
              <div>
                <a className="btn" href="/api/me/export.json" download>
                  <Download size={16} strokeWidth={1.65} aria-hidden="true" /> {t("exportMyData")}
                </a>
              </div>
            </section>
          </div>
          <div className="stack-lg">
            <PwaCenterCard onOpenQuickImport={openQuickImport} />
            <section className="card pad stack channels-card">
            <div className="row-gap wrap">
              <div className="grow">
                <h3>{t("channelsTitle")}</h3>
                <p className="muted small">{t("channelsHint")}</p>
              </div>
              <button type="button" className="btn sm" disabled={offline} onClick={() => void testBriefing()}>{t("testBriefing")}</button>
            </div>
            {policy && <div className="stack channel-policy">
              <label className="switch">{t("careSummary")}<Switch label={t("careSummary")} disabled={offline} checked={policy.summary_only} onChange={(summary_only) => void savePolicy({summary_only})} /></label>
              <div className="field"><span>{t("careUrgent")}</span>
                <Select ariaLabel={t("careUrgent")} disabled={offline} value={policy.urgent} onChange={(v) => void savePolicy({urgent:v as typeof policy.urgent})}
                  options={["all","travel","none"].map((value) => ({value,label:t(`care_${value}`)}))} />
              </div>
              {state.notification_logs.slice(0, 3).some((l) => ["delivery_unknown","failed","retry_pending"].includes(l.status)) && <small>{t("careHelp")}</small>}
            </div>}
            <small className="muted">{t("webhookFallback")}</small>
            {state.channels.map((c) => (
              <div key={c.id} className="list-row">
                <strong className="grow">{c.label}</strong>
                <label className="switch"><Switch label={c.label + " · " + t("enabled")} disabled={offline} checked={c.enabled} onChange={(enabled) => void run(() => api(`/api/channels/${c.id}`, "PATCH", {enabled}))} /> {t("enabled")}</label>
                <label className="switch"><Switch label={c.label + " · " + t("respectDnd")} disabled={offline} checked={c.respect_focus_dnd} onChange={(respect_focus_dnd) => void run(() => api(`/api/channels/${c.id}`, "PATCH", {respect_focus_dnd}))} /> {t("respectDnd")}</label>
                {c.enabled && (
                  <input
                    className="webhook-in" disabled={offline}
                    value={webhooks[c.id] ?? c.webhook_url ?? ""}
                    onChange={(e) => setWebhooks({ ...webhooks, [c.id]: e.target.value })}
                    onBlur={() => {
                      const val = (webhooks[c.id] ?? c.webhook_url ?? "").trim();
                      if (val !== (c.webhook_url ?? "")) void run(() => api(`/api/channels/${c.id}`, "PATCH", { webhook_url: val }));
                    }}
                    placeholder={t("webhookPh")}
                    aria-label={`${c.label} webhook`}
                  />
                )}
              </div>
            ))}
            {state.notification_logs.length > 0 && (
              <div className="stack">
                {state.notification_logs.slice(0, 3).map((lg) => (
                  <div key={lg.id} className="notice small">
                    <strong>{lg.provider}</strong> · {lg.title} <span className="muted">({["retry_pending","delivery_unknown","summary_queued","failed","accepted"].includes(lg.status) ? t(`care_${lg.status}`) : lg.status} · {new Date(lg.created_at * 1000).toLocaleString(locale)})</span>
                  </div>
                ))}
              </div>
            )}
            </section>
          </div>
        </div>
      )}
    </div>
  );
}

function SeatRouteModal({ agent, onClose }: { agent: Agent; onClose: () => void }) {
  const { t, run, toast } = useApp();
  const [primaryModel, setPrimaryModel] = useState(agent.primary_model || "");
  const [fallbackModel, setFallbackModel] = useState(agent.fallback_model || "");
  const [budget, setBudget] = useState(String(agent.monthly_budget_cny ?? 10));

  async function save(e: FormEvent) {
    e.preventDefault();
    const ok = await run(() => api(`/api/agents/${agent.id}`, "PATCH", {
      primary_model: primaryModel.trim(),
      fallback_model: fallbackModel.trim(),
      monthly_budget_cny: Math.max(0, Number(budget) || 0),
    }));
    if (ok) { toast(t("workSave")); onClose(); }
  }

  return (
    <Modal title={`${agent.name} · ${t("seatEditRoute")}`} closeLabel={t("close")} onClose={onClose}>
      <form className="stack" onSubmit={(e) => void save(e)}>
        <label className="field">
          <span>{t("seatPrimaryModel")}</span>
          <input value={primaryModel} onChange={(e) => setPrimaryModel(e.target.value)} placeholder={t("seatModelPh")} maxLength={80} />
        </label>
        <label className="field">
          <span>{t("seatFallbackModel")}</span>
          <input value={fallbackModel} onChange={(e) => setFallbackModel(e.target.value)} placeholder={t("seatModelPh")} maxLength={80} />
        </label>
        <label className="field">
          <span>{t("budgetMonth")} (CNY)</span>
          <input type="number" step="1" min="0" value={budget} onChange={(e) => setBudget(e.target.value)} required />
        </label>
        <div className="row-gap end">
          <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
          <button className="btn primary">{t("workSave")}</button>
        </div>
      </form>
    </Modal>
  );
}
