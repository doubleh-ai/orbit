import { useState } from "react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { Modal, Select } from "../ui";
import type { UnifiedPerson } from "./ConnectionsView";

type Destination = "ledger" | "trips";

export function ContactAccess({ person, destination, close }: {
  person?: UnifiedPerson; destination: Destination; close: () => void;
}) {
  const { state, t, b, go, reload, toast } = useApp();
  const [dest, setDest] = useState(destination);
  const [id, setId] = useState("");
  const [role, setRole] = useState("viewer");
  const [name, setName] = useState(person?.rawName ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const friend = person?.kind === "friend" ? person.friend : null;
  const toTrip = dest === "trips";
  const trips = state.projects.filter(p => p.domain === "trip" && p.role === "owner");
  const books = (state.ledgers ?? []).filter(book => book.is_owner);
  const trip = toTrip && trips.find(p => String(p.id) === id) || undefined;
  const book = !toTrip && books.find(p => String(p.id) === id) || undefined;
  const linked = book?.project_id && friend ? trips.find(p => p.id === book.project_id) : undefined;
  const already = friend && (trip?.members.some(m => m.username === friend.username)
    || book?.participants.some(m => !m.historical && m.user_id === friend.user_id));
  const norm = (s: string) => s.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
  const duplicate = !friend && book?.participants.some(m =>
    norm(m.display_name) === norm(name) || norm(m.member_key) === norm(name));
  const choice = t(toTrip ? "connTargetTrip" : "connTargetBook");
  const targets = toTrip
    ? trips.map(p => ({ value: String(p.id), label: [b(p.name), b(p.destination), p.start_date, "#" + p.id].filter(Boolean).join(" · ") }))
    : books.map(p => ({ value: String(p.id), label: [b(p.name), p.base_currency, "#" + p.id].join(" · ") }));

  function openTarget(share = false) {
    try {
      if (toTrip) {
        sessionStorage.setItem("orbit.focus_trip_id", id);
        if (share) sessionStorage.setItem("orbit.open_trip_share", state.user.id + ":" + id);
      } else sessionStorage.setItem("orbit.focus_ledger_id", id);
    } catch { /* Navigation remains available without storage. */ }
    close();
    go(dest);
  }

  async function confirm() {
    if (!person || busy || (!book && !trip)) return;
    if (already) return openTarget();
    if (trip && !friend) return openTarget(true);
    if (linked) {
      setDest("trips");
      setId(String(linked.id));
      setRole("viewer");
      setError("");
      return;
    }
    setBusy(true);
    try {
      const members_version = trip?.members_version ?? book?.members_version;
      const member = friend ? { username: friend.username, friendship_id: friend.friendship_id, role, members_version }
        : { display_name: name.trim(), role: "viewer", require_new: true, members_version };
      if (trip && friend) {
        await api(`/api/projects/${trip.id}/members`, "POST", member);
        toast(t("connAddedToTripToast", { user: friend.username, trip: b(trip.name) }), { dismissOnAction: true });
      } else if (book && !(friend && book.project_id)) {
        await api(`/api/ledgers/${book.id}/participants`, "POST", member);
        toast(t("connAddedToLedgerToast", { name: friend ? person.rawName : name.trim(), ledger: b(book.name) }), { dismissOnAction: true });
      } else return;
      await reload();
      openTarget();
    } catch (err) {
      if (err instanceof ApiError && [403, 404, 409].includes(err.status)) {
        setRole("viewer");
        setId("");
        setError(t(err.message === "traveler key conflict" ? "tripTrackConflict"
          : err.message === "ledger participants changed" || err.message === "project members changed"
          ? "memberRosterChanged" : !friend && book && err.status === 409 ? "connReviewDuplicate" : "connReviewMissing"));
        await reload();
      } else setError(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  const ready = Boolean((trip || book) && person && (friend
    ? already || !book?.project_id || linked
    : trip || (name.trim() && name.length <= 60 && !duplicate)));
  return (
    <Modal title={t(toTrip ? "connActAddToTrip" : "connActAddToLedger")} closeLabel={t("close")} onClose={() => !busy && close()}>
      <div className="stack conn-review">
        <strong>{person?.displayName} {person?.handle}</strong>
        {!person || (id && !trip && !book) ? <p role="alert">{t("connReviewMissing")}</p>
        : !targets.length ? <p>{t(toTrip ? "connNoEditableTrip" : "connNoEditableLedger")}</p> : null}
        {targets.length > 0 && <label className="field">
          <span>{choice}</span>
          <Select ariaLabel={choice} wrapLabels value={id} options={[{ value: "", label: choice }, ...targets]}
            disabled={busy} onChange={value => { setId(value); setRole("viewer"); setError(""); }} />
        </label>}
        {(book || trip) && person && (already ? <p>{t("connReviewIncluded")}</p>
          : !friend && trip ? <p>{t("connReviewShare")}</p>
          : !friend ? <>
            <label className="field">
              <span>{t("connReviewName")}</span>
              <input maxLength={60} disabled={busy} value={name} onChange={e => { setName(e.target.value); setError(""); }} />
            </label>
            <p className="small muted">{t("connReviewVirtual")}</p>
            {duplicate && <p role="alert">{t("connReviewDuplicate")}</p>}
          </> : book?.project_id ? <p>{t("connReviewTripBook")}</p> : <>
            <label className="field">
              <span>{t("connReviewRole")}</span>
              <Select ariaLabel={t("connReviewRole")} value={role} disabled={busy}
                onChange={setRole} options={["viewer", "editor"].map(value =>
                  ({ value, label: t(value === "viewer" ? "role_viewer" : "role_editor") }))} />
            </label>
            <p className="small muted">{t(toTrip ? "connReviewTrip" : "connReviewLedger")} {role === "editor" && t("connReviewEdit")}</p>
          </>)}
        {error && <p role="alert">{error}</p>}
        <div className="row-gap end">
          <button className="btn" type="button" disabled={busy} onClick={close}>{t("cancel")}</button>
          {targets.length > 0 && <button className="btn primary" type="button" disabled={busy || !ready} onClick={() => void confirm()}>
            {t(already ? "connReviewShow" : linked ? "connReviewTripAccess" : friend ? "connReviewAdd"
              : toTrip ? "connOpenTripShare" : "connReviewRegister")}
          </button>}
        </div>
      </div>
    </Modal>
  );
}
