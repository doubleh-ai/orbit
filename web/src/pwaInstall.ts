import { useSyncExternalStore } from "react";

interface InstallPrompt extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

// Listen before settings is downloaded. A prompt may only be used once.
let prompt: InstallPrompt | null = null;
const listeners = new Set<() => void>();
function update(next: InstallPrompt | null) {
  prompt = next;
  listeners.forEach(fn => fn());
}
function subscribe(fn: () => void) {
  listeners.add(fn);
  return () => { listeners.delete(fn); };
}
export function useCanInstall() {
  return useSyncExternalStore(subscribe, () => !!prompt);
}
export function registerPwaInstallListener() {
  window.addEventListener("beforeinstallprompt", event => {
    event.preventDefault();
    update(event as InstallPrompt);
  });
  window.addEventListener("appinstalled", () => update(null));
}
export async function requestInstall() {
  const current = prompt;
  if (!current) return false;
  update(null);
  await current.prompt();
  return (await current.userChoice).outcome === "accepted";
}
