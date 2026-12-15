import { createContext, useContext, useLayoutEffect, useSyncExternalStore, type MutableRefObject } from "react";
import type { AppState, Bi, Cabin, Locale, MinimalTone, Skin } from "./types";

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
  date?: string;
  traveler?: string;
  document_id?: string;
}

export interface ActiveAgentPage {
  userId: number;
  cabin: Cabin;
  selection: AgentPageSelection;
}

export interface Ctx {
  agentPage: MutableRefObject<ActiveAgentPage | null>;
  locale: Locale;
  t: (key: string, vars?: Record<string, string | number>) => string;
  b: (value: Bi) => string;
  state: AppState;
  reload: (scheduleDate?: string) => Promise<void>;
  run: <T>(task: () => Promise<T>) => Promise<T | undefined>;
  go: (cabin: Cabin) => void;
  cabin: Cabin;
  scheduleDate: string;
  setScheduleDate: (d: string) => void;
  openDock: (mode?: "router" | "direct" | "roundtable", target?: string, messageId?: number) => void;
  openRitual: (mode: "kickoff" | "shutdown") => void;
  openQuickImport: () => void;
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
