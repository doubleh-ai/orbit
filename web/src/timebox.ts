import { useLayoutEffect, useRef, useState } from "react";
import { ApiError } from "./api";
import { CreationError } from "./creation";
import { useApp } from "./ctx";

type Placement = { taskId: number; date: string; start: string; end: string };
type Review = Placement & { step: "check" | "confirm" | "retry" };

export function useTimebox(scope: string) {
  const { drafts, state, t, offline, reload, toast } = useApp();
  const [pending, setPending] = useState(false);
  const [checkDay, setDay] = useState("");
  const [review, setReview] = useState<Review>();
  const sequence = useRef(0);
  const busy = useRef(false);

  useLayoutEffect(() => {
    setReview(undefined);
    setDay("");
    setPending(false);
    busy.current = false;
    return () => { sequence.current++; };
  }, [scope, state.user.id, state.user.home_timezone]);

  function setCheckDay(date: string) {
    setReview(undefined);
    setDay(date);
  }

  async function place(taskId: number, date: string, start = "", end = "") {
    if (offline || busy.current) return;
    const attempt = ++sequence.current;
    const slot = { taskId, date, start, end };
    busy.current = true;
    setPending(true);
    setCheckDay("");
    try {
      const result = await drafts.creations.submit("/api/schedule/timebox", { task_id: taskId, date, start, end });
      await reload();
      if (sequence.current !== attempt) return;
      toast(t(result.reused ? "todaySlotReuse" : "todaySlotAdded", { start: result.start, end: result.end }));
      return result;
    } catch (error) {
      if (sequence.current !== attempt) return;
      const message = error instanceof ApiError ? error.message : "";
      if (error instanceof ApiError && error.status === 409 && message.includes("(unchecked)")) {
        setReview({ ...slot, step: "check" });
        return;
      }
      if (error instanceof CreationError && error.key === "creationUnconfirmed") {
        setReview({ ...slot, step: "retry" });
      } else {
        toast(t(error instanceof CreationError ? error.key
          : error instanceof ApiError && error.status === 409
          ? message.includes("(occupied)") ? "todaySlotConflict"
          : message.includes("(past)") ? "todayNextTime"
          : message.includes("(capacity)") ? "todaySlotFull"
          : message === "completed tasks cannot be scheduled" ? "todaySlotCompleted" : "todaySlotNoRoom"
          : error instanceof ApiError && error.status === 403 ? "readOnly" : "actionFailed"));
      }
      await reload();
    } finally {
      if (sequence.current === attempt) {
        busy.current = false;
        setPending(false);
      }
    }
  }
  const checked = () => setReview(current => current && current === review ? { ...current, step: "confirm" } : current);
  return { place, pending, checkDay, setCheckDay, review, checked, disabled: pending || offline };
}
