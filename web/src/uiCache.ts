import { useCallback, useEffect, useRef, useState } from "react";

import { isTemporaryDevice } from "./devicePrivacy";

const volatileUi = new Map<string,unknown>();
export function clearPrivateUi() { volatileUi.clear(); }
const PREFIX = "orbit.ui.";

function storageKey(userId: number | string | undefined, key: string): string {
  return `${PREFIX}${userId ?? "anon"}.${key}`;
}

export function readUiCache<T>(userId: number | string | undefined, key: string, fallback: T): T {
  if (typeof window === "undefined") return fallback;
  try {
    if (isTemporaryDevice()) {
      const k = storageKey(userId, key);
      return volatileUi.has(k) ? volatileUi.get(k) as T : fallback;
    }
    const raw = window.localStorage.getItem(storageKey(userId, key));
    if (raw === null) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function writeUiCache<T>(userId: number | string | undefined, key: string, value: T): void {
  if (typeof window === "undefined") return;
  try {
    if (isTemporaryDevice()) { volatileUi.set(storageKey(userId,key), value); return; }
    window.localStorage.setItem(storageKey(userId, key), JSON.stringify(value));
  } catch {
    /* ignore storage quota errors */
  }
}

export function useUiState<T>(
  userId: number | string | undefined,
  key: string,
  defaultValue: T,
): [T, (next: T | ((prev: T) => T)) => void] {
  const [value, setValue] = useState<T>(() => readUiCache(userId, key, defaultValue));

  // The initializer already read this slot. A second read on mount can
  // overwrite navigation requested by a child (e.g. opening a search hit).
  const slot = useRef(storageKey(userId, key));
  useEffect(() => {
    const next = storageKey(userId, key);
    if (slot.current === next) return;
    slot.current = next;
    setValue(readUiCache(userId, key, defaultValue));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId, key]);

  const setPersisted = useCallback(
    (next: T | ((prev: T) => T)) => {
      setValue((prev) => {
        const resolved = typeof next === "function" ? (next as (p: T) => T)(prev) : next;
        writeUiCache(userId, key, resolved);
        return resolved;
      });
    },
    [userId, key],
  );

  return [value, setPersisted];
}

export function fmtTaskEstimate(estimateMin?: number | null, appetiteBlocks?: number | null): string {
  const mins = estimateMin && estimateMin > 0 ? estimateMin : Math.max(1, appetiteBlocks || 1) * 30;
  if (mins >= 60) {
    const hrs = mins / 60;
    return Number.isInteger(hrs) ? `${hrs}h` : `${hrs.toFixed(1)}h`;
  }
  return `${mins}m`;
}
