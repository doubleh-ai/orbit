import { useRef, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { currentOfflineEpoch } from "../offlineVault";

/** Delete exactly the version shown, with the same undo path in trips and ledgers. */
export function useExpenseDeletion() {
  const { state, t, reload, toast, offline } = useApp();
  const [removing, setRemoving] = useState(false);
  const lock = useRef(false);
  async function removeExpense(path: string, version?: string, linkedError?: string) {
    if (offline || lock.current) return;
    const epoch = currentOfflineEpoch();
    lock.current = true;
    setRemoving(true);
    try {
      if (!version) {
        toast(t("expenseDeleteChanged"));
        return;
      }
      const result = await api<{ trash_id: number }>(path + "?version=" + encodeURIComponent(version), "DELETE");
      if (epoch === currentOfflineEpoch()) {
        const days = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
        toast(t("trashMovedToast", { n: days }), { undoTrashId: result.trash_id });
      }
    } catch (error) {
      if (epoch !== currentOfflineEpoch()) return;
      const status = error instanceof ApiError ? error.status : 0;
      const key = status === 404 || status === 409 ? "expenseDeleteChanged"
        : status === 403 ? "readOnly"
        : status === 422 && linkedError ? linkedError : "expenseDeleteUnknown";
      toast(t(key));
    } finally {
      if (epoch === currentOfflineEpoch()) await reload().catch(() => {});
      lock.current = false;
      setRemoving(false);
    }
  }
  return { removing: removing || offline, removeExpense };
}
