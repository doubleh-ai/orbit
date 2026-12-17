import { Fragment, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ArrowUp, ArrowUpRight, BookOpen, ListChecks, WandSparkles, Camera, Check, ChevronLeft, Copy, Download, FileText, FolderArchive, Globe, Paperclip, Plus, ChevronDown, Play, Square, TriangleAlert } from "lucide-react";
import { ApiError, api, apiStream, uploadFile, newUploadId, dismissPendingUpload, hasPendingUpload, sha256 } from "../api";
import { AttachmentUploadQueue, matchPickedFiles, type RunningUpload } from "../attachmentUploadQueue";
import { AttachmentTile } from "./AttachmentTile";
import { uploadFailureReason, uploadStatusLabel, type UploadStatus } from "../uploadUi";
import { ASSISTANT_CHAT, ASSISTANT_SLUG, assistantOf, latestReplyId, mainReply } from "../assistant";
import { travelerName } from "../tripTracks";
import { useApp, useChatSelection } from "../ctx";
import { cycleModalTab } from "../ui";
import { cleanExternalUrl, renderInlineRich, RichChatText } from "./RichChatText";
import { GoogleDayReply } from "./GoogleDayReply";
import { GOOGLE_CONNECTIONS_OPEN } from "../googleAvailability";
import { isTemporaryDevice } from "../devicePrivacy";
import { chatDraftKey, requestDraftReview, useHasSharedDraft, useInputDraft } from "../chatDraft";
import { cacheBlobDirect, currentOfflineEpoch, readOrFetchFileBlob } from "../offlineVault";
import { useSwipeDismiss } from "../swipeBack";
import type { Bi, Cabin, ChatAttachment, ChatEngineMeta, TripArchiveCandidate, ChatStreamPacket, ManifestStep, Message } from "../types";
import { MeetingOfferReply } from "./MeetingOfferReply";
import { ScheduleReceiptEditor, scheduleSlot } from "./ScheduleReceiptEditor";
import { useChatDecision } from "./useChatDecision";
import "./ChatDecision.css";
import { ExpenseReceipt, ExpenseDraftList } from "./ExpenseReceipt";
import "./ConversationPicker.css";
import "../styles/assistant-intake.css";
import { readUiCache, writeUiCache } from "../uiCache";
import { MascotAvatar } from "./MascotAvatar";
import { useActionBus } from "./OrbitActionBus";
import { IMAGE_TYPES, normalizeImage } from "../normalizeImage";
import { VoiceMicButton } from "./VoiceMicButton";
import { OrbitCall } from "./OrbitCall";
import { NaviConversation } from "./NaviConversation";
import { offersReusableSkill, SharedSkills } from "./SharedSkills";
import { AgentsIcon, CloseIcon, ConnectionsIcon, LedgerIcon, LifeIcon, ScheduleIcon, TripIcon, UndoIcon, WorkIcon } from "./Icons";

type CancelStatus = "cancelled" | "committed" | "unknown";
type NextMessage = {
  kind: "supplement" | "separate"; version: string; scope: string; message: string;
};
type ActiveChat = {
  scope: string;
  draftKey: string;
  next?: NextMessage;
  id: string;
  controller: AbortController;
  background?: boolean;
  cancellation?: Promise<CancelStatus>;
};

// Keep only opaque identifiers. An identical caption can be a newer edit.
function retryId(key: string, digest: string | null, version: string, inMemoryId?: string) {
  if (isTemporaryDevice() || !digest) return inMemoryId ?? newUploadId();
  try {
    const [savedDigest, savedId] = (sessionStorage.getItem(key) || "").split(":");
    if (savedDigest === digest && /^[0-9a-f]{32}$/.test(savedId)) return savedId;
  } catch { /* Same-page retry remains available with storage disabled. */ }
  const id = inMemoryId ?? newUploadId();
  try { sessionStorage.setItem(key, [digest, id, version].join(":")); } catch { /* in-memory fallback */ }
  return id;
}

function pendingReceipt(scope: string) {
  if (isTemporaryDevice()) return;
  try {
    const [, id, version] = (sessionStorage.getItem("orbit.chat.retry." + scope) || "").split(":");
    if (id && /^[0-9a-f]{32}$/.test(id)) return { id, version };
  } catch { /* use memory only */ }
}

type ChatUploadJob = {
  id: string;
  file: File;
  epoch: string;
  progress: number;
  status: UploadStatus;
  retrying?: boolean;
  reason?: string;
};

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
    { title: { zh: "天气与动线排雷", en: "Weather & itinerary audit" }, body: { zh: "检查降温与店休风险", en: "Check weather and closures" }, prompt: { zh: "查一下京都这几天天气和行程动线有没有坑", en: "Check Kyoto weather and audit our itinerary" } },
  ],
  ledger: [
    { title: { zh: "语音或一句话记一笔", en: "Log an expense in one line" }, body: { zh: "自动识别币种与分摊人", en: "Auto-detects currency & split" }, prompt: { zh: "帮我记一笔：札幌拉面晚餐 6800 日元，我和同行人均摊", en: "Log an expense: Sapporo ramen dinner 6800 JPY, split equally" } },
    { title: { zh: "核对多币种结清方案", en: "Review multi-currency settlements" }, body: { zh: "汇总原币种与折算净额", en: "Summarize native & base balances" }, prompt: { zh: "帮我看看当前账本的支出构成和待结清金额", en: "Summarize current ledger spending and pending settlements" } },
  ],
  life: [
    { title: { zh: "开启专注冲刺与打卡", en: "Focus sprint & habit check" }, body: { zh: "查看今天的习惯和可用时间", en: "Review habits and available time" }, prompt: { zh: "帮我看看今天还有哪些习惯没打卡，顺便安排一段专注时间", en: "Check today's remaining habits and suggest a focus block" } },
    { title: { zh: "整理证照效期", en: "Review document expiry" }, body: { zh: "提前提醒续期", en: "Renewal reminders ahead" }, prompt: { zh: "检查护照与签证的有效期", en: "Check passport and visa expiry" } },
  ],
  connections: [
    { title: { zh: "添加一位外部关系网成员", en: "Add an external network contact" }, body: { zh: "记录时区、角色与出行偏好", en: "Save timezone, role & preferences" }, prompt: { zh: "帮我在联络舱添加外部伙伴 Avery，常驻新加坡，偏好早班机", en: "Add external contact Avery in Connections, based in Singapore, prefers morning flights" } },
    { title: { zh: "梳理同行旅伴与时区重叠", en: "Review travel circle & timezones" }, body: { zh: "看看谁和我的工作时段重叠", en: "Check overlap across friends" }, prompt: { zh: "帮我看看联络舱里的好友和旅伴分别在什么时区", en: "Summarize my Connections friends and travel contacts by timezone" } },
  ],
  agents: [
    { title: { zh: "检查行程和工作冲突", en: "Check for conflicts" }, body: { zh: "一起核对出行日期与发布日", en: "Compare travel dates with a launch" }, prompt: { zh: "元旦能不能把出行和发布都排下？", en: "Can we fit both the trip and the launch around New Year?" } },
  ],
};

interface Props {
  onReady: (ready: boolean) => void;
  focusMessage?: { id: number };
  open: boolean; onClose: () => void;
  mode: "router" | "direct" | "roundtable"; setMode: (m: "router" | "direct" | "roundtable") => void;
  target: string; setTarget: (slug: string) => void;
}

const PDF_TYPE = "application/pdf";
const IMAGE_LIMIT = 4 * 1024 * 1024;
const PDF_LIMIT = 12 * 1024 * 1024;
const TOTAL_ATTACHMENT_LIMIT = 16 * 1024 * 1024;
const MAX_IMAGES = 3;

function isPdfFile(file: File): boolean {
  return file.type === PDF_TYPE || /\.pdf$/i.test(file.name || "");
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

function flightSource(meta: Message["meta"]) {
  const board = meta?.flight_board;
  if (!board || !meta?.citations?.[0] || !board.scheduled) return null;
  const source = parseCitationSource(meta.citations[0]);
  if (!source) return null;
  try {
    const url = new URL(source.url);
    if (url.username || url.password || !url.hostname) return null;
    return { ...board, domain: url.hostname, url: source.url };
  } catch { return null; }
}

function ChatSources({ meta, skipFirst }: { meta?: Message["meta"]; skipFirst: boolean }) {
  const { t } = useApp();
  const records = new Set((meta?.evidence ?? []).flatMap((source) => typeof source?.label === "string" && source.label.trim() ? [source.label.trim()] : []));
  const citations = [...new Set(meta?.citations)].slice(skipFirst ? 1 : 0).filter((source) => !records.has(source.trim()));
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

function StepIcon({ kind }: { kind: string }) {
  switch (kind) {
    case "add_trip_expense":
    case "add_ledger_expense":
      return <LedgerIcon size={13} />;
    case "create_trip":
    case "create_trip_item":
    case "update_trip_item":
    case "delete_trip_item":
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
    { count: message.schedule_retry ? 0 : counts.skipped, label: t("chatActionsSkipped", { n: counts.skipped }) },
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

function chatTurns(messages: Message[]) {
  const turns: { user?: Message; replies: Message[] }[] = [];
  for (const message of messages) {
    if (message.sender === "user") turns.push({ user: message, replies: [] });
    else {
      if (!turns.length || message.meta?.schedule_continuation) turns.push({ replies: [] });
      turns[turns.length - 1].replies.push(message);
    }
  }
  return turns;
}

function TripArchivePrompt({ candidate, messageId, onCloseDock }: { candidate: TripArchiveCandidate; messageId: number; onCloseDock: () => void }) {
  const { state, t, locale, openRecord } = useApp();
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
    openRecord({ cabin: "trips", id: candidate.project_id, vault: true });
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

export function CopilotDock({ open, onReady, focusMessage: focusRequest, onClose, mode, setMode, target, setTarget }: Props) {
  const focusMessage = focusRequest?.id;
  useEffect(() => { onReady(true); }, [onReady]);
  const { chatJobs, agentPage, state, t, b, locale, skin, cabin, go, openRecord, reload, toast, offline, openQuickImport } = useApp();
  const actionBus = useActionBus();
  const [temporary, setTemporary] = useState(false);
  const [dictating,setDictating] = useState(false);
  const [talking, setTalking] = useState(false);
  const [skills, setSkills] = useState<{ uid: number; source?: { id: number; scope: string; text?: string; answerId?: number } } | null>(null);
  const [declinedSkill, setDeclinedSkill] = useState("");
  useEffect(() => { if (!open || temporary) setSkills(null); }, [open, temporary]);
  const [archived, setArchived] = useState<{ message: Message; origin?: Message; scope: string }>();
  const [sessionMessages, setSessionMessages] = useState<Message[]>([]);
  const selection = useChatSelection();
  const selectedTask = state.tasks.find((task) => task.id === selection.task_id);
  const ledger = state.ledgers?.find((l) => l.id === selection.ledger_id);
  const selectedProject = state.projects.find((p) => p.id === selection.project_id);
  const destination = temporary ? ".temporary" : selection.ledger_id ? ".ledger." + selection.ledger_id
    : selection.project_id ? ".project." + selection.project_id : cabin === "triage" ? "" : "." + cabin;
  // History and the live call stay in the same project. Each task keeps its
  // own unsent text, files, in-flight uploads and delivery receipt.
  const conversationKey = chatDraftKey(state.user.id, mode, target, destination, temporary);
  const taskScope = !temporary && selection.task_id ? ".task." + selection.task_id : "";
  const key = conversationKey + taskScope;
  const expenses = (state.followups ?? []).filter(item => {
    const scope = item.expense_scope;
    return item.kind === "expense" && item.status === "waiting" && scope?.mode === mode &&
      scope.target === (mode === "direct" ? target : "") && scope.cabin === cabin &&
      scope.project_id === (selection.project_id ?? null) && scope.ledger_id === (selection.ledger_id ?? null);
  });
  const receiptsByTurn = new Map((temporary || mode !== "router" ? [] : state.followups ?? [])
    .filter(item => item.expense && item.expense_scope?.mode === mode)
    .map(item => [item.expense!.last_message_id, item]));
  const expense = !temporary && expenses.length === 1 ? expenses[0] : undefined;
  const [delivered, setDelivered] = useState<Message[]>([]);
  const persistedId = state.messages[state.messages.length - 1]?.id ?? 0;
  const allMessages = [...state.messages, ...delivered.filter((message) => message.id > persistedId)];
  const history = mode !== "router";
  useLayoutEffect(() => { if (history || temporary) setTalking(false); }, [history, temporary]);
  const replyId = temporary || history ? undefined : latestReplyId(allMessages);
  const draft = useInputDraft(key, expense && { id: expense.id, version: expense.version }, replyId);
  const { text, setText, snapshot: draftSnapshot, clearSent: clearSentDraft } = draft;
  const capture = useInputDraft(chatDraftKey(state.user.id));
  const hasShares = useHasSharedDraft(capture.key);
  const captureWaiting = hasShares || (capture.key !== key && Boolean(capture.text.trim() || capture.info.files.length));
  const reviewRequired = !!draft.info.route;
  const [busy, setBusy] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const pickerToggle = useRef<HTMLButtonElement>(null);
  const conversationScope = `${state.user.id}:${mode}:${mode === "direct" ? target : ""}`;
  const attachmentScope = conversationScope + destination + taskScope;
  const files = draft.info.files;
  const attachments = files.flatMap((entry) => entry.uploaded ? [entry.uploaded] : []);
  const pendingFiles = files.filter((entry) => !entry.uploaded);
  const [uploadingByScope, setUploadingByScope] = useState<Record<string, boolean>>({});
  const uploading = !!uploadingByScope[key];
  const setUploading = (value: boolean) => setUploadingByScope((all) => ({ ...all, [key]: value }));
  const [jobsByScope, setJobsByScope] = useState<Record<string, ChatUploadJob[]>>({});
  const uploadJobs: ChatUploadJob[] = pendingFiles.map((entry) => jobsByScope[key]?.find((job) => job.id === entry.id)
    ?? { file: entry.file, id: entry.id, epoch: currentOfflineEpoch(), progress: 0, status: "queued" as const });
  const setUploadJobs = (change: (current: ChatUploadJob[]) => ChatUploadJob[]) => {
    setJobsByScope((all) => ({ ...all, [key]: change(all[key] || []) }));
  };
  const [pendingUpload, setPendingUpload] = useState<{ scope: string; value: boolean } | null>(null);
  useEffect(() => {
    let active = true;
    if (uploadJobs.length === 0) {
      void hasPendingUpload(attachmentScope).then((value) => {
        if (active) setPendingUpload({ scope: attachmentScope, value });
      }).catch(() => { if (active) setPendingUpload({ scope: attachmentScope, value: false }); });
    }
    return () => { active = false; };
  }, [attachmentScope, uploadJobs.length]);
  const [dragging, setDragging] = useState(false);
  const [errorsByScope, setErrorsByScope] = useState<Record<string, string>>({});
  const error = errorsByScope[attachmentScope] || "";
  const setError = (value: string) => setErrorsByScope((all) => ({ ...all, [attachmentScope]: value }));
  const [preview, setPreview] = useState<ChatAttachment | null>(null);
  const [optimisticUser, setOptimisticUser] = useState<{ id: number; text: string; attachments: ChatAttachment[] } | null>(null);
  const [lastEngine, setLastEngine] = useState<ChatEngineMeta | null>(null);
  const [stage, setStage] = useState("seat_thinking");
  const [shownDelta, setShownDelta] = useState("");
  const { decide, deciding, discarding, flash, checkFor, forget } = useChatDecision();
  const [kbdOpen, setKbdOpen] = useState(false);
  const [closing, setClosing] = useState(false);
  const prevOpenRef = useRef(open);
  const closedViaSwipeRef = useRef(false);
  const isRendered = open || closing;
  const [webSearch, setWebSearch] = useState<boolean>(() => {
    try { return localStorage.getItem("orbit.chat_web_search") !== "0"; } catch { return true; }
  });
  const sending = useRef(false);
  const uploadActive = useRef(new Map<string, AttachmentUploadQueue>());
  const activeRequest = useRef<ActiveChat | null>(null);
  const sendScope = JSON.stringify([attachmentScope, cabin, selection, webSearch]);
  const [next, setNext] = useState<NextMessage>();
  const dispatch = useRef<NextMessage>();
  const currentScope = activeRequest.current?.scope === sendScope;
  const sameDraft = activeRequest.current?.draftKey === key;
  const waitingElsewhere = busy && !sameDraft;
  const combined = [optimisticUser?.text, text.trim()].filter(Boolean).join("\n");
  // Keep only the latest unanswered payload per thread, in memory, never a second stored copy of the chat.
  const retryRequests = useRef(new Map<string, {
    payload: string; id: string; draftVersion: string;
    delivered?: { fileIds: string[]; clearText: boolean };
  }>());
  const receipt = !temporary && !busy && (retryRequests.current.get(attachmentScope)?.id ?? pendingReceipt(attachmentScope)?.id);
  const restoredJob = !busy && !temporary && mode === "router" ? chatJobs.jobs.find(j =>
    j.status === "running" && (j.request_id === receipt || j.background)) : undefined;
  const restoring = !!receipt && (!chatJobs.ready || restoredJob?.request_id === receipt);
  const [checking, setChecking] = useState(false);
  const rawDeltaRef = useRef("");
  const shownLenRef = useRef(0);
  const twFrameRef = useRef<number | null>(null);
  const userScrolledUp = useRef(false);
  const lastAutoScroll = useRef<number | null>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [callSlot, setCallSlot] = useState<HTMLDivElement | null>(null);
  const toolsRef = useRef<HTMLDivElement>(null);
  const moreRef = useRef<HTMLButtonElement>(null);
  const hasDraft = !!text.trim() || files.length > 0;

  const previewRef = useRef<HTMLDialogElement>(null);
  const dockRef = useRef<HTMLElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const lead = assistantOf(state.agents);
  const pastConversations = new Set<string>();
  let hasRoundtable = false;
  let directRecipient = "";
  const messages = temporary ? sessionMessages : allMessages.filter((message) => {
    if (message.sender === "user") directRecipient = message.mode === "direct" ? (message.meta?.direct_target || message.speaker) : "";
    const recipient = message.meta?.direct_target || directRecipient;
    if (message.mode === "direct" && recipient) pastConversations.add(recipient);
    if (message.mode === "roundtable") hasRoundtable = true;
    return message.mode === mode && (mode !== "direct" || recipient === target);
  });
  const foundFocus = !temporary && focusMessage ? messages.find(m => m.id === focusMessage) : undefined;
  if (archived && open && !temporary && archived.message.id === focusMessage && archived.scope === conversationScope) {
    if (!foundFocus) messages.unshift(archived.message);
    const origin = archived.origin;
    if (origin && !messages.some(m => m.id === origin.id)) {
      messages.splice(messages.findIndex(m => m.id === focusMessage), 0, origin);
    }
  }
  const latestId = messages[messages.length - 1]?.id;
  const turns = chatTurns(messages);
  const latestTurn = turns[turns.length - 1];
  const skillMessage = latestTurn?.replies.length ? latestTurn.user : undefined;
  const skillText = skillMessage?.content[locale] || "";
  const skillReply = latestTurn?.replies[latestTurn.replies.length - 1];
  const skillScope = attachmentScope + ":" + cabin;
  const previousMemory = skillReply?.meta?.shared_skill_request === "previous_memory"
    && skillReply.meta.cabin === cabin && skillReply.meta.ledger_id === selection.ledger_id
    && (selection.project_id === undefined || selection.project_id === skillReply.meta.scope_project);
  const skillDecision = readUiCache(state.user.id, "sharedSkills.lastDecision", 0);
  const offerSkill = !history && !temporary && !offline && !busy && skillMessage && skillMessage.id > skillDecision
    && declinedSkill !== `${state.user.id}:${skillMessage.id}` && (previousMemory || offersReusableSkill(skillText));

  function dismissSkill(id: number) {
    setDeclinedSkill(`${state.user.id}:${id}`);
    writeUiCache(state.user.id, "sharedSkills.lastDecision", Math.max(id, skillDecision));
  }
  const engine = lastEngine ?? state.llm_gateway;
  const engineDetail = engine.reason ? t(`chatReason_${engine.reason}`) : b(engine.label);
  const welcome = !restoredJob && !temporary && !history && !messages.length && !optimisticUser && !busy;
  const recipient = temporary ? t("chatEphemeral") : history ? t("chatArchive") : lead?.name;
  const archiveName = mode === "roundtable" ? t("modeRound") : state.agents.find((agent) => agent.slug === target)?.name || target;
  // Uploads belong to their original conversation. Only a turn in progress
  // or a pending receipt lookup needs to keep the conversation selected.
  const conversationLocked = busy || checking || talking;
  const disabled = conversationLocked || uploading;
  // A reply reserves its own draft, not the next task's editor.
  const filesBlocked = (conversationLocked && !waitingElsewhere) || draft.busy || !draft.restored ||
    history || temporary || isTemporaryDevice();
  const reviewBlocked = disabled || dictating || !draft.restored;
  const hasContext = !!(ledger || selectedProject || selectedTask);
  const savedQuietly = !offline && (draft.saveLabel === "inputSaving" || draft.saveLabel === "inputAutosaved");
  const quietSave = savedQuietly && !captureWaiting && !hasContext;
  const sendUnavailable = offline || dictating || history || restoring || draft.busy || !draft.restored || reviewRequired || text.length > 2000;
  const sendBlocked = sendUnavailable || uploading || pendingFiles.length > 0;
  const [sendWhenReady, setSendWhenReady] = useState<string>();
  const retryOnSend = useRef(new Set<string>());
  const photoQueue = uploadActive.current.get(key);
  const failedPhotos = uploadJobs.filter(job => job.status === "failed");
  const retryable = (job: ChatUploadJob) => job.status === "failed" &&
    (job.reason === "uploadErrorNetwork" || job.reason === "uploadErrorServer");
  const canWaitForPhotos = !!pendingFiles.length && !conversationLocked && !temporary &&
    !sendUnavailable && !receipt && !error && !photoQueue?.selecting &&
    files.every(entry => !isPdfFile(entry.file)) && uploadJobs.every(job =>
      job.status === "queued" || retryable(job) || (job.status !== "failed" && photoQueue?.has(job.id)));

  // A press of Send authorizes exactly this caption and these photos in this
  // conversation. Only receipt changes are allowed while waiting. Never persist
  // this intent, or replay it after a failed attempt, navigation or reconnection.
  function submissionKey() {
    const current = draftSnapshot();
    return JSON.stringify([sendScope, currentOfflineEpoch(), current.version, current.text,
      current.details.replyToId, current.details.files.map(entry => entry.id)]);
  }
  function submitDraft() {
    if (busy || sendWhenReady || offline || navigator.onLine === false) return;
    if (!canWaitForPhotos) { void send(text); return; }
    const current = draftSnapshot();
    if (current.text !== text || current.details.version !== draft.info.version || isTemporaryDevice()) return;
    // A fresh Send can retry transient failures once. Paused or rejected
    // files still require attention, and retrying one tile never sends a draft.
    retryOnSend.current = new Set(failedPhotos.map(job => job.id));
    setSendWhenReady(submissionKey());
  }
  useEffect(() => {
    if (!sendWhenReady) return;
    const disarm = () => setSendWhenReady(undefined);
    window.addEventListener("pagehide", disarm);
    window.addEventListener("offline", disarm);
    return () => {
      window.removeEventListener("pagehide", disarm);
      window.removeEventListener("offline", disarm);
    };
  }, [sendWhenReady]);
  useEffect(() => {
    if (!sendWhenReady) return;
    const failedAgain = failedPhotos.some(job => !retryOnSend.current.has(job.id));
    if (open && sendWhenReady === submissionKey() && failedAgain && failedPhotos.some(job => job.reason !== "uploadPaused")) {
      toast(t("chatPhotoHeld"));
    }
    if (!open || offline || temporary || isTemporaryDevice() || conversationLocked || sendUnavailable || receipt ||
        sendWhenReady !== submissionKey() || failedAgain ||
        (pendingFiles.length && !canWaitForPhotos && !photoQueue?.selecting)) {
      setSendWhenReady(undefined);
      return;
    }
    // Keep the request on hold until duplicate detection finishes. A
    // duplicate is a no-op; adding a distinct file revokes the send below.
    if (photoQueue?.selecting) return;
    // Only this explicit press may start offline or restored photos. A
    // reconnect, reopening a draft, or tapping one tile never starts the rest.
    const missing = uploadJobs.filter(job => (job.status === "queued" || retryable(job)) && !photoQueue?.has(job.id));
    if (!files.length || (!missing.length && (uploading || pendingFiles.length))) return;
    let active = true;
    void draft.refreshStored().then(result => {
      if (!active || uploadActive.current.get(key)?.selecting) return;
      if (result !== "current" || navigator.onLine === false || sendWhenReady !== submissionKey()) {
        setSendWhenReady(undefined);
        if (result === "changed") toast(t("inputMoveChanged"));
        if (result === "unavailable") toast(t("chatPhotoCheckFailed"));
        return;
      }
      if (missing.length) {
        retryOnSend.current.clear();
        addImages(missing, missing.some(retryable));
        return;
      }
      setSendWhenReady(undefined);
      void send(text);
    });
    return () => { active = false; };
  });


  function reviewInput(captured = false) {
    if (reviewBlocked) return;
    if (!captured) requestDraftReview(state.user.id, key);
    openQuickImport();
  }

  const scrollToEnd = (force = false) => {
    if (!force && userScrolledUp.current) return;
    const body = bodyRef.current;
    if (body) {
      body.scrollTop = body.scrollHeight;
      lastAutoScroll.current = body.scrollTop;
    }
  };

  useLayoutEffect(() => {
    const el = textareaRef.current;
    // A draft may have been restored while the closed dock had no layout.
    if (!open || !el) return;
    if (!text) {
      el.style.removeProperty("height");
      return;
    }
    el.style.height = "auto";
    el.style.height = `${Math.min(Math.max(el.scrollHeight, 38), 156)}px`;
  }, [text, open, talking]);

  useEffect(() => {
    if (open) scrollToEnd(false);
  }, [latestId, open, stage, shownDelta, optimisticUser?.id]);

  useLayoutEffect(() => {
    const body = bodyRef.current;
    if (!open || !body || typeof ResizeObserver === "undefined") return;
    // Follow the last message as the composer/keyboard grows. Never move a
    // reader who scrolled back to an earlier message or opened a receipt.
    const observer = new ResizeObserver(() => scrollToEnd());
    observer.observe(body);
    return () => observer.disconnect();
  }, [open]);

  useEffect(() => {
    setArchived(undefined);
    if (!open || !focusMessage) return;
    if (temporary) endTemporary();
    if (foundFocus && (!foundFocus.user_message_id || messages.some(m => m.id === foundFocus.user_message_id))) return;
    let active = true;
    // A receipt may predate the live chat window. Only load the original
    // request explicitly linked to this reply, never a neighbouring message.
    const lookup = (id: number) => api<Message>("/api/chat/messages/" + id);
    void (foundFocus ? Promise.resolve(foundFocus) : lookup(focusMessage)).then(async (message) => {
      if (!active) return;
      if (message.id !== focusMessage || message.mode !== mode || (mode === "direct" && (message.meta?.direct_target || message.speaker) !== target)) {
        toast(t("chatReceiptExpired"));
        return;
      }
      const originId = message.user_message_id;
      const origin = originId ? await lookup(originId).catch(() => undefined) : undefined;
      if (!active) return;
      const linked = origin && origin.id === originId && origin.sender === "user" && origin.mode === mode &&
        (mode !== "direct" || (origin.meta?.direct_target || origin.speaker) === target);
      setArchived({ message, origin: linked ? origin : undefined, scope: conversationScope });
    }).catch(() => { if (active) toast(t("chatReceiptExpired")); });
    return () => { active = false; };
  }, [open, focusRequest]);

  useEffect(() => {
    if (!open || !focusMessage || (!foundFocus && archived?.message.id !== focusMessage)) return;
    const frame = window.requestAnimationFrame(() => {
      const message = bodyRef.current?.querySelector<HTMLElement>('[data-message-id="' + focusMessage + '"]');
      for (let parent = message?.parentElement; parent; parent = parent.parentElement) {
        if (parent instanceof HTMLDetailsElement) parent.open = true;
      }
      if (!message) { toast(t("chatReceiptExpired")); return; }
      userScrolledUp.current = true;
      (message.querySelector(".orbit-plan-card") ?? message).scrollIntoView({ block: "center", behavior: "instant" });
      message.focus({preventScroll:true});
    });
    return () => window.cancelAnimationFrame(frame);
  }, [open, focusRequest, foundFocus?.id, archived?.message.id]);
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
        // The animation can split a surrogate pair even when transport chunks are intact.
        let end = Math.min(full.length, shownLenRef.current + step);
        if (end < full.length && full.codePointAt(end - 1)! > 0xffff) end += 1;
        shownLenRef.current = end;
        setShownDelta(full.slice(0, shownLenRef.current));
      }
      if (shownLenRef.current < rawDeltaRef.current.length) {
        twFrameRef.current = window.requestAnimationFrame(tick);
      } else {
        twFrameRef.current = null;
      }
    };
    twFrameRef.current = window.requestAnimationFrame(tick);
  };

  useEffect(() => () => {
    stopTypewriter();
    activeRequest.current?.controller.abort();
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
    if (!open || !el) {
      setKbdOpen(false);
      if (el) {
        el.style.removeProperty("--vv-height");
        el.style.removeProperty("--vv-top");
      }
      return;
    }
    const vv = window.visualViewport;
    let baseVvHeight = window.innerHeight;
    let baseWidth = window.innerWidth;
    let blurTimer = 0, resumeTimer = 0;
    const clearKeyboard = () => {
      el.style.removeProperty("--vv-height");
      el.style.removeProperty("--vv-top");
      setKbdOpen(false);
    };
    const syncViewport = () => {
      if (document.hidden || (vv && Math.abs(vv.scale - 1) > 0.02) ||
          (window.innerWidth > 1080 && (!vv || window.innerHeight - vv.height <= 100))) {
        clearKeyboard();
        return;
      }
      const active = document.activeElement;
      const editing = active instanceof HTMLElement && el.contains(active) &&
        (active.matches("textarea, input:not([type=file])") || active.isContentEditable);
      const vh = Math.round(vv ? vv.height : window.innerHeight);
      const vt = Math.round(vv ? vv.offsetTop : 0);
      if (!editing && blurTimer) return;
      if (!editing || baseWidth !== window.innerWidth) {
        baseVvHeight = window.innerHeight;
        baseWidth = window.innerWidth;
      }
      baseVvHeight = Math.max(baseVvHeight, vh);
      if (!editing || vh <= 0 || baseVvHeight - vh <= 100) return clearKeyboard();
      el.style.setProperty("--vv-height", `${vh}px`);
      el.style.setProperty("--vv-top", `${Math.max(0, vt)}px`);
      setKbdOpen(true);
    };
    const onBlur = () => {
      window.clearTimeout(blurTimer);
      blurTimer = window.setTimeout(() => { blurTimer = 0; syncViewport(); }, 320);
    };
    // Safari can restore a stale keyboard rectangle from its page cache without
    // firing resize. Discard that rectangle before the first foreground paint.
    const onResume = (event: Event) => {
      window.clearTimeout(blurTimer);
      window.clearTimeout(resumeTimer);
      blurTimer = 0;
      baseVvHeight = window.innerHeight;
      clearKeyboard();
      if (!document.hidden && event.type !== "pagehide") {
        resumeTimer = window.setTimeout(syncViewport, 320);
      }
    };
    syncViewport();
    el.addEventListener("focusin", syncViewport);
    el.addEventListener("focusout", onBlur);
    document.addEventListener("visibilitychange", onResume);
    window.addEventListener("pagehide", onResume);
    window.addEventListener("pageshow", onResume);
    vv?.addEventListener("resize", syncViewport);
    vv?.addEventListener("scroll", syncViewport);
    window.addEventListener("resize", syncViewport);
    return () => {
      window.clearTimeout(blurTimer);
      window.clearTimeout(resumeTimer);
      el.removeEventListener("focusin", syncViewport);
      el.removeEventListener("focusout", onBlur);
      document.removeEventListener("visibilitychange", onResume);
      window.removeEventListener("pagehide", onResume);
      window.removeEventListener("pageshow", onResume);
      vv?.removeEventListener("resize", syncViewport);
      vv?.removeEventListener("scroll", syncViewport);
      window.removeEventListener("resize", syncViewport);
      clearKeyboard();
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
    setPickerOpen(false);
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
    function onKey(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      const dock = dockRef.current;
      if (!dock || (event.key !== "Escape" && event.key !== "Tab")) return;
      // Search and other dialogs own Escape before the dock, even when
      // their key handler is registered on window rather than document.
      if (document.querySelector('dialog[open], .scrim, [aria-modal="true"]')) return;
      if (event.key === "Tab") {
        if (window.matchMedia("(max-width: 639px)").matches) cycleModalTab(dock, event);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        if (toolsOpen) {
          closeTools();
        } else if (pickerOpen) {
          setPickerOpen(false);
          pickerToggle.current?.focus();
        } else if (sendWhenReady) {
          setSendWhenReady(undefined);
        } else {
          onClose();
        }
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, onClose, pickerOpen, toolsOpen, sendWhenReady]);

  function closeTools() {
    setToolsOpen(false);
    moreRef.current?.focus({ preventScroll: true });
  }

  useEffect(() => { setToolsOpen(false); }, [open, key, busy, cabin]);
  useEffect(() => {
    if (!toolsOpen) return;
    function outside(event: Event) {
      if (!toolsRef.current?.contains(event.target as Node)) setToolsOpen(false);
    }
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("focusin", outside, true);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("focusin", outside, true);
    };
  }, [toolsOpen]);

  function endTemporary() {
    setSessionMessages([]);
    setText("");
    setTemporary(false);
    setError("");
  }
  useEffect(() => {
    if (temporary && !open && !busy) endTemporary();
  }, [open, temporary, busy]);
  function chooseConversation(next: Props["mode"], slug?: string) {
    if (conversationLocked) return;
    if (temporary) endTemporary();
    setPickerOpen(false);
    setTarget(slug ?? ASSISTANT_SLUG);
    setMode(next);
    userScrolledUp.current = false;
    textareaRef.current?.focus();
    window.requestAnimationFrame(() => scrollToEnd(true));
  }

  function uploadQueue() {
    const existing = uploadActive.current.get(key);
    if (existing) return existing;
    const queue = new AttachmentUploadQueue(() => {
      uploadActive.current.delete(key);
      setUploading(false);
    });
    uploadActive.current.set(key, queue);
    setUploading(true);
    return queue;
  }

  function pickChatFiles(files: File[]) {
    if (filesBlocked || (sending.current && !waitingElsewhere) || !files.length) return;
    // Reject an excess batch before it can cancel an already requested send.
    // Pasting, dragging and the native picker all enter here.
    const count = draft.snapshot().details.files.length;
    if (files.length > MAX_IMAGES || (sendWhenReady && count + files.length > MAX_IMAGES)) {
      toast(t(sendWhenReady ? "chatPhotosUnchanged" : "chatImageCount"));
      return;
    }
    const epoch = currentOfflineEpoch();
    const queue = uploadQueue();
    void queue.select(async () => {
      if (epoch !== currentOfflineEpoch() || isTemporaryDevice()) return;
      const before = draft.snapshot().details;
      // A duplicate in a new selection is not a resume request. Snapshot active
      // transfers too: the user may pause one while we compare large originals.
      const preserve = new Set(before.files.filter(entry => queue.has(entry.id) ||
        uploadJobs.some(job => job.id === entry.id && job.reason === "uploadPaused")).map(entry => entry.id));
      const picked = files;
      const jobs: Pick<ChatUploadJob, "file" | "id" | "epoch">[] = [];
      // Apply to the latest list: uploads and removals can finish while comparing.
      const matches = await matchPickedFiles(before.files.map(entry => entry.file), picked);
      const sync = await draft.refreshStored();
      if (epoch !== currentOfflineEpoch() || isTemporaryDevice()) return;
      if (sync === "unavailable") { toast(t("chatPhotoCheckFailed")); return; }
      const latest = draft.snapshot().details;
      if (before.route !== latest.route || latest.files.some(item => !before.files.some(old => old.id === item.id))) {
        toast(t("chatScopeMove"));
        return;
      }
      const entries = [...latest.files];
      for (const file of picked) {
        const original = matches.get(file) ?? file;
        const same = (entry: typeof entries[number]) => entry.file === original;
        let match = entries.find(same);
        if (!match) {
          if (before.files.some(same)) continue; // Explicitly removed during the comparison.
          // Deduplicate before checking the available space. Nothing has
          // touched the draft or started uploading until the whole batch fits.
          if (entries.length >= MAX_IMAGES) { toast(t("chatImageCount")); return; }
          match = { id: newUploadId(), file };
          entries.push(match);
        }
        const { id, uploaded } = match;
        if (!uploaded && !preserve.has(id) && !jobs.some(job => job.id === id)) jobs.push({ file, id, epoch });
      }
      setError("");
      const additions = entries.slice(latest.files.length);
      if (additions.length) {
        setSendWhenReady(undefined);
        draft.update(current => ({ ...current, files: [...current.files, ...additions] }));
      }
      addImages(jobs);
    });
  }
  async function removeAttachment(id: string) {
    // The server may already have the bytes. Discard only this draft slot,
    // and don't let a late receipt add it back or stop the rest of the batch.
    setSendWhenReady(undefined);
    const epoch = currentOfflineEpoch();
    uploadActive.current.get(key)?.stop(id);
    const sync = await draft.refreshStored();
    if (epoch !== currentOfflineEpoch() || isTemporaryDevice()) return;
    if (sync === "unavailable") { toast(t("chatPhotoCheckFailed")); return; }
    draft.update(current => current.files.some(item => item.id === id)
      ? { ...current, files: current.files.filter(item => item.id !== id) } : current);
    setUploadJobs(all => all.filter(item => item.id !== id));
    setPendingUpload({ scope: attachmentScope, value: false });
    void dismissPendingUpload(attachmentScope, id);
    setError("");
  }

  function pauseImage(job: ChatUploadJob) {
    setSendWhenReady(undefined);
    uploadActive.current.get(key)?.stop(job.id);
    // A first-time queued tile exists only in the draft until a slot opens.
    if (job.status === "queued") setUploadJobs(all => [...all.filter(item => item.id !== job.id),
      { ...job, status: "failed", retrying: false, reason: "uploadPaused" }]);
  }

  function retryImage(job: ChatUploadJob) {
    if (job.reason && ["uploadAttachmentExpired", "chatFileFormat", "chatImageSize", "chatPdfSize"].includes(job.reason)) {
      toast(t(job.reason));
      return;
    }
    addImages([job], job.status === "failed");
  }

  function addImages(jobs: Pick<ChatUploadJob, "file" | "id" | "epoch">[], retry = false) {
    if (temporary || isTemporaryDevice() || offline || navigator.onLine === false || reviewRequired || !jobs.length) return;
    const queue = uploadQueue();
    // Give immediate feedback even if both photo slots are still occupied.
    if (retry) setUploadJobs(all => all.map(item => jobs.some(job => job.id === item.id)
      ? { ...item, status: "queued", progress: 0, retrying: true, reason: "" } : item));
    queue.add(jobs.map(job => ({
      id: job.id,
      exclusive: isPdfFile(job.file),
      run: slot => uploadImage(job, slot, queue, retry),
    })));
  }

  async function uploadImage(job: Pick<ChatUploadJob, "file" | "id" | "epoch">, slot: RunningUpload, queue: AttachmentUploadQueue, retry: boolean) {
    const { controller } = slot;
    const pdf = isPdfFile(job.file);
    const pending = () => draft.snapshot().details.files.some(entry => entry.id === job.id && !entry.uploaded);
    if (!pending()) return;
    const update = (patch: Partial<ChatUploadJob>) => {
      setUploadJobs(all => all.map(item => item.id === job.id ? { ...item, ...patch } : item));
    };
    if (job.epoch !== currentOfflineEpoch() || navigator.onLine === false || isTemporaryDevice()) {
      if (retry) update({ status: "failed", retrying: false,
        reason: navigator.onLine === false ? "uploadErrorNetwork" : "uploadErrorSession" });
      return;
    }
    setUploadJobs(all => [...all.filter(item => item.id !== job.id),
      { ...job, status: "uploading", progress: 0, retrying: retry, reason: "" }]);
    try {
      const file = pdf ? job.file : await normalizeImage(job.file, IMAGE_LIMIT);
      if (controller.signal.aborted) throw controller.signal.reason;
      if (!pending()) return;
      const mime = pdf ? PDF_TYPE : file.type;
      if (!pdf && !IMAGE_TYPES.includes(mime)) throw new Error("chatFileFormat");
      if (file.size > (pdf ? PDF_LIMIT : IMAGE_LIMIT) || !file.size) throw new Error(pdf ? "chatPdfSize" : "chatImageSize");
      const uploaded = draft.snapshot().details.files.flatMap(entry => entry.uploaded ? [entry.uploaded] : []);
      if (uploaded.length >= MAX_IMAGES) throw new Error("chatImageCount");
      const total = uploaded.reduce((sum, image) => sum + image.byte_size, queue.reservedBytes);
      if (total + file.size > TOTAL_ATTACHMENT_LIMIT) throw new Error("chatFileTotal");
      slot.bytes = file.size;
      if (isTemporaryDevice() || job.epoch !== currentOfflineEpoch()) throw new Error("uploadErrorSession");
      const image = await uploadFile<ChatAttachment>("/api/chat/attachments", file,
        { filename: file.name, mime_type: mime, visibility: "private" }, job.id,
        progress => update({ progress, status: progress >= 100 ? "processing" : "uploading",
          ...(progress > 0 && { retrying: false }) }), attachmentScope, job.epoch, controller.signal,
        () => update({ retrying: true }));
      if (controller.signal.aborted) throw controller.signal.reason;
      const result = await draft.refreshStored();
      if (result === "unavailable") throw new Error("chatPhotoCheckFailed");
      if (controller.signal.aborted) throw controller.signal.reason;
      if (job.epoch !== currentOfflineEpoch() || !pending()) return;
      void cacheBlobDirect(image.url, file, mime, job.epoch);
      draft.update(current => ({
        ...current, files: current.files.map(entry => entry.id === job.id ? { ...entry, uploaded: image } : entry),
      }));
      setUploadJobs(all => all.filter(item => item.id !== job.id));
    } catch (issue) {
      if (!pending()) return;
      const reason = controller.signal.aborted ? "uploadPaused"
        : job.epoch !== currentOfflineEpoch() ? "uploadErrorSession"
        : issue instanceof Error && issue.message.startsWith("chat") ? issue.message : uploadFailureReason(issue);
      update({ status: "failed", reason, retrying: false });
      if (retry && !controller.signal.aborted && job.epoch === currentOfflineEpoch()) toast(t(reason));
    } finally {
      slot.bytes = 0;
    }
  }

  useEffect(() => {
    const request = activeRequest.current;
    if ((open && sameDraft) || !busy || temporary || !request || request.background || request.cancellation) return;
    request.background = true;
    void chatJobs.background(request.id).then(() => { if (!open) toast(t("chatJobSent")); })
      .catch(() => toast(t("chatJobUnconfirmed")));
  }, [open, busy, sameDraft, temporary, chatJobs.background]);

  // Acknowledge only when the requested reply can actually be displayed.
  const focusedJob = open && (foundFocus || archived?.message.id === focusMessage) && focusMessage && !temporary &&
    chatJobs.jobs.find(job => job.message_id === focusMessage);
  useEffect(() => {
    if (focusedJob) void chatJobs.acknowledge(focusedJob.request_id).catch(() => undefined);
  }, [focusedJob && focusedJob.request_id, chatJobs.acknowledge]);

  function steer(kind: NextMessage["kind"]) {
    const request = activeRequest.current;
    if (!request || request.scope !== sendScope || request.next || request.cancellation ||
        !text.trim() || !optimisticUser || temporary || offline) return;
    const message = kind === "separate" ? text.trim() : combined;
    if (message.length > 2000) { toast(t("chatTooLongTogether")); return; }
    request.next = {kind, message, scope:sendScope, version:draftSnapshot().version};
    setNext(request.next);
    if (kind === "supplement") stopStream();
  }
  function unqueue() {
    if (activeRequest.current) activeRequest.current.next = undefined;
    setNext(undefined);
  }
  // Explicit intent only. A cancelled request can be replaced. A committed
  // request can be followed by a separate message. Neither may do both.
  useEffect(() => {
    if (busy || !dispatch.current) return;
    const job = dispatch.current;
    dispatch.current = undefined;
    const pending = draftSnapshot();
    if (sendBlocked || checking || offline || job.scope !== sendScope || pending.version !== job.version ||
        pending.text !== job.message || (job.kind === "separate" && pending.details.files.length)) {
      toast(t("chatNextHeld"));
      return;
    }
    void send(job.message);
  }, [busy]);

  function stopStream() {
    const request = activeRequest.current;
    if (!request || request.draftKey !== key || request.cancellation) return;
    if (temporary) {
      request.cancellation = Promise.resolve("cancelled");
      request.controller.abort();
      return;
    }
    setStopping(true);
    // A closed socket alone does not tell us whether a write was committed.
    request.cancellation = api<{ status: "cancelled" | "committed" }>(
      `/api/chat/requests/${request.id}/cancel`, "POST",
    ).then(({ status }) => {
      if (status === "cancelled" || status === "committed") {
        request.controller.abort();
        return status;
      }
      throw new Error("Unknown cancellation status");
    }).catch(() => {
      if (activeRequest.current === request) {
        toast(t("chatStopFailed"));
        unqueue();
        request.cancellation = undefined;
        setStopping(false);
      }
      return "unknown" as const;
    });
  }

  async function checkDelivery() {
    if (!draft.restored || checking || !receipt || sending.current) return;
    const pendingDraft = draftSnapshot();
    const attempt = retryRequests.current.get(attachmentScope);
    const stored = pendingReceipt(attachmentScope);
    const submittedVersion = attempt?.id === receipt ? attempt.draftVersion
      : stored?.id === receipt ? stored.version : undefined;
    const epoch = currentOfflineEpoch();
    setChecking(true);
    try {
      // A confirmed send needs only a local reconciliation. Never issue a
      // second chat request because a browser storage transaction failed.
      const delivered = attempt?.delivered ? undefined :
        await api<{status:"done"|"cancelled"|"missing"; messages?:Message[]}>("/api/chat/requests/" + receipt);
      if (epoch !== currentOfflineEpoch()) return;
      if (delivered?.status === "missing") { setError("chatNotFound"); return; }
      const sent = delivered?.messages?.find((m) => m.sender === "user");
      let cleanup = attempt?.delivered;
      if (sent && delivered?.status === "done") {
        const ids = new Set(sent.attachments?.map((a) => a.id));
        cleanup = {
          fileIds: pendingDraft.details.files.filter(file => file.uploaded && ids.has(file.uploaded.id)).map(file => file.id),
          clearText: b(sent.content) === pendingDraft.text.trim(),
        };
      }
      if (cleanup && !await clearSentDraft(pendingDraft, cleanup.fileIds,
          cleanup.clearText && submittedVersion === pendingDraft.version)) {
        if (attempt) attempt.delivered = cleanup;
        if (epoch === currentOfflineEpoch()) setError("chatCleanupPending");
        return;
      }
      const key = "orbit.chat.retry." + attachmentScope;
      if (retryRequests.current.get(attachmentScope)?.id === receipt) retryRequests.current.delete(attachmentScope);
      try { if (pendingReceipt(attachmentScope)?.id === receipt) sessionStorage.removeItem(key); } catch { /* memory only */ }
      setError("");
      if (delivered?.status === "cancelled") { toast(t("chatStopped")); return; }
      await reload();
      if (!chatJobs.jobs.some(job => job.request_id === receipt)) toast(t("chatFound"));
    } catch { toast(t("actionFailed")); }
    finally { setChecking(false); }
  }

  // Reconcile the original id once when the connection or this destination returns.
  // Only query status here. A missing request is never resubmitted automatically.
  const lookedUp = useRef<string>();
  useEffect(() => {
    if (!receipt || offline || restoring) { lookedUp.current = undefined; return; }
    if (!draft.restored || checking || lookedUp.current === receipt) return;
    lookedUp.current = receipt;
    void checkDelivery();
  }, [receipt, offline, checking, draft.restored, restoring]);

  async function send(message: string) {
    const body = message.trim();
    if (sendBlocked || checking || navigator.onLine === false || sending.current || uploadActive.current.has(draft.key) || (!body && !attachments.length)) return;
    if (!temporary && retryRequests.current.get(attachmentScope)?.delivered) return checkDelivery();
    setPickerOpen(false);
    const sentDraft = draftSnapshot();
    if (sentDraft.details.version !== draft.info.version || sentDraft.details.files.some(entry => !entry.uploaded)) return;
    const sentFiles = sentDraft.details.files;
    const draftAttachments = sentFiles.flatMap((entry) => entry.uploaded ? [entry.uploaded] : []);
    const page = agentPage.current;
    const active = page?.userId === state.user.id && page.cabin === cabin ? page.selection : {};
    if (!temporary && (active.project_id !== selection.project_id || active.ledger_id !== selection.ledger_id
      || active.task_id !== selection.task_id || (selection.task_id && !selectedTask))) {
      toast(t("chatScopeMove"));
      return;
    }
    const payload = temporary ? {message:body, temporary:true, web_search:false} : {
      ...ASSISTANT_CHAT, message: body, cabin,
      reply_to_id: (sentDraft.text !== message ? replyId : body ? sentDraft.replyToId : sentDraft.details.replyToId) ?? null,
      expense_ref: sentDraft.text === message ? sentDraft.expenseRef : undefined,
      project_id: selection.project_id,
      page_context: selection,
      attachment_ids: draftAttachments.map((image) => image.id),
      web_search: webSearch,
    };
    const releaseDraft = draft.reserve(sentDraft.text === message ? sentDraft : undefined);
    if (!releaseDraft) return;
    sending.current = true;
    const epoch = currentOfflineEpoch();
    const serialized = JSON.stringify(payload);
    // Even a row of completed photos can be stale. Check the exact version
    // the user saw before allocating a request ID or sending any message.
    const [digest, conflict] = await Promise.all([
      sha256(new TextEncoder().encode(serialized).buffer).catch(() => null),
      draft.checkSubmission(sentDraft),
    ]);
    if (conflict || epoch !== currentOfflineEpoch() || !navigator.onLine) {
      sending.current = false;
      releaseDraft();
      if (conflict && epoch === currentOfflineEpoch()) toast(t(conflict));
      return;
    }
    const key = "orbit.chat.retry." + attachmentScope;
    const previous = retryRequests.current.get(attachmentScope);
    const id = temporary ? newUploadId() : retryId(key, digest, sentDraft.version, previous?.payload === serialized ? previous.id : undefined);
    const request: ActiveChat = { id, draftKey: draft.key, scope: sendScope, controller: new AbortController() };
    activeRequest.current = request;
    if (!temporary) retryRequests.current.set(attachmentScope, { payload: serialized, id, draftVersion:sentDraft.version });
    setBusy(true);
    setError("");
    rawDeltaRef.current = "";
    shownLenRef.current = 0;
    setShownDelta("");
    setStage("routed");
    setOptimisticUser({ id: -Date.now(), text: body, attachments: draftAttachments });
    userScrolledUp.current = false;
    window.requestAnimationFrame(() => scrollToEnd(true));
    function clearRetry() {
      retryRequests.current.delete(attachmentScope);
      try {
        if (pendingReceipt(attachmentScope)?.id === id) sessionStorage.removeItem(key);
      } catch { /* in-memory record already cleared */ }
    }
    function scheduleNext(kind: NextMessage["kind"]) {
      const job = request.next;
      if (!job || job.kind !== kind || epoch !== currentOfflineEpoch()) return;
      const version = draft.revise(job.version, job.message, kind === "supplement" ? sentDraft : undefined);
      if (version) dispatch.current = { ...job, version };
    }
    async function acknowledge() {
      const cleanup = { fileIds: sentFiles.map(file => file.id), clearText: sentDraft.text === message };
      if (epoch === currentOfflineEpoch() && !await clearSentDraft(sentDraft, cleanup.fileIds, cleanup.clearText)) {
        const attempt = retryRequests.current.get(attachmentScope);
        if (attempt?.id === id) attempt.delivered = cleanup;
        if (epoch === currentOfflineEpoch()) setError("chatCleanupPending");
      } else clearRetry();
      if (request.cancellation && !request.next) toast(t("chatStopCommitted"));
      if (!temporary) void reload();
    }
    try {
      const result = await apiStream("/api/chat/stream", { ...payload, request_id: id }, onPacket, request.controller.signal);
      await acknowledge();
      stopTypewriter();
      if (temporary) { setSessionMessages(result.messages); setOptimisticUser(null); return; }
      if (!request.cancellation && result.engine.mode !== "gateway_error") scheduleNext("separate");
      setLastEngine(result.engine);
      setDelivered(result.messages);
      setOptimisticUser(null);
      const newest = result.messages[result.messages.length - 1];
      const sent = result.messages[result.messages.length - 2];
      if (!request.background && !request.next && newest?.sender === "agent" && newest.meta?.shared_skill_request === "previous_memory"
        && sent?.sender === "user" && sent.content[locale] === body && !request.cancellation
        && !("replayed" in result && result.replayed) && epoch === currentOfflineEpoch()) {
        setSkills({ uid: state.user.id, source: { id: sent.id, scope: skillScope, answerId: newest.id } });
      }
      const intents = newest?.meta?.ui_intents;
      if (intents?.length && !request.next && !request.background && !request.cancellation && !("replayed" in result && result.replayed)) {
        const speakerAgent = state.agents.find((a) => a.slug === newest.speaker);
        actionBus.enqueue(intents, { speaker: speakerAgent?.name || b(newest.speaker_name), onBeforeMobileJump: onClose });
      }
    } catch (issue) {
      stopTypewriter();
      setOptimisticUser(null);
      // The server may send a terminal stream error before the cancel response arrives.
      const status = request.cancellation && await request.cancellation;
      if (status === "committed") {
        await acknowledge();
        return;
      }
      if (issue instanceof ApiError && issue.status === 409 && issue.message === "chat already committed, reply no longer available") {
        await acknowledge();
        toast(t("chatReceiptExpired"));
        return;
      }
      if (status === "cancelled" || (issue instanceof ApiError && issue.status === 409 && issue.message === "chat request cancelled")) {
        clearRetry();
        if (status === "cancelled") scheduleNext("supplement");
        if (!request.next) toast(t("chatStopped"));
      } else if (issue instanceof ApiError && issue.status === 409 && issue.message === "chat request id already used") {
        clearRetry();
        setError("chatSendFailed");
      } else if (issue instanceof ApiError && issue.status === 409 && draftAttachments.length) {
        setError("chatAttachmentUsed");
      } else if (issue instanceof ApiError && issue.status === 404 && draftAttachments.length) {
        setError("chatAttachmentMissing");
      } else {
        if (temporary || (issue instanceof ApiError && issue.status < 500)) {
          clearRetry();
          setError(temporary ? "chatTempFailed" : "chatSendFailed");
        } else setError("chatRequestUncertain");
      }
    } finally {
      if (request.next && !dispatch.current) toast(t(request.next.kind === "supplement" ? "chatKeepDraft" : "chatNextHeld"));
      setNext(undefined);
      if (request.background) chatJobs.refresh();
      activeRequest.current = null;
      releaseDraft();
      setStopping(false);
      sending.current = false;
      setBusy(false);
    }
  }

  function onPacket(packet: ChatStreamPacket) {
    switch (packet.type) {
      case "routed":
      case "grounded":
      case "seat_thinking":
      case "understanding":
      case "checking_records":
      case "workspace_read":
      case "web_searching":
        setStage(packet.type);
        break;
      case "delta":
        rawDeltaRef.current += packet.text;
        startTypewriter();
        break;
      case "seat_message":
        // The complete turn supplies the answer and the specialist evidence together.
        break;
    }
  }

  const formatStep = (step: ManifestStep): { kindLabel: string; code: string; title: string; meta: string } => {
    const title = String(step[`title_${locale}`] ?? step.title ?? "").trim();
    const badge = String(step.badge ?? "").trim();
    const day = String(step.date ?? "").trim();
    const start = String(step.start ?? step.start_time ?? "").trim();
    const end = String(step.end ?? step.end_time ?? "").trim();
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
        const travelers = Array.isArray(step.travelers) ? step.travelers.filter((name) => typeof name === "string").map(key => travelerName(key, t)).join(", ") : "";
        const address = typeof step.address === "string" ? (step.address.trim() ? t("stepAddress", { address: step.address }) : t("stepClearAddress")) : "";
        if (step.kind === "update_trip_item" && step.kind_item === "transit") {
          const old = String(step.previous_badge ?? "");
          return { kindLabel: "", code: old && badge && old !== badge ? `${old} → ${badge}` : badge,
            title, meta: [travelers && t("stepTravelers", { names: travelers }), address].filter(Boolean).join(" · ") };
        }
        const booking = step.kind === "create_booking";
        const offset = step.kind_item === "stay" && step.end_day
          ? Number(step.end_day) - Number(step.day_index) : Number(step.day_offset);
        const suffix = booking && Number.isInteger(offset) && offset ? ` (${offset > 0 ? "+" : ""}${offset}d)` : "";
        const hours = start && end ? `${start}–${end}${suffix}` : start;
        const when = [!title.startsWith(day) && day, hours, travelers && t("stepTravelers", { names: travelers }), address].filter(Boolean).join(" · ");
        return {
          kindLabel: booking ? (day && start ? "" : t("stepKindBooking")) : t("stepKindTripItem"),
          code: booking && ["FLIGHT", "#STAY"].includes(badge) ? "" : badge,
          title,
          meta: when,
        };
      }
      case "add_ledger_expense":
      case "add_trip_expense": {
        const amt = step.amount ? `${step.currency || "CNY"} ${step.amount}` : "";
        const kindLabel = t(step.kind === "add_trip_expense" ? "stepKindExpense" : "stepKindLedgerExpense");
        return { kindLabel, code: amt, title, meta: String(step.category ?? "").trim() };
      }
      case "create_block":
      case "move_block":
      case "delete_block": {
        const when = [day, start && end ? `${start}–${end}` : start].filter(Boolean).join(" · ");
        return { kindLabel: t(step.linked_task ? "stepTaskFocus" : "stepKindBlock"), code: "", title, meta: when };
      }
      case "create_task":
        return { kindLabel: t("stepKindTask"), code: String(step.priority ?? "").trim(), title, meta: String(step.due_date ?? "").trim() };
      case "move_task":
        return { kindLabel: t("stepKindMoveTask"), code: "", title, meta: "" };
      case "update_task": {
        const st = step.status ? t(`chatTaskStatus_${String(step.status)}`) : "";
        const pr = step.priority ? String(step.priority).toUpperCase() : "";
        const due = step.due_date === "" ? t("stepClearDue") : String(step.due_date ?? "").trim();
        const estimate = typeof step.estimate_min === "number" ? t("focusMinutes", { n: step.estimate_min }) : "";
        return { kindLabel: t("stepKindTask"), code: pr, title, meta: [st, due, estimate].filter(Boolean).join(" · ") };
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
      data-welcome={welcome || undefined}
      data-mode={mode} data-dragging={dragging} data-kbd={kbdOpen || undefined} aria-label={t("agentDock")} aria-hidden={!open}
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return;
        event.preventDefault();
        const acceptsFiles = !filesBlocked && files.length < MAX_IMAGES;
        event.dataTransfer.dropEffect = acceptsFiles ? "copy" : "none";
        setDragging(acceptsFiles);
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
        <button type="button" className="grow conversation-choice" ref={pickerToggle} aria-expanded={pickerOpen}
          aria-controls="conversation-picker" aria-label={`${recipient} · ${t("chatChooseMode")}`}
          disabled={conversationLocked} onClick={() => setPickerOpen(!pickerOpen)}>
          {isRendered && (!welcome || skin === "minimal") && lead && <MascotAvatar
            url={lead.avatar_url} animal={lead.animal_id} variant="bust" shape="medallion" name={lead.name}
            size={32} ring={false} status={busy ? "working" : "idle"}
          />}
          <span className="dock-identity">
            <strong>{recipient}</strong>
            {!temporary && (history ? <small>{archiveName}</small> : <small className="assistant-subtitle">{t("assistantRole")}</small>)}
          </span>
          <ChevronDown size={15} strokeWidth={1.65} aria-hidden="true" />
        </button>
        {!history && !temporary && engine.mode !== "live_gateway" && (
          <span className="conversation-local" title={engineDetail} aria-label={engineDetail}>
            {engine.mode === "gateway_error" && <TriangleAlert size={13} strokeWidth={1.65} aria-hidden="true" />}
            <span>{engine.mode === "gateway_error" ? t("chatDegraded") : b(engine.label)}</span>
          </span>
        )}
        {!history && !temporary && <button type="button" className="icon-btn shared-skill-entry" aria-label={t("sharedSkillLibrary")} aria-haspopup="dialog"
          title={t("sharedSkillLibrary")} disabled={offline} onClick={() => {
            setPickerOpen(false);
            setSkills({ uid: state.user.id });
          }}>
          <BookOpen size={17} strokeWidth={1.65} aria-hidden="true" />
        </button>}
        <button ref={closeRef} type="button" className="icon-btn dock-close-btn" onClick={onClose} aria-label={t("close")}><CloseIcon size={18} /></button>
      </header>
      <div className="dock-stream-bar" data-active={busy} aria-hidden="true" />
      <div id="conversation-picker" className="conversation-picker" role="group" aria-label={t("chatChooseMode")} hidden={!pickerOpen}>
        {pickerOpen && <>
          {history ? <button type="button" onClick={() => chooseConversation("router")}>{t("chatReturn")}</button>
            : <button type="button" aria-pressed={temporary} onClick={() => {
              if (temporary) endTemporary();
              else { setTemporary(true); setSessionMessages([]); }
              setPickerOpen(false);
            }}><span><strong>{t(temporary ? "chatEphemeralExit" : "chatEphemeral")}</strong><small>{t("chatEphemeralInfo")}</small></span></button>}
          <button type="button" onClick={() => {
            setPickerOpen(false);
            onClose();
            if (cabin === "agents") window.dispatchEvent(new Event("orbit:focus-assistant"));
            else {
              try { sessionStorage.setItem("orbit.focus_agents_tab", "seats"); } catch { /* Storage unavailable. */ }
              go("agents");
            }
          }}>
            <AgentsIcon size={18} /><span><strong>{t("assistantSettings")}</strong><small>{t("assistantSettingsHint")}</small></span>
          </button>
          {!temporary && (!!pastConversations.size || hasRoundtable) && (
            <details className="conversation-archive">
              <summary>{t("chatArchive")}</summary>
              <p className="small muted">{t("chatArchiveHint")}</p>
              {[...pastConversations].map((slug) => (
                <button type="button" key={slug} aria-pressed={mode === "direct" && target === slug} onClick={() => chooseConversation("direct", slug)}>
                  {state.agents.find((agent) => agent.slug === slug)?.name || slug}
                </button>
              ))}
              {hasRoundtable && <button type="button" aria-pressed={mode === "roundtable"} onClick={() => chooseConversation("roundtable")}>{t("modeRound")}</button>}
            </details>
          )}
        </>}
      </div>
      <div
        ref={bodyRef}
        className="dock-body"
        onScroll={() => {
          const el = bodyRef.current;
          if (!el) return;
          // A queued auto-scroll can fire after the keyboard shrinks the
          // available height. It does not mean the reader scrolled away.
          if (lastAutoScroll.current === el.scrollTop) return;
          lastAutoScroll.current = null;
          userScrolledUp.current = el.scrollHeight - el.scrollTop - el.clientHeight > 80;
        }}
      >
        {temporary && !messages.length && <p className="small muted">{t("chatEphemeralInfo")}</p>}
        {welcome && (
          <div className="starters">
            <div className="chat-welcome">
              {isRendered && lead && skin !== "minimal" && (!lead.animal_id
                ? <span className="chat-welcome-name">{lead.name}</span>
                : <MascotAvatar animal={lead.animal_id} name={lead.name} variant="full" shape="floating"
                    motionMode={open ? "daily" : "still"} size={108} ring={false} />
              )}
              <h2>{t("chatWelcome")}</h2>
            </div>
            {!talking && <div className="starter-pills" aria-hidden={hasDraft || undefined}>
              {STARTERS[cabin].map((s, idx) => (
                <button type="button" key={s.title.en} className="starter" title={s.body[locale]}
                  disabled={disabled || sendBlocked || hasDraft} onClick={() => {
                    setText(s.prompt[locale]);
                    textareaRef.current?.focus();
                  }}>
                  {idx ? <WandSparkles size={16} strokeWidth={1.65} /> : <ListChecks size={16} strokeWidth={1.65} />}
                  <span>{s.title[locale]}</span>
                </button>
              ))}
            </div>}
          </div>
        )}
        {turns.map(({ user, replies }) => {
          const answer = mainReply(replies);
          const specialists = replies.filter((reply) => reply !== answer);
          function renderMessage(original: Message): ReactNode {
            const check = checkFor(original);
            const m = check?.latest ?? original;
            const board = flightSource(m.meta);
            const notice = check?.notice;
            if (notice === "planUnavailable") {
              return <div key={m.id} className="msg agent" data-message-id={m.id}>
                <p role="alert" className="orbit-plan-notice">{t(notice)}</p>
              </div>;
            }
            const uncertain = notice === "planCheckFailed";
            const agent = state.agents.find((a) => a.slug === m.speaker);
            const bill = user && answer === original ? receiptsByTurn.get(user.id) : undefined;
            // The live receipt supersedes the historical amount, even for offline draft replies.
            const pureExpense = bill && (bill.version > 1 || m.meta?.delegation === "expense" || m.meta?.delegation === "expense_edit");
            const candidate = scheduleSlot(m);
            const slot = m.meta?.single_agent && m.action && candidate &&
              m.action_results?.every(r => r.status === (m.action_state || "queued")) &&
              m.action_results.length <= 2 && (m.action_results.length === 1 || m.action_results[0].type === "create_task")
              ? candidate : undefined;
            const bookingTrip = !uncertain && m.action?.booking_trip && b(m.action.booking_trip);
            const retry = m.schedule_retry;
            const editTime = (slot || (retry && !retry.scheduled)) && !uncertain && notice !== "planReselectProject"
              ? <ScheduleReceiptEditor message={m} disabled={deciding !== null} onSaved={updated => {
                  forget(m.id);
                  if (archived?.message.id === updated.id) setArchived({ ...archived, message: updated });
                  setDelivered(list => list.map(old => old.id === updated.id ? updated : old));
                }} /> : null;
            const meeting = !temporary && !history && !m.action && m.meta?.meeting_offer;
            const prose = !GOOGLE_CONNECTIONS_OPEN && m.meta?.google_day
              ? t("gCalendarOnHold", { day: m.meta.google_day.day })
              : slot || (retry && m.action) || uncertain || (m.action_state === "undone" && !m.action_results?.length)
              ? String(m.action?.findings ?? "") : b(m.content);
            // Keep the model attribution with this reply, even after the primary recovers.
            const replyEngine = m.meta?.engine;
            let fallback = "";
            if (replyEngine?.mode === "gateway_error") {
              fallback = t("chatFallback", { reason: t(`chatReason_${replyEngine.reason || "upstream_error"}`) });
            } else if (replyEngine?.mode === "live_gateway" && replyEngine.reason === "fallback_model") {
              const model = replyEngine.model?.trim();
              fallback = model && replyEngine.model_source === "requested"
                ? t("chatBackupRequested", { model })
                : [t("chatReason_fallback_model"), model].filter(Boolean).join(" · ");
            }
            return m.sender === "user" ? (
            <div key={m.id} className="msg-user-turn" data-request-id={m.id}>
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
            <div key={m.id} className="msg agent" data-message-id={m.id} tabIndex={-1}>
              {(history || original !== answer) && <div className="msg-head">
                {agent && (history || agent.slug === ASSISTANT_SLUG) && <MascotAvatar url={agent.avatar_url} animal={agent.animal_id} name={agent.name} size={24} ring={false} />}
                <strong>{agent?.name || b(m.speaker_name)}</strong>
                {agent && <span className="msg-role">{agent.slug === ASSISTANT_SLUG ? t("assistantRole") : t("chatArchive")}</span>}
              </div>}
              <div className="msg-copy">
                {bookingTrip ? <p>{bookingTrip} · {t("localTimes")}</p> : meeting ? (
                  <MeetingOfferReply key={attachmentScope + ":" + m.id} messageId={m.id} offer={meeting} onOpen={onClose}
                    onSent={sent => {
                      const updated = { ...m, meta: { ...m.meta, meeting_offer: { ...meeting, sent } } };
                      if (archived?.message.id === m.id) setArchived({ ...archived, message: updated });
                      setDelivered(list => list.map(old => old.id === m.id ? updated : old));
                    }} />
                ) : !pureExpense && <RichChatText text={prose} />}
                {GOOGLE_CONNECTIONS_OPEN && open && m.meta?.google_day && <GoogleDayReply
                  key={JSON.stringify([attachmentScope, m.id, m.meta.google_day, offline])}
                  query={m.meta.google_day} onCloseDock={onClose} />}
                {bill && <ExpenseReceipt key={bill.id} item={bill} onCloseDock={onClose} />}
                {pureExpense && <details className="chat-evidence"><summary>{t("chatOriginalReply")}</summary><RichChatText text={prose} /></details>}
                {board && <a className="chat-citation-link flight-source" href={board.url} target="_blank" rel="noopener noreferrer">
                  <Globe size={15} strokeWidth={1.65} aria-hidden="true" />
                  <span>
                    <strong>{board.airport} {t(board.direction === "arrival" ? "flightBoardArrivals" : "flightBoardDepartures")} · {board.number} · {board.scheduled.slice(0, 10)}</strong>
                    <small>{board.domain}</small>
                  </span>
                  <ArrowUpRight size={14} strokeWidth={1.65} aria-hidden="true" />
                </a>}
                {(meeting || (original === answer && specialists.length) || m.meta?.bullets?.length || (m.meta?.citations?.length ?? 0) > (board ? 1 : 0) || m.meta?.evidence?.length) ? (
                  <details className="chat-evidence">
                    <summary>{t(meeting ? "chatOriginalReply" : original === answer && specialists.length ? "chatSpecialistEvidence" : "chatAnswerEvidence")}</summary>
                    {meeting && <RichChatText text={prose} />}
                    {!!m.meta?.bullets?.length && (
                      <ul className="msg-list">{m.meta.bullets.map((bullet, index) => <li key={index}>{renderInlineRich(bullet)}</li>)}</ul>
                    )}
                    <ChatSources meta={m.meta} skipFirst={!!board} />
                    {original === answer && specialists.map(renderMessage)}
                  </details>
                ) : null}
                {fallback && (
                  <p className="chat-fallback" role="note">
                    <TriangleAlert size={13} strokeWidth={1.65} aria-hidden="true" />
                    <span>{fallback}</span>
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
                          openRecord({ cabin: "trips", id: doc.project_id, vault: true });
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
                  if (m.action_state === "dismissed") return null;
                  const originalReceipts = uncertain || m.action_state === "undone" ? undefined : m.meta?.ui_intents;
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
                    const skippedSteps = m.action_results?.filter(r => r.status === "skipped") ?? [];
                    const skipped = skippedSteps.length;
                    return (
                      <section className="orbit-plan-card" data-schedule={!!slot || undefined} data-state={uncertain ? "unverified" : planState} data-notice={notice} aria-busy={isApplying} aria-label={t("receiptHeading")}>
                        {flash?.id === m.id && flash.state === m.action_state && (
                          <span key={flash.state} className="action-sweep" aria-hidden="true" />
                        )}
                        <header className="orbit-plan-hd">
                          <span className="orbit-plan-status">
                            {notice ? <TriangleAlert size={13} aria-hidden="true" /> : planState === "applied"
                              ? <Check size={13} strokeWidth={2.2} aria-hidden="true" />
                              : <span className="orbit-plan-dot" aria-hidden="true" />}
                            <strong>
                              {uncertain ? t("planCheckNeeded") : notice === "planUndoFailed" ? t("planUndoBlocked")
                                : notice === "planReselectProject" ? t("planProjectNeeded")
                                : notice === "planDiscardFailed" ? t("planDiscardBlocked")
                                : notice === "planApplyFailed" ? t("planApplyBlocked")
                                : retry ? t(retry.scheduled ? "scheduleRetryLinked" : "scheduleRetryTask")
                                : slot && planState !== "undone" ? t(planState === "applied" ? "chatPlanDone" : "chatPlanReady")
                                : planState === "applied"
                                ? t("planTitleApplied", { n: steps.length })
                                : planState === "undone"
                                  ? t("planTitleUndone")
                                  : t("planTitlePending", { n: steps.length })}
                            </strong>
                          </span>
                          {planState === "applied" && !!receipts?.length && (
                            <button
                              type="button"
                              className="orbit-receipt-replay" disabled={isApplying}
                              data-address={receipts.some((intent) => intent.action_id === "trips.focus_address")}
                              onClick={() => actionBus.enqueue(receipts, { speaker: speakerLabel, force: true, mode: "guided", onBeforeMobileJump: onClose })}
                            >
                              <Play size={11} strokeWidth={1.8} aria-hidden="true" />
                              <span>{t("receiptReplayShort")}</span>
                            </button>
                          )}
                        </header>
                        <ol className="orbit-plan-rows">
                          {slot ? <li className="orbit-plan-row">
                            <span className="orbit-plan-ic" aria-hidden="true"><ScheduleIcon size={17} /></span>
                            <div className="orbit-plan-main">
                              <strong className="orbit-plan-title">{slot.title}</strong>
                              <div className="receipt-when tnum">{slot.focus_date} · {slot.start}–{slot.end}</div>
                              <div className="orbit-plan-sub">{[t(steps.length > 1 ? "chatScheduleBoth" : "chatScheduleTime"),
                                steps[0].priority, steps[0].due_date].filter(Boolean).join(" · ")}</div>
                              {slot.status === "queued" && slot.shift_until && <small className="muted">
                                {t("chatScheduleShift", {time:slot.shift_until})}
                              </small>}
                            </div>
                          </li> : steps.map((st, idx) => {
                            const info = formatStep(st);
                            const risk = !offline && !uncertain && planState !== "undone" && st.connection_warning;
                            return (
                              <li key={idx} className="orbit-plan-row">
                                <span className="orbit-plan-ic" aria-hidden="true"><StepIcon kind={st.kind} /></span>
                                <div className="orbit-plan-main">
                                  <div className="orbit-plan-line">
                                    {info.code && <span className="orbit-plan-code tnum">{info.code}</span>}
                                    <span className="orbit-plan-title">{info.title}</span>
                                  </div>
                                  {st.kind === "update_trip_item" && st.kind_item === "transit" &&
                                    <div className="orbit-plan-leg tnum" role="group" aria-label={t("stepRebook")}>
                                      <span>{t("tripDeparture")}</span>
                                      <strong>{String(st.date || "")} {String(st.start || "—")}</strong>
                                      <span>{String(st.departure_offset || st.origin_tz || t("tripZoneUnknown"))}</span>
                                      <span>{t("tripArrival")}</span>
                                      <strong>{String(st.arrival_date || "")} {String(st.end || "—")}</strong>
                                      <span>{String(st.arrival_offset || st.dest_tz || t("tripZoneUnknown"))}</span>
                                    </div>}
                                  {risk && <div className="orbit-connection-warning tnum" role="status">
                                    <strong>{t("stepConnectionShort", {
                                      leg: risk.badge || t("stepNextLeg"), min: risk.short_min,
                                    })}</strong>
                                    {risk.buffer_min > 0 && <span>{t("stepConnectionBuffer", { min: risk.buffer_min })}</span>}
                                  </div>}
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
                        {retry && !uncertain && !retry.scheduled && (
                          <div className="small orbit-plan-notice" data-partial="">
                            {t("scheduleRetryPending", {
                              date: retry.date, duration: retry.duration, start: retry.start, end: retry.until,
                            })}
                          </div>
                        )}
                        {!retry && skipped > 0 && planState !== "undone" && !uncertain && (
                          <div className="small orbit-plan-notice" data-partial="">
                            {t("chatActionsSkipped", { n: skipped })}
                            {skipped === 1 && skippedSteps[0].task_focus && <> · {t("chatFocusNotScheduled")}</>}
                          </div>
                        )}
                        {notice && <div className="orbit-plan-notice" role="alert">
                          {t(check?.reason ?? notice)}
                          {uncertain && <button type="button" className="btn sm" disabled={deciding !== null || offline}
                            onClick={() => void decide(m)}>{t("planCheckAgain")}</button>}
                        </div>}
                        {!uncertain && <div className="receipt-actions">
                        {editTime}
                        <footer className="orbit-plan-ft">
                          {planState === "pending" && m.can_discard && (
                            <button type="button" className="btn sm ghost plan-discard" disabled={offline || deciding !== null}
                              onClick={() => void decide(m, "discard")}>
                              {t(isApplying && discarding ? "planDiscarding" : "planDiscard")}
                            </button>
                          )}
                          {planState === "applied" ? (
                            <>
                              {!!receipts?.length && (
                                <button
                                  type="button"
                                  className="orbit-plan-locate" disabled={isApplying}
                                  onClick={() => actionBus.enqueue(receipts, { speaker: speakerLabel, force: true, onBeforeMobileJump: onClose })}
                                >
                                  <span>{window.innerWidth <= 900 ? t("receiptLocateMobile") : t("receiptLocate")}</span>
                                  <ArrowUpRight size={13} strokeWidth={1.8} aria-hidden="true" />
                                </button>
                              )}
                              {!retry?.scheduled && <button type="button" className="orbit-plan-undo" disabled={offline || deciding !== null} onClick={() => void decide(m, "dismiss")}>
                                <UndoIcon size={13} />
                                <span>{isApplying ? t("planUndoing") : steps.length > 1 ? t("undoManifest") : t("undo")}</span>
                              </button>}
                            </>
                          ) : planState === "undone" ? (
                            <span className="muted small">{t("undone")}</span>
                          ) : notice === "planReselectProject" ? (
                            <button type="button" key="reselect-project" className="btn sm" autoFocus
                              onFocus={event => event.currentTarget.closest(".orbit-plan-card")?.scrollIntoView({ block: "center", behavior: "instant" })}
                              onClick={() => { onClose(); go("work"); }}>
                              {t("planChooseProject")} <ArrowUpRight size={14} aria-hidden="true" />
                            </button>
                          ) : notice === "planApplyFailed" ? null : (
                            <button type="button" className="btn primary orbit-plan-cta" disabled={offline || deciding !== null} onClick={() => void decide(m, "approve")}>
                              <Check size={14} strokeWidth={2} aria-hidden="true" />
                              <span>
                                {isApplying && !discarding
                                  ? t("planApplying")
                                  : slot ? t("chatConfirmSchedule") : steps.length > 1 ? t("planApplyMulti", { n: steps.length }) : t("planApplySingle")}
                              </span>
                            </button>
                          )}
                        </footer>
                        </div>}
                      </section>
                    );
                  }
                  return (
                    <>
                      <ActionResults message={m} />
                      {editTime}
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
                {prose && !bill && !m.action && !(meeting && meeting.sent) && <button className="answer-copy" type="button" title={t("chatCopyAnswer")}
                  aria-label={t("chatCopyAnswer")} onClick={async () => {
                    try { await navigator.clipboard.writeText(prose); toast(t("copiedGeneric")); }
                    catch { toast(t("actionFailed")); }
                  }}><Copy size={14} strokeWidth={1.65} aria-hidden="true" /></button>}
              </div>
            </div>
            );
          }
          return <Fragment key={user?.id ?? answer?.id}>
            {user && renderMessage(user)}
            {answer && renderMessage(answer)}
            {offerSkill && user?.id === skillMessage.id && <section className="shared-skill-offer" aria-label={t("sharedSkillOffer")}>
              <p>{t(previousMemory ? "sharedSkillContinue" : "sharedSkillOffer")}</p>
              <div className="shared-skill-actions">
                <button type="button" className="btn sm" onClick={() => setSkills({
                  uid: state.user.id, source: { id: user.id, scope: skillScope, ...(previousMemory ? { answerId: skillReply.id } : { text: skillText }) },
                })}>{t("sharedSkillPrepare")}</button>
                <button type="button" className="btn sm" onClick={() => dismissSkill(user.id)}>{t("sharedSkillDecline")}</button>
              </div>
            </section>}
          </Fragment>;
        })}
        {optimisticUser && sameDraft && (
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
        {restoredJob && <div role="status" className="dock-thinking">
          <span className="job-dot" data-running="true" aria-hidden="true" />
          <span>{t(`chatStage_${restoredJob.stage === "responding" ? "seat_thinking" : restoredJob.stage}`, {name:lead?.name || ""})}</span>
        </div>}
        {busy && sameDraft && (
          <>
            {!shownDelta && (
              <div className="dock-thinking" role="status">
                <span className="job-dot" data-running="true" aria-hidden="true" />
                <span>{t(`chatStage_${stage}`, {name: lead?.name || ""})}</span>
                {!temporary && !stopping && <button type="button" className="background-chat" onClick={onClose}>
                  {t("chatBackground")}
                </button>}
              </div>
            )}
            {shownDelta && (
              <div className="msg agent">
                <div className="msg-copy">
                  <RichChatText text={shownDelta} caret />
                </div>
              </div>
            )}
          </>
        )}
      </div>
      {!temporary && !history && <ExpenseDraftList key={key} rows={expenses} onCloseDock={onClose} />}
      {talking && !history && !temporary ? <NaviConversation
        replyId={replyId} onEnd={() => setTalking(false)}
        onResult={(rows, engine) => {
          userScrolledUp.current = false;
          setDelivered(rows);
          setLastEngine(engine);
        }}
      /> : history ? <footer className="dock-composer">
        <p className="small muted">{t("chatArchiveHint")}</p>
        <button type="button" className="btn sm" disabled={conversationLocked} onClick={() => chooseConversation("router")}>{t("chatReturn")}</button>
      </footer> : <form className="dock-composer" onSubmit={(event) => { event.preventDefault(); submitDraft(); }}
        onPaste={(event) => {
          const files = Array.from(event.clipboardData.files).filter((file) => file.type.startsWith("image/") || isPdfFile(file));
          if (!files.length) return;
          // Native paste inserts the caption even when the attachment cannot
          // be accepted. Keep a mixed paste atomic, including during a reply.
          if (filesBlocked || (sending.current && !waitingElsewhere)) {
            event.preventDefault();
            toast(t(temporary ? "chatEphemeralInfo" : isTemporaryDevice() ? "inputTemporaryNoUpload" : "chatPasteBusy"));
            return;
          }
          if (!event.clipboardData.getData("text/plain")) event.preventDefault();
          else if (uploadActive.current.get(key)?.selecting || draft.snapshot().details.files.length + files.length > MAX_IMAGES) {
            event.preventDefault();
            toast(t(uploadActive.current.get(key)?.selecting ? "chatPasteBusy"
              : sendWhenReady ? "chatPhotosUnchanged" : "chatImageCount"));
            return;
          }
          pickChatFiles(files);
        }}>
        <div className="dock-composer-box">
          <div className="dock-composer-notes">
            {receipt && !restoring && <button type="button" className="today-text-link" disabled={checking || offline} onClick={() => void checkDelivery()}>{t("chatRetryCheck")}</button>}
            {temporary && <button type="button" className="today-text-link" disabled={busy} onClick={endTemporary}>{t("chatEphemeralExit")}</button>}
            {temporary && !!text.trim() && <span className="muted small" role="status">{t(draft.saveLabel)}</span>}
            {!temporary && (hasContext || offline || hasDraft || captureWaiting) && <div className="chat-destination" data-quiet={quietSave || undefined}>
              <div>{hasContext && <span>{selectedTask ? [selectedProject && b(selectedProject.name), b(selectedTask.title)].filter(Boolean).join(" · ")
                : ledger ? b(ledger.name) : selectedProject && b(selectedProject.name)}</span>}
                {text.trim() || files.length
                  ? <span className={savedQuietly ? "dock-sr-only" : undefined} role="status" title={draft.saveLabel === "inputAutosaved" ? t("chatPrivateHint") : undefined}>{t(draft.saveLabel)}</span>
                  : null}
                {offline && draft.saveLabel === "inputAutosaved" && <small role="status">{t("chatPrivateOnly")}</small>}
                {draft.saveLabel === "inputSaveFailed" && <button type="button" className="today-text-link" disabled={disabled}
                  onClick={() => void draft.retrySave()}>{t("inputRetrySave")}</button>}
              </div>
              {captureWaiting ? <button type="button" className="today-text-link" disabled={reviewBlocked} onClick={() => reviewInput(true)}>{t("inputOpenCapture")}</button> : null}
            </div>}
            {waitingElsewhere && <span className="dock-wait-other muted small" role="status">{t("chatWaitOther")}</span>}
            {reviewRequired && !temporary && <p className="muted small" role="status">{t("inputReviewNeeded")}</p>}
            {text.length > 2000 && <p className="muted small">{t("inputChatLength")}</p>}
            {!!files.length && !(optimisticUser && sameDraft) && (
              <ul className="dock-attachments attachment-strip">
                {files.map(({ id, file, uploaded }) => {
                  const job = uploadJobs.find(item => item.id === id);
                  const remove = () => removeAttachment(id);
                  const removeLabel = t("chatRemoveImage", { name: file.name });
                  if (uploaded) return <AttachmentTile key={id} file={file} state="done"
                    label={file.name + " · " + t("uploadDone")} action={t("openPreview")}
                    onAction={() => setPreview(uploaded)} removeLabel={removeLabel}
                    onRemove={remove} disabled={checking || (busy && sameDraft)} />;
                  if (!job) return null;
                  const active = job.retrying || job.status === "uploading" || job.status === "processing" ||
                    (job.status === "queued" && photoQueue?.has(id));
                  const paused = job.reason === "uploadPaused";
                  const state = paused ? "paused" : job.retrying ? "retrying" : job.status;
                  const label = state === "retrying" ? t("uploadRetrying") : uploadStatusLabel(job, t, "chatUploadFailed");
                  const action = active ? t(job.status === "processing" ? "uploadPauseWait" : "uploadPause")
                    : job.status === "queued" ? t("inputUploadToChat") : t(paused ? "uploadResume" : "weekRetry");
                  return <AttachmentTile key={id} file={file} state={state}
                    progress={job.progress} label={file.name + " · " + label} action={action}
                    onAction={active ? () => pauseImage(job)
                      : reviewRequired || offline ? undefined : () => retryImage(job)}
                    removeLabel={removeLabel} onRemove={remove} disabled={checking || (busy && sameDraft)} />;
                })}
              </ul>
            )}
            {!files.length && pendingUpload?.scope === attachmentScope && pendingUpload.value &&
              <p className="muted small">{t("uploadResumeChatHint")}</p>}
            {error && <p className="chat-error" role="alert">{t(error)}</p>}
            {dragging && <span className="muted small">{t("chatDropFiles")}</span>}
            {busy && currentScope && !temporary && text.trim() && !offline && <div className="chat-steer">
              {next ? <><span role="status">{t(next.kind === "supplement" ? "chatStopPending" : "chatQueuedNext")}</span>
                {next.kind === "separate" && <button type="button" onClick={unqueue}>{t("chatUnqueue")}</button>}</> :
                !stopping && <>
                  <button type="button" className="chat-supplement" onClick={() => steer("supplement")}>{t("chatSupplement")}</button>
                  <button type="button" className="chat-separate" onClick={() => steer("separate")}>{t("chatSeparate")}</button>
                </>}
            </div>}
          </div>
          <div className="dock-composer-actions">
            {!temporary && <div className="dock-tools" ref={toolsRef}>
              <button type="button" className="dock-more-btn" ref={moreRef}
                aria-controls="dock-tools-panel" aria-expanded={toolsOpen}
                aria-label={t("chatMoreTools")} title={t("chatMoreTools")}
                onClick={() => { setPickerOpen(false); setToolsOpen(!toolsOpen); }}>
                <Plus size={22} strokeWidth={1.65} aria-hidden="true" />
              </button>
              <div className="dock-tools-panel" id="dock-tools-panel" hidden={!toolsOpen}
                role="group" aria-label={t("chatMoreTools")}>
                {!isTemporaryDevice() && [false, true].map(camera => {
                  const label = t(camera ? "cameraCapture" : "chatAddFiles");
                  const Icon = camera ? Camera : Paperclip;
                  const blocked = filesBlocked || files.length >= MAX_IMAGES;
                  return <label key={key + label} className={camera ? "dock-attach-btn dock-camera-btn" : "dock-attach-btn"}
                    data-disabled={blocked || undefined} title={label}>
                    <Icon size={18} strokeWidth={1.65} aria-hidden="true" />
                    <span>{camera ? label : t("chatFileTypes")}</span>
                    <input className="dock-file-overlay" type="file" aria-label={label}
                      accept={camera ? "image/*" : "image/*,application/pdf,.pdf"}
                      multiple={!camera} capture={camera ? "environment" : undefined}
                      disabled={blocked}
                      onChange={(event) => {
                        const picked = Array.from(event.currentTarget.files ?? []);
                        event.currentTarget.value = "";
                        closeTools();
                        pickChatFiles(picked);
                      }}
                    />
                  </label>;
                })}
                <div ref={setCallSlot} />
                {hasDraft && <button type="button" disabled={reviewBlocked || !!receipt}
                  onClick={() => { closeTools(); reviewInput(); }}>
                  <FolderArchive size={18} strokeWidth={1.65} aria-hidden="true" />
                  {t("inputReview")}
                </button>}
                <button type="button" className="dock-web-btn" disabled={busy || !!sendWhenReady} data-on={webSearch}
                  aria-pressed={webSearch} title={t(webSearch ? "chatWebSearchOnHint" : "chatWebSearchOffHint")}
                  onClick={() => {
                    const next = !webSearch;
                    setWebSearch(next);
                    closeTools();
                    try { localStorage.setItem("orbit.chat_web_search", next ? "1" : "0"); } catch { /* memory only */ }
                  }}>
                  <Globe size={18} strokeWidth={1.65} aria-hidden="true" />
                  <span>{t("chatWebAuto")}</span>
                  <span aria-hidden="true" className="dock-web-switch" />
                </button>
              </div>
            </div>}
            <textarea
              ref={textareaRef}
              readOnly={!!next && currentScope}
              value={text}
              rows={1}
              onChange={(event) => {
                const value = event.target.value;
                setText(value);
                if (pickerOpen) setPickerOpen(false);
                if (toolsOpen) setToolsOpen(false);
              }}
              placeholder={t(temporary ? "chatTempPlaceholder" : "chatAsk")}
              aria-label={t("chatAsk")}
              enterKeyHint="send"
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
                  event.preventDefault();
                  submitDraft();
                }
              }}
            />
            <div className="dock-composer-right">
              {open && !temporary && !busy && <VoiceMicButton
                key={JSON.stringify([key, selection.task_id])}
                compact
                locale={locale}
                contextHint="chat"
                onActivity={setDictating}
                disabled={offline || conversationLocked || !draft.restored}
                t={t}
                onTranscript={(tr) => setText((cur) => (cur ? `${cur} ${tr}` : tr))}
                onError={(msg) => toast(msg)}
              />}
              {open && !temporary && !busy && !dictating && <OrbitCall
                launchIn={hasDraft ? callSlot : null} onLaunch={closeTools}
                onTalk={!receipt && !sendWhenReady && !sending.current && !restoring ? () => setTalking(true) : undefined}
                key={"call-" + conversationKey}
                disabled={disabled || busy || !draft.restored || reviewRequired || uploading}
                priorLength={text.trim() ? text.length + 1 : 0}
                onText={value => {
                  setText(cur => cur.trim() ? cur + "\n" + value : value);
                  textareaRef.current?.focus({ preventScroll: true });
                }}
              />}
              {sendWhenReady ? (
                <button key="cancel-photo-send" type="button" className="btn sm dock-stop-btn" title={t("chatCancelPhotoSend")}
                  aria-label={t("chatCancelPhotoSend")} onClick={event => {
                    // Never reuse the clicked node as a submit button during its default action.
                    event.preventDefault();
                    setSendWhenReady(undefined);
                  }}>
                  <Square size={12} strokeWidth={1.8} fill="currentColor" aria-hidden="true" />
                </button>
              ) : busy && sameDraft ? (
                <button key="stop-reply" type="button" className="btn sm dock-stop-btn" disabled={stopping} onMouseDown={(event) => event.preventDefault()} onClick={stopStream}>
                  <Square size={12} strokeWidth={1.8} fill="currentColor" aria-hidden="true" />
                  <span className="dock-sr-only">{t(stopping ? "chatStopPending" : "stopGen")}</span>
                </button>
              ) : !dictating && (hasDraft || temporary) && (
                <button
                  key="send-draft"
                  type="submit"
                  className="dock-send-circle"
                  aria-label={t(canWaitForPhotos && failedPhotos.length ? "chatPhotoRetrySend" : "send")}
                  title={t(canWaitForPhotos && failedPhotos.length ? "chatPhotoRetrySend" : "send")}
                  disabled={waitingElsewhere || (!canWaitForPhotos && (checking || sendBlocked || (!text.trim() && !attachments.length)))}
                  onMouseDown={(event) => event.preventDefault()}
                  onTouchEnd={(event) => {
                    if (!busy && (text.trim() || files.length)) {
                      event.preventDefault();
                      submitDraft();
                    }
                  }}
                >
                  <ArrowUp size={19} strokeWidth={2} aria-hidden="true" />
                </button>
              )}
            </div>
          </div>
        </div>
      </form>}
      {open && !history && !temporary && skills?.uid === state.user.id && (!skills.source || skills.source.scope === skillScope)
        && <SharedSkills key={skills.uid + ":" + skills.source?.id}
        sourceText={skills.source?.text} answerId={skills.source?.answerId} onClose={() => setSkills(null)}
        onPublished={() => { if (skills.source) dismissSkill(skills.source.id); }} />}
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
