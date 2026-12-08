import { useEffect, useRef, useState } from "react";
import { Check, ImagePlus, TriangleAlert } from "lucide-react";
import { ApiError, api, apiStream } from "../api";
import { useApp } from "../ctx";
import type { Bi, Cabin, ChatAttachment, ChatEngineMeta, ChatStreamPacket, ManifestStep, Message } from "../types";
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

const IMAGE_TYPES = ["image/png", "image/jpeg", "image/webp"];
const IMAGE_LIMIT = 4 * 1024 * 1024;
const TOTAL_IMAGE_LIMIT = 8 * 1024 * 1024;
const MAX_IMAGES = 3;

function fileData(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") resolve(reader.result.slice(reader.result.indexOf(",") + 1));
      else reject(new Error("Image could not be read."));
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function AttachmentThumb({ image, onOpen }: { image: ChatAttachment; onOpen: () => void }) {
  const { t } = useApp();
  const [unavailable, setUnavailable] = useState(false);
  const name = image.filename || t("chatImage");
  return (
    <button type="button" className="chat-thumb" onClick={onOpen} disabled={unavailable}
      aria-label={unavailable ? t("chatImageUnavailable") : t("chatOpenImage", { name })}>
      {unavailable
        ? <span>{t("chatImageUnavailable")}</span>
        : <img src={image.url} alt="" loading="lazy" onError={() => setUnavailable(true)} />}
    </button>
  );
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
  const { state, t, b, locale, cabin, run, reload } = useApp();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<ChatAttachment | null>(null);
  const [delivered, setDelivered] = useState<Message[]>([]);
  const [lastEngine, setLastEngine] = useState<ChatEngineMeta | null>(null);
  const [stage, setStage] = useState("seat_thinking");
  const [routedSeat, setRoutedSeat] = useState("");
  const [thinkingSeats, setThinkingSeats] = useState<string[]>([]);
  const [delta, setDelta] = useState("");
  const [seatMessages, setSeatMessages] = useState<Message[]>([]);
  const [deciding, setDeciding] = useState<number | null>(null);
  const [flash, setFlash] = useState<{ id: number; state: string } | null>(null);
  const sending = useRef(false);
  const uploadActive = useRef(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const previewRef = useRef<HTMLDialogElement>(null);
  const dockRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const leadSlug = routedSeat || (mode === "direct" ? target : LEAD[cabin]);
  const lead = state.agents.find((a) => a.slug === leadSlug) ?? state.agents[0];
  const persistedId = state.messages[state.messages.length - 1]?.id ?? 0;
  const messages = [...state.messages, ...delivered.filter((message) => message.id > persistedId)]
    .filter((message) => message.mode === mode);
  const latestId = messages[messages.length - 1]?.id;
  const engine = lastEngine ?? state.llm_gateway;
  const engineText = engine.mode === "live_gateway" && engine.model ? engine.model : b(engine.label);
  const engineDetail = engine.reason ? t(`chatReason_${engine.reason}`) : engineText;
  const disabled = busy || uploading;

  useEffect(() => {
    if (open) endRef.current?.scrollIntoView({ block: "end" });
  }, [latestId, open, stage, delta, seatMessages.length]);

  useEffect(() => {
    if (dockRef.current) dockRef.current.inert = !open;
    if (!open) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus({ preventScroll: true });
    return () => previous?.focus({ preventScroll: true });
  }, [open]);

  useEffect(() => {
    const dialog = previewRef.current;
    if (open && preview && dialog && !dialog.open) dialog.showModal();
    if ((!open || !preview) && dialog?.open) dialog.close();
  }, [open, preview]);

  useEffect(() => {
    if (!open) return;
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape" && !event.defaultPrevented && !previewRef.current?.open) {
        event.preventDefault();
        onClose();
      }
    }
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [open, onClose]);

  async function addImages(files: File[]) {
    if (sending.current || uploadActive.current || !files.length) return;
    uploadActive.current = true;
    setUploading(true);
    setError("");
    let count = attachments.length;
    let total = attachments.reduce((sum, image) => sum + image.byte_size, 0);
    try {
      for (const file of files) {
        if (count >= MAX_IMAGES) { setError("chatImageCount"); break; }
        if (!IMAGE_TYPES.includes(file.type)) { setError("chatImageFormat"); continue; }
        if (file.size > IMAGE_LIMIT || file.size === 0) { setError("chatImageSize"); continue; }
        if (total + file.size > TOTAL_IMAGE_LIMIT) { setError("chatImageTotal"); continue; }
        try {
          const image = await api<ChatAttachment>("/api/chat/attachments", "POST", {
            filename: file.name, mime_type: file.type, data_base64: await fileData(file),
          });
          setAttachments((current) => [...current, image]);
          count++;
          total += image.byte_size;
        } catch (issue) {
          setError(issue instanceof ApiError && issue.status === 422 ? "chatImageInvalid" : "chatUploadFailed");
        }
      }
    } finally {
      uploadActive.current = false;
      setUploading(false);
    }
  }

  async function send(message: string) {
    const body = message.trim();
    if (sending.current || uploadActive.current || (!body && !attachments.length)) return;
    sending.current = true;
    setBusy(true);
    setError("");
    setDelta("");
    setSeatMessages([]);
    setStage("routed");
    try {
      const result = await apiStream("/api/chat/stream", {
        message: body, mode, cabin, target, attachment_ids: attachments.map((image) => image.id),
      }, onPacket);
      setLastEngine(result.engine);
      setDelivered(result.messages);
      setText((current) => current.trim() === body ? "" : current);
      setAttachments([]);
      void reload();
    } catch (issue) {
      setText((current) => current || message);
      if (issue instanceof ApiError && issue.status === 409 && attachments.length) {
        setError("chatAttachmentUsed");
      } else if (issue instanceof ApiError && issue.status === 404 && attachments.length) {
        setError("chatAttachmentMissing");
      } else {
        setError("chatSendFailed");
      }
    } finally {
      sending.current = false;
      setBusy(false);
      setRoutedSeat("");
      setThinkingSeats([]);
    }
  }

  function onPacket(packet: ChatStreamPacket) {
    switch (packet.type) {
      case "routed":
        setRoutedSeat(packet.seat);
        setThinkingSeats(packet.seats);
        setStage(packet.type);
        break;
      case "grounded":
        setStage(packet.type);
        break;
      case "seat_thinking":
        setThinkingSeats(packet.seats);
        setStage(packet.type);
        break;
      case "delta":
        setRoutedSeat(packet.seat);
        setDelta((current) => current + packet.text);
        break;
      case "seat_message":
        setSeatMessages((current) => [...current, packet.message]);
        break;
    }
  }

  const decide = async (m: Message, action: "approve" | "dismiss") => {
    if (deciding !== null) return;
    setDeciding(m.id);
    try {
      const result = await run(() => api<{ action_state: string }>(
        `/api/chat/messages/${m.id}/action`, "POST", { action },
      ));
      if (result?.action_state === "applied" || result?.action_state === "undone") {
        setFlash({ id: m.id, state: result.action_state });
      }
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
    <aside ref={dockRef} className="copilot-shell" data-state={open ? "open" : "closed"}
      data-dragging={dragging} aria-label={t("agentDock")} aria-hidden={!open}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = disabled ? "none" : "copy";
        setDragging(!disabled);
      }}
      onDragLeave={(event) => {
        if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) setDragging(false);
      }}
      onDrop={(event) => {
        if (!event.dataTransfer.files.length) return;
        event.preventDefault();
        setDragging(false);
        void addImages(Array.from(event.dataTransfer.files));
      }}>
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
        <div className="grow dock-identity">
          <strong>{lead?.name}</strong>
          <span className="engine-pill" data-engine={engine.mode} title={engineDetail}
            aria-label={engineDetail === engineText ? engineText : engineText + " · " + engineDetail}>
            {engine.mode === "gateway_error"
              ? <TriangleAlert size={13} strokeWidth={1.65} aria-hidden="true" />
              : <span className="engine-dot" aria-hidden="true" />}
            <span className="engine-text">{engineText}</span>
          </span>
        </div>
        <button ref={closeRef} type="button" className="icon-btn" onClick={onClose} aria-label={t("close")}><CloseIcon size={18} /></button>
      </header>
      <div className="dock-modes">
        <Seg value={mode} label={t("agentDock")} onChange={(value) => { if (!busy) setMode(value); }} options={[
          { id: "router", label: t("modeRouter") }, { id: "direct", label: t("modeDirect") }, { id: "roundtable", label: t("modeRound") },
        ]} />
        {mode === "direct" && (
          <Select
            ariaLabel={t("target")}
            value={target}
            onChange={(value) => { if (!busy) setTarget(value); }}
            options={state.agents.map((a) => ({ value: a.slug, label: `${a.name} · ${b(a.role)}` }))}
          />
        )}
      </div>
      <div className="dock-body">
        {messages.length === 0 && (
          <div className="starters">
            <p className="muted">{t("dockIntro", { name: lead?.name ?? "" })}</p>
            {STARTERS[cabin].map((s) => (
              <button type="button" key={s.title.en} className="starter" disabled={disabled} onClick={() => void send(s.prompt[locale])}>
                <span><strong>{s.title[locale]}</strong><small>{s.body[locale]}</small></span><ArrowRightIcon size={16} />
              </button>
            ))}
          </div>
        )}
        {messages.map((m) => {
          const agent = state.agents.find((a) => a.slug === m.speaker);
          return m.sender === "user" ? (
            <div key={m.id} className="msg user">
              {m.content[locale] && <p>{m.content[locale]}</p>}
              {!!m.attachments?.length && (
                <div className="msg-images">
                  {m.attachments.map((image) => (
                    <AttachmentThumb key={image.id} image={image} onOpen={() => setPreview(image)} />
                  ))}
                </div>
              )}
            </div>
          ) : (
            <div key={m.id} className="msg agent">
              {agent && <MascotAvatar url={agent.avatar_url} name={agent.name} size={28} ring={false} />}
              <div className="msg-copy">
                <small className="muted">{agent?.name || b(m.speaker_name)}</small>
                <p>{b(m.content)}</p>
                {!!m.meta?.bullets?.length && (
                  <ul className="chat-bullets">{m.meta.bullets.map((bullet, index) => <li key={index}>{bullet}</li>)}</ul>
                )}
                {m.meta?.reply_kind === "grounded_qa" && !!m.meta.citations?.length && (
                  <ul className="chat-citations" aria-label={t("chatSources")}>
                    {m.meta.citations.map((source, index) => <li key={index}>{source}</li>)}
                  </ul>
                )}
                {m.meta?.engine?.mode === "gateway_error" && (
                  <p className="chat-fallback">
                    <TriangleAlert size={13} strokeWidth={1.65} aria-hidden="true" />
                    {t("chatFallback", { reason: t(`chatReason_${m.meta.engine.reason || "upstream_error"}`) })}
                  </p>
                )}
                <ActionResults message={m} />
                {m.action && (
                  <div className="action-card">
                    {flash?.id === m.id && flash.state === m.action_state && (
                      <span key={flash.state} className="action-sweep" aria-hidden="true" />
                    )}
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
        {busy && (
          <>
            <div className="dock-thinking" role="status">
              {lead && (
                <span className="dock-thinking-avatar">
                  <MascotAvatar url={lead.avatar_url} name={lead.name} size={28} ring={false} status="working" />
                </span>
              )}
              <span>{t(`chatStage_${stage}`, {
                name: thinkingSeats.map((slug) => state.agents.find((agent) => agent.slug === slug)?.name || slug).join(" · ") || lead?.name || "",
              })}</span>
            </div>
            {delta && <div className="msg agent"><div className="msg-copy"><p>{delta}</p></div></div>}
            {seatMessages.map((message) => (
              <div className="msg agent" key={message.id}>
                <div className="msg-copy"><small className="muted">{b(message.speaker_name)}</small><p>{b(message.content)}</p></div>
              </div>
            ))}
          </>
        )}
        <div ref={endRef} />
      </div>
      <form className="dock-composer" onSubmit={(event) => { event.preventDefault(); void send(text); }}
        onPaste={(event) => {
          const files = Array.from(event.clipboardData.files).filter((file) => file.type.startsWith("image/"));
          if (!files.length) return;
          if (!event.clipboardData.getData("text/plain")) event.preventDefault();
          void addImages(files);
        }}>
        {!!attachments.length && (
          <ul className="dock-attachments">
            {attachments.map((image) => (
              <li key={image.id}>
                <AttachmentThumb image={image} onOpen={() => setPreview(image)} />
                <button type="button" className="chat-remove icon-btn" disabled={disabled}
                  aria-label={t("chatRemoveImage", { name: image.filename || t("chatImage") })}
                  onClick={() => { setAttachments((current) => current.filter((item) => item.id !== image.id)); setError(""); }}>
                  <CloseIcon size={12} />
                </button>
              </li>
            ))}
          </ul>
        )}
        <textarea value={text} rows={2} onChange={(event) => setText(event.target.value)} placeholder={t("chatPh")}
          maxLength={2000} aria-label={t("chatPh")} readOnly={busy} enterKeyHint="send"
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
              event.preventDefault();
              void send(text);
            }
          }} />
        {error && <p className="chat-error" role="alert">{t(error)}</p>}
        <div className="dock-composer-actions">
          <input ref={fileRef} type="file" accept={IMAGE_TYPES.join(",")} hidden multiple
            onChange={(event) => {
              const files = Array.from(event.currentTarget.files ?? []);
              event.currentTarget.value = "";
              void addImages(files);
            }} />
          <button type="button" className="icon-btn" aria-label={t("chatAddImages")} title={t("chatAddImages")}
            onClick={() => fileRef.current?.click()} disabled={disabled || attachments.length >= MAX_IMAGES}>
            <ImagePlus size={19} strokeWidth={1.65} aria-hidden="true" />
          </button>
          {uploading && <span className="muted small" role="status">{t("chatUploading")}</span>}
          {dragging && <span className="muted small">{t("chatDropImages")}</span>}
          <button type="submit" className="btn primary" disabled={disabled || (!text.trim() && !attachments.length)}>{t("send")}</button>
        </div>
      </form>
      <dialog ref={previewRef} className="chat-preview" aria-label={t("chatImagePreview")} onClose={() => setPreview(null)}
        onClick={(event) => { if (event.target === event.currentTarget) event.currentTarget.close(); }}>
        {preview && (
          <div className="chat-preview-frame">
            <div className="chat-preview-heading">
              <strong>{preview.filename || t("chatImage")}</strong>
              <button type="button" className="icon-btn" onClick={() => previewRef.current?.close()} aria-label={t("close")}>
                <CloseIcon size={18} />
              </button>
            </div>
            <img src={preview.url} alt={preview.filename || t("chatImage")} />
          </div>
        )}
      </dialog>
    </aside>
  );
}
