import { useSyncExternalStore } from "react";
import { isTemporaryDevice } from "./devicePrivacy";

// A display preference on this device. Animal assignments stay with each seat.
export type CompanionEdition = "story" | "classic";
const key = "orbit.companionEdition";
const subscribers = new Set<() => void>();

function readEdition(): CompanionEdition {
  try { return localStorage.getItem(key) === "classic" ? "classic" : "story"; }
  catch { return "story"; }
}

let edition = readEdition();
function update(next: CompanionEdition) {
  if (edition === next) return;
  edition = next;
  subscribers.forEach(notify => notify());
}

function onStorage(event: StorageEvent) {
  if (event.key === key || event.key === null) update(readEdition());
}

function subscribe(notify: () => void) {
  if (!subscribers.size) window.addEventListener("storage", onStorage);
  subscribers.add(notify);
  return () => {
    subscribers.delete(notify);
    if (!subscribers.size) window.removeEventListener("storage", onStorage);
  };
}

export function setCompanionEdition(next: CompanionEdition) {
  if (!isTemporaryDevice()) {
    try { localStorage.setItem(key, next); } catch { /* Keep this session usable. */ }
  }
  update(next);
}

export function useCompanionEdition(): CompanionEdition {
  return useSyncExternalStore<CompanionEdition>(subscribe, () => edition, () => "story");
}
