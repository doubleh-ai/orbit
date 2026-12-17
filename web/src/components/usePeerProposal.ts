import { useLayoutEffect, useState } from "react";
import { useApp } from "../ctx";
import type { DelegationGrant, PeerScheduleTarget } from "../types";

interface Proposal {
  kind: "schedule" | "task";
  title: string;
  note: string;
  weekStart: string;
  picked?: { day: string; rejected?: boolean };
  dateVal: string;
  startVal: string;
  endVal: string;
  priority: "P0" | "P1" | "P2";
  dueDate: string;
  estimateMin: string;
  edited: boolean;
  busy: boolean;
  request?: { content: string; id: string };
}

// Only the sender's inputs and retry identity live here. Never cache the
// recipient's calendar or infer permission to send from a saved proposal.
export interface ProposalSlot {
  version?: string;
  viewerZone: string;
  hostZone?: string;
  value: Proposal;
  publish?: (value: Proposal) => void;
}

export function usePeerProposal(peer?: DelegationGrant, target?: PeerScheduleTarget, targetWeek?: string) {
  const { state, drafts: { peerProposals } } = useApp();
  const name = peer?.username ?? "";
  const viewerZone = state.timezones.home.tz;
  const hostZone = peer?.timezone.tz;
  const empty = (): Proposal => ({
    kind: "schedule", title: "", note: "", weekStart: target ? targetWeek ?? "" : "",
    dateVal: target?.viewerDay ?? state.today, startVal: target ? "" : "10:00", endVal: target ? "" : "11:00",
    priority: "P1", dueDate: "", estimateMin: "30", edited: false, busy: false,
  });
  // PeerCalendar remounts on a change of account, recipient, grant or time zone.
  const [slot] = useState<ProposalSlot>(() => {
    const prior = peerProposals.get(name);
    if (peer?.allow_propose && peer.version && prior?.version === peer.version &&
        prior.viewerZone === viewerZone && prior.hostZone === hostZone) return prior;
    return { version: peer?.version, hostZone, viewerZone, value: empty() };
  });
  const [form, setForm] = useState(slot.value);
  useLayoutEffect(() => {
    slot.publish = setForm;
    return () => { delete slot.publish; };
  }, [slot]);

  function change(fields: Partial<Proposal>) {
    // The request may finish off screen. Never resurrect a discarded slot
    // or clear a newer draft, even if the same name is selected again.
    if (!slot.publish && peerProposals.get(name) !== slot) return;
    const next = { ...slot.value, ...fields };
    slot.value = next;
    if (peer?.allow_propose && slot.version && next.edited) {
      peerProposals.set(name, slot);
    } else if (peerProposals.get(name) === slot) {
      peerProposals.delete(name);
    }
    slot.publish?.(next);
  }
  function edit(fields: Partial<Proposal>) {
    change({ ...fields, edited: true });
  }
  function clear() {
    change({ ...empty(), weekStart: target ? targetWeek ?? "" : slot.value.weekStart, picked: undefined, request: undefined });
  }
  return { slot, form, change, edit, clear };
}
