import { useRef, useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { foldedName } from "../ledgerPeople";
import type { Project, TripTraveler } from "../types";
import { Modal, Select } from "../ui";

export function AddTraveler({ trip, close, added }: {
  trip: Project; close: () => void; added: (key: string) => void;
}) {
  const { state, b, t, toast, reload, offline } = useApp();
  const [name, setName] = useState("");
  const [friendId, setFriendId] = useState<number>();
  const [role, setRole] = useState("viewer");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const members = [...trip.members, ...(trip.companions ?? [])];
  const friends = trip.role === "owner" ? (state.connections?.friends ?? []).filter(
    f => !trip.members.some(m => m.username === f.username)) : [];
  const contacts = state.connections?.external_contacts ?? [];
  const friend = friends.find(f => f.friendship_id === friendId);
  const value = foldedName(name);
  const clashes = (person: string) => foldedName(person) === value;
  const duplicate = members.some(m => clashes(m.display_name) || clashes(m.username)) ||
    state.ledgers?.find(l => l.project_id === trip.id)?.participants.some(
      p => clashes(p.display_name) || clashes(p.member_key));
  const problem = !value ? "" : value.startsWith("@") ? t("tripTrackNamePrivate")
    : duplicate ? t("connCompanionConflict") : "";

  function enterName(next: string) {
    setFriendId(undefined);
    setName(next);
    setError("");
    setRole("viewer");
  }

  async function save() {
    if (busy || offline || (friendId !== undefined ? !friend || error : !value || problem || name.length > 48)) return;
    setBusy(true);
    setError("");
    try {
      const version = trip.members_version;
      let key: string;
      if (friend) {
        await api(`/api/projects/${trip.id}/members`, "POST", {
          username: friend.username, friendship_id: friend.friendship_id, role, members_version: version,
        });
        key = friend.username;
      } else {
        const res = await api<{ companion: TripTraveler }>(`/api/trips/${trip.id}/companions`, "POST", {
          display_name: name.trim(), require_new: true, members_version: version,
        });
        key = res.companion.username;
      }
      await reload();
      added(key);
      toast(friend ? t("connAddedToTripToast", { user: key, trip: b(trip.name) })
        : t("tripCompanionAddedToast", { name: name.trim() }));
    } catch (err) {
      if (err instanceof ApiError && [403, 404, 409].includes(err.status)) {
        setError(t(err.message === "traveler key conflict" ? "tripTrackConflict"
          : !friend && err.status === 409 && err.message !== "project members changed"
          ? "connCompanionConflict" : "memberRosterChanged"));
        setRole("viewer");
        await reload();
      } else toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  return <Modal title={t("tripCompanionModalTitle")} closeLabel={t("close")} onClose={() => !busy && close()}>
    <div className="stack conn-review trip-track-add">
      {friendId !== undefined ? <div className="stack trip-track-review">
        <strong>{b(trip.name)}</strong>
        {friend && <>
          <strong>{friend.display_name} @{friend.username}</strong>
          <label className="field">
            <span>{t("connReviewRole")}</span>
            <Select ariaLabel={t("connReviewRole")} value={role} disabled={busy || !!error}
              options={["viewer", "editor"].map(v => ({ value: v, label: t(`role_${v}`) }))}
              onChange={setRole} />
          </label>
          <p className="muted small">{t("connReviewTrip")} {role === "editor" && t("connReviewEdit")}</p>
        </>}
        {(!friend || error) && <p role="alert">{error || t("memberRosterChanged")}</p>}
        <div className="row-gap end">
          <button type="button" className="btn" disabled={busy} onClick={() => enterName("")}>{t("cancel")}</button>
          <button type="button" className="btn primary" disabled={busy || offline || !friend || !!error}
            onClick={() => void save()}>{t("tripTrackInvite")}</button>
        </div>
      </div> : <form className="stack" onSubmit={e => { e.preventDefault(); void save(); }}>
        <strong>{b(trip.name)}</strong>
        <label className="field">
          <span>{t("tripCompanionNameLabel")}</span>
          <input value={name} ref={input} disabled={busy} required autoComplete="off"
            onChange={e => enterName(e.target.value)} placeholder={t("tripCompanionNamePh")}
            aria-label={t("tripCompanionNameLabel")} maxLength={48} />
        </label>
        <p className="muted small">{t("tripCompanionModalHint")}</p>
        {(problem || error) && <p role="alert">{problem || error}</p>}
        <button className="btn primary" type="submit" disabled={busy || offline || !value || !!problem || name.length > 48}>
          {t("tripTrackNameOnly")}
        </button>
      </form>}
      {(friends.length > 0 || contacts.length > 0) && <div className="conn-quick-picker">
        {friends.length > 0 && <>
          <span className="conn-quick-picker-lbl">{t("tripCompanionQuickFriends")}</span>
          <div className="conn-quick-chips">
            {friends.map(f => <button type="button" key={f.friendship_id} className="conn-quick-chip"
              aria-pressed={f.friendship_id === friendId} disabled={busy}
              onClick={() => { setError(""); setFriendId(f.friendship_id); setRole("viewer"); }}>
              <span>{f.alias || f.display_name}</span><small>@{f.username}</small>
            </button>)}
          </div>
        </>}
        {contacts.length > 0 && <>
          <span className="conn-quick-picker-lbl">{t("tripCompanionQuickExternal")}</span>
          <div className="conn-quick-chips">
            {contacts.map(c => <button type="button" key={c.id} className="conn-quick-chip is-external"
              disabled={busy} onClick={() => { enterName(c.display_name); input.current?.focus(); }}>
              <span>{c.display_name}</span>{c.handle && <small>{c.handle}</small>}
            </button>)}
          </div>
        </>}
      </div>}
    </div>
  </Modal>;
}
