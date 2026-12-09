import { createContext, useContext } from "react";
import type { AppState, Bi, Cabin, Locale, MinimalTone, Skin } from "./types";

export interface ToastOpts {
  undoTrashId?: number;
}

export interface Ctx {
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
  openDock: (mode?: "router" | "direct" | "roundtable", target?: string) => void;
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
}

export const AppContext = createContext<Ctx | null>(null);

export function useApp(): Ctx {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("AppContext missing");
  return ctx;
}
