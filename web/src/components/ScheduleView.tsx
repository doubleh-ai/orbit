import { useMemo, useState } from "react";
import { api } from "../api";
import { useApp } from "../ctx";
import { convert, toMinutes } from "../time";
import type { Block, Overlap } from "../types";
import { Empty, Select, TzDot } from "../ui";
import { MascotAvatar } from "./MascotAvatar";
import { PlusIcon, RefreshIcon } from "./Icons";

const FIRST = 7;
const LAST = 23;
const HOUR_PX = 52;
const px = (minutes: number) => ((minutes - FIRST * 60) / 60) * HOUR_PX;

function Band({ w, kind, label }: { w: Overlap; kind: "team" | "second"; label: string }) {
  const top = Math.max(px(toMinutes(w.start)), 0);
  const bottom = Math.min(px(toMinutes(w.end)), (LAST - FIRST) * HOUR_PX);
  if (bottom <= top) return null;
  return (
    <div className="band" data-kind={kind} style={{ top, height: bottom - top }}>
      <span>{label}</span>
    </div>
  );
}

export function ScheduleView() {
  const { state, t, b, run, setSecondary, openDock } = useApp();
  const [adding, setAdding] = useState(false);
  const tz = state.timezones;
  const hours = useMemo(() => Array.from({ length: LAST - FIRST + 1 }, (_, i) => FIRST + i), []);
  const nowMin = toMinutes(tz.home.local_time);
  const conflicts = state.schedule.filter((s) => s.conflict).length;
  const agentBy = Object.fromEntries(state.agents.map((a) => [a.slug, a]));

  const renderBlock = (s: Block) => {
    const top = px(toMinutes(s.start));
    const height = Math.max(px(toMinutes(s.end)) - top, 24);
    const compact = height < 38;
    const agent = agentBy[s.agent];
    return (
      <div key={s.id} className="blk" data-kind={s.kind} data-conflict={s.conflict} data-compact={compact} title={`${b(s.title)} (${s.start}–${s.end})`} style={{ top, height }}>
        {agent && !compact && <MascotAvatar url={agent.avatar_url} name={agent.name} size={18} ring={false} />}
        <div className="blk-t">
          <strong>{b(s.title)}</strong>
          {!compact && (
            <small className="tnum">
              {s.start}–{s.end}
              {s.kind === "external_cal" && ` · ${t("external")}`}
              {s.kind === "meeting" && ` · ${t("meeting")}`}
              {s.conflict && ` · ${t("conflict")}`}
            </small>
          )}
        </div>
      </div>
    );
  };

  async function submit(form: HTMLFormElement) {
    const data = new FormData(form);
    const title = String(data.get("title") ?? "").trim();
    const start = String(data.get("start") ?? "");
    const end = String(data.get("end") ?? "");
    if (!title || !start || !end) return;
    await run(() => api("/api/schedule/blocks", "POST", { title, start, end }));
    form.reset();
    setAdding(false);
  }

  return (
    <div className="stack-lg">
      <section className="toolbar">
        <div className="tz-pair">
          <span className="tz-card"><TzDot state={tz.home.state} /><strong>{tz.home.city}</strong><span className="tnum">{tz.home.local_time}</span><small>{tz.home.offset}</small></span>
          <span className="tz-arrow">+</span>
          <div className="tz-card tz-select" title={tz.secondary.tz}>
            <TzDot state={tz.secondary.state} />
            <Select
              variant="inline"
              ariaLabel={t("secondaryZone")}
              value={tz.secondary.tz}
              onChange={setSecondary}
              options={tz.catalog.filter((c) => c.tz !== tz.home.tz).map((c) => ({ value: c.tz, label: `${c.city} · ${c.offset}` }))}
            />
            <span className="tnum">{tz.secondary.local_time}</span>
          </div>
        </div>
        <div className="grow" />
        <div className="legend">
          <span><i data-kind="team" /> {t("overlapTeam")}</span>
          <span><i data-kind="second" /> {t("overlapWith", { city: tz.secondary.city })}</span>
        </div>
        <div className="row-gap wrap">
          <button type="button" className="btn" onClick={() => setAdding(!adding)}><PlusIcon size={16} /> {t("addBlock")}</button>
          <button type="button" className="btn primary" onClick={() => run(() => api("/api/schedule/reflow", "POST"))}>
            <RefreshIcon size={16} /> {t("reflow")}
          </button>
        </div>
      </section>

      {conflicts > 0 && <div className="notice warn">{t("conflictsN", { n: conflicts })} <button type="button" className="link" onClick={() => openDock("direct")}>{t("askTempo")}</button></div>}

      {adding && (
        <form className="card pad form-row" onSubmit={(e) => { e.preventDefault(); void submit(e.currentTarget); }}>
          <input name="title" placeholder={t("blockTitle")} required maxLength={120} />
          <input name="start" type="time" required aria-label={t("start")} />
          <input name="end" type="time" required aria-label={t("end")} />
          <button className="btn primary">{t("add")}</button>
        </form>
      )}

      <section className="card tl-wrap">
        <div className="tl-head">
          <span>{tz.home.city}</span><span>{tz.secondary.city}</span>
          <strong>{t("humanTrack")}</strong><strong>{t("agentTrack")}</strong>
        </div>
        <div className="tl" style={{ height: (LAST - FIRST) * HOUR_PX }}>
          <div className="tl-gutter">
            {hours.slice(0, -1).map((h) => <span key={h} className="tnum" style={{ top: (h - FIRST) * HOUR_PX }}>{String(h).padStart(2, "0")}:00</span>)}
          </div>
          <div className="tl-gutter sec">
            {hours.slice(0, -1).map((h) => {
              const c = convert(state.today, `${String(h).padStart(2, "0")}:00`, tz.home.tz, tz.secondary.tz);
              return <span key={h} className="tnum" style={{ top: (h - FIRST) * HOUR_PX }}>{c.time}{c.delta !== 0 && <sup>{c.delta > 0 ? "+" : ""}{c.delta}d</sup>}</span>;
            })}
          </div>
          <div className="tl-tracks">
            {tz.overlap_secondary.map((w) => <Band key={`s${w.start}`} w={w} kind="second" label={t("overlapWith", { city: tz.secondary.city })} />)}
            {tz.overlap_team.map((w) => <Band key={`t${w.start}`} w={w} kind="team" label={t("goldenWindow")} />)}
            {nowMin >= FIRST * 60 && nowMin <= LAST * 60 && <div className="now" style={{ top: px(nowMin) }}><span className="tnum">{tz.home.local_time}</span></div>}
            <div className="track">{state.schedule.filter((s) => s.track === "human").map(renderBlock)}</div>
            <div className="track">{state.schedule.filter((s) => s.track === "agent").map(renderBlock)}</div>
          </div>
        </div>
        {state.schedule.length === 0 && <Empty>{t("noBlocks")}</Empty>}
      </section>
    </div>
  );
}
