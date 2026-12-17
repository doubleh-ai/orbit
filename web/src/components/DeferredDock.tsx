import { useLayoutEffect, useRef, type ReactNode } from "react";
import { useApp } from "../ctx";
import { deferredView } from "../deferredView";
import { cycleModalTab } from "../ui";
import { CloseIcon } from "./Icons";

// Load alongside the authenticated workspace. Mount once even if closed:
// recovering unconfirmed sends and moving work to the background depend on it.
export const CopilotDock = deferredView(
  () => import("./CopilotDock").then(m => m.CopilotDock),
  ({ open, onClose }, notice) => open ? <OpeningDock onClose={onClose}>{notice}</OpeningDock> : null,
);

function OpeningDock({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const { t } = useApp();
  const shell = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const previous = document.activeElement;
    const panel = shell.current!;
    panel.querySelector("button")?.focus({ preventScroll: true });
    function onKey(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || document.querySelector('dialog[open], .scrim, [aria-modal="true"]')) return;
      if (event.key === "Escape") { event.preventDefault(); onClose(); }
      if (event.key === "Tab" && window.matchMedia("(max-width: 639px)").matches) cycleModalTab(panel, event);
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      if (panel.contains(document.activeElement) && previous instanceof HTMLElement) previous.focus({ preventScroll: true });
    };
  }, [onClose]);
  return <aside ref={shell} className="copilot-shell" data-state="open" data-rendered="true" aria-label={t("agentDock")}>
    <header className="dock-hd">
      <strong className="grow">{t("agentDock")}</strong>
      <button type="button" className="icon-btn" onClick={onClose} aria-label={t("close")}><CloseIcon size={18} /></button>
    </header>
    <div className="dock-body">{children}</div>
  </aside>;
}
