import { useEffect, useState, type FormEvent } from "react";
import { Download, Pencil } from "lucide-react";
import { api } from "../api";
import { useAgentPage, useApp } from "../ctx";
import { TripVisibilityPreference } from "./TripFileVisibility";
import { tzCity } from "../time";
import type { Agent } from "../types";
import { Modal, Seg, Select } from "../ui";
import { useUiState } from "../uiCache";
import { companionThumbUrl, MascotAvatar } from "./MascotAvatar";
import { ChevronDownIcon, CopyIcon } from "./Icons";
import { MemoryDuty } from "./MemoryDuty";
import { PwaCenterCard } from "./PwaCenterCard";
import { TrashButton } from "./TrashModal";

type Tab = "seats" | "finops" | "time" | "memory";

function Seat({ agent, expanded, onToggle }: { agent: Agent; expanded: boolean; onToggle: () => void }) {
  const { state, t, b, run, skin } = useApp();
  const patch = (body: Record<string, string>) => run(() => api(`/api/agents/${agent.id}`, "PATCH", body));
  const curAnimal = state.mascots.animals.find((a) => a.id === agent.animal_id);
  const minimal = skin === "minimal";
  return (
    <article className="card seat">
      <header>
        <MascotAvatar
          url={agent.avatar_url}
          animal={agent.animal_id}
          artStyle="cel"
          variant="full"
          pose="sit"
          name={agent.name}
          size={minimal ? 42 : 82}
          status="idle"
        />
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
      {!minimal && (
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
                      <img src={companionThumbUrl(a.id, "cel")} alt={b(a.name)} width={40} height={40} loading="lazy" />
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}
        </>
      )}
    </article>
  );
}

export function AgentsView() {
  const { state, t, b, locale, run, setHome, setSecondary, openQuickImport, toast, perchCompact, setPerchCompact, skin, setSkin, minimalTone, setMinimalTone, deviceSkinPin, setDeviceSkinPin } = useApp();
  const [tab, setTab] = useUiState<Tab>(state.user.id, "agents.tab", "seats");
  useAgentPage({ tab });
  const [openSeat, setOpenSeat] = useState<number | null>(null);
  const [editRouteSeat, setEditRouteSeat] = useState<Agent | null>(null);
  const [webhooks, setWebhooks] = useState<Record<number, string>>({});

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
        <Seg value={tab} label={t("navAgents")} onChange={setTab} options={[
          { id: "seats", label: t("tabSeats") },
          { id: "finops", label: t("tabFinops"), shortLabel: t("tabFinopsShort") },
          { id: "time", label: t("tabTime"), shortLabel: t("tabTimeShort") },
          { id: "memory", label: t("tabMemoryDuty") },
        ]} />
        <div className="grow" />
        <TrashButton cabin="agents" compact />
      </div>

      {tab === "memory" && <MemoryDuty />}

      {tab === "seats" && (
        <div className="grid-2 seats">
          {state.agents.map((a) => (
            <Seat key={a.id} agent={a} expanded={openSeat === a.id} onToggle={() => setOpenSeat(openSeat === a.id ? null : a.id)} />
          ))}
        </div>
      )}

      {tab === "finops" && (
        <div className="stack-lg">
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
            <div className="table-wrap">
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
                      <td className="tnum">¥{a.today_cost_cny.toFixed(3)}</td>
                      <td className="tnum">¥{a.monthly_budget_cny.toFixed(0)}</td>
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
              <div className="field">
                <span>{t("perchSizeLabel")}</span>
                <div className="row-gap wrap" role="radiogroup" aria-label={t("perchSizeLabel")}>
                  {[true, false].map((small) => (
                    <label className="row-gap small perch-size-option" key={String(small)}>
                      <input type="radio" name="perch-size" checked={perchCompact === small} onChange={() => setPerchCompact(small)} />
                      {t(small ? "perchSmall" : "perchLarge")}
                    </label>
                  ))}
                </div>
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
              <button type="button" className="btn sm" onClick={() => void testBriefing()}>{t("testBriefing")}</button>
            </div>
            {state.channels.map((c) => (
              <div key={c.id} className="list-row">
                <strong className="grow">{c.label}</strong>
                <label className="switch"><input type="checkbox" checked={c.enabled} onChange={(e) => run(() => api(`/api/channels/${c.id}`, "PATCH", { enabled: e.target.checked }))} /> {t("enabled")}</label>
                <label className="switch"><input type="checkbox" checked={c.respect_focus_dnd} onChange={(e) => run(() => api(`/api/channels/${c.id}`, "PATCH", { respect_focus_dnd: e.target.checked }))} /> {t("respectDnd")}</label>
                {c.enabled && (
                  <input
                    className="webhook-in"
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
                    <strong>{lg.provider}</strong> · {lg.title} <span className="muted">({lg.status} · {lg.detail})</span>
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
