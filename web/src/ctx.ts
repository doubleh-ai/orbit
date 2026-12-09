import { createContext, useContext } from "react";
import type { AppState, Bi, Cabin, Locale } from "./types";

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
  setSecondary: (tz: string) => void;
  setHome: (tz: string) => void;
  toast: (message: string) => void;
  toggleLang: () => void;
  toggleTheme: () => void;
  dockMode: "router" | "direct" | "roundtable";
  offline: boolean;
}

export const AppContext = createContext<Ctx | null>(null);

export function useApp(): Ctx {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("AppContext missing");
  return ctx;
}
