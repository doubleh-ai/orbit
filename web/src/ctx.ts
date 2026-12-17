import { createContext, useContext, useEffect, useLayoutEffect, useRef, useSyncExternalStore, type MutableRefObject } from "react";
import type { AppState, Bi, Cabin, Locale, MinimalTone, PeerScheduleTarget, Skin } from "./types";

export interface ToastOpts {
  dismissOnAction?: boolean;
  undoTrashId?: number;
}

export interface AgentPageSelection {
  tab?: string;
  scope?: string;
  project_id?: number;
  ledger_id?: number;
  task_id?: number;
  milestone_id?: number;
  date?: string;
  traveler?: string;
  document_id?: string;
}

export interface ActiveAgentPage {
  userId: number;
  cabin: Cabin;
  selection: AgentPageSelection;
}

/** User-selected destinations stay in memory and expire when leaving the page. */
export type GoogleTarget = { cabin: "agents"; kind: "google"; section: "busy" | "events" | "mail" | "files" };

export type RecordTarget =
  | GoogleTarget
  | { cabin: "work"; kind: "project" | "task"; id: number }
  | { cabin: "life"; kind: "project" | "vault"; id: number }
  | { cabin: "life"; kind: "habit" | "journal"; id: string }
  | { cabin: "life"; kind: "routine"; id: number; projectId: number }
  | { cabin: "trips"; id: number; itemId?: number; flight?: import("./directPush").FlightNotice; reviewedArrivalVersion?: string; reviewedConnection?: { id: number; version: string }; todoId?: number; vault?: boolean; documentId?: string; bookingRetry?: import("./bookingRecovery").BookingRetry; expenseId?: number; entryId?: number }
  | { cabin: "ledger"; id: number; entryId?: number }
  | { cabin: "connections"; kind: "friend" | "external"; id: number }
  | { cabin: "agents"; kind: "memory"; id: string }
  | { cabin: "agents"; kind: "notifications" };

export type PendingRecord = RecordTarget & { userId: number };

/** Tab-local drafts. A new sign-in receives entirely new maps. */
export interface WorkspaceDrafts {
  creations: import("./creation").CreationAttempts;
  peerProposals: Map<string, import("./components/usePeerProposal").ProposalSlot>;
  ledger: Map<number, import("./components/useLedgerEntryDraft").EntrySlot>;
  debt: Map<number, unknown>;
  trip: Map<number, unknown>;
  itinerary: Map<string, import("./components/useTripDraft").TripDraft>;
  taskWrites: Map<number, Promise<void>>;
  taskDetails: Map<number, { projectId: number | null; subtask: string; comment: string }>;
  task: Map<string, { projectId: number; milestoneId?: number; title: string; unconfirmed?: string; pending?: Promise<void> }>;
}

export interface Ctx {
  drafts: WorkspaceDrafts;
  canStillEditTask: (id: number, projectId: number | null) => boolean;
  openRecord: (target: RecordTarget) => void;
  pendingRecord?: PendingRecord;
  consumeRecord: (target: PendingRecord) => void;
  chatJobs: ReturnType<typeof import("./components/ChatJobs").useChatJobs>;
  agentPage: MutableRefObject<ActiveAgentPage | null>;
  locale: Locale;
  t: (key: string, vars?: Record<string, string | number>) => string;
  b: (value: Bi) => string;
  state: AppState;
  acceptTimer: (timer: NonNullable<AppState["focus_timer"]>) => void;
  reload: (scheduleDate?: string) => Promise<void>;
  run: <T>(task: () => Promise<T>) => Promise<T | undefined>;
  go: (cabin: Cabin) => void;
  cabin: Cabin;
  scheduleDate: string;
  setScheduleDate: (d: string) => void;
  openPeerSchedule: (target: PeerScheduleTarget) => void;
  openScheduleDay: (date: string, blockId?: number, meetingLinkId?: number) => void;
  dockOpen: boolean;
  openDock: (mode?: "router" | "direct" | "roundtable", target?: string, messageId?: number) => void;
  openRitual: (mode: "kickoff" | "shutdown") => void;
  openQuickImport: () => void;
  openMailDraft: (id: string) => void;
  openFileDraft: (id: string) => void;
  openTrash: (cabin?: Cabin | "all") => void;
  setSecondary: (tz: string) => void;
  setHome: (tz: string) => void;
  toast: (message: string, opts?: ToastOpts) => void;
  toggleLang: () => void;
  toggleTheme: () => void;
  skin: Skin;
  setSkin: (s: Skin) => void;
  toggleSkin: () => void;
  minimalTone: MinimalTone;
  setMinimalTone: (tone: MinimalTone) => void;
  deviceSkinPin: Skin | null;
  setDeviceSkinPin: (pin: Skin | null) => void;
  dockMode: "router" | "direct" | "roundtable";
  offline: boolean;
  hideSamples: boolean;
  setHideSamples: (value: boolean) => void;
}

export const AppContext = createContext<Ctx | null>(null);

export function useApp(): Ctx {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("AppContext missing");
  return ctx;
}

function targetsCabin<C extends RecordTarget["cabin"]>(
  target: RecordTarget, cabin: C,
): target is Extract<RecordTarget, { cabin: C }> {
  return target.cabin === cabin;
}

/** Consume once after the destination mounts, even if its chunk loaded late.
 * A view can return a selector to focus after its tabs and filters commit.
 * A dialog manages its own focus. A missing record should return null. */
export function useRecordTarget<C extends RecordTarget["cabin"]>(
  cabin: C,
  reveal: (target: Extract<RecordTarget, { cabin: C }>) => string | null | void,
) {
  const { pendingRecord, consumeRecord, state, t, toast } = useApp();
  const last = useRef<PendingRecord>();
  const focus = useRef<string | null>();
  useEffect(() => {
    if (!pendingRecord || pendingRecord === last.current || !targetsCabin(pendingRecord, cabin) ||
        pendingRecord.userId !== state.user.id) return;
    last.current = pendingRecord;
    const selector = reveal(pendingRecord);
    if (selector !== undefined) focus.current = selector;
    consumeRecord(pendingRecord);
  }, [pendingRecord, consumeRecord, state.user.id, cabin, reveal]);

  useLayoutEffect(() => {
    if (pendingRecord || focus.current === undefined) return;
    const selector = focus.current;
    focus.current = undefined;
    const el = selector && document.querySelector<HTMLElement>(selector);
    if (!el) { toast(t("searchRecordMissing")); return; }
    const details = el.closest("details");
    if (details) details.open = true;
    if (!el.hasAttribute("tabindex")) el.tabIndex = -1;
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: el.offsetHeight > window.innerHeight / 2 ? "start" : "center", inline: "nearest" });
    el.classList.add("agent-focus-pulse");
    const timer = window.setTimeout(() => el.classList.remove("agent-focus-pulse"), 1450);
    return () => { window.clearTimeout(timer); el.classList.remove("agent-focus-pulse"); };
  }, [pendingRecord, t, toast]);
}

/** Publish committed UI selections only while their owner is mounted. */
export function useAgentPage(selection: AgentPageSelection | null) {
  const { agentPage, cabin, state } = useApp();
  useLayoutEffect(() => {
    if (!selection) return;
    const entry = { userId: state.user.id, cabin, selection };
    agentPage.current = entry;
    window.dispatchEvent(new Event("orbit:selection"));
    return () => {
      if (agentPage.current === entry) {
        agentPage.current = null;
        window.dispatchEvent(new Event("orbit:selection"));
      }
    };
  }, [agentPage, cabin, selection, state.user.id]);
}

function subscribeSelection(onChange: () => void) {
  window.addEventListener("orbit:selection", onChange);
  return () => window.removeEventListener("orbit:selection", onChange);
}
// useAgentPage publishes a new object each render. A primitive snapshot avoids
// rerendering the dock for unrelated clock ticks or transient ref identities.
export function useChatSelection(): AgentPageSelection {
  const {agentPage, cabin, state} = useApp();
  const key = useSyncExternalStore(subscribeSelection, () => {
    const page = agentPage.current;
    return page?.userId === state.user.id && page.cabin === cabin ? JSON.stringify(page.selection) : "{}";
  });
  return JSON.parse(key);
}
