import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowUp, ArrowUpRight, Camera, Check, ChevronLeft, Download, FileText, FolderArchive, Globe, ImagePlus, MousePointer2, Play, Square, TriangleAlert, Zap } from "lucide-react";
import { ApiError, api, apiStream } from "../api";
import { useApp } from "../ctx";
import { cacheBlobDirect, readOrFetchFileBlob } from "../offlineVault";
import { useSwipeDismiss } from "../swipeBack";
import type { Bi, Cabin, ChatAttachment, ChatEngineMeta, TripArchiveCandidate, ChatStreamPacket, ManifestStep, Message, OrbitUiIntent } from "../types";
import { Seg, Select } from "../ui";
import { readUiCache, writeUiCache } from "../uiCache";
import { MascotAvatar } from "./MascotAvatar";
import { useActionBus } from "./OrbitActionBus";
import { VoiceMicButton } from "./VoiceMicButton";
import { AgentsIcon, ArrowRightIcon, CloseIcon, ConnectionsIcon, LedgerIcon, LifeIcon, ScheduleIcon, TripIcon, UndoIcon, WorkIcon } from "./Icons";

export const LEAD: Record<Cabin, string> = { triage: "navi", schedule: "tempo", work: "forge", trips: "roam", ledger: "iggy", life: "iggy", connections: "navi", agents: "navi" };

const STARTERS: Record<Cabin, { title: Bi; body: Bi; prompt: Bi }[]> = {
  triage: [
    { title: { zh: "整理今天的待确认事项", en: "Sort today's pending items" }, body: { zh: "按影响与紧急度排序", en: "Ranked by impact and urgency" }, prompt: { zh: "帮我把今天的待确认事项排个优先级", en: "Rank today's pending items by priority" } },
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
    { title: { zh: "找回聊天里的凭证", en: "Recover chat vouchers" }, body: { zh: "按原来的可见性补入本次行程", en: "Keep the original sharing choice" }, prompt: { zh: "把我之前聊天里的凭证补到这趟行程", en: "Recover my previous chat vouchers for this trip" } },
    { title: { zh: "查大阪飞上海返程航班", en: "Search KIX → PVG return flights" }, body: { zh: "双时区班次比选 + 一键入舱", en: "Dual-zone options + 1-click add" }, prompt: { zh: "帮我查大阪 KIX 飞上海 PVG 的返程航班", en: "Search return flights from Osaka KIX to Shanghai PVG" } },
    { title: { zh: "粘贴订单一键入舱", en: "Import a booking confirmation" }, body: { zh: "自动识别航班号与时区", en: "Auto-parses flight & timezones" }, prompt: { zh: "返程预订确认：NH959 KIX 14:10 → PVG 16:00 经济舱 23A 行李 23kg", en: "Booking confirmed: NH959 KIX 14:10 -> PVG 16:00 Economy 23A 23kg" } },
    { title: { zh: "天气与动线排雷", en: "Weather & itinerary audit" }, body: { zh: "Scout 检查降温与店休风险", en: "Scout checks weather & pacing" }, prompt: { zh: "查一下京都这几天天气和行程动线有没有坑", en: "Check Kyoto weather and audit our itinerary" } },
  ],
  ledger: [
    { title: { zh: "语音或一句话记一笔", en: "Log an expense in one line" }, body: { zh: "自动识别币种与分摊人", en: "Auto-detects currency & split" }, prompt: { zh: "帮我记一笔：札幌拉面晚餐 6800 日元，我和同行人均摊", en: "Log an expense: Sapporo ramen dinner 6800 JPY, split equally" } },
    { title: { zh: "核对多币种结清方案", en: "Review multi-currency settlements" }, body: { zh: "汇总原币种与折算净额", en: "Summarize native & base balances" }, prompt: { zh: "帮我看看当前账本的支出构成和待结清金额", en: "Summarize current ledger spending and pending settlements" } },
  ],
  life: [
    { title: { zh: "开启专注冲刺与打卡", en: "Focus sprint & habit check" }, body: { zh: "Iggy 陪跑今日节律与习惯", en: "Iggy coaches focus & streaks" }, prompt: { zh: "帮我看看今天还有哪些习惯没打卡，顺便安排一段专注时间", en: "Check today's remaining habits and suggest a focus block" } },
    { title: { zh: "整理证照效期", en: "Review document expiry" }, body: { zh: "提前提醒续期", en: "Renewal reminders ahead" }, prompt: { zh: "检查护照与签证的有效期", en: "Check passport and visa expiry" } },
  ],
  connections: [
    { title: { zh: "添加一位外部关系网成员", en: "Add an external network contact" }, body: { zh: "记录时区、角色与出行偏好", en: "Save timezone, role & preferences" }, prompt: { zh: "帮我在联络舱添加外部伙伴 Avery，常驻新加坡，偏好早班机", en: "Add external contact Avery in Connections, based in Singapore, prefers morning flights" } },
    { title: { zh: "梳理同行旅伴与时区重叠", en: "Review travel circle & timezones" }, body: { zh: "看看谁和我的工作时段重叠", en: "Check overlap across friends" }, prompt: { zh: "帮我看看联络舱里的好友和旅伴分别在什么时区", en: "Summarize my Connections friends and travel contacts by timezone" } },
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
const PDF_TYPE = "application/pdf";
const IMAGE_LIMIT = 4 * 1024 * 1024;
const PDF_LIMIT = 12 * 1024 * 1024;
const TOTAL_ATTACHMENT_LIMIT = 16 * 1024 * 1024;
const MAX_IMAGES = 3;

function isPdfFile(file: File): boolean {
  return file.type === PDF_TYPE || /\.pdf$/i.test(file.name || "");
}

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

async function normalizeChatImage(file: File): Promise<File> {
  if (IMAGE_TYPES.includes(file.type) && file.size > 0 && file.size <= IMAGE_LIMIT) {
    return file;
  }
  const looksImage = file.type.startsWith("image/") || /\.(heic|heif|jpg|jpeg|png|webp|gif|bmp)$/i.test(file.name);
  if (!looksImage || typeof document === "undefined") return file;
  const objUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error("decode"));
      el.src = objUrl;
    });
    const maxSide = 2048;
    const w0 = img.naturalWidth || 1;
    const h0 = img.naturalHeight || 1;
    const scale = Math.min(1, maxSide / Math.max(w0, h0));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(w0 * scale));
    canvas.height = Math.max(1, Math.round(h0 * scale));
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.86));
    if (!blob || blob.size === 0) return file;
    const baseName = (file.name || "photo").replace(/\.[^.]+$/, "");
    return new File([blob], `${baseName}.jpg`, { type: "image/jpeg" });
  } catch {
    return file;
  } finally {
    URL.revokeObjectURL(objUrl);
  }
}

function AttachmentThumb({ image, onOpen }: { image: ChatAttachment; onOpen: () => void }) {
  const { t } = useApp();
  const [unavailable, setUnavailable] = useState(false);
  const isPdf = image.mime_type === PDF_TYPE || /\.pdf$/i.test(image.filename || "");
  const name = image.filename || (isPdf ? "document.pdf" : t("chatImage"));
  if (isPdf) {
    return (
      <button
        type="button"
        className="chat-thumb chat-pdf-thumb"
        onClick={onOpen}
        aria-label={t("chatOpenImage", { name })}
        title={name}
      >
        <span className="chat-pdf-ic"><FileText size={16} strokeWidth={1.75} aria-hidden="true" /></span>
        <span className="chat-pdf-meta">
          <strong>{name}</strong>
          <small className="tnum">PDF · {Math.max(1, Math.round(image.byte_size / 1024))} KB</small>
        </span>
      </button>
    );
  }
  return (
    <button type="button" className="chat-thumb" onClick={onOpen} disabled={unavailable}
      aria-label={unavailable ? t("chatImageUnavailable") : t("chatOpenImage", { name })}>
      {unavailable
        ? <span>{t("chatImageUnavailable")}</span>
        : <img src={image.url} alt="" loading="lazy" onError={() => setUnavailable(true)} />}
    </button>
  );
}

const INLINE_TOKEN_RE = /(\[[^\]\n]+\]\(https?:\/\/[^\s)]+\)|\*\*[^*\n]+\*\*|`[^`\n]+`|\b(?:[A-Z]{2}\d{2,4}|[GD]\d{2,4})\b|\b\d{1,2}:\d{2}(?:\s*[–—~-]\s*\d{1,2}:\d{2})?\b)/g;

function cleanExternalUrl(raw: string): string {
  try {
    const u = new URL(raw);
    u.searchParams.delete("utm_source");
    return u.toString();
  } catch {
    return raw;
  }
}

function parseCitationSource(raw: string): { label: string; url: string } | null {
  const m = raw.match(/^(.*?)\s*\|\s*(https?:\/\/\S+)$/);
  if (m) {
    const url = cleanExternalUrl(m[2]);
    const label = m[1].trim() || (() => { try { return new URL(url).hostname; } catch { return url; } })();
    return { label, url };
  }
  const bare = raw.trim().match(/^(https?:\/\/\S+)$/);
  if (bare) {
    const url = cleanExternalUrl(bare[1]);
    const label = (() => { try { return new URL(url).hostname; } catch { return url; } })();
    return { label, url };
  }
  return null;
}

function ChatSources({ meta }: { meta?: Message["meta"] }) {
  const { t } = useApp();
  const records = new Set((meta?.evidence ?? []).flatMap((source) => typeof source?.label === "string" && source.label.trim() ? [source.label.trim()] : []));
  const citations = [...new Set(meta?.citations)].filter((source) => !records.has(source.trim()));
  return (
    <>
      {records.size > 0 && (
        <div className="chat-workspace-sources">
          <small>{t("chatWorkspaceSources")}</small>
          <ul className="chat-citations" aria-label={t("chatWorkspaceSources")}>
            {[...records].map((label) => <li key={label}>{label}</li>)}
          </ul>
        </div>
      )}
      {citations.length > 0 && (
        <ul className="chat-citations" aria-label={t("chatSources")}>
          {citations.map((source) => {
            const parsed = parseCitationSource(source);
            return parsed ? (
              <li key={source} className="has-link">
                <a className="chat-citation-link" href={parsed.url} target="_blank" rel="noopener noreferrer">
                  <Globe size={11} strokeWidth={1.8} aria-hidden="true" />
                  <span>{parsed.label}</span>
                  <ArrowUpRight size={10} strokeWidth={1.8} aria-hidden="true" />
                </a>
              </li>
            ) : <li key={source}>{source}</li>;
          })}
        </ul>
      )}
    </>
  );
}

function renderInlineRich(line: string, keyPrefix: string): ReactNode[] {
  const parts = line.split(INLINE_TOKEN_RE);
  return parts.map((part, idx) => {
    if (!part) return null;
    const key = `${keyPrefix}-${idx}`;
    const linkMatch = part.match(/^\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)$/);
    if (linkMatch) {
      return (
        <a key={key} className="msg-ext-link" href={cleanExternalUrl(linkMatch[2])} target="_blank" rel="noopener noreferrer">
          {linkMatch[1]}
        </a>
      );
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={key} className="msg-strong">{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return <code key={key} className="msg-code">{part.slice(1, -1)}</code>;
    }
    if (/^(?:[A-Z]{2}\d{2,4}|[GD]\d{2,4})$/.test(part)) {
      return <span key={key} className="msg-code-pill tnum">{part}</span>;
    }
    if (/^\d{1,2}:\d{2}/.test(part)) {
      return <span key={key} className="msg-time tnum">{part}</span>;
    }
    return <Fragment key={key}>{part}</Fragment>;
  });
}

function RichChatText({ text, caret = false }: { text: string; caret?: boolean }) {
  const lines = text.replace(/\r\n/g, "\n").split("\n");
  const blocks: { kind: "p" | "ul" | "ol"; items: string[] }[] = [];
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) continue;
    const ulMatch = line.match(/^(?:[•·\-*])\s+(.+)$/);
    const olMatch = line.match(/^\d+[.)、]\s+(.+)$/);
    if (ulMatch) {
      const prev = blocks[blocks.length - 1];
      if (prev && prev.kind === "ul") prev.items.push(ulMatch[1]);
      else blocks.push({ kind: "ul", items: [ulMatch[1]] });
    } else if (olMatch) {
      const prev = blocks[blocks.length - 1];
      if (prev && prev.kind === "ol") prev.items.push(olMatch[1]);
      else blocks.push({ kind: "ol", items: [olMatch[1]] });
    } else {
      blocks.push({ kind: "p", items: [line] });
    }
  }
  if (!blocks.length) return caret ? <p className="msg-p"><span className="msg-stream-caret" aria-hidden="true" /></p> : null;
  return (
    <div className="msg-prose">
      {blocks.map((blk, bIdx) => {
        const isLastBlock = bIdx === blocks.length - 1;
        if (blk.kind === "ul") {
          return (
            <ul key={bIdx} className="msg-list">
              {blk.items.map((item, iIdx) => (
                <li key={iIdx}>
                  {renderInlineRich(item, `${bIdx}-u-${iIdx}`)}
                  {caret && isLastBlock && iIdx === blk.items.length - 1 && <span className="msg-stream-caret" aria-hidden="true" />}
                </li>
              ))}
            </ul>
          );
        }
        if (blk.kind === "ol") {
          return (
            <ol key={bIdx} className="msg-list is-num">
              {blk.items.map((item, iIdx) => (
                <li key={iIdx}>
                  {renderInlineRich(item, `${bIdx}-o-${iIdx}`)}
                  {caret && isLastBlock && iIdx === blk.items.length - 1 && <span className="msg-stream-caret" aria-hidden="true" />}
                </li>
              ))}
            </ol>
          );
        }
        return (
          <p key={bIdx} className="msg-p">
            {renderInlineRich(blk.items[0], `${bIdx}-p`)}
            {caret && isLastBlock && <span className="msg-stream-caret" aria-hidden="true" />}
          </p>
        );
      })}
    </div>
  );
}

function StepIcon({ kind }: { kind: string }) {
  switch (kind) {
    case "create_trip":
    case "create_trip_item":
    case "update_trip_item":
    case "delete_trip_item":
    case "add_trip_expense":
    case "add_ledger_expense":
      return <LedgerIcon size={13} />;
    case "create_booking":
    case "create_trip_todo":
    case "update_trip_memo":
      return <TripIcon size={13} />;
    case "create_block":
    case "move_block":
    case "delete_block":
      return <ScheduleIcon size={13} />;
    case "create_task":
    case "update_task":
    case "move_task":
      return <WorkIcon size={13} />;
    case "create_vault_item":
    case "update_vault_item":
    case "toggle_habit":
      return <LifeIcon size={13} />;
    case "create_contact":
      return <ConnectionsIcon size={13} />;
    default:
      return <AgentsIcon size={13} />;
  }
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

function flushIosTopChromeRepaint() {
  if (typeof document === "undefined") return;
  const nodes = document.querySelectorAll<HTMLElement>(".ios-status-cap, .topbar");
  if (!nodes.length) return;
  nodes.forEach((node) => {
    node.style.transform = "translateZ(0.01px)";
  });
  window.requestAnimationFrame(() => {
    nodes.forEach((node) => {
      node.style.transform = "";
    });
  });
}

function TripArchivePrompt({ candidate, messageId, onCloseDock }: { candidate: TripArchiveCandidate; messageId: number; onCloseDock: () => void }) {
  const { state, t, locale, go } = useApp();
  const cacheKey = `chat.archive.${candidate.attachment_id}.${candidate.project_id}`;
  const [status, setStatus] = useState<"pending" | "saved" | "dismissed">(() => readUiCache(state.user.id, cacheKey, "pending"));
  const [visibility, setVisibility] = useState<"private" | "shared">("private");
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  function finish(next: "saved" | "dismissed") {
    writeUiCache(state.user.id, cacheKey, next);
    setStatus(next);
  }
  function openVault() {
    writeUiCache(state.user.id, "trips.pid", candidate.project_id);
    writeUiCache(state.user.id, "trips.subTab", "vault");
    go("trips");
    if (window.innerWidth <= 900) onCloseDock();
  }
  if (status === "dismissed" && !candidate.archived_doc) return null;
  if (status === "saved" || candidate.archived_doc) return <div className="chat-archived-stubs"><button type="button" className="chat-stub-pill" onClick={openVault}><FolderArchive size={13} aria-hidden="true" /><span>{t("chatArchivedStub")} · {candidate.original_name}</span><ArrowUpRight size={12} aria-hidden="true" /></button></div>;
  return <section className="chat-archive-prompt" aria-label={t("chatArchiveQuestion")}>
    <strong>{t("chatArchiveQuestion")}</strong>
    <span>{candidate.original_name} · {candidate.project_name[locale]}</span>
    <div className="chat-archive-options" role="group" aria-label={t("chatArchiveVisibility")}>
      {(["private", "shared"] as const).map((option) => <button key={option} type="button" className="btn sm" aria-pressed={visibility === option} disabled={saving} onClick={() => setVisibility(option)}>{t(option === "private" ? "tripDocPrivateBadge" : "tripDocSharedBadge")}</button>)}
    </div>
    <div className="chat-archive-options">
      <button type="button" className="btn sm" disabled={saving} onClick={() => void (async () => {
        setSaving(true); setFailed(false);
        try {
          await api(`/api/chat/attachments/${candidate.attachment_id}/archive-to-trip`, "POST", { project_id: candidate.project_id, visibility, message_id: messageId });
          finish("saved");
          window.dispatchEvent(new CustomEvent("orbit:trip-hub-refresh", { detail: { projectId: candidate.project_id } }));
        } catch { setFailed(true); } finally { setSaving(false); }
      })()}>{t(saving ? "chatArchiveSaving" : "chatArchiveConfirm")}</button>
      <button type="button" className="btn sm" disabled={saving} onClick={() => finish("dismissed")}>{t("chatArchiveLater")}</button>
    </div>
    {failed && <span role="alert">{t("chatArchiveFailed")}</span>}
  </section>;
}

export function CopilotDock({ open, onClose, mode, setMode, target, setTarget }: Props) {
  const { agentPage, state, t, b, locale, cabin, go, run, reload, toast } = useApp();
  const actionBus = useActionBus();
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [attachments, setAttachments] = useState<ChatAttachment[]>([]);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<ChatAttachment | null>(null);
  const [delivered, setDelivered] = useState<Message[]>([]);
  const [optimisticUser, setOptimisticUser] = useState<{ id: number; text: string; attachments: ChatAttachment[] } | null>(null);
  const [appliedIntents, setAppliedIntents] = useState<Record<number, OrbitUiIntent[]>>({});
  const [lastEngine, setLastEngine] = useState<ChatEngineMeta | null>(null);
  const [stage, setStage] = useState("seat_thinking");
  const [routedSeat, setRoutedSeat] = useState("");
  const [thinkingSeats, setThinkingSeats] = useState<string[]>([]);
  const [shownDelta, setShownDelta] = useState("");
  const [seatMessages, setSeatMessages] = useState<Message[]>([]);
  const [deciding, setDeciding] = useState<number | null>(null);
  const [flash, setFlash] = useState<{ id: number; state: string } | null>(null);
  const [kbdOpen, setKbdOpen] = useState(false);
  const [closing, setClosing] = useState(false);
  const prevOpenRef = useRef(open);
  const closedViaSwipeRef = useRef(false);
  const isRendered = open || closing;
  const [webSearch, setWebSearch] = useState<boolean>(() => {
    try { return localStorage.getItem("orbit.chat_web_search") !== "0"; } catch { return true; }
  });
  const sending = useRef(false);
  const uploadActive = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const rawDeltaRef = useRef("");
  const shownLenRef = useRef(0);
  const twFrameRef = useRef<number | null>(null);
  const userScrolledUp = useRef(false);
  const bodyRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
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

  const scrollToEnd = (force = false) => {
    if (!force && userScrolledUp.current) return;
    endRef.current?.scrollIntoView({ block: "end", behavior: force ? "instant" : "auto" });
  };

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    if (!text) {
      el.style.removeProperty("height");
      return;
    }
    el.style.height = "auto";
    el.style.height = `${Math.min(Math.max(el.scrollHeight, 38), 156)}px`;
  }, [text]);

  useEffect(() => {
    if (open) scrollToEnd(false);
  }, [latestId, open, stage, shownDelta, seatMessages.length, optimisticUser?.id]);

  const stopTypewriter = () => {
    if (twFrameRef.current !== null) {
      window.cancelAnimationFrame(twFrameRef.current);
      twFrameRef.current = null;
    }
  };

  const startTypewriter = () => {
    if (twFrameRef.current !== null) return;
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const tick = () => {
      const full = rawDeltaRef.current;
      if (shownLenRef.current < full.length) {
        const backlog = full.length - shownLenRef.current;
        const step = reduced ? backlog : backlog > 40 ? Math.ceil(backlog / 6) : 3;
        shownLenRef.current = Math.min(full.length, shownLenRef.current + step);
        setShownDelta(full.slice(0, shownLenRef.current));
      }
      if (sending.current || shownLenRef.current < rawDeltaRef.current.length) {
        twFrameRef.current = window.requestAnimationFrame(tick);
      } else {
        twFrameRef.current = null;
      }
    };
    twFrameRef.current = window.requestAnimationFrame(tick);
  };

  useEffect(() => () => {
    stopTypewriter();
    abortRef.current?.abort();
  }, []);

  useEffect(() => {
    if (dockRef.current) dockRef.current.inert = !open;
    if (!open) return;
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeRef.current?.focus({ preventScroll: true });
    return () => previous?.focus({ preventScroll: true });
  }, [open]);

  // Sync iOS Safari / standalone PWA VisualViewport strictly from physical keyboard geometry.
  // Never collapse --vv-height synchronously on focusout (otherwise tapping Send/Photo jumps
  // the button away before iOS WebKit dispatches click/submit).
  useEffect(() => {
    const el = dockRef.current;
    if (!open || !el || window.innerWidth > 1080) {
      setKbdOpen(false);
      if (el) {
        el.style.removeProperty("--vv-height");
        el.style.removeProperty("--vv-top");
      }
      return;
    }
    let baseVvHeight = Math.max(Math.round(window.visualViewport?.height ?? 0), window.innerHeight);
    const syncViewport = () => {
      const vv = window.visualViewport;
      const vh = Math.round(vv ? vv.height : window.innerHeight);
      const vt = Math.round(vv ? vv.offsetTop : 0);
      if (vh > baseVvHeight) baseVvHeight = vh;
      const nextKbd = baseVvHeight - vh > 100;
      if (nextKbd) {
        el.style.setProperty("--vv-height", `${vh}px`);
        el.style.setProperty("--vv-top", `${vt}px`);
      } else {
        el.style.removeProperty("--vv-height");
        el.style.removeProperty("--vv-top");
      }
      setKbdOpen((prev) => {
        if (nextKbd && !prev) window.requestAnimationFrame(() => scrollToEnd(true));
        return nextKbd;
      });
    };
    syncViewport();
    const vv = window.visualViewport;
    vv?.addEventListener("resize", syncViewport);
    vv?.addEventListener("scroll", syncViewport);
    window.addEventListener("resize", syncViewport);
    return () => {
      vv?.removeEventListener("resize", syncViewport);
      vv?.removeEventListener("scroll", syncViewport);
      window.removeEventListener("resize", syncViewport);
      el.style.removeProperty("--vv-height");
      el.style.removeProperty("--vv-top");
      setKbdOpen(false);
    };
  }, [open]);

  useEffect(() => {
    if (open) {
      closedViaSwipeRef.current = false;
      setClosing(false);
      prevOpenRef.current = true;
      return;
    }
    if (!prevOpenRef.current) return;
    prevOpenRef.current = false;
    if (closedViaSwipeRef.current || (typeof window !== "undefined" && window.innerWidth > 1080)) {
      closedViaSwipeRef.current = false;
      setClosing(false);
      flushIosTopChromeRepaint();
      return;
    }
    setClosing(true);
    const timer = window.setTimeout(() => {
      setClosing(false);
      flushIosTopChromeRepaint();
    }, 230);
    return () => window.clearTimeout(timer);
  }, [open]);

  useSwipeDismiss(dockRef, {
    enabled: open && typeof window !== "undefined" && window.innerWidth <= 1080,
    interactive: true,
    onDismiss: (meta) => {
      if (meta?.viaSwipe) closedViaSwipeRef.current = true;
      onClose();
    },
  });

  useEffect(() => {
    const dialog = previewRef.current;
    if (open && preview && dialog && !dialog.open) dialog.showModal();
    if ((!open || !preview) && dialog?.open) dialog.close();
  }, [open, preview]);

  const [previewBlobUrl, setPreviewBlobUrl] = useState<string>("");
  useEffect(() => {
    if (!preview) {
      setPreviewBlobUrl("");
      return;
    }
    let alive = true;
    let objUrl = "";
    void readOrFetchFileBlob(preview.url)
      .then(({ blob }) => {
        if (!alive) return;
        objUrl = URL.createObjectURL(blob);
        setPreviewBlobUrl(objUrl);
      })
      .catch(() => {
        if (alive) setPreviewBlobUrl("");
      });
    return () => {
      alive = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [preview]);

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

  function pickChatFiles(files: File[]) {
    if (sending.current || uploadActive.current || !files.length) return;
    const places = MAX_IMAGES - attachments.length;
    if (files.length > places) setError("chatImageCount");
    void addImages(files.slice(0, places));
  }

  async function addImages(files: File[]) {
    if (sending.current || uploadActive.current) return;
    uploadActive.current = true;
    setUploading(true);
    setError("");
    let count = attachments.length;
    let total = attachments.reduce((sum, image) => sum + image.byte_size, 0);
    try {
      for (const rawFile of files) {
        if (count >= MAX_IMAGES) { setError("chatImageCount"); break; }
        const pdf = isPdfFile(rawFile);
        const file = pdf ? rawFile : await normalizeChatImage(rawFile);
        const effMime = pdf ? PDF_TYPE : file.type;
        if (!pdf && !IMAGE_TYPES.includes(effMime)) { setError("chatFileFormat"); continue; }
        const maxSingle = pdf ? PDF_LIMIT : IMAGE_LIMIT;
        if (file.size > maxSingle || file.size === 0) { setError(pdf ? "chatPdfSize" : "chatImageSize"); continue; }
        if (total + file.size > TOTAL_ATTACHMENT_LIMIT) { setError("chatFileTotal"); continue; }
        try {
          const image = await api<ChatAttachment>("/api/chat/attachments", "POST", {
            filename: file.name, mime_type: effMime, data_base64: await fileData(file),
          });
          void cacheBlobDirect(image.url, file, effMime);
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

  function stopStream() {
    abortRef.current?.abort();
  }

  async function send(message: string) {
    const body = message.trim();
    if (sending.current || uploadActive.current || (!body && !attachments.length)) return;
    const draftAttachments = [...attachments];
    sending.current = true;
    setBusy(true);
    setError("");
    rawDeltaRef.current = "";
    shownLenRef.current = 0;
    setShownDelta("");
    setSeatMessages([]);
    setStage("routed");
    setText("");
    setAttachments([]);
    setOptimisticUser({ id: -Date.now(), text: body, attachments: draftAttachments });
    userScrolledUp.current = false;
    window.requestAnimationFrame(() => scrollToEnd(true));
    const controller = new AbortController();
    abortRef.current = controller;
    startTypewriter();
    try {
      const page = agentPage.current;
      const selection = page?.userId === state.user.id && page.cabin === cabin ? page.selection : {};
      const result = await apiStream("/api/chat/stream", {
        message: body,
        mode,
        cabin,
        target,
        project_id: selection.project_id,
        page_context: selection,
        attachment_ids: draftAttachments.map((image) => image.id),
        web_search: webSearch,
      }, onPacket, controller.signal);
      stopTypewriter();
      setLastEngine(result.engine);
      setDelivered(result.messages);
      setOptimisticUser(null);
      const newest = result.messages[result.messages.length - 1];
      const intents = newest?.meta?.ui_intents;
      if (intents?.length) {
        const speakerAgent = state.agents.find((a) => a.slug === newest.speaker);
        actionBus.enqueue(intents, { speaker: speakerAgent?.name || b(newest.speaker_name), onBeforeMobileJump: onClose });
      }
      void reload();
    } catch (issue) {
      stopTypewriter();
      setOptimisticUser(null);
      if (issue instanceof DOMException && issue.name === "AbortError") {
        toast(t("chatStopped"));
        void reload();
      } else {
        setText((current) => current || message);
        setAttachments((current) => current.length ? current : draftAttachments);
        if (issue instanceof ApiError && issue.status === 409 && draftAttachments.length) {
          setError("chatAttachmentUsed");
        } else if (issue instanceof ApiError && issue.status === 404 && draftAttachments.length) {
          setError("chatAttachmentMissing");
        } else {
          setError("chatSendFailed");
        }
      }
    } finally {
      abortRef.current = null;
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
      case "workspace_read":
      case "web_searching":
        setRoutedSeat(packet.seat);
        setThinkingSeats([packet.seat]);
        setStage(packet.type);
        break;
      case "delta":
        setRoutedSeat(packet.seat);
        rawDeltaRef.current += packet.text;
        startTypewriter();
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
      const result = await run(() => api<{ action_state: string; ui_intents?: OrbitUiIntent[] }>(
        `/api/chat/messages/${m.id}/action`, "POST", { action },
      ));
      if (result?.action_state === "applied" || result?.action_state === "undone") {
        setFlash({ id: m.id, state: result.action_state });
      }
      if (action === "approve" && result?.ui_intents?.length) {
        setAppliedIntents((prev) => ({ ...prev, [m.id]: result.ui_intents! }));
        const speakerAgent = state.agents.find((a) => a.slug === m.speaker);
        actionBus.enqueue(result.ui_intents, { speaker: speakerAgent?.name || b(m.speaker_name), onBeforeMobileJump: onClose });
      }
    } finally {
      setDeciding(null);
    }
  };
  const formatStep = (step: ManifestStep): { kindLabel: string; code: string; title: string; meta: string } => {
    const title = String(step[`title_${locale}`] ?? step.title ?? "").trim();
    const badge = String(step.badge ?? "").trim();
    const day = String(step.date ?? "").trim();
    const start = String(step.start ?? "").trim();
    const end = String(step.end ?? "").trim();
    switch (step.kind) {
      case "create_trip": {
        const sd = String(step.start_date ?? "").trim();
        const ed = String(step.end_date ?? "").trim();
        const dest = String(step.destination ?? "").trim();
        const range = sd && ed ? `${sd} – ${ed}` : sd || ed;
        return { kindLabel: t("stepKindTrip"), code: "", title, meta: [range, dest].filter(Boolean).join(" · ") };
      }
      case "create_trip_item":
      case "update_trip_item":
      case "delete_trip_item":
      case "create_booking": {
        const travelers = Array.isArray(step.travelers) ? step.travelers.filter((name) => typeof name === "string").join(", ") : "";
        const address = typeof step.address === "string" ? (step.address.trim() ? t("stepAddress", { address: step.address }) : t("stepClearAddress")) : "";
        const when = [!title.startsWith(day) && day, start && end ? `${start}–${end}` : start, travelers && t("stepTravelers", { names: travelers }), address].filter(Boolean).join(" · ");
        return {
          kindLabel: step.kind === "create_booking" ? t("stepKindBooking") : t("stepKindTripItem"),
          code: badge,
          title,
          meta: when,
        };
      }
      case "add_trip_expense": {
        const amt = step.amount ? `${step.currency || "CNY"} ${step.amount}` : "";
        return { kindLabel: t("stepKindExpense"), code: amt, title, meta: String(step.category ?? "").trim() };
      }
      case "create_block":
      case "move_block":
      case "delete_block": {
        const when = [day, start && end ? `${start}–${end}` : start].filter(Boolean).join(" · ");
        return { kindLabel: t("stepKindBlock"), code: "", title, meta: when };
      }
      case "create_task":
        return { kindLabel: t("stepKindTask"), code: String(step.priority ?? "").trim(), title, meta: String(step.due_date ?? "").trim() };
      case "move_task":
        return { kindLabel: t("stepKindMoveTask"), code: "", title, meta: "" };
      case "update_task": {
        const st = step.status ? t(`chatTaskStatus_${String(step.status)}`) : "";
        const pr = step.priority ? String(step.priority).toUpperCase() : "";
        return { kindLabel: t("stepKindTask"), code: pr, title, meta: [st, String(step.due_date ?? "").trim()].filter(Boolean).join(" · ") };
      }
      case "toggle_habit":
        return { kindLabel: t("stepKindHabit"), code: "", title, meta: step.done === false ? t("undone") : t("colDone") };
      case "create_vault_item":
      case "update_vault_item":
        return { kindLabel: t("stepKindVault"), code: "", title, meta: String(step.expires_on ?? step.expiry_date ?? "").trim() };
      case "create_trip_todo":
        return { kindLabel: t("stepKindTripTodo"), code: "", title, meta: String(step.stage ?? "").trim() };
      case "update_trip_memo":
        return { kindLabel: t("stepKindTripMemo"), code: "", title, meta: "" };
      case "create_contact":
        return { kindLabel: t("stepKindContact"), code: String(step.handle ?? "").trim(), title: String(step.display_name ?? title).trim(), meta: String(step.role_title ?? step.timezone ?? "").trim() };
      case "save_memory":
        return { kindLabel: t("stepKindMemory"), code: "", title, meta: "" };
      default:
        return { kindLabel: "", code: badge, title, meta: "" };
    }
  };

  return (
    <aside ref={dockRef} className="copilot-shell" data-state={open ? "open" : "closed"} data-rendered={isRendered ? "true" : "false"}
      data-dragging={dragging} data-kbd={kbdOpen || undefined} aria-label={t("agentDock")} aria-hidden={!open}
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
        pickChatFiles(Array.from(event.dataTransfer.files));
      }}>
      <header className="dock-hd">
        <button type="button" className="dock-back-btn" onClick={onClose} aria-label={t("close")}>
          <ChevronLeft size={16} strokeWidth={2.1} aria-hidden="true" />
          <span>{t("backShort")}</span>
        </button>
        {isRendered && lead && (
          <MascotAvatar
            url={lead.avatar_url}
            animal={lead.animal_id}
            artStyle="cel"
            variant="bust"
            pose={busy ? "work" : "sit"}
            shape="medallion"
            name={lead.name}
            size={32}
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
        <button ref={closeRef} type="button" className="icon-btn dock-close-btn" onClick={onClose} aria-label={t("close")}><CloseIcon size={18} /></button>
      </header>
      <div className="dock-stream-bar" data-active={busy} aria-hidden="true" />
      <div className="dock-modes">
        <div className="dock-toolbar">
          <Seg value={mode} label={t("agentDock")} onChange={(value) => { if (!busy) setMode(value); }} options={[
            { id: "router", label: t("modeRouter") }, { id: "direct", label: t("modeDirect") }, { id: "roundtable", label: t("modeRound") },
          ]} />
          <div className="dock-exec-pills" role="group" aria-label={t("receiptHeading")}>
            <button
              type="button"
              className="dock-exec-btn"
              aria-pressed={actionBus.execMode === "guided"}
              title={t("execGuidedHint")}
              onClick={() => actionBus.setExecMode("guided")}
            >
              <MousePointer2 size={12} strokeWidth={1.65} aria-hidden="true" />
              <span>{t("execGuidedShort")}</span>
            </button>
            <button
              type="button"
              className="dock-exec-btn"
              aria-pressed={actionBus.execMode === "fast"}
              title={t("execFastHint")}
              onClick={() => actionBus.setExecMode("fast")}
            >
              <Zap size={12} strokeWidth={1.65} aria-hidden="true" />
              <span>{t("execFastShort")}</span>
            </button>
          </div>
        </div>
        {mode === "direct" && (
          <Select
            ariaLabel={t("target")}
            value={target}
            onChange={(value) => { if (!busy) setTarget(value); }}
            options={state.agents.map((a) => ({ value: a.slug, label: `${a.name} · ${b(a.role)}` }))}
          />
        )}
      </div>
      <div
        ref={bodyRef}
        className="dock-body"
        onScroll={() => {
          const el = bodyRef.current;
          if (!el) return;
          userScrolledUp.current = el.scrollHeight - el.scrollTop - el.clientHeight > 80;
        }}
      >
        {messages.length === 0 && !optimisticUser && (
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
            <div key={m.id} className="msg-user-turn">
              {!!m.attachments?.length && (
                <div className="msg-user-images">
                  {m.attachments.map((image) => (
                    <AttachmentThumb key={image.id} image={image} onOpen={() => setPreview(image)} />
                  ))}
                </div>
              )}
              {m.content[locale] && (
                <div className="msg user">
                  <p>{m.content[locale]}</p>
                </div>
              )}
            </div>
          ) : (
            <div key={m.id} className="msg agent">
              <div className="msg-head">
                {agent && <MascotAvatar url={agent.avatar_url} name={agent.name} size={24} ring={false} />}
                <strong>{agent?.name || b(m.speaker_name)}</strong>
                {agent && <span className="msg-role">{b(agent.role)}</span>}
              </div>
              <div className="msg-copy">
                <RichChatText text={b(m.content)} />
                {!!m.meta?.bullets?.length && (
                  <ul className="msg-list">{m.meta.bullets.map((bullet, index) => <li key={index}>{renderInlineRich(bullet, `b-${m.id}-${index}`)}</li>)}</ul>
                )}
                <ChatSources meta={m.meta} />
                {m.meta?.engine?.mode === "gateway_error" && (
                  <p className="chat-fallback">
                    <TriangleAlert size={13} strokeWidth={1.65} aria-hidden="true" />
                    {t("chatFallback", { reason: t(`chatReason_${m.meta.engine.reason || "upstream_error"}`) })}
                  </p>
                )}
                {!!m.meta?.archived_trip_docs?.length && (
                  <div className="chat-archived-stubs">
                    {m.meta.archived_trip_docs.map((doc) => (
                      <button
                        key={doc.id}
                        type="button"
                        className="chat-stub-pill"
                        onClick={() => {
                          writeUiCache(state.user.id, "trips.pid", doc.project_id);
                          writeUiCache(state.user.id, "trips.subTab", "vault");
                          go("trips");
                          if (typeof window !== "undefined" && window.innerWidth <= 900) onClose();
                        }}
                      >
                        <FolderArchive size={13} strokeWidth={1.8} aria-hidden="true" />
                        <span>{t("chatArchivedStub")} · {doc.title}.{doc.ext}</span>
                        <ArrowUpRight size={12} strokeWidth={1.8} aria-hidden="true" />
                      </button>
                    ))}
                  </div>
                )}
                {m.meta?.trip_archive_candidates?.map((candidate) => (
                  <TripArchivePrompt key={`${state.user.id}:${candidate.attachment_id}:${candidate.project_id}`} candidate={candidate} messageId={m.id} onCloseDock={onClose} />
                ))}
                {(() => {
                  const originalReceipts = m.meta?.ui_intents?.length ? m.meta.ui_intents : appliedIntents[m.id];
                  const addressIds = new Set((m.action?.steps ?? (m.action ? [m.action] : []))
                    .filter((step) => typeof step.address === "string" && step.item_id != null).map((step) => String(step.item_id)));
                  const receipts = originalReceipts?.map((intent) => intent.target_kind === "trip_item" && addressIds.has(String(intent.target_id))
                    ? { ...intent, action_id: "trips.focus_address" } : intent);
                  const speakerLabel = agent?.name || b(m.speaker_name);
                  if (m.action) {
                    const steps: ManifestStep[] = m.action.kind === "manifest" && Array.isArray(m.action.steps)
                      ? m.action.steps
                      : [m.action];
                    const planState = m.action_state || "pending";
                    const isApplying = deciding === m.id;
                    return (
                      <section className="orbit-plan-card" data-state={planState} aria-label={t("receiptHeading")}>
                        {flash?.id === m.id && flash.state === m.action_state && (
                          <span key={flash.state} className="action-sweep" aria-hidden="true" />
                        )}
                        <header className="orbit-plan-hd">
                          <span className="orbit-plan-status">
                            {planState === "applied"
                              ? <Check size={13} strokeWidth={2.2} aria-hidden="true" />
                              : <span className="orbit-plan-dot" aria-hidden="true" />}
                            <strong>
                              {planState === "applied"
                                ? t("planTitleApplied", { n: steps.length })
                                : planState === "undone"
                                  ? t("planTitleUndone")
                                  : t("planTitlePending", { n: steps.length })}
                            </strong>
                          </span>
                          {planState === "applied" && !!receipts?.length && (
                            <button
                              type="button"
                              className="orbit-receipt-replay"
                              data-address={receipts.some((intent) => intent.action_id === "trips.focus_address")}
                              onClick={() => actionBus.enqueue(receipts, { speaker: speakerLabel, force: true, mode: "guided", onBeforeMobileJump: onClose })}
                            >
                              <Play size={11} strokeWidth={1.8} aria-hidden="true" />
                              <span>{t("receiptReplayShort")}</span>
                            </button>
                          )}
                        </header>
                        <ol className="orbit-plan-rows">
                          {steps.map((st, idx) => {
                            const info = formatStep(st);
                            return (
                              <li key={idx} className="orbit-plan-row">
                                <span className="orbit-plan-ic" aria-hidden="true"><StepIcon kind={st.kind} /></span>
                                <div className="orbit-plan-main">
                                  <div className="orbit-plan-line">
                                    {info.code && <span className="orbit-plan-code tnum">{info.code}</span>}
                                    <span className="orbit-plan-title">{info.title}</span>
                                  </div>
                                  {(info.kindLabel || info.meta) && (
                                    <div className="orbit-plan-sub tnum">
                                      {[info.kindLabel, info.meta].filter(Boolean).join(" · ")}
                                    </div>
                                  )}
                                </div>
                              </li>
                            );
                          })}
                        </ol>
                        <footer className="orbit-plan-ft">
                          {planState === "applied" ? (
                            <>
                              {!!receipts?.length && (
                                <button
                                  type="button"
                                  className="orbit-plan-locate"
                                  onClick={() => actionBus.enqueue(receipts, { speaker: speakerLabel, force: true, onBeforeMobileJump: onClose })}
                                >
                                  <span>{window.innerWidth <= 900 ? t("receiptLocateMobile") : t("receiptLocate")}</span>
                                  <ArrowUpRight size={13} strokeWidth={1.8} aria-hidden="true" />
                                </button>
                              )}
                              <button type="button" className="orbit-plan-undo" disabled={deciding !== null} onClick={() => void decide(m, "dismiss")}>
                                <UndoIcon size={13} />
                                <span>{m.action.kind === "manifest" ? t("undoManifest") : t("undo")}</span>
                              </button>
                            </>
                          ) : planState === "undone" ? (
                            <span className="muted small">{t("undone")}</span>
                          ) : (
                            <button type="button" className="btn primary orbit-plan-cta" disabled={deciding !== null} onClick={() => void decide(m, "approve")}>
                              <Check size={14} strokeWidth={2} aria-hidden="true" />
                              <span>
                                {isApplying
                                  ? t("planApplying")
                                  : steps.length > 1 ? t("planApplyMulti", { n: steps.length }) : t("planApplySingle")}
                              </span>
                            </button>
                          )}
                        </footer>
                      </section>
                    );
                  }
                  return (
                    <>
                      <ActionResults message={m} />
                      {!!receipts?.length && (
                        <div className="orbit-inline-receipts" role="region" aria-label={t("receiptHeading")}>
                          {receipts.map((intent, idx) => (
                            <div key={`${intent.action_id}-${idx}`} className="orbit-inline-row">
                              <span className="orbit-inline-dot" data-kind={intent.change_kind} aria-hidden="true" />
                              <span className="orbit-inline-title">{b(intent.label)}</span>
                              <button
                                type="button"
                                className="orbit-receipt-locate"
                                onClick={() => actionBus.enqueue([intent], { speaker: speakerLabel, force: true, onBeforeMobileJump: onClose })}
                              >
                                <span>{window.innerWidth <= 900 ? t("receiptLocateMobile") : t("receiptLocate")}</span>
                                <ArrowUpRight size={13} strokeWidth={1.7} aria-hidden="true" />
                              </button>
                            </div>
                          ))}
                          <button
                            type="button"
                            className="orbit-receipt-replay orbit-inline-replay"
                            data-address={receipts.some((intent) => intent.action_id === "trips.focus_address")}
                            onClick={() => actionBus.enqueue(receipts, { speaker: speakerLabel, force: true, mode: "guided", onBeforeMobileJump: onClose })}
                          >
                            <Play size={11} strokeWidth={1.8} aria-hidden="true" />
                            <span>{t("receiptReplayShort")}</span>
                          </button>
                        </div>
                      )}
                    </>
                  );
                })()}
              </div>
            </div>
          );
        })}
        {optimisticUser && (
          <div className="msg-user-turn">
            {!!optimisticUser.attachments.length && (
              <div className="msg-user-images">
                {optimisticUser.attachments.map((image) => (
                  <AttachmentThumb key={image.id} image={image} onOpen={() => setPreview(image)} />
                ))}
              </div>
            )}
            {optimisticUser.text && (
              <div className="msg user">
                <p>{optimisticUser.text}</p>
              </div>
            )}
          </div>
        )}
        {busy && (
          <>
            {!shownDelta && seatMessages.length === 0 && (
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
            )}
            {shownDelta && (
              <div className="msg agent">
                <div className="msg-head">
                  {lead && <MascotAvatar url={lead.avatar_url} name={lead.name} size={24} ring={false} status="working" />}
                  <strong>{lead?.name}</strong>
                  {lead && <span className="msg-role">{b(lead.role)}</span>}
                </div>
                <div className="msg-copy">
                  <RichChatText text={shownDelta} caret />
                </div>
              </div>
            )}
            {seatMessages.map((message) => (
              <div className="msg agent" key={message.id}>
                <div className="msg-head"><strong>{b(message.speaker_name)}</strong></div>
                <div className="msg-copy"><RichChatText text={b(message.content)} /></div>
              </div>
            ))}
          </>
        )}
        <div ref={endRef} />
      </div>
      <form className="dock-composer" onSubmit={(event) => { event.preventDefault(); if (busy) stopStream(); else void send(text); }}
        onPaste={(event) => {
          const files = Array.from(event.clipboardData.files).filter((file) => file.type.startsWith("image/") || isPdfFile(file));
          if (!files.length) return;
          if (!event.clipboardData.getData("text/plain")) event.preventDefault();
          pickChatFiles(files);
        }}>
        <div className="dock-composer-box">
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
          <textarea
            ref={textareaRef}
            value={text}
            rows={1}
            onChange={(event) => setText(event.target.value)}
            placeholder={t("chatPh")}
            maxLength={2000}
            aria-label={t("chatPh")}
            enterKeyHint="send"
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                event.preventDefault();
                if (!busy) void send(text);
              }
            }}
          />
          {error && <p className="chat-error" role="alert">{t(error)}</p>}
          <div className="dock-composer-actions">
            <label
              className="icon-btn dock-attach-btn"
              data-disabled={(disabled || attachments.length >= MAX_IMAGES) || undefined}
              aria-label={t("chatAddFiles")}
              title={t("chatAddFiles")}
            >
              <ImagePlus size={18} strokeWidth={1.65} aria-hidden="true" />
              <input
                ref={fileRef}
                className="dock-file-overlay"
                type="file"
                accept="image/*,application/pdf,.pdf"
                multiple
                disabled={disabled || attachments.length >= MAX_IMAGES}
                onChange={(event) => {
                  const files = Array.from(event.currentTarget.files ?? []);
                  event.currentTarget.value = "";
                  pickChatFiles(files);
                }}
              />
            </label>
            <label
              className="icon-btn dock-attach-btn dock-camera-btn"
              data-disabled={(disabled || attachments.length >= MAX_IMAGES) || undefined}
              aria-label={t("cameraCapture")}
              title={t("cameraCapture")}
            >
              <Camera size={17} strokeWidth={1.65} aria-hidden="true" />
              <input
                className="dock-file-overlay"
                type="file"
                accept="image/*"
                capture="environment"
                disabled={disabled || attachments.length >= MAX_IMAGES}
                onChange={(event) => {
                  const files = Array.from(event.currentTarget.files ?? []);
                  event.currentTarget.value = "";
                  pickChatFiles(files);
                }}
              />
            </label>
            <button
              type="button"
              className="dock-web-btn"
              data-on={webSearch}
              aria-pressed={webSearch}
              title={webSearch ? t("chatWebSearchOnHint") : t("chatWebSearchOffHint")}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => {
                setWebSearch((cur) => {
                  const next = !cur;
                  try { localStorage.setItem("orbit.chat_web_search", next ? "1" : "0"); } catch { /* ignore */ }
                  return next;
                });
              }}
            >
              <Globe size={13} strokeWidth={1.8} aria-hidden="true" />
              <span>{t("chatWebSearch")}</span>
            </button>
            {uploading && <span className="muted small" role="status">{t("chatUploading")}</span>}
            {dragging && <span className="muted small">{t("chatDropFiles")}</span>}
            <div className="dock-composer-right">
              <VoiceMicButton
                compact
                locale={locale}
                contextHint="chat"
                disabled={disabled}
                t={t}
                onTranscript={(tr) => setText((cur) => (cur ? `${cur} ${tr}` : tr))}
                onError={(msg) => toast(msg)}
              />
              {busy ? (
                <button type="button" className="btn sm dock-stop-btn" onMouseDown={(event) => event.preventDefault()} onClick={stopStream}>
                  <Square size={11} strokeWidth={1.8} fill="currentColor" aria-hidden="true" />
                  <span>{t("stopGen")}</span>
                </button>
              ) : (
                <button
                  type="submit"
                  className="dock-send-circle"
                  aria-label={t("send")}
                  title={t("send")}
                  disabled={uploading || (!text.trim() && !attachments.length)}
                  onMouseDown={(event) => event.preventDefault()}
                  onTouchEnd={(event) => {
                    if (!uploading && !busy && (text.trim() || attachments.length)) {
                      event.preventDefault();
                      void send(text);
                    }
                  }}
                >
                  <ArrowUp size={16} strokeWidth={2.2} aria-hidden="true" />
                </button>
              )}
            </div>
          </div>
        </div>
      </form>
      <dialog ref={previewRef} className="chat-preview" aria-label={t("chatImagePreview")} onClose={() => setPreview(null)}
        onClick={(event) => { if (event.target === event.currentTarget) event.currentTarget.close(); }}>
        {preview && (() => {
          const isPdfPreview = preview.mime_type === PDF_TYPE || /\.pdf$/i.test(preview.filename || "");
          return (
            <div className={`chat-preview-frame${isPdfPreview ? " is-pdf" : ""}`}>
              <div className="chat-preview-heading">
                <strong>{preview.filename || t("chatImage")}</strong>
                <div className="row-gap">
                  <a className="btn sm" href={previewBlobUrl || preview.url} download={preview.filename || "voucher"}>
                    <Download size={13} strokeWidth={1.75} /> {t("chatDownloadFile")}
                  </a>
                  <button type="button" className="icon-btn" onClick={() => previewRef.current?.close()} aria-label={t("close")}>
                    <CloseIcon size={18} />
                  </button>
                </div>
              </div>
              {isPdfPreview
                ? <iframe className="chat-pdf-iframe" src={previewBlobUrl || preview.url} title={preview.filename || "PDF"} />
                : <img src={previewBlobUrl || preview.url} alt={preview.filename || t("chatImage")} />}
            </div>
          );
        })()}
      </dialog>
    </aside>
  );
}
