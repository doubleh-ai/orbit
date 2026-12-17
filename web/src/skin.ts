import { useSyncExternalStore } from "react";
import type { MinimalTone, Skin, Theme } from "./types";

const SKIN_KEY = "orbit.skin";
const SKIN_PIN_KEY = "orbit.skin_device_pin";
const TONE_KEY = "orbit.minimal_tone";

const listeners = new Set<() => void>();

function notify() {
  for (const fn of listeners) fn();
}

function onAppearanceStorage(event: StorageEvent) {
  // A sibling tab can switch a device pin without any account update.
  // Re-read the effective skin without writing this tab's account settings.
  if (event.key === null || [SKIN_KEY, SKIN_PIN_KEY, TONE_KEY].includes(event.key)) notify();
}

function subscribe(fn: () => void) {
  if (!listeners.size) window.addEventListener("storage", onAppearanceStorage);
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
    if (!listeners.size) window.removeEventListener("storage", onAppearanceStorage);
  };
}

export function getDeviceSkinPin(): Skin | null {
  try {
    const v = localStorage.getItem(SKIN_PIN_KEY);
    if (v === "minimal" || v === "companion") return v;
  } catch {
    /* ignore storage error */
  }
  return null;
}

export function getEffectiveSkin(): Skin {
  const pin = getDeviceSkinPin();
  if (pin) return pin;
  try {
    const saved = localStorage.getItem(SKIN_KEY);
    if (saved === "minimal" || saved === "companion") return saved;
  } catch {
    /* ignore storage error */
  }
  if (typeof document !== "undefined" && document.documentElement.dataset.skin === "minimal") {
    return "minimal";
  }
  return "companion";
}

export function getEffectiveMinimalTone(): MinimalTone {
  try {
    const saved = localStorage.getItem(TONE_KEY);
    if (saved === "stone" || saved === "graphite") return saved;
  } catch {
    /* ignore storage error */
  }
  if (typeof document !== "undefined" && document.documentElement.dataset.minimalTone === "stone") {
    return "stone";
  }
  return "graphite";
}

export function themeColorFor(theme: Theme, skin: Skin, minimalTone: MinimalTone = getEffectiveMinimalTone()): string {
  if (skin === "minimal") {
    if (minimalTone === "stone") return theme === "dark" ? "#131312" : "#faf8f5";
    return theme === "dark" ? "#101114" : "#fafafa";
  }
  return theme === "dark" ? "#131917" : "#faf8f3";
}

export function syncThemeChrome(theme: Theme, skin: Skin, minimalTone: MinimalTone = getEffectiveMinimalTone()): string {
  const bg = themeColorFor(theme, skin, minimalTone);
  if (typeof document !== "undefined") {
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", bg);
    try {
      document.cookie = `orbit_ui_bg=${encodeURIComponent(bg)}; path=/; max-age=31536000; SameSite=Lax`;
    } catch {
      /* ignore cookie errors */
    }
  }
  return bg;
}

export function applySkinDom(skin: Skin, theme?: Theme, minimalTone?: MinimalTone) {
  let changed = false;
  const resolvedTone = minimalTone ?? getEffectiveMinimalTone();
  if (typeof document !== "undefined") {
    changed = document.documentElement.dataset.skin !== skin || document.documentElement.dataset.minimalTone !== resolvedTone;
    document.documentElement.dataset.skin = skin;
    document.documentElement.dataset.minimalTone = resolvedTone;
    document.documentElement.style.backgroundColor = "";
    const resolvedTheme: Theme = theme ?? (document.documentElement.classList.contains("dark") ? "dark" : "light");
    syncThemeChrome(resolvedTheme, skin, resolvedTone);
  }
  try {
    if (!getDeviceSkinPin()) {
      localStorage.setItem(SKIN_KEY, skin);
    }
    if (minimalTone) {
      localStorage.setItem(TONE_KEY, resolvedTone);
    }
  } catch {
    /* ignore storage error */
  }
  if (changed) notify();
}

export function applyMinimalToneDom(tone: MinimalTone, theme?: Theme, skin?: Skin) {
  const resolvedSkin = skin ?? getEffectiveSkin();
  try {
    localStorage.setItem(TONE_KEY, tone);
  } catch {
    /* ignore storage error */
  }
  applySkinDom(resolvedSkin, theme, tone);
  notify();
}

export function writeDeviceSkinPin(pin: Skin | null) {
  try {
    if (pin === "minimal" || pin === "companion") {
      localStorage.setItem(SKIN_PIN_KEY, pin);
    } else {
      localStorage.removeItem(SKIN_PIN_KEY);
    }
  } catch {
    /* ignore storage error */
  }
  notify();
}

export function useSkin(): Skin {
  return useSyncExternalStore(subscribe, getEffectiveSkin, () => "companion");
}

export function useMinimalTone(): MinimalTone {
  return useSyncExternalStore(subscribe, getEffectiveMinimalTone, () => "graphite");
}

export function useDeviceSkinPin(): Skin | null {
  return useSyncExternalStore(subscribe, getDeviceSkinPin, () => null);
}
