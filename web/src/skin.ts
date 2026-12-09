import { useSyncExternalStore } from "react";
import type { Skin, Theme } from "./types";

const SKIN_KEY = "orbit.skin";
const SKIN_PIN_KEY = "orbit.skin_device_pin";

const listeners = new Set<() => void>();

function notify() {
  for (const fn of listeners) fn();
}

function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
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

export function themeColorFor(theme: Theme, skin: Skin): string {
  if (skin === "minimal") return theme === "dark" ? "#0f1115" : "#f6f7f9";
  return theme === "dark" ? "#131917" : "#faf8f3";
}

export function applySkinDom(skin: Skin, theme?: Theme) {
  let changed = false;
  if (typeof document !== "undefined") {
    changed = document.documentElement.dataset.skin !== skin;
    document.documentElement.dataset.skin = skin;
    document.documentElement.style.backgroundColor = "";
    const resolvedTheme: Theme = theme ?? (document.documentElement.classList.contains("dark") ? "dark" : "light");
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", themeColorFor(resolvedTheme, skin));
  }
  try {
    if (!getDeviceSkinPin()) {
      localStorage.setItem(SKIN_KEY, skin);
    }
  } catch {
    /* ignore storage error */
  }
  if (changed) notify();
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

export function useDeviceSkinPin(): Skin | null {
  return useSyncExternalStore(subscribe, getDeviceSkinPin, () => null);
}
