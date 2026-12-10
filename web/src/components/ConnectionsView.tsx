import { CabinSectionNav } from "./CabinSectionNav";
import { useMemo, useState } from "react";
import {
  Calendar,
  Copy,
  Globe,
  HeartHandshake,
  Link2,
  MessageCircle,
  Pencil,
  Plane,
  RefreshCw,
  Search,
  Sparkles,
  Ticket,
  Trash2,
  UserCheck,
  UserPlus,
  UserX,
  Users,
  Wallet,
} from "lucide-react";
import { ApiError, api } from "../api";
import { useAgentPage, useApp } from "../ctx";
import { tzCity } from "../time";
import type {
  ConnectionCircle,
  ExternalContact,
  PlatformFriend,
  TripCoopSettings,
  TzSnap,
} from "../types";
import { Empty, Modal, Seg, Select, Switch, TzDot, useCountUp } from "../ui";
import { readUiCache, useUiState } from "../uiCache";
import { Monogram } from "./MascotAvatar";
import { TrashButton } from "./TrashModal";
import "../styles/connections.css";

const CIRCLES: ConnectionCircle[] = ["inner", "friend", "travel", "work", "external"];

type UnifiedPerson =
  | {
      uidKey: string;
      kind: "friend";
      displayName: string;
      rawName: string;
      handle: string;
      circle: ConnectionCircle;
      roleTitle: string;
      timezone: TzSnap;
      contactHint: string;
      importantDate: string;
      preferences: string;
      notes: string;
      friend: PlatformFriend;
    }
  | {
      uidKey: string;
      kind: "external";
      displayName: string;
      rawName: string;
      handle: string;
      circle: ConnectionCircle;
      roleTitle: string;
      timezone: TzSnap;
      contactHint: string;
      importantDate: string;
      preferences: string;
      notes: string;
      contact: ExternalContact;
    };

function tzDotFill(state: TzSnap["state"]): string {
  if (state === "work") return "#29a36a";
  if (state === "evening") return "#d99026";
  return "#6e7791";
}

function initialsOf(name: string): string {
  const clean = (name || "?").trim();
  if (!clean) return "?";
  if (/[\u3400-\u9fff]/.test(clean)) {
    return Array.from(clean)[0];
  }
  const parts = clean.split(/\s+/);
  if (parts.length >= 2 && /^[A-Za-z]/.test(clean)) {
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }
  return Array.from(clean).slice(0, 2).join("").toUpperCase();
}

export function ConnectionsView() {
  const { state, locale, t, b, reload, go, setSecondary, toast } = useApp();
  const uid = state.user.id;
  const retentionDays = state.trash_summary?.retention_days ?? state.user.trash_retention_days ?? 30;
  const conn = state.connections ?? {
    friends: [],
    external_contacts: [],
    incoming_requests: [],
    outgoing_requests: [],
    friend_link: { enabled: true, token: "", path: "" },
    can_issue_signup_invite: false,
  };

  const [viewMode, setViewMode] = useUiState<"directory" | "orbit">(uid, "connections.view", "directory");
  const [kindFilter, setKindFilter] = useUiState<"all" | "friends" | "external">(uid, "connections.kind", "all");
  useAgentPage({ tab: viewMode, scope: kindFilter });
  const [circleFilter, setCircleFilter] = useUiState<"all" | ConnectionCircle>(uid, "connections.circle", "all");
  const [query, setQuery] = useState("");
  const [selectedOrbitKey, setSelectedOrbitKey] = useState<string>("");

  // Add Platform Friend modal
  const [addFriendOpen, setAddFriendOpen] = useState(false);
  const [reqUsername, setReqUsername] = useState("");
  const [reqCircle, setReqCircle] = useState<ConnectionCircle>("friend");
  const [reqNote, setReqNote] = useState("");
  const [notFoundUser, setNotFoundUser] = useState("");
  const [busyReq, setBusyReq] = useState(false);

  // Add / Edit External Contact OR Edit Friend Meta modal
  const [contactModal, setContactModal] = useState<
    | { mode: "create"; seedHandle?: string }
    | { mode: "edit_external"; contact: ExternalContact }
    | { mode: "edit_friend"; friend: PlatformFriend }
    | null
  >(null);
  const [formName, setFormName] = useState("");
  const [formHandle, setFormHandle] = useState("");
  const [formCircle, setFormCircle] = useState<ConnectionCircle>("friend");
  const [formRole, setFormRole] = useState("");
  const [formTz, setFormTz] = useState(state.user.home_timezone || "Asia/Shanghai");
  const [formHint, setFormHint] = useState("");
  const [formDate, setFormDate] = useState("");
  const [formPref, setFormPref] = useState("");
  const [formNotes, setFormNotes] = useState("");
  const [busySave, setBusySave] = useState(false);

  // Bind existing @username modal for an external contact
  const [bindModalContact, setBindModalContact] = useState<ExternalContact | null>(null);
  const [bindUsername, setBindUsername] = useState("");
  const [busyBind, setBusyBind] = useState(false);

  const people = useMemo<UnifiedPerson[]>(() => {
    const out: UnifiedPerson[] = [];
    for (const f of conn.friends) {
      out.push({
        uidKey: `f-${f.friendship_id}`,
        kind: "friend",
        displayName: f.alias ? `${f.alias} (${f.display_name})` : f.display_name,
        rawName: f.alias || f.display_name,
        handle: `@${f.username}`,
        circle: f.circle || "friend",
        roleTitle: f.role_title || "",
        timezone: f.timezone,
        contactHint: f.contact_hint || "",
        importantDate: f.important_date || "",
        preferences: f.preferences || "",
        notes: f.notes || "",
        friend: f,
      });
    }
    for (const c of conn.external_contacts) {
      out.push({
        uidKey: `c-${c.id}`,
        kind: "external",
        displayName: c.display_name,
        rawName: c.display_name,
        handle: c.handle || "",
        circle: c.circle || "friend",
        roleTitle: c.role_title || "",
        timezone: c.timezone,
        contactHint: c.contact_hint || "",
        importantDate: c.important_date || "",
        preferences: c.preferences || "",
        notes: c.notes || "",
        contact: c,
      });
    }
    return out;
  }, [conn.friends, conn.external_contacts]);

  const filtered = useMemo(() => {
    const kw = query.trim().toLowerCase();
    return people.filter((p) => {
      if (kindFilter === "friends" && p.kind !== "friend") return false;
      if (kindFilter === "external" && p.kind !== "external") return false;
      if (circleFilter !== "all" && p.circle !== circleFilter) return false;
      if (!kw) return true;
      const city = tzCity(p.timezone, locale);
      return [p.displayName, p.handle, p.roleTitle, city, p.timezone.tz, p.preferences, p.contactHint, p.notes]
        .some((s) => s.toLowerCase().includes(kw));
    });
  }, [people, kindFilter, circleFilter, query, locale]);

  const totalCountShown = Math.round(useCountUp(people.length));
  const friendsCountShown = Math.round(useCountUp(conn.friends.length));
  const externalCountShown = Math.round(useCountUp(conn.external_contacts.length));
  const pendingReqCount = conn.incoming_requests.length + conn.outgoing_requests.length;

  const tzOptions = useMemo(() => {
    const base = state.timezones.catalog.map((c) => ({
      value: c.tz,
      label: `${tzCity(c, locale)} · ${c.tz} (${c.offset})`,
    }));
    if (!base.some((o) => o.value === formTz) && formTz) {
      base.unshift({ value: formTz, label: formTz });
    }
    return base;
  }, [state.timezones.catalog, locale, formTz]);

  const circleOptions = useMemo(
    () => CIRCLES.map((c) => ({ value: c, label: t(`connCircle_${c}`) })),
    [t],
  );

  const fullFriendUrl = conn.friend_link.path
    ? `${window.location.origin}${conn.friend_link.path}`
    : `${window.location.origin}/`;

  function openCreateExternal(seedHandle = "") {
    const cleanSeed = seedHandle.replace(/^@/, "").trim();
    setFormName(cleanSeed ? cleanSeed : "");
    setFormHandle(cleanSeed ? `@${cleanSeed}` : "");
    setFormCircle("friend");
    setFormRole("");
    setFormTz(state.user.home_timezone || "Asia/Shanghai");
    setFormHint("");
    setFormDate("");
    setFormPref("");
    setFormNotes("");
    setContactModal({ mode: "create", seedHandle: cleanSeed });
  }

  function openEditExternal(c: ExternalContact) {
    setFormName(c.display_name);
    setFormHandle(c.handle);
    setFormCircle(c.circle);
    setFormRole(c.role_title);
    setFormTz(c.timezone.tz);
    setFormHint(c.contact_hint);
    setFormDate(c.important_date);
    setFormPref(c.preferences);
    setFormNotes(c.notes);
    setContactModal({ mode: "edit_external", contact: c });
  }

  function openEditFriend(f: PlatformFriend) {
    setFormName(f.alias);
    setFormHandle(`@${f.username}`);
    setFormCircle(f.circle);
    setFormRole(f.role_title);
    setFormTz(f.timezone.tz);
    setFormHint(f.contact_hint);
    setFormDate(f.important_date);
    setFormPref(f.preferences);
    setFormNotes(f.notes);
    setContactModal({ mode: "edit_friend", friend: f });
  }

  async function copyText(url: string, msg: string) {
    try {
      await navigator.clipboard.writeText(url);
      toast(msg);
    } catch {
      toast(url);
    }
  }

  async function handleToggleFriendLink(enabled: boolean) {
    try {
      await api("/api/connections/friend-link", "PATCH", { enabled });
      await reload();
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function handleRotateFriendLink() {
    try {
      await api("/api/connections/friend-link", "PATCH", { rotate_token: true });
      await reload();
      toast(t("connLinkRotatedToast"));
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function handleCopyInviteBundle(bindToken = "", labelName = "") {
    try {
      const res = await api<{ invite_code: string; share_path: string }>(
        "/api/connections/friend-link/invite-bundle",
        "POST",
        { bind_token: bindToken, label: labelName ? `Invite ${labelName}` : "Connections invite" },
      );
      const url = `${window.location.origin}${res.share_path}`;
      await copyText(url, t("connLinkBundleCopied", { code: res.invite_code }));
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function handleSendFriendReq(e: React.FormEvent) {
    e.preventDefault();
    const clean = reqUsername.trim().replace(/^@/, "").trim();
    if (!clean) return;
    setBusyReq(true);
    setNotFoundUser("");
    try {
      const res = await api<{ status: string }>("/api/connections/requests", "POST", {
        username: clean,
        circle: reqCircle,
        note: reqNote.trim(),
      });
      await reload();
      setAddFriendOpen(false);
      setReqUsername("");
      setReqNote("");
      if (res.status === "accepted") toast(t("connReqAutoAcceptedToast", { user: clean }));
      else if (res.status === "already_friends") toast(t("connReqAlreadyFriends", { user: clean }));
      else if (res.status === "already_pending") toast(t("connReqAlreadyPending", { user: clean }));
      else toast(t("connReqSentToast", { user: clean }));
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setNotFoundUser(clean);
      } else {
        toast(t("actionFailed"));
      }
    } finally {
      setBusyReq(false);
    }
  }

  async function handleSaveNotFoundAsExternal() {
    if (!notFoundUser) return;
    setBusyReq(true);
    try {
      const created = await api<ExternalContact>("/api/connections/contacts", "POST", {
        display_name: notFoundUser,
        handle: `@${notFoundUser}`,
        circle: reqCircle,
        timezone: state.user.home_timezone || "Asia/Shanghai",
        notes: reqNote.trim(),
      });
      await reload();
      setAddFriendOpen(false);
      setReqUsername("");
      setReqNote("");
      const savedHandle = notFoundUser;
      setNotFoundUser("");
      if (conn.can_issue_signup_invite) {
        await handleCopyInviteBundle(created.bind_token, savedHandle);
      } else {
        const link = `${window.location.origin}${conn.friend_link.path}&bind=${encodeURIComponent(created.bind_token)}`;
        await copyText(link, t("connBindLinkCopiedToast", { name: savedHandle }));
      }
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusyReq(false);
    }
  }

  async function handleDecideRequest(reqId: number, action: "accept" | "decline") {
    try {
      await api(`/api/connections/requests/${reqId}/decide`, "POST", { action });
      await reload();
      toast(action === "accept" ? t("connAcceptedToast") : t("connDeclinedToast"));
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function handleSaveContactModal(e: React.FormEvent) {
    e.preventDefault();
    if (!contactModal) return;
    setBusySave(true);
    try {
      if (contactModal.mode === "create") {
        if (!formName.trim()) return;
        await api("/api/connections/contacts", "POST", {
          display_name: formName.trim(),
          handle: formHandle.trim(),
          circle: formCircle,
          role_title: formRole.trim(),
          timezone: formTz,
          contact_hint: formHint.trim(),
          important_date: formDate.trim(),
          preferences: formPref.trim(),
          notes: formNotes.trim(),
        });
      } else if (contactModal.mode === "edit_external") {
        await api(`/api/connections/contacts/${contactModal.contact.id}`, "PATCH", {
          display_name: formName.trim(),
          handle: formHandle.trim(),
          circle: formCircle,
          role_title: formRole.trim(),
          timezone: formTz,
          contact_hint: formHint.trim(),
          important_date: formDate.trim(),
          preferences: formPref.trim(),
          notes: formNotes.trim(),
        });
      } else {
        await api(`/api/connections/friends/${contactModal.friend.user_id}/meta`, "PATCH", {
          alias: formName.trim(),
          circle: formCircle,
          role_title: formRole.trim(),
          contact_hint: formHint.trim(),
          important_date: formDate.trim(),
          preferences: formPref.trim(),
          notes: formNotes.trim(),
        });
      }
      await reload();
      setContactModal(null);
      toast(t("connContactSavedToast"));
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusySave(false);
    }
  }

  async function handleDeleteExternal(c: ExternalContact) {
    try {
      const res = await api<{ ok: boolean; trash_id?: number }>(`/api/connections/contacts/${c.id}`, "DELETE");
      await reload();
      toast(t("trashMovedToast", { n: retentionDays }), { undoTrashId: res.trash_id });
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function handleRemoveFriend(f: PlatformFriend) {
    try {
      await api(`/api/connections/friends/${f.friendship_id}`, "DELETE");
      await reload();
      toast(t("connFriendRemovedToast"));
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function handleBindExistingUser(e: React.FormEvent) {
    e.preventDefault();
    if (!bindModalContact || !bindUsername.trim()) return;
    const clean = bindUsername.trim().replace(/^@/, "").trim();
    setBusyBind(true);
    try {
      const res = await api<{ status: string; username: string }>(
        `/api/connections/contacts/${bindModalContact.id}/bind`,
        "POST",
        { username: clean },
      );
      await reload();
      setBindModalContact(null);
      setBindUsername("");
      if (res.status === "merged") toast(t("connBindMergedToast", { user: res.username }));
      else toast(t("connReqSentToast", { user: res.username }));
    } catch (err) {
      toast(err instanceof ApiError && err.status === 404 ? t("userNotFound") : t("actionFailed"));
    } finally {
      setBusyBind(false);
    }
  }

  function handleAlignTimezone(p: UnifiedPerson) {
    setSecondary(p.timezone.tz);
    toast(t("connTzAlignedToast", { city: tzCity(p.timezone, locale) }));
    go("schedule");
  }

  async function handleAddToLedger(p: UnifiedPerson) {
    const books = state.ledgers ?? [];
    const cachedId = readUiCache<number | null>(uid, "ledger.activeId", null);
    const target = books.find((bk) => bk.id === cachedId) ?? books[0];
    if (!target) {
      toast(t("connNoEditableLedger"));
      go("ledger");
      return;
    }
    try {
      await api(`/api/ledgers/${target.id}/participants`, "POST", {
        username: p.kind === "friend" ? p.friend.username : "",
        display_name: p.rawName,
        role: "editor",
      });
      await reload();
      toast(t("connAddedToLedgerToast", { name: p.rawName, ledger: b(target.name) }));
      try { sessionStorage.setItem("orbit.focus_ledger_id", String(target.id)); } catch { /* ignore */ }
      go("ledger");
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function handleAddToTrip(p: UnifiedPerson) {
    const editableTrips = state.projects.filter((pr) => pr.domain === "trip" && pr.role !== "viewer");
    const cachedPid = readUiCache<number | null>(uid, "trips.pid", null);
    const trip = editableTrips.find((pr) => pr.id === cachedPid) ?? editableTrips[0];
    if (!trip) {
      toast(t("connNoEditableTrip"));
      go("trips");
      return;
    }
    try {
      if (p.kind === "friend") {
        const already = trip.members.some((m) => m.username === p.friend.username);
        if (!already) {
          await api(`/api/projects/${trip.id}/members`, "POST", {
            username: p.friend.username,
            role: "editor",
          });
          await reload();
        }
        toast(t("connAddedToTripToast", { user: p.friend.username, trip: b(trip.name) }));
        try { sessionStorage.setItem("orbit.focus_trip_id", String(trip.id)); } catch { /* ignore */ }
        go("trips");
      } else {
        const res = await api<{ coop: TripCoopSettings }>(`/api/trips/${trip.id}/coop`, "PATCH", { enabled: true });
        const url = `${window.location.origin}${res.coop.share_path}`;
        await copyText(url, t("connExternalTripLinkCopied", { name: p.rawName, trip: b(trip.name) }));
        try { sessionStorage.setItem("orbit.focus_trip_id", String(trip.id)); } catch { /* ignore */ }
        go("trips");
      }
    } catch {
      toast(t("actionFailed"));
    }
  }

  async function handleCopyBindInvite(c: ExternalContact) {
    if (!conn.friend_link.enabled) {
      await api("/api/connections/friend-link", "PATCH", { enabled: true });
      await reload();
    }
    if (conn.can_issue_signup_invite) {
      await handleCopyInviteBundle(c.bind_token, c.display_name);
    } else {
      const basePath = conn.friend_link.path || "/?friend=";
      const url = `${window.location.origin}${basePath}&bind=${encodeURIComponent(c.bind_token)}`;
      await copyText(url, t("connBindLinkCopiedToast", { name: c.display_name }));
    }
  }

  // Compute Concentric Orbit Map node coordinates (keeping 12 o'clock sector -142..-38 deg clear for ring titles)
  const orbitNodes = useMemo(() => {
    const cx = 320;
    const cy = 232;
    const ringGroups: { r: number; singleDeg: number; reverse: boolean; list: UnifiedPerson[] }[] = [
      { r: 78, singleDeg: 28, reverse: false, list: filtered.filter((p) => p.circle === "inner" || p.circle === "friend") },
      { r: 136, singleDeg: 152, reverse: true, list: filtered.filter((p) => p.circle === "travel" || p.circle === "work") },
      { r: 192, singleDeg: -22, reverse: false, list: filtered.filter((p) => p.circle === "external") },
    ];
    const placed: { person: UnifiedPerson; x: number; y: number; r: number }[] = [];
    for (const grp of ringGroups) {
      const n = grp.list.length;
      grp.list.forEach((person, idx) => {
        let angleDeg: number;
        if (n === 1) {
          angleDeg = grp.singleDeg;
        } else {
          const arcStart = -26;
          const arcSpan = 232; // spans -26 deg (2 o'clock) clockwise through 90 deg (6 o'clock) to +206 deg (10 o'clock)
          const slot = grp.reverse ? (n - 1 - idx) : idx;
          angleDeg = arcStart + (arcSpan / (n - 1)) * slot;
        }
        const angleRad = (angleDeg * Math.PI) / 180;
        const x = Math.round(cx + grp.r * Math.cos(angleRad) * 1.16);
        const y = Math.round(cy + grp.r * Math.sin(angleRad) * 0.92);
        placed.push({ person, x, y, r: grp.r });
      });
    }
    return placed;
  }, [filtered]);

  const activeOrbitNode = useMemo(() => {
    if (!orbitNodes.length) return null;
    return orbitNodes.find((n) => n.person.uidKey === selectedOrbitKey) ?? orbitNodes[0];
  }, [orbitNodes, selectedOrbitKey]);

  function renderPersonCard(p: UnifiedPerson) {
    const city = tzCity(p.timezone, locale);
    return (
      <article
        key={p.uidKey}
        className="card conn-person-card"
        data-kind={p.kind}
        data-contact-id={p.kind === "external" ? String(p.contact.id) : undefined}
      >
        <div className="conn-person-hd">
          <div className="conn-avatar-ring" data-kind={p.kind} data-circle={p.circle}>
            <Monogram name={p.rawName} size={38} />
          </div>
          <div className="conn-person-title">
            <div className="conn-name-row">
              <strong>{p.displayName}</strong>
              {p.handle && <span className="conn-handle">{p.handle}</span>}
            </div>
            <div className="conn-badges-row">
              <span className="conn-kind-pill" data-kind={p.kind}>
                {p.kind === "friend" ? <UserCheck size={11} strokeWidth={2} /> : <Users size={11} strokeWidth={2} />}
                <span>{p.kind === "friend" ? t("connBadgePlatform") : t("connBadgeExternal")}</span>
              </span>
              <span className="conn-circle-pill">{t(`connCircle_${p.circle}`)}</span>
            </div>
          </div>
        </div>

        <div className="conn-tz-bar">
          <span className="conn-tz-left">
            <TzDot state={p.timezone.state} />
            <strong>{city}</strong>
            <span className="tnum">{p.timezone.local_time}</span>
            <small className="muted tnum">{p.timezone.offset}</small>
          </span>
          {p.roleTitle && <span className="conn-role-text" title={p.roleTitle}>{p.roleTitle}</span>}
        </div>

        {(p.preferences || p.contactHint || p.importantDate || p.notes) && (
          <div className="conn-details-list">
            {p.preferences && (
              <div className="conn-detail-row">
                <Sparkles size={13} strokeWidth={1.75} />
                <span>{p.preferences}</span>
              </div>
            )}
            {p.contactHint && (
              <div className="conn-detail-row">
                <MessageCircle size={13} strokeWidth={1.75} />
                <span>{p.contactHint}</span>
              </div>
            )}
            {p.importantDate && (
              <div className="conn-detail-row">
                <Calendar size={13} strokeWidth={1.75} />
                <span className="tnum">{p.importantDate}</span>
              </div>
            )}
            {p.notes && (
              <div className="conn-detail-row">
                <HeartHandshake size={13} strokeWidth={1.75} />
                <span>{p.notes}</span>
              </div>
            )}
          </div>
        )}

        <div className="conn-card-acts">
          <div className="conn-primary-acts">
            <button type="button" className="btn sm" onClick={() => void handleAddToTrip(p)}>
              <Plane size={13} strokeWidth={1.75} />
              <span>{t("connActAddToTrip")}</span>
            </button>
            <button type="button" className="btn sm" onClick={() => void handleAddToLedger(p)}>
              <Wallet size={13} strokeWidth={1.75} />
              <span>{t("connActAddToLedger")}</span>
            </button>
            <button type="button" className="btn sm ghost" onClick={() => handleAlignTimezone(p)}>
              <Globe size={13} strokeWidth={1.75} />
              <span>{t("connActAlignTz")}</span>
            </button>
            {p.kind === "external" && (
              <>
                <button type="button" className="btn sm ghost" onClick={() => void handleCopyBindInvite(p.contact)}>
                  <Link2 size={13} strokeWidth={1.75} />
                  <span>{t("connActInviteBind")}</span>
                </button>
                <button
                  type="button"
                  className="btn sm ghost"
                  onClick={() => {
                    setBindModalContact(p.contact);
                    setBindUsername(p.contact.handle.replace(/^@/, ""));
                  }}
                >
                  <UserCheck size={13} strokeWidth={1.75} />
                  <span>{t("connActBindExisting")}</span>
                </button>
              </>
            )}
          </div>
          <div className="conn-sec-acts">
            <button
              type="button"
              className="icon-btn sm"
              aria-label={t("connActEditMeta")}
              title={t("connActEditMeta")}
              onClick={() => (p.kind === "friend" ? openEditFriend(p.friend) : openEditExternal(p.contact))}
            >
              <Pencil size={14} strokeWidth={1.75} />
            </button>
            {p.kind === "external" ? (
              <button
                type="button"
                className="icon-btn sm"
                aria-label={t("delete")}
                title={t("delete")}
                onClick={() => void handleDeleteExternal(p.contact)}
              >
                <Trash2 size={14} strokeWidth={1.75} />
              </button>
            ) : (
              <button
                type="button"
                className="icon-btn sm"
                aria-label={t("connActRemoveFriend")}
                title={t("connActRemoveFriend")}
                onClick={() => void handleRemoveFriend(p.friend)}
              >
                <UserX size={14} strokeWidth={1.75} />
              </button>
            )}
          </div>
        </div>
      </article>
    );
  }

  return (
    <div className="conn-cabin">
      <section className="conn-mast">
        <div className="conn-mast-copy">
          <p>{t("connSubtitle")}</p>
        </div>
        <div className="conn-mast-acts">
          <button
            type="button"
            className="btn sm"
            onClick={() => {
              setNotFoundUser("");
              setAddFriendOpen(true);
            }}
          >
            <UserPlus size={14} strokeWidth={1.75} />
            <span>{t("connAddFriendBtn")}</span>
          </button>
          <button type="button" className="btn primary sm" onClick={() => openCreateExternal("")}>
            <Users size={14} strokeWidth={1.75} />
            <span>{t("connAddContactBtn")}</span>
          </button>
          <TrashButton cabin="connections" compact />
        </div>
      </section>

      <section className="card metric-strip" aria-label={t("navConnections")}>
        <div className="metric-cell">
          <div className="metric-lbl"><Users size={14} /><span>{t("connStatTotal")}</span></div>
          <div className="metric-val tnum">{totalCountShown}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><UserCheck size={14} /><span>{t("connStatFriends")}</span></div>
          <div className="metric-val tnum">{friendsCountShown}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><HeartHandshake size={14} /><span>{t("connStatExternal")}</span></div>
          <div className="metric-val tnum">{externalCountShown}</div>
        </div>
        <div className="metric-cell">
          <div className="metric-lbl"><UserPlus size={14} /><span>{t("connStatPending")}</span></div>
          <div className="metric-val tnum">{pendingReqCount}</div>
        </div>
      </section>

      <section className="card conn-link-card">
        <div className="conn-link-main">
          <span className="conn-link-ic" aria-hidden="true"><Link2 size={18} strokeWidth={1.8} /></span>
          <div className="conn-link-copy">
            <div className="conn-link-title-row">
              <strong>{t("connLinkCardTitle")}</strong>
              <Switch
                checked={conn.friend_link.enabled}
                onChange={(next) => void handleToggleFriendLink(next)}
                label={t("connLinkCardTitle")}
              />
            </div>
            <p>{t("connLinkCardHint")}</p>
          </div>
        </div>
        {conn.friend_link.enabled && (
          <div className="conn-link-controls">
            <span className="conn-url-pill" title={fullFriendUrl}>{fullFriendUrl}</span>
            <button
              type="button"
              className="btn sm"
              onClick={() => void copyText(fullFriendUrl, t("connLinkCopiedToast"))}
            >
              <Copy size={13} strokeWidth={1.75} />
              <span>{t("connLinkCopyBtn")}</span>
            </button>
            {conn.can_issue_signup_invite && (
              <button
                type="button"
                className="btn sm primary"
                onClick={() => void handleCopyInviteBundle("", "")}
              >
                <Ticket size={13} strokeWidth={1.75} />
                <span>{t("connLinkBundleBtn")}</span>
              </button>
            )}
            <button
              type="button"
              className="btn sm ghost"
              onClick={() => void handleRotateFriendLink()}
              title={t("connLinkRotateBtn")}
            >
              <RefreshCw size={13} strokeWidth={1.75} />
              <span>{t("connLinkRotateBtn")}</span>
            </button>
          </div>
        )}
      </section>

      {(conn.incoming_requests.length > 0 || conn.outgoing_requests.length > 0) && (
        <section className="conn-requests-grid">
          {conn.incoming_requests.length > 0 && (
            <div className="card conn-req-card">
              <div className="sec-hd">
                <h3>{t("connIncomingTitle")}</h3>
                <span className="sec-count tnum">{conn.incoming_requests.length}</span>
              </div>
              <div className="conn-req-list">
                {conn.incoming_requests.map((req) => (
                  <div key={req.id} className="conn-req-row">
                    <div className="conn-req-who">
                      <Monogram name={req.display_name} size={32} />
                      <div className="conn-req-meta">
                        <strong>{req.display_name} · @{req.username}</strong>
                        <small className="tnum">
                          {tzCity(req.timezone, locale)} · {req.timezone.local_time}
                          {req.note ? ` · "${req.note}"` : ""}
                        </small>
                      </div>
                    </div>
                    <div className="row-gap">
                      <button
                        type="button"
                        className="btn primary sm"
                        onClick={() => void handleDecideRequest(req.id, "accept")}
                      >
                        {t("connAcceptBtn")}
                      </button>
                      <button
                        type="button"
                        className="btn ghost sm"
                        onClick={() => void handleDecideRequest(req.id, "decline")}
                      >
                        {t("connDeclineBtn")}
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {conn.outgoing_requests.length > 0 && (
            <div className="card conn-req-card">
              <div className="sec-hd">
                <h3>{t("connOutgoingTitle")}</h3>
                <span className="sec-count tnum">{conn.outgoing_requests.length}</span>
              </div>
              <div className="conn-req-list">
                {conn.outgoing_requests.map((req) => (
                  <div key={req.id} className="conn-req-row">
                    <div className="conn-req-who">
                      <Monogram name={req.display_name} size={32} />
                      <div className="conn-req-meta">
                        <strong>{req.display_name} · @{req.username}</strong>
                        <small className="tnum">{tzCity(req.timezone, locale)} · {req.timezone.local_time}</small>
                      </div>
                    </div>
                    <button
                      type="button"
                      className="btn ghost sm"
                      onClick={() => void handleDecideRequest(req.id, "decline")}
                    >
                      {t("connCancelReqBtn")}
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </section>
      )}

      <section className="conn-toolbar">
        <div className="conn-toolbar-top">
          <div className="conn-toolbar-segs">
            <CabinSectionNav><Seg
              value={viewMode}
              label={t("navConnections")}
              onChange={setViewMode}
              options={[
                { id: "directory", label: t("connViewDirectory") },
                { id: "orbit", label: t("connViewOrbit") },
              ]}
            /></CabinSectionNav>
            <Seg
              value={kindFilter}
              label={t("connKindAll")}
              onChange={setKindFilter}
              options={[
                { id: "all", label: t("connKindAll") },
                { id: "friends", label: t("connKindFriends") },
                { id: "external", label: t("connKindExternal") },
              ]}
            />
          </div>
          <label className="work-search grow">
            <Search size={14} strokeWidth={1.65} aria-hidden="true" />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t("connSearchPh")}
              aria-label={t("connSearchPh")}
            />
          </label>
        </div>

        <div className="conn-circles-bar" role="tablist" aria-label={t("connCircleAll")}>
          <button
            type="button"
            role="tab"
            aria-selected={circleFilter === "all"}
            className="chip pick"
            data-on={circleFilter === "all"}
            onClick={() => setCircleFilter("all")}
          >
            <span>{t("connCircleAll")}</span>
            <em className="tnum">{people.length}</em>
          </button>
          {CIRCLES.map((c) => {
            const cnt = people.filter((p) => p.circle === c).length;
            return (
              <button
                key={c}
                type="button"
                role="tab"
                aria-selected={circleFilter === c}
                className="chip pick"
                data-on={circleFilter === c}
                onClick={() => setCircleFilter(c)}
              >
                <span>{t(`connCircle_${c}`)}</span>
                {cnt > 0 && <em className="tnum">{cnt}</em>}
              </button>
            );
          })}
        </div>
      </section>

      {filtered.length === 0 ? (
        <Empty>{t("connEmptyDirectory")}</Empty>
      ) : viewMode === "directory" ? (
        <section className="conn-grid">
          {filtered.map((p) => renderPersonCard(p))}
        </section>
      ) : (
        <section className="conn-orbit-layout">
          <div className="card conn-orbit-stage">
            <div className="conn-orbit-legend">
              <span>{t("connOrbitHint")}</span>
              <div className="conn-legend-items">
                <span className="conn-legend-item">
                  <i className="conn-legend-dot" aria-hidden="true" />
                  <span>{t("connBadgePlatform")}</span>
                </span>
                <span className="conn-legend-item">
                  <i className="conn-legend-dot is-external" aria-hidden="true" />
                  <span>{t("connBadgeExternal")}</span>
                </span>
              </div>
            </div>
            <div className="conn-orbit-svg-wrap">
              <svg className="conn-orbit-svg" viewBox="0 0 640 460" role="img" aria-label={t("connViewOrbit")}>
                <defs>
                  <radialGradient id="connCenterGlow" cx="50%" cy="50%" r="50%">
                    <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.22" />
                    <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
                  </radialGradient>
                </defs>
                <circle cx="320" cy="232" r="112" fill="url(#connCenterGlow)" />

                <ellipse className="conn-orbit-ring is-inner" cx="320" cy="232" rx={Math.round(78 * 1.16)} ry={Math.round(78 * 0.92)} />
                <ellipse className="conn-orbit-ring" cx="320" cy="232" rx={Math.round(136 * 1.16)} ry={Math.round(136 * 0.92)} />
                <ellipse className="conn-orbit-ring" cx="320" cy="232" rx={Math.round(192 * 1.16)} ry={Math.round(192 * 0.92)} />

                {[
                  { ry: Math.round(78 * 0.92), label: t("connRingInner") },
                  { ry: Math.round(136 * 0.92), label: t("connRingMid") },
                  { ry: Math.round(192 * 0.92), label: t("connRingOuter") },
                ].map((ring) => {
                  const tagW = Math.max(118, ring.label.length * 10 + 18);
                  const yTop = 232 - ring.ry;
                  return (
                    <g key={ring.label}>
                      <rect className="conn-orbit-ring-tag" x={320 - tagW / 2} y={yTop - 9} width={tagW} height="18" rx="9" />
                      <text className="conn-orbit-ring-lbl" x="320" y={yTop} textAnchor="middle" dominantBaseline="central">
                        {ring.label}
                      </text>
                    </g>
                  );
                })}

                {activeOrbitNode && (
                  <line
                    className="conn-orbit-ray"
                    x1="320"
                    y1="232"
                    x2={activeOrbitNode.x}
                    y2={activeOrbitNode.y}
                  />
                )}

                <g transform="translate(320, 232)">
                  <circle r="26" fill="var(--accent)" opacity="0.16" />
                  <circle r="20" fill="var(--surface)" stroke="var(--accent)" strokeWidth="2.4" />
                  <text y="0" textAnchor="middle" dominantBaseline="central" fontSize="11.5" fontWeight="700" fill="var(--text)">
                    {t("connYouCenter")}
                  </text>
                </g>

                {orbitNodes.map((node) => {
                  const isSel = activeOrbitNode?.person.uidKey === node.person.uidKey;
                  const shortLabel = node.person.rawName.length > 8
                    ? `${node.person.rawName.slice(0, 7)}…`
                    : node.person.rawName;
                  const pillW = Math.max(54, Math.min(108, shortLabel.length * 10 + 18));
                  return (
                    <g
                      key={node.person.uidKey}
                      className="conn-orbit-node"
                      data-kind={node.person.kind}
                      data-selected={isSel ? "true" : undefined}
                      transform={`translate(${node.x}, ${node.y})`}
                      tabIndex={0}
                      role="button"
                      aria-label={`${node.person.displayName} · ${tzCity(node.person.timezone, locale)}`}
                      onClick={() => setSelectedOrbitKey(node.person.uidKey)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setSelectedOrbitKey(node.person.uidKey);
                        }
                      }}
                    >
                      <circle className="node-halo" r="24" fill="transparent" />
                      <circle className="node-bg" r="17" />
                      <text className="node-init" y="0">{initialsOf(node.person.rawName)}</text>
                      <circle
                        cx="12"
                        cy="-12"
                        r="4.5"
                        fill={tzDotFill(node.person.timezone.state)}
                        stroke="var(--surface)"
                        strokeWidth="1.5"
                      />
                      <rect
                        className="node-pill"
                        x={-pillW / 2}
                        y="21"
                        width={pillW}
                        height="18"
                        rx="9"
                      />
                      <text className="node-lbl" x="0" y="30">{shortLabel}</text>
                    </g>
                  );
                })}
              </svg>
            </div>
          </div>

          <div className="conn-orbit-inspector">
            {activeOrbitNode && renderPersonCard(activeOrbitNode.person)}
          </div>
        </section>
      )}

      {addFriendOpen && (
        <Modal
          title={t("connAddFriendModalTitle")}
          closeLabel={t("close")}
          onClose={() => setAddFriendOpen(false)}
        >
          <form className="stack" onSubmit={(e) => void handleSendFriendReq(e)}>
            <p className="muted small">{t("connAddFriendHint")}</p>
            <label className="field">
              <span>{t("connUsernameLabel")}</span>
              <input
                value={reqUsername}
                onChange={(e) => {
                  setReqUsername(e.target.value);
                  if (notFoundUser) setNotFoundUser("");
                }}
                placeholder={t("connUsernamePh")}
                required
                autoFocus
              />
            </label>
            <label className="field">
              <span>{t("connCircleLabel")}</span>
              <Select
                ariaLabel={t("connCircleLabel")}
                value={reqCircle}
                onChange={(v) => setReqCircle(v as ConnectionCircle)}
                options={circleOptions}
              />
            </label>
            <label className="field">
              <span>{t("connReqNoteLabel")}</span>
              <input
                value={reqNote}
                onChange={(e) => setReqNote(e.target.value)}
                placeholder={t("connReqNotePh")}
                maxLength={200}
              />
            </label>

            {notFoundUser && (
              <div className="conn-fallback-box" role="status">
                <p>{t("connUserNotFoundFallback", { user: notFoundUser })}</p>
                <button
                  type="button"
                  className="btn sm primary"
                  disabled={busyReq}
                  onClick={() => void handleSaveNotFoundAsExternal()}
                >
                  <Users size={13} strokeWidth={1.8} />
                  <span>{t("connSaveAsExternalBtn")}</span>
                </button>
              </div>
            )}

            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => setAddFriendOpen(false)}>{t("cancel")}</button>
              <button type="submit" className="btn primary" disabled={busyReq || !reqUsername.trim()}>
                {t("connSendReqBtn")}
              </button>
            </div>
          </form>
        </Modal>
      )}

      {contactModal && (
        <Modal
          title={
            contactModal.mode === "create"
              ? t("connContactModalAddTitle")
              : contactModal.mode === "edit_friend"
                ? t("connFriendMetaModalTitle")
                : t("connContactModalEditTitle")
          }
          closeLabel={t("close")}
          onClose={() => setContactModal(null)}
        >
          <form className="stack" onSubmit={(e) => void handleSaveContactModal(e)}>
            <div className="conn-form-grid">
              <label className="field">
                <span>{contactModal.mode === "edit_friend" ? t("connAliasLabel") : t("connNameLabel")}</span>
                <input
                  value={formName}
                  onChange={(e) => setFormName(e.target.value)}
                  placeholder={contactModal.mode === "edit_friend" ? contactModal.friend.display_name : t("connNamePh")}
                  required={contactModal.mode !== "edit_friend"}
                  maxLength={80}
                  autoFocus
                />
              </label>
              {contactModal.mode !== "edit_friend" ? (
                <label className="field">
                  <span>{t("connHandleLabel")}</span>
                  <input
                    value={formHandle}
                    onChange={(e) => setFormHandle(e.target.value)}
                    placeholder={t("connHandlePh")}
                    maxLength={48}
                  />
                </label>
              ) : (
                <label className="field">
                  <span>{t("connUsernameLabel")}</span>
                  <input value={`@${contactModal.friend.username}`} disabled />
                </label>
              )}
            </div>

            <div className="conn-form-grid">
              <label className="field">
                <span>{t("connCircleLabel")}</span>
                <Select
                  ariaLabel={t("connCircleLabel")}
                  value={formCircle}
                  onChange={(v) => setFormCircle(v as ConnectionCircle)}
                  options={circleOptions}
                />
              </label>
              <label className="field">
                <span>{t("connRoleLabel")}</span>
                <input
                  value={formRole}
                  onChange={(e) => setFormRole(e.target.value)}
                  placeholder={t("connRolePh")}
                  maxLength={80}
                />
              </label>
            </div>

            {contactModal.mode !== "edit_friend" && (
              <label className="field">
                <span>{t("connTzLabel")}</span>
                <Select
                  ariaLabel={t("connTzLabel")}
                  value={formTz}
                  onChange={setFormTz}
                  options={tzOptions}
                />
              </label>
            )}

            <div className="conn-form-grid">
              <label className="field">
                <span>{t("connHintLabel")}</span>
                <input
                  value={formHint}
                  onChange={(e) => setFormHint(e.target.value)}
                  placeholder={t("connHintPh")}
                  maxLength={120}
                />
              </label>
              <label className="field">
                <span>{t("connDateLabel")}</span>
                <input
                  value={formDate}
                  onChange={(e) => setFormDate(e.target.value)}
                  placeholder={t("connDatePh")}
                  maxLength={20}
                />
              </label>
            </div>

            <label className="field">
              <span>{t("connPrefLabel")}</span>
              <input
                value={formPref}
                onChange={(e) => setFormPref(e.target.value)}
                placeholder={t("connPrefPh")}
                maxLength={240}
              />
            </label>

            <label className="field">
              <span>{t("connNotesLabel")}</span>
              <textarea
                rows={3}
                value={formNotes}
                onChange={(e) => setFormNotes(e.target.value)}
                placeholder={t("connNotesPh")}
                maxLength={1000}
              />
            </label>

            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => setContactModal(null)}>{t("cancel")}</button>
              <button
                type="submit"
                className="btn primary"
                disabled={busySave || (contactModal.mode !== "edit_friend" && !formName.trim())}
              >
                {t("save")}
              </button>
            </div>
          </form>
        </Modal>
      )}

      {bindModalContact && (
        <Modal
          title={t("connBindModalTitle")}
          closeLabel={t("close")}
          onClose={() => setBindModalContact(null)}
        >
          <form className="stack" onSubmit={(e) => void handleBindExistingUser(e)}>
            <p className="muted small">{t("connBindModalHint", { name: bindModalContact.display_name })}</p>
            <label className="field">
              <span>{t("connUsernameLabel")}</span>
              <input
                value={bindUsername}
                onChange={(e) => setBindUsername(e.target.value)}
                placeholder={t("connUsernamePh")}
                required
                autoFocus
              />
            </label>
            <div className="row-gap end">
              <button type="button" className="btn" onClick={() => setBindModalContact(null)}>{t("cancel")}</button>
              <button type="submit" className="btn primary" disabled={busyBind || !bindUsername.trim()}>
                {t("connBindSubmitBtn")}
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
