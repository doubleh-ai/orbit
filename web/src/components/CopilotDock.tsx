import { useEffect, useRef, useState } from "react";
import { Check } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import type { Bi, Cabin, ManifestStep, Message } from "../types";
import { Seg, Select } from "../ui";
import { MascotAvatar } from "./MascotAvatar";
import { ArrowRightIcon, CheckIcon, CloseIcon, UndoIcon } from "./Icons";

export const LEAD: Record<Cabin, string> = { triage: "navi", schedule: "tempo", work: "forge", trips: "roam", life: "iggy", agents: "navi" };

const STARTERS: Record<Cabin, { title: Bi; body: Bi; prompt: Bi }[]> = {
  triage: [
    { title: { zh: "整理今天的待拍板", en: "Sort today's approvals" }, body: { zh: "按影响与紧急度排序", en: "Ranked by impact and urgency" }, prompt: { zh: "帮我把今天的待拍板事项排个优先级", en: "Rank today's pending approvals by priority" } },
    { title: { zh: "把想法拆成任务", en: "Turn an idea into tasks" }, body: { zh: "先出草稿，确认后才生效", en: "Draft first, nothing applies unasked" }, prompt: { zh: "下周把新官网上线，帮我拆一下任务", en: "Break down launching the new website next week" } },
  ],
  schedule: [
    { title: { zh: "约 Alex 对齐接口", en: "Sync with Alex" }, body: { zh: "按对方当地时间换算", en: "Converted from their local time" }, prompt: { zh: "和 Alex 约他那边 10:00 过一下接口", en: "Sync with Alex at 10:00 his time to review the API" } },
    { title: { zh: "给 Lin 排一个会", en: "Schedule with Lin" }, body: { zh: "自动落在黄金重叠窗", en: "Lands in the golden overlap" }, prompt: { zh: "和 Lin 约东京 17:00 开个短会", en: "Short call with Lin at 17:00 Tokyo time" } },
  ],
  work: [
    { title: { zh: "推进本周看板", en: "Push this week's board" }, body: { zh: "找出被卡住的任务", en: "Find blocked tasks" }, prompt: { zh: "梳理看板里被卡住的任务", en: "Review blocked tasks on the board" } },
    { title: { zh: "新建一个任务", en: "Create a task" }, body: { zh: "一句话生成任务卡", en: "One sentence becomes a card" }, prompt: { zh: "修复手机端分栏的横向溢出", en: "Fix horizontal overflow in the mobile split" } },
  ],
  trips: [
    { title: { zh: "查大阪飞上海返程航班", en: "Search KIX → PVG return flights" }, body: { zh: "双时区班次比选 + 一键入舱", en: "Dual-zone options + 1-click add" }, prompt: { zh: "帮我查大阪 KIX 飞上海 PVG 的返程航班", en: "Search return flights from Osaka KIX to Shanghai PVG" } },
    { title: { zh: "粘贴订单一键入舱", en: "Import a booking confirmation" }, body: { zh: "自动识别航班号与时区", en: "Auto-parses flight & timezones" }, prompt: { zh: "返程预订确认：NH959 KIX 14:10 → PVG 16:00 经济舱 23A 行李 23kg", en: "Booking confirmed: NH959 KIX 14:10 -> PVG 16:00 Economy 23A 23kg" } },
    { title: { zh: "天气与动线排雷", en: "Weather & itinerary audit" }, body: { zh: "Scout 检查降温与店休风险", en: "Scout checks weather & pacing" }, prompt: { zh: "查一下京都这几天天气和行程动线有没有坑", en: "Check Kyoto weather and audit our itinerary" } },
  ],
  life: [
    { title: { zh: "开启专注冲刺与打卡", en: "Focus sprint & habit check" }, body: { zh: "Iggy 陪跑今日节律与习惯", en: "Iggy coaches focus & streaks" }, prompt: { zh: "帮我看看今天还有哪些习惯没打卡，顺便安排一段专注时间", en: "Check today's remaining habits and suggest a focus block" } },
    { title: { zh: "整理证照效期", en: "Review document expiry" }, body: { zh: "提前提醒续期", en: "Renewal reminders ahead" }, prompt: { zh: "检查护照与签证的有效期", en: "Check passport and visa expiry" } },
  ],
  agents: [
    { title: { zh: "召开圆桌会诊", en: "Hold a roundtable" }, body: { zh: "多位伙伴给出不同视角", en: "Several companions weigh in" }, prompt: { zh: "元旦能不能把出行和发布都排下？", en: "Can we fit both the trip and the launch around New Year?" } },
  ],
};

interface Props {
  open: boolean; onClose: () => void;
  mode: "router" | "direct" | "roundtable"; setMode: (m: "router" | "direct" | "roundtable") => void;
  target: string; setTarget: (slug: string) => void;
}

function ActionResults({ message }: { message: Message }) {
  const { t } = useApp();
  const counts = { saved: 0, applied: 0, queued: 0, observed: 0, skipped: 0, undone: 0 };
  for (const result of message.action_results ?? []) {
    if (result.status === "applied" && result.type === "save_memory") counts.saved++;
    else counts[result.status]++;
  }
  const badgeLabels = [
    { count: counts.saved, label: t("chatMemorySaved"), confirmed: true },
    { count: counts.applied, label: t("chatActionsApplied", { n: counts.applied }), confirmed: true },
    { count: message.action ? 0 : counts.queued, label: t("chatActionsQueued", { n: counts.queued }) },
    { count: counts.observed, label: t("chatActionsObserved", { n: counts.observed }) },
    { count: counts.skipped, label: t("chatActionsSkipped", { n: counts.skipped }) },
    { count: message.action ? 0 : counts.undone, label: t("undone") },
  ].filter((status) => status.count);
  if (!badgeLabels.length) return null;
  return (
    <div className="chips chat-results">
      {badgeLabels.map(({ label, confirmed }) => (
        <span className={`badge${confirmed ? " shield" : ""}`} key={label}>
          {confirmed && <Check size={13} strokeWidth={1.65} aria-hidden="true" />} {label}
        </span>
      ))}
    </div>
  );
}

export function CopilotDock({ open, onClose, mode, setMode, target, setTarget }: Props) {
  const { state, t, b, locale, cabin, run } = useApp();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [deciding, setDeciding] = useState<number | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const lead = state.agents.find((a) => a.slug === (mode === "direct" ? target : LEAD[cabin])) ?? state.agents[0];
  const messages = state.messages.filter((m) => m.mode === mode);
  const latestId = messages[messages.length - 1]?.id;

  useEffect(() => { if (open) endRef.current?.scrollIntoView({ block: "end" }); }, [latestId, open]);

  async function send(message: string) {
    const body = message.trim();
    if (!body || busy) return;
    setBusy(true);
    setText("");
    try {
      const sent = await run(() => api("/api/chat/send", "POST", { message: body, mode, cabin, target }));
      if (!sent) setText((current) => current || message);
    } finally {
      setBusy(false);
    }
  }
  const decide = async (m: Message, action: "approve" | "dismiss") => {
    if (deciding !== null) return;
    setDeciding(m.id);
    try {
      await run(() => api(`/api/chat/messages/${m.id}/action`, "POST", { action }));
    } finally {
      setDeciding(null);
    }
  };
  const describe = (action: ManifestStep) => {
    const title = String(action[`title_${locale}`] ?? action.title);
    switch (action.kind) {
      case "create_block":
      case "move_block":
        return t(action.kind === "create_block" ? "actBlock" : "actMoveBlock", {
          title, start: String(action.start ?? ""), end: String(action.end ?? ""), date: String(action.date ?? ""),
        });
      case "create_booking": return t("actBooking", { badge: String(action.badge ?? ""), title });
      case "create_trip_item": return t("actTrip", { title });
      case "create_task": return t("actTask", { title });
      case "update_task": return t("actUpdateTask", { title, status: t(`chatTaskStatus_${String(action.status)}`) });
      case "create_vault_item": return t("actVault", { title });
      case "save_memory": return t("actMemory", { title });
      default: return title;
    }
  };

  return (
    <aside className="copilot-shell" data-state={open ? "open" : "closed"} aria-label={t("agentDock")} aria-hidden={!open}>
      <header className="dock-hd">
        {lead && (
          <MascotAvatar
            url={lead.avatar_url}
            animal={lead.animal_id}
            artStyle={lead.avatar_style as "cel" | "matte" | "print" | "planar"}
            variant="full"
            pose={busy ? "work" : "sit"}
            shape="floating"
            name={lead.name}
            size={46}
            ring={false}
            status={busy ? "working" : "idle"}
          />
        )}
        <div className="grow"><strong>{lead?.name}</strong><small>{lead ? b(lead.role) : ""}</small></div>
        <button type="button" className="icon-btn" onClick={onClose} aria-label={t("close")}><CloseIcon size={18} /></button>
      </header>
      <div className="dock-modes">
        <Seg value={mode} label={t("agentDock")} onChange={setMode} options={[
          { id: "router", label: t("modeRouter") }, { id: "direct", label: t("modeDirect") }, { id: "roundtable", label: t("modeRound") },
        ]} />
        {mode === "direct" && (
          <Select
            ariaLabel={t("target")}
            value={target}
            onChange={setTarget}
            options={state.agents.map((a) => ({ value: a.slug, label: `${a.name} · ${b(a.role)}` }))}
          />
        )}
      </div>
      <div className="dock-body">
        {messages.length === 0 && (
          <div className="starters">
            <p className="muted">{t("dockIntro", { name: lead?.name ?? "" })}</p>
            {STARTERS[cabin].map((s) => (
              <button type="button" key={s.title.en} className="starter" onClick={() => send(s.prompt[locale])}>
                <span><strong>{s.title[locale]}</strong><small>{s.body[locale]}</small></span><ArrowRightIcon size={16} />
              </button>
            ))}
          </div>
        )}
        {messages.map((m) => {
          const agent = state.agents.find((a) => a.slug === m.speaker);
          return m.sender === "user" ? (
            <div key={m.id} className="msg user">{m.content[locale]}</div>
          ) : (
            <div key={m.id} className="msg agent">
              {agent && <MascotAvatar url={agent.avatar_url} name={agent.name} size={28} ring={false} />}
              <div>
                <small className="muted">{agent?.name}</small>
                <p>{b(m.content)}</p>
                <ActionResults message={m} />
                {m.action && (
                  <div className="action-card">
                    {m.action.kind === "manifest" && Array.isArray(m.action.steps) ? (
                      <div className="manifest-box">
                        <ol className="manifest-steps">
                          {m.action.steps.map((st, idx) => (
                            <li key={idx}>
                              <span className="badge tnum">{idx + 1}</span>
                              <span>{describe(st)}</span>
                            </li>
                          ))}
                        </ol>
                      </div>
                    ) : (
                      <span className="grow">{describe(m.action)}</span>
                    )}
                    {m.action_state === "applied" ? (
                      <>
                        {!m.action_results?.some((result) => result.status === "applied") && <span className="ok"><CheckIcon size={14} /> {t("applied")}</span>}
                        <button type="button" className="btn sm" disabled={deciding !== null} onClick={() => void decide(m, "dismiss")}>
                          <UndoIcon size={14} /> {m.action.kind === "manifest" ? t("undoManifest") : t("undo")}
                        </button>
                      </>
                    ) : m.action_state === "undone" ? (
                      <span className="muted">{t("undone")}</span>
                    ) : (
                      <button type="button" className="btn primary sm" disabled={deciding !== null} onClick={() => void decide(m, "approve")}>
                        {m.action.kind === "manifest" && m.action.steps ? t("applyManifest", { n: m.action.steps.length }) : t("apply")}
                      </button>
                    )}
                  </div>
                )}
              </div>
            </div>
          );
        })}
        <div ref={endRef} />
      </div>
      <form className="dock-in" onSubmit={(e) => { e.preventDefault(); void send(text); }}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder={t("chatPh")} maxLength={2000} aria-label={t("chatPh")} />
        <button className="btn primary" disabled={busy || !text.trim()}>{t("send")}</button>
      </form>
    </aside>
  );
}
