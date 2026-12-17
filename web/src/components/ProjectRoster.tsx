import { useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import type { Project } from "../types";

// Keep the version from the first click even if background sync replaces the list.
export function ProjectRoster({ project, busy, setBusy }: {
  project: Project; busy: boolean; setBusy: (next: boolean) => void;
}) {
  const { t, reload, toast, offline } = useApp();
  const [review, setReview] = useState<{ id: string; version?: string }>();
  const [error, setError] = useState("");
  const trip = project.domain === "trip";
  const rows = [...project.members, ...(trip ? project.companions ?? [] : [])];
  const stale = review && review.version !== project.members_version;

  async function remove(username: string, name: string, guest: boolean) {
    if (busy || offline || !review || stale || review.id !== username) return;
    const base = guest ? `/api/trips/${project.id}/companions` : `/api/projects/${project.id}/members`;
    const query = review.version ? "?members_version=" + encodeURIComponent(review.version) : "";
    setBusy(true);
    setError("");
    try {
      await api(base + "/" + encodeURIComponent(username) + query, "DELETE");
      setReview(undefined);
      toast(t("accessRemoved", { name }), { dismissOnAction: true });
    } catch (err) {
      if (err instanceof ApiError && [403, 404, 409].includes(err.status)) {
        setReview(undefined);
        setError(t("memberRosterChanged"));
      } else setError(t("actionFailed"));
    } finally {
      await reload();
      setBusy(false);
    }
  }

  return <div className="access-roster">
    <strong className="small">{t("projectMemberList", { n: rows.length })}</strong>
    {(stale || error) && <p className="notice warn" role="alert">{error || t("memberRosterChanged")}</p>}
    {rows.map(m => {
      const guest = "is_external" in m && !!m.is_external;
      const name = guest ? m.display_name : "@" + m.username;
      const active = review?.id === m.username && !stale;
      return <div className="access-person" key={m.username}>
        <div className="access-person-row">
          <span><b>{m.display_name}</b>{!guest && <small>{name}</small>}</span>
          <small>{t(guest ? "connBadgeExternal" : `role_${m.role}`)}</small>
          {m.role !== "owner" && !active &&
            <button type="button" className="btn ghost sm" aria-label={t("accessRemoveWho", { name })}
              disabled={busy || offline} onClick={() => { setError(""); setReview({ id: m.username, version: project.members_version }); }}>
              {t("accessRemove")}
            </button>}
        </div>
        {active && <div className="access-review">
          <p className="small">{t(guest ? "accessRemoveName" : trip ? "accessRemoveTrip" : "accessRemoveWork")}</p>
          <div className="row-gap wrap end">
            <button type="button" className="btn sm" disabled={busy} onClick={() => { setReview(undefined); setError(""); }}>{t("cancel")}</button>
            <button type="button" className="btn sm danger" disabled={busy || offline}
              onClick={() => void remove(m.username, name, guest)}>{t("accessRemoveConfirm")}</button>
          </div>
        </div>}
      </div>;
    })}
  </div>;
}
