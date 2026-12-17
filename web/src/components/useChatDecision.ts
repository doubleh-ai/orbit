import { createContext, createElement, useContext, useRef, useState, type ReactNode } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { Message, OrbitUiIntent } from "../types";
import { scheduleDecision, scheduleSlot } from "./ScheduleReceiptEditor";
import { useActionBus } from "./OrbitActionBus";

type Decision = "approve" | "dismiss" | "discard";
type Outcome = {
  action_state: Message["action_state"];
  action_results?: { effect?: string }[];
  ui_intents?: OrbitUiIntent[];
};
type Check = {
  user: number;
  source?: string;
  latest?: Message;
  notice?: "planCheckFailed" | "planUndoFailed" | "planApplyFailed" | "planReselectProject" | "planUnavailable" | "planDiscardFailed";
  reason?: string;
};

// Use only known server errors. Raw details may contain internal or private data.
function applyReason(status: number, detail: string) {
  if (status === 403) return "planNoWriteAccess";
  if (status === 422) return "planInvalid";
  switch (detail) {
    case "schedule stale": return "scheduleReceiptStale";
    case "schedule unchecked": return "todaySlotReason_unchecked";
    case "slot no longer available": return "scheduleReceiptOccupied";
    case "document or traveler access has changed": return "planDocumentChanged";
    case "the original itinerary leg changed; review the voucher again": return "planLegChanged";
    case "multiple possible itinerary legs; select the intended leg": return "planMultipleLegs";
    default: return "planApplyFailed";
  }
}

// Only cover a stale snapshot of the same plan. Later edits, revocations and
// undo events arriving via the workspace stream must always take precedence.
function stamp(message: Message) {
  return [message.action_state || (message.action ? "pending" : "none"),
    scheduleSlot(message)?.schedule_version ?? 0, message.schedule_retry?.version ?? 0, message.can_discard].join(":");
}

// Today and the dock can display the same proposal simultaneously. They must
// share the lock and the outcome, especially while a reply is unverified.
const Decisions = createContext<ReturnType<typeof useDecisionStore> | null>(null);
export function ChatDecisionProvider({ children, onClose }: { children: ReactNode; onClose: () => void }) {
  const value = useDecisionStore(onClose);
  return createElement(Decisions.Provider, { value }, children);
}

export function useChatDecision() {
  const decisions = useContext(Decisions);
  if (!decisions) throw new Error("ChatDecisionProvider missing");
  return decisions;
}

function useDecisionStore(onClose: () => void) {
  const { state, reload, offline, t, toast, b } = useApp();
  const bus = useActionBus();
  const lock = useRef(false);
  const [deciding, setDeciding] = useState<number | null>(null);
  const [discarding, setDiscarding] = useState(false);
  const [flash, setFlash] = useState<{ id: number; state: string }>();
  const [checks, setChecks] = useState<Record<number, Check>>({});
  const uid = state.user.id;

  function checkFor(target: Message | number) {
    const message = typeof target === "number" ? state.messages.find(m => m.id === target) : target;
    const check = checks[typeof target === "number" ? target : target.id];
    if (check?.user !== uid) return;
    // Older Today cards may be outside the chat window. Never mask a later
    // terminal state if we first saw only the pending summary.
    if (!message || (check.source ? check.source === stamp(message) : !message.action_state)) return check;
  }

  function forget(id: number) {
    setChecks(previous => {
      const next = { ...previous };
      delete next[id];
      return next;
    });
  }

  // Checking a lost receipt is deliberately read-only. Never replay the POST.
  async function decide(target: Message | number, action?: Decision) {
    if (lock.current || (offline && action)) return;
    const id = typeof target === "number" ? target : target.id;
    const message = typeof target === "number" ? state.messages.find(m => m.id === id) : target;
    const current = checkFor(target);
    if (action && current?.notice === "planCheckFailed") return;
    if (action === "discard") {
      const draft = current?.latest ?? message;
      if (draft ? !draft.can_discard || draft.action_state
        : !state.followups?.some(row => row.kind === "plan" && row.message_id === id && row.can_discard)) return;
    } else if (action && !message) return;
    lock.current = true;
    const path = "/api/chat/messages/" + id;
    setDeciding(id);
    setDiscarding(action === "discard");
    setFlash(undefined);
    const previous = checks[id];
    const check: Check = { user: uid, source: message && (previous?.latest === message ? previous.source : stamp(message)) };
    try {
      let response: Outcome | undefined;
      let status = 0;
      let detail = "";
      if (action) {
        const slot = message && scheduleSlot(message);
        if (action === "dismiss" && slot?.id != null) bus.cancelScheduleFollow(slot.id);
        try {
          const extra = message && action !== "discard" ? scheduleDecision(message) : {};
          response = await api<Outcome>(path + "/action", "POST", { action, ...extra });
        } catch (error) {
          if (error instanceof ApiError) {
            status = error.status;
            detail = error.message;
          }
        }
      }
      let latest: Message | undefined;
      const refresh = reload();
      try {
        latest = await api<Message>(path);
      } catch (error) {
        if (error instanceof ApiError && [401, 403, 404].includes(error.status)) status = error.status;
      }
      if (response?.action_results?.some(r => r.effect === "access_changed") || (!latest && [401, 403, 404].includes(status))) {
        check.notice = "planUnavailable";
        toast(t("planUnavailable"));
      } else if (!latest || latest.id !== id) {
        check.notice = "planCheckFailed";
      } else {
        if (stamp(latest) !== check.source) check.latest = latest;
        const expected = action === "approve" ? "applied" : action === "discard" ? "dismissed" : "undone";
        if (action && latest.action_state === expected) {
          if (action === "discard") toast(t("planDiscarded"));
          else setFlash({ id, state: expected });
        } else if (action === "discard" && latest.action_state === "applied") {
          toast(t("planAlreadyApplied"));
        } else if (action && latest.action && latest.action_state === (message?.action_state ?? "")) {
          check.notice = status === 0 || status >= 500 ? "planCheckFailed"
            : action === "dismiss" ? "planUndoFailed"
            : action === "discard" ? "planDiscardFailed"
            : status === 409 && detail === "reselect-project" ? "planReselectProject" : "planApplyFailed";
          if (check.notice === "planApplyFailed") check.reason = applyReason(status, detail);
        }
      }
      setChecks(previous => ({ ...previous, [id]: check }));
      await refresh;
      if (action === "approve" && latest?.action_state === "applied" && response?.action_state === "applied" && response.ui_intents?.length) {
        bus.enqueue(response.ui_intents, { speaker: b(latest.speaker_name), onBeforeMobileJump: onClose });
      }
    } finally {
      setDeciding(null);
      setDiscarding(false);
      lock.current = false;
    }
  }
  return { decide, deciding, discarding, flash, checkFor, forget };
}
