import { useEffect, useReducer } from "react";
import { useApp } from "../ctx";

export interface TripDraft {
  tripId: number;
  fields: unknown;
  saving?: Promise<void>;
}

// Input lives only in this signed-in tab. A late response can complete the
// original draft, never a replacement or a draft in a different workspace.
export function useTripDraft<T>(tripId: number, slot: string) {
  const { drafts: { itinerary } } = useApp();
  const key = tripId + "/" + slot;
  const row = itinerary.get(key);
  const [, redraw] = useReducer(n => n + 1, 0);
  useEffect(() => {
    if (!row?.saving) return;
    let live = true;
    void row.saving.then(() => { if (live) redraw(); });
    return () => { live = false; };
  }, [row]);

  function change(fields?: T) {
    if (itinerary.get(key)?.saving) return;
    if (fields === undefined) itinerary.delete(key);
    else itinerary.set(key, { tripId, fields });
    redraw();
  }

  function submit(save: () => Promise<boolean>) {
    if (!row || itinerary.get(key) !== row || row.saving) return;
    const pending = { ...row, saving: save().then(saved => {
      if (itinerary.get(key) !== pending) return;
      if (saved) itinerary.delete(key);
      else itinerary.set(key, row);
    }) };
    itinerary.set(key, pending);
    redraw();
  }

  return { fields: row?.fields as T | undefined, change, submit, busy: !!row?.saving };
}
