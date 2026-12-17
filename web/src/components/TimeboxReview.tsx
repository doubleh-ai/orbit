import { useApp } from "../ctx";
import type { useTimebox } from "../timebox";
import { CalendarCheck } from "./CalendarCheck";

type Props = {
  box: ReturnType<typeof useTimebox>;
  day: string;
  disabled?: boolean;
  onPlaced: (date: string, id: number) => void;
};

export function TimeboxReview({ box, day, disabled, onPlaced }: Props) {
  const { t, b, state } = useApp();
  const review = box.review;
  const task = state.tasks.find(item => item.id === review?.taskId);
  if (!review || review.date !== day || !task || task.status === "done") return null;
  const { taskId, date, start, end, step } = review;
  const locked = disabled || box.disabled;
  if (step === "check") {
    return <div className="stack">
      <CalendarCheck key={[taskId, date, start, end].join("/")} day={day} disabled={locked} onChecked={box.checked} />
      <button type="button" className="btn ghost sm" onClick={() => box.setCheckDay("")}>{t("cancel")}</button>
    </div>;
  }
  return <div className="calendar-check timebox-review">
    <span role="status">
      {t(step === "retry" ? "timeboxUnknown" : "checkedTimebox")}<br />
      <strong>{b(task.title)}</strong> · <span className="tnum">{date}{start && ` · ${start}–${end}`}</span>
    </span>
    <button type="button" className="btn ghost sm" onClick={() => box.setCheckDay("")}>{t("cancel")}</button>
    <button type="button" className="btn sm" disabled={locked} onClick={async () => {
      const result = await box.place(taskId, date, start, end);
      if (result) onPlaced(result.date, result.id);
    }}>{t(step === "retry" ? "viewRetry" : start ? "confirmTimebox" : "slotFree")}</button>
  </div>;
}
