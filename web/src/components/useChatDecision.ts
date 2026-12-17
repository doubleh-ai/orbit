import { useRef, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { Message, OrbitUiIntent } from "../types";
import { scheduleDecision, scheduleSlot } from "./ScheduleReceiptEditor";
import { useActionBus } from "./OrbitActionBus";

type Decision = "approve" | "dismiss";
type Outcome = {
  action_state: Message["action_state"];
  action_results?: { effect?: string }[];
  ui_intents?: OrbitUiIntent[];
};
type Check = {
  user: number;
  source: string;
  latest?: Message;
  notice?: "planCheckFailed" | "planUndoFailed" | "planApplyFailed" | "planReselectProject" | "planUnavailable";
};

// Only cover a stale snapshot of the same plan. Later edits, revocations and
// undo events arriving via the workspace stream must always take precedence.
function stamp(message: Message) {
  return [message.action_state || (message.action ? "pending" : "none"),
    scheduleSlot(message)?.schedule_version ?? 0, message.schedule_retry?.version ?? 0].join(":");
}

export function useChatDecision(onClose: () => void) {
  const { state, reload, offline, t, toast, b } = useApp();
  const bus = useActionBus();
  const lock = useRef(false);
  const [deciding, setDeciding] = useState<number | null>(null);
  const [flash, setFlash] = useState<{ id: number; state: string }>();
  const [checks, setChecks] = useState<Record<number, Check>>({});
  const uid = state.user.id;

  function checkFor(message: Message) {
    const check = checks[message.id];
    return check?.user === uid && check.source === stamp(message) ? check : undefined;
  }

  function forget(id: number) {
    setChecks(previous => {
      const next = { ...previous };
      delete next[id];
      return next;
    });
  }

  // Checking a lost receipt is deliberately read-only. Never replay the POST.
  async function decide(message: Message, action?: Decision) {
    if (lock.current || (offline && action)) return;
    lock.current = true;
    const { id } = message;
    const path = "/api/chat/messages/" + id;
    setDeciding(id);
    setFlash(undefined);
    const previous = checks[id];
    const check: Check = { user: uid, source: previous?.latest === message ? previous.source : stamp(message) };
    try {
      let response: Outcome | undefined;
      let status = 0;
      let reselect = false;
      if (action) {
        const slot = scheduleSlot(message);
        if (action === "dismiss" && slot?.id != null) bus.cancelScheduleFollow(slot.id);
        try {
          response = await api<Outcome>(path + "/action", "POST", { action, ...scheduleDecision(message) });
        } catch (error) {
          if (error instanceof ApiError) {
            status = error.status;
            reselect = status === 409 && error.message === "reselect-project";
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
        const expected = action === "approve" ? "applied" : "undone";
        if (action && latest.action_state === expected) {
          setFlash({ id, state: expected });
        } else if (action && latest.action && latest.action_state === message.action_state) {
          check.notice = reselect ? "planReselectProject"
            : status === 0 || status >= 500 ? "planCheckFailed"
            : action === "dismiss" ? "planUndoFailed" : "planApplyFailed";
        }
      }
      setChecks(previous => ({ ...previous, [id]: check }));
      await refresh;
      if (action === "approve" && latest?.action_state === "applied" && response?.action_state === "applied" && response.ui_intents?.length) {
        bus.enqueue(response.ui_intents, { speaker: b(latest.speaker_name), onBeforeMobileJump: onClose });
      }
    } finally {
      setDeciding(null);
      lock.current = false;
    }
  }
  return { decide, deciding, flash, checkFor, forget };
}
