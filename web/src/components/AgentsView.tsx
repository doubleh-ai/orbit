import { useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import type { Agent } from "../types";
import { Seg, Select } from "../ui";
import { MascotAvatar } from "./MascotAvatar";
import { CopyIcon } from "./Icons";

type Tab = "seats" | "finops" | "time";

function Seat({ agent }: { agent: Agent }) {
  const { state, t, b, run } = useApp();
  const patch = (body: Record<string, string>) => run(() => api(`/api/agents/${agent.id}`, "PATCH", body));
  return (
    <article className="card seat">
      <header>
        <MascotAvatar url={agent.avatar_url} name={agent.name} size={84} status="idle" />
        <div className="grow">
          <h3>{agent.name}</h3>
          <p className="muted">{b(agent.role)}</p>
          <p className="small">{b(agent.charter)}</p>
          <div className="chips">{agent.connectors.map((c) => <span key={c} className="chip">{c}</span>)}</div>
        </div>
      </header>
      <div className="field">{t("gear")}
        <Seg value={agent.gear} label={t("gear")} onChange={(g) => patch({ autonomy_gear: g })}
          options={(["shadow", "copilot", "autopilot"] as const).map((g) => ({ id: g, label: t(`gear_${g}`) }))} />
      </div>
      <div className="field">{t("artStyle")}
        <Seg value={agent.avatar_style} label={t("artStyle")} onChange={(s) => patch({ avatar_style: s })}
          options={state.mascots.styles.map((s) => ({ id: s.id, label: b(s.name) }))} />
      </div>
      <div className="field">{t("pickAnimal")}
        <div className="animals" role="listbox" aria-label={t("pickAnimal")}>
          {state.mascots.animals.map((a) => (
            <button type="button" key={a.id} role="option" aria-selected={agent.animal_id === a.id} title={b(a.name)} className="animal" data-on={agent.animal_id === a.id}
              onClick={() => patch({ animal_id: a.id })}>
              <img src={`/avatars/cats/bust_${agent.avatar_style}_${a.id}.png`} alt={b(a.name)} width={40} height={40} loading="lazy" />
            </button>
          ))}
        </div>
      </div>
    </article>
  );
}

export function AgentsView() {
  const { state, t, run, setHome, setSecondary, toast } = useApp();
  const [tab, setTab] = useState<Tab>("seats");
  const tz = state.timezones;
  const icsUrl = `${window.location.origin}${state.user.ics_path}`;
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
      <Seg value={tab} label={t("navAgents")} onChange={setTab} options={[
        { id: "seats", label: t("tabSeats") }, { id: "finops", label: t("tabFinops") }, { id: "time", label: t("tabTime") },
      ]} />

      {tab === "seats" && <div className="grid-2 seats">{state.agents.map((a) => <Seat key={a.id} agent={a} />)}</div>}

      {tab === "finops" && (
        <section className="card pad">
          <h3>{t("finops")}</h3>
          <p className="muted">{t("finopsHint")}</p>
          <div className="table-wrap">
            <table>
              <thead><tr><th>{t("seat")}</th><th>{t("route")}</th><th>{t("costToday")}</th><th>{t("budgetMonth")}</th></tr></thead>
              <tbody>
                {state.agents.map((a) => (
                  <tr key={a.id}>
                    <td><span className="who"><MascotAvatar url={a.avatar_url} name={a.name} size={24} ring={false} /> {a.name}</span></td>
                    <td className="tnum">{a.primary_model} / {a.fallback_model}</td>
                    <td className="tnum">¥{a.today_cost_cny.toFixed(2)}</td>
                    <td className="tnum">¥{a.monthly_budget_cny.toFixed(0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {tab === "time" && (
        <div className="grid-2">
          <section className="card pad stack">
            <h3>{t("zonesTitle")}</h3>
            <div className="field"><span>{t("homeZone")}</span>
              <Select ariaLabel={t("homeZone")} value={tz.home.tz} onChange={setHome} options={tz.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz} · ${c.offset}` }))} />
            </div>
            <div className="field"><span>{t("secondaryZone")}</span>
              <Select ariaLabel={t("secondaryZone")} value={tz.secondary.tz} onChange={setSecondary} options={tz.catalog.map((c) => ({ value: c.tz, label: `${c.city} · ${c.tz} · ${c.offset}` }))} />
            </div>
            <p className="muted small">{t("quietHint", { range: state.user.quiet_hours })}</p>
            <div className="field">{t("icsTitle")}
              <div className="copy-row"><code>{icsUrl}</code><button type="button" className="btn sm" onClick={copy}><CopyIcon size={14} /> {t("copy")}</button></div>
              <small className="muted">{t("icsHint")}</small>
            </div>
          </section>
          <section className="card pad stack">
            <h3>{t("channelsTitle")}</h3>
            <p className="muted small">{t("channelsHint")}</p>
            {state.channels.map((c) => (
              <div key={c.id} className="list-row">
                <strong className="grow">{c.label}</strong>
                <label className="switch"><input type="checkbox" checked={c.enabled} onChange={(e) => run(() => api(`/api/channels/${c.id}`, "PATCH", { enabled: e.target.checked }))} /> {t("enabled")}</label>
                <label className="switch"><input type="checkbox" checked={c.respect_focus_dnd} onChange={(e) => run(() => api(`/api/channels/${c.id}`, "PATCH", { respect_focus_dnd: e.target.checked }))} /> {t("respectDnd")}</label>
              </div>
            ))}
          </section>
        </div>
      )}
    </div>
  );
}
