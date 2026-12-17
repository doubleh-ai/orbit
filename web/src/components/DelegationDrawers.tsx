import { useEffect, useLayoutEffect, useRef, useState, type MutableRefObject } from "react";
import { flushSync } from "react-dom";
import { CalendarDays, ChevronLeft, ChevronRight, Lock, MapPin, RefreshCw, Send, ShieldCheck, Trash2, Users } from "lucide-react";
import { api, ApiError, newUploadId } from "../api";
import { useApp } from "../ctx";
import { liveTzSnap, tzCity, useNowTick } from "../time";
import type { DelegationGrant, PeerScheduleTarget, SharedScheduleData } from "../types";
import { Empty, Seg, Select, TzDot } from "../ui";
import { CopyIcon, ExternalIcon } from "./Icons";
import { SharedCalendarTime, shiftDate } from "./SharedCalendarTime";
import { SentMeetings } from "./MeetingStatus";
import { usePeerProposal } from "./usePeerProposal";
import "./DelegationDrawers.css";

const ESTIMATE_OPTIONS = [
  { value: "15", label: "15 min" },
  { value: "30", label: "30 min" },
  { value: "45", label: "45 min" },
  { value: "60", label: "60 min" },
  { value: "90", label: "90 min" },
  { value: "120", label: "120 min" },
];

type Permissions = SharedScheduleData["permissions"];
const defaultPermissions: Permissions = {
  allow_view_schedule: true, schedule_detail_tier: "free_busy", include_trips: false, allow_propose: true,
};

function permissionKey(peer?: DelegationGrant) {
  return peer ? [peer.username, peer.timezone.tz, peer.allow_view_schedule, peer.schedule_detail_tier, peer.include_trips, peer.allow_propose, peer.version].join(":") : "";
}

function memberName(peer: { username: string; display_name: string }) {
  return peer.display_name === peer.username ? `@${peer.username}` : `${peer.display_name} @${peer.username}`;
}

async function sendChange(path: string, method: string, body?: unknown) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 15_000);
  try { return await api(path, method, body, undefined, controller.signal); }
  finally { window.clearTimeout(timer); }
}

export function DelegationAccessDrawer() {
  const { state } = useApp();
  return <AccessForm key={state.user.id} />;
}

function AccessForm() {
  const { state, t, run, reload, offline, toast } = useApp();
  const { settings, grants, directory } = state.delegation;
  const friendUsernames = new Set((state.connections?.friends ?? []).map((f) => f.username.toLowerCase()));
  const mergedDirectory = [
    ...(state.connections?.friends ?? []).map((f) => ({
      username: f.username,
      display_name: f.alias || f.display_name,
      timezone: f.timezone,
      isFriend: true,
    })),
    ...directory
      .filter((u) => !friendUsernames.has(u.username.toLowerCase()))
      .map((u) => ({ ...u, isFriend: false })),
  ];
  const [passcode, setPasscode] = useState<{ value: string; version?: string }>();
  const passcodeInput = passcode?.value ?? "";
  const passcodeChanged = !!passcodeInput && passcode?.version !== settings.version;
  const [selection, setSelection] = useState<{ username: string; grant: string }>();
  const grant = grants.find(g => g.username === selection?.username);
  const pickedUser = selection && permissionKey(grant) === selection.grant
    ? mergedDirectory.find(u => u.username === selection.username)?.username ?? "" : "";
  const current = pickedUser ? grant : undefined;
  const [edit, setEdit] = useState<{ key: string; values: Permissions }>();
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState(false);
  const needsRefresh = !settings.version || grants.some(g => !g.version);
  const locked = saving || offline || needsRefresh;
  const key = pickedUser + ":" + permissionKey(current);
  const values = edit?.key === key ? edit.values : current ?? defaultPermissions;
  const { allow_view_schedule: grantView, schedule_detail_tier: grantTier, include_trips: grantTrips, allow_propose: grantPropose } = values;
  const change = (patch: Partial<Permissions>) => setEdit({ key, values: { ...values, ...patch } });

  useEffect(() => {
    if (!pickedUser && selection) {
      setSelection(undefined);
      setEdit(undefined);
      if (!saving) setConflict(true);
    }
  }, [selection, pickedUser, saving]);

  const portalUrl = `${window.location.origin}${settings.link_path}`;

  async function write(request: () => Promise<unknown>, okToast?: string) {
    if (locked) return;
    setSaving(true);
    setConflict(false);
    try {
      const saved = await run(async () => {
        try { await request(); return true; }
        catch (err) {
          if (err instanceof ApiError && err.status === 409 && err.message === "delegation_changed") return false;
          throw err;
        }
      });
      if (saved === false) {
        setSelection(undefined);
        setEdit(undefined);
        setConflict(true);
        toast(t("delegationChanged"));
      } else if (saved && okToast) toast(okToast);
      return saved;
    } finally { setSaving(false); }
  }

  async function patchSettings(body: Record<string, unknown>, okToast?: string) {
    return write(() => sendChange("/api/delegation/settings", "PATCH", { ...body, base_version: settings.version }), okToast);
  }

  async function rotateLink() {
    await write(() => sendChange("/api/delegation/settings/rotate-token", "POST", { base_version: settings.version }), t("delegationLinkRotated"));
  }

  async function saveGrant() {
    if (!pickedUser || saving || (!grantView && !grantPropose)) return;
    await write(() => sendChange(`/api/delegation/grants/${encodeURIComponent(pickedUser)}`, "PUT", {
      base_version: current?.version ?? "new",
      allow_view_schedule: grantView,
      schedule_detail_tier: grantTier,
      include_trips: grantView && grantTrips,
      allow_propose: grantPropose,
    }), t("delegationGrantSaved"));
  }

  async function revokeGrant(peer: DelegationGrant) {
    if (!peer.version) return;
    const path = `/api/delegation/grants/${encodeURIComponent(peer.username)}?base_version=${encodeURIComponent(peer.version)}`;
    await write(() => sendChange(path, "DELETE"), t("delegationGrantRevoked"));
  }

  return (
    <section className="card pad stack-lg delegation-drawer">
      <div className="row-gap wrap">
        <div className="grow delegation-heading">
          <h3><ShieldCheck size={16} strokeWidth={1.65} /> {t("delegationAccessTitle")}</h3>
          <p className="muted small">{t("delegationAccessHint")}</p>
        </div>
      </div>

      {(needsRefresh || conflict) && <div className="notice row-gap wrap" role="alert">
        <span className="grow">{t(needsRefresh ? "delegationRefreshFirst" : "delegationChanged")}</span>
        {needsRefresh && <button type="button" className="btn sm" onClick={() => void reload()}>{t("weekRetry")}</button>}
      </div>}
      <fieldset className="delegation-split" disabled={locked} aria-busy={saving}>
        <div className="delegation-pane stack">
          <div className="row-gap wrap">
            <strong className="grow">{t("delegationLinkTitle")}</strong>
            <label className="switch">
              <input
                type="checkbox"
                checked={settings.link_enabled}
                onChange={(e) => void patchSettings({ link_enabled: e.target.checked },
                  e.target.checked ? undefined : t("delegationLinkRevoked"))}
              />
              {t("delegationLinkEnable")}
            </label>
          </div>

          {settings.link_enabled ? (
            <div className="copy-row">
              <code>{portalUrl}</code>
              <button
                type="button"
                className="btn sm"
                onClick={async () => {
                  try { await navigator.clipboard.writeText(portalUrl); toast(t("copied")); }
                  catch { toast(t("pwaCopyDenied")); }
                }}
              >
                <CopyIcon size={13} /> {t("copy")}
              </button>
              <a className="btn sm" href={locked ? undefined : settings.link_path} aria-disabled={locked} target="_blank" rel="noopener noreferrer">
                <ExternalIcon size={13} /> {t("openPreview")}
              </a>
              <button type="button" className="btn sm ghost" onClick={() => void rotateLink()}>
                <RefreshCw size={13} strokeWidth={1.65} /> {t("delegationRotateBtn")}
              </button>
            </div>
          ) : (
            <p className="muted small">{t("delegationLinkOffHint")}</p>
          )}

          <div className="stack">
            <label className="switch">
              <input
                type="checkbox"
                checked={settings.allow_propose}
                onChange={(e) => void patchSettings({ allow_propose: e.target.checked })}
              />
              {t("delegationAllowPropose")}
            </label>
            <label className="switch">
              <input
                type="checkbox"
                checked={settings.allow_view_schedule}
                onChange={(e) => void patchSettings({ allow_view_schedule: e.target.checked })}
              />
              {t("delegationAllowView")}
            </label>
            {settings.allow_view_schedule && (
              <>
                <div className="field">
                  <span>{t("delegationTierLabel")}</span>
                  <Seg
                    value={settings.schedule_detail_tier}
                    label={t("delegationTierLabel")}
                    onChange={(tier) => void patchSettings({ schedule_detail_tier: tier })}
                    options={[
                      { id: "free_busy", label: t("delegationTierBusy") },
                      { id: "full", label: t("delegationTierFull") },
                    ]}
                  />
                </div>
                <label className="switch">
                  <input
                    type="checkbox"
                    checked={settings.include_trips}
                    onChange={(e) => void patchSettings({ include_trips: e.target.checked })}
                  />
                  {t("delegationIncludeTrips")}
                </label>
              </>
            )}
          </div>

          <div className="stack">
            <div className="row-gap wrap">
              <span className="small"><Lock size={13} strokeWidth={1.65} /> {t("delegationPasscodeLabel")}</span>
              <span className={`badge ${settings.has_passcode ? "shield" : ""}`}>
                {settings.has_passcode ? t("delegationPasscodeSet") : t("delegationPasscodeNone")}
              </span>
            </div>
            <form
              className="form-row"
              onSubmit={(e) => {
                e.preventDefault();
                if (passcodeChanged || passcodeInput.trim().length < 4) return;
                void patchSettings({ passcode: passcodeInput.trim() }, t("delegationPasscodeSaved"))
                  .then(saved => { if (saved) setPasscode(undefined); });
              }}
            >
              <input
                type="password"
                value={passcodeInput}
                onChange={(e) => setPasscode({ value: e.target.value, version: settings.version })}
                placeholder={t("delegationPasscodePh")}
                aria-label={t("delegationPasscodeLabel")}
                maxLength={64}
              />
              <button className="btn sm primary" disabled={passcodeChanged || passcodeInput.trim().length < 4}>{t("delegationSavePasscode")}</button>
              {settings.has_passcode && (
                <button
                  type="button"
                  className="btn sm ghost"
                  onClick={() => void patchSettings({ clear_passcode: true }, t("delegationPasscodeCleared"))}
                >
                  {t("delegationClearPasscode")}
                </button>
              )}
            </form>
            {passcodeChanged && <div className="notice small" role="alert">{t("delegationPasscodeChanged")}</div>}
          </div>
        </div>

        <div className="delegation-pane stack">
          <div className="row-gap wrap">
            <strong className="grow"><Users size={14} strokeWidth={1.65} /> {t("delegationGrantsTitle")}</strong>
          </div>
          {mergedDirectory.length > 0 ? (
            <div className="stack">
              <div className="field">
                <span>{t("delegationPickMember")}</span>
                <Select
                  ariaLabel={t("delegationPickMember")}
                  value={pickedUser}
                  onChange={username => {
                    setEdit(undefined);
                    setConflict(false);
                    setSelection(username ? { username, grant: permissionKey(grants.find(g => g.username === username)) } : undefined);
                  }}
                  disabled={locked}
                  options={[{ value: "", label: t("delegationPickMember") }, ...mergedDirectory.map((u) => ({
                    value: u.username,
                    label: `${memberName(u)} · ${u.timezone.city}${u.isFriend ? ` · ${t("connBadgePlatform")}` : ""}`,
                  }))]}
                />
              </div>
              <div className="row-gap wrap">
                <label className="switch">
                  <input type="checkbox" checked={grantView} disabled={!pickedUser || saving} onChange={(e) => change({ allow_view_schedule: e.target.checked })} />
                  {t("delegationPeerViewShort")}
                </label>
                <label className="switch">
                  <input type="checkbox" checked={grantView && grantTrips} onChange={(e) => change({ include_trips: e.target.checked })} disabled={!pickedUser || saving || !grantView} />
                  {t("delegationPeerTripsShort")}
                </label>
                <label className="switch">
                  <input type="checkbox" checked={grantPropose} disabled={!pickedUser || saving} onChange={(e) => change({ allow_propose: e.target.checked })} />
                  {t("delegationPeerProposeShort")}
                </label>
              </div>
              <div className="row-gap wrap">
                {pickedUser && grantView && (
                  <Seg
                    value={grantTier}
                    label={t("delegationTierLabel")}
                    onChange={(tier) => change({ schedule_detail_tier: tier })}
                    options={[
                      { id: "free_busy", label: t("delegationTierBusy") },
                      { id: "full", label: t("delegationTierFull") },
                    ]}
                  />
                )}
                <button type="button" className="btn sm primary" disabled={saving || !pickedUser || (!grantView && !grantPropose)} onClick={() => void saveGrant()}>
                  {t("delegationAddGrant")}
                </button>
              </div>
            </div>
          ) : (
            <p className="muted small">{t("delegationNoDirectory")}</p>
          )}

          <div className="list">
            {grants.length === 0 && <div className="muted small">{t("delegationNoGrants")}</div>}
            {grants.map((g) => (
              <div key={g.username} className="list-row">
                <div className="grow delegation-grant-meta">
                  <strong>{g.display_name}</strong>
                  <span className="muted small tnum">@{g.username} · {g.timezone.city}</span>
                </div>
                <div className="row-gap wrap">
                  {g.allow_view_schedule && (
                    <span className="badge">{g.schedule_detail_tier === "full" ? t("delegationTierFull") : t("delegationTierBusy")}</span>
                  )}
                  {g.allow_view_schedule && g.include_trips && <span className="badge shield">{t("delegationPeerTripsShort")}</span>}
                  {g.allow_propose && <span className="badge">{t("delegationPeerProposeShort")}</span>}
                  <button
                    type="button"
                    className="btn sm ghost"
                    aria-label={`${t("delegationRevoke")} ${g.display_name} @${g.username}`}
                    onClick={() => void revokeGrant(g)}
                  >
                    <Trash2 size={13} strokeWidth={1.65} /> {t("delegationRevoke")}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      </fieldset>
    </section>
  );
}

type PeerVisit = { target?: PeerScheduleTarget; targetWeek?: string; draft: MutableRefObject<boolean> };

export function PeerSchedulesDrawer({ target, targetWeek, draft }: PeerVisit) {
  const { state, drafts } = useApp();
  const peers = state.delegation.shared_with_me;
  // A chat link binds to one grant. Only a deliberate picker selection
  // can leave that scope, even if access is revoked and re-granted.
  const [manual, choose] = useState<{ visit?: PeerScheduleTarget; name: string } | undefined>(
    () => target ? undefined : { name: Array.from(drafts.peerProposals.keys()).pop() ?? peers[0]?.username ?? "" });
  const picked = manual && manual.visit === target ? manual : undefined;
  const link = picked ? undefined : target;
  const selected = picked?.name ?? link?.username;
  const active = peers.find(p => p.username === selected &&
    (!link || (p.version === link.version && p.allow_view_schedule)));
  useEffect(() => {
    if (picked?.name && !active) choose({ visit:target, name:"" });
  }, [picked, active, target]);

  return <PeerCalendar key={[state.user.id, state.timezones.home.tz, permissionKey(active), link?.day, link?.viewerDay].join(":")}
    peer={active} setSelected={name => choose({ visit:target, name })} target={link} targetWeek={targetWeek} draft={draft} />;
}

function PeerCalendar({ peer, setSelected, target, targetWeek, draft }: PeerVisit & {
  peer?: DelegationGrant; setSelected: (name: string) => void;
}) {
  const { state, locale, t, b, toast, reload, offline } = useApp();
  const selected = peer?.username ?? "";
  const peers = state.delegation.shared_with_me;
  const { form, edit, change, clear, slot } = usePeerProposal(peer, target, targetWeek);
  const { weekStart, picked, kind, title, dateVal, startVal, endVal, edited, priority, dueDate, estimateMin, note, busy } = form;
  const [paused, setPaused] = useState(document.hidden);
  const [verified, setVerified] = useState(false);
  const [restored, setRestored] = useState(form.edited);
  const [attempt, setAttempt] = useState(0);
  const [read, setRead] = useState<{ key: string; data?: SharedScheduleData; denied?: boolean }>();
  const readKey = [selected, weekStart, state.revision, attempt, offline].join(":");
  const current = read?.key === readKey && !paused && !offline ? read : undefined;
  const data = verified ? current?.data : undefined;
  const retry = () => setAttempt(n => n + 1);
  const formRef = useRef<HTMLFormElement>(null);
  const weekRef = useRef<HTMLDivElement>(null);
  const viewerCity = tzCity(state.timezones.home, locale);

  const panel = useRef<HTMLElement>(null);
  const returnField = useRef<{ index: number; start: number | null; end: number | null }>();
  const located = useRef<PeerScheduleTarget>();
  useLayoutEffect(() => {
    draft.current = !!(busy || edited || picked);
    return () => { draft.current = false; };
  }, [busy, edited, picked, draft]);

  useEffect(() => {
    if (!target) return;
    panel.current?.focus({ preventScroll: true });
    panel.current?.scrollIntoView({ block: "start" });
  }, [target, targetWeek]);

  useEffect(() => {
    if (!data || !target || located.current === target || weekStart !== targetWeek) return;
    const day = weekRef.current?.querySelector<HTMLElement>("[data-target-day]");
    if (day) {
      located.current = target;
      day.scrollIntoView({ block: "center", inline: "nearest" });
    }
  }, [data, target, targetWeek, weekStart]);

  // The workspace stream sleeps in the background. Remove sensitive content
  // before the browser freezes the page, even when /state is slow on return.
  useLayoutEffect(() => {
    const invalidate = (hidden: boolean) => {
      setPaused(hidden);
      setVerified(false);
      setRead(undefined);
      setAttempt(n => n + 1);
    };
    const pause = () => {
      const field = document.activeElement;
      if (field instanceof HTMLInputElement && formRef.current?.contains(field)) {
        returnField.current = {
          index: Array.from(formRef.current.querySelectorAll("input")).indexOf(field),
          start: field.selectionStart, end: field.selectionEnd,
        };
      }
      const drawer = panel.current;
      const bounds = drawer?.getBoundingClientRect();
      flushSync(() => invalidate(true));
      // A long week collapses to one status line. Keep that line in view
      // if the user was inside the drawer, without moving other pages.
      if (drawer && bounds && bounds.top < 0 && bounds.bottom > 0) {
        drawer.scrollIntoView({ block: "center", behavior: "instant" });
      }
    };
    const resume = () => { if (!document.hidden) invalidate(false); };
    const visibility = () => document.hidden ? pause() : resume();
    const show = (event: PageTransitionEvent) => { if (event.persisted) resume(); };
    document.addEventListener("visibilitychange", visibility);
    window.addEventListener("pagehide", pause);
    window.addEventListener("pageshow", show);
    window.addEventListener("offline", pause);
    window.addEventListener("online", resume);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      window.removeEventListener("pagehide", pause);
      window.removeEventListener("pageshow", show);
      window.removeEventListener("offline", pause);
      window.removeEventListener("online", resume);
    };
  }, []);

  useEffect(() => {
    if (!selected || !peer?.version || offline || paused) return;
    let active = true;
    const query = new URLSearchParams();
    if (weekStart) query.set("start_date", weekStart);
    query.set("grant_version", peer.version);
    const path = `/api/delegation/peers/${encodeURIComponent(selected)}/schedule?${query}`;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 15_000);
    void api<SharedScheduleData>(path, "GET", undefined, undefined, controller.signal)
      .then(res => {
        if (!active) return;
        if (res.host.username !== selected || res.viewer_tz !== state.timezones.home.tz
          || res.host.timezone.tz !== peer?.timezone.tz || (weekStart && weekStart !== res.start_date)
          || res.permissions.allow_view_schedule !== peer.allow_view_schedule
          || res.permissions.allow_propose !== peer.allow_propose
          || res.permissions.include_trips !== peer.include_trips
          || res.permissions.schedule_detail_tier !== peer.schedule_detail_tier) {
          setRead({ key: readKey, denied: true });
          void reload();
          return;
        }
        setVerified(true);
        setRead({ key: readKey, data: res });
      })
      .catch(err => {
        if (!active) return;
        const denied = err instanceof ApiError && [403, 404, 409].includes(err.status);
        setRead({ key: readKey, denied });
        if (denied) void reload();
      })
      .finally(() => window.clearTimeout(timer));
    return () => { active = false; controller.abort(); window.clearTimeout(timer); };
  }, [readKey, selected, weekStart, paused, offline, reload, state.timezones.home.tz, peer?.version, peer?.timezone.tz,
      peer?.allow_view_schedule, peer?.allow_propose, peer?.include_trips, peer?.schedule_detail_tier]);

  useLayoutEffect(() => {
    if (offline) setRead(undefined);
    if (offline || current?.denied) setVerified(false);
    if (current?.denied && edited) clear();
    if (!edited) setRestored(false);
  }, [current?.denied, edited, offline]);

  useLayoutEffect(() => {
    const field = returnField.current;
    if (!field || !current) return;
    returnField.current = undefined;
    if (!data || !edited || document.activeElement !== document.body) return;
    const input = formRef.current?.querySelectorAll("input")[field.index];
    if (!input || input.disabled) return;
    input.scrollIntoView({ block: "center", behavior: "instant" });
    input.focus({ preventScroll: true });
    if (field.start !== null && field.end !== null && input.type === "text") {
      input.setSelectionRange(field.start, field.end);
    }
  }, [current, data, edited]);

  const selectedSlot = picked && data?.days.find(day => day.date === picked.day)?.free_slots.find(slot =>
    shiftDate(picked.day, slot.day_delta) === dateVal && slot.viewer_start === startVal && slot.viewer_end === endVal);
  const slotChanged = kind === "schedule" && picked && (picked.rejected || (data && !selectedSlot));
  function chooseAgain() {
    const week = weekRef.current;
    if (!week) return;
    const target = week.querySelector<HTMLButtonElement>('button[aria-pressed="true"]') ||
      week.querySelector<HTMLButtonElement>(".chip.pick") || week;
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: "center" });
  }
  const canSubmit = !busy && !offline && !!peer?.version && data?.permissions.allow_propose && title.trim().length > 0
    && (kind === "task" || (!!dateVal && !!startVal && !!endVal && !slotChanged));

  async function submitPeerProposal() {
    if (!canSubmit || !selected || !data || slot.value.busy || document.hidden || !navigator.onLine) return;
    try {
      const body = {
        grant_version: peer.version,
        kind,
        title: title.trim(),
        note: note.trim(),
        date: kind === "schedule" ? dateVal : "",
        start: kind === "schedule" ? startVal : "",
        end: kind === "schedule" ? endVal : "",
        proposer_tz: kind === "schedule" ? data.viewer_tz : "",
        require_free: kind === "schedule" && !!picked,
        priority,
        due_date: kind === "task" ? dueDate : "",
        estimate_min: Number(estimateMin) || 30,
      };
      const content = JSON.stringify(body);
      const request = form.request?.content === content ? form.request : { content, id: newUploadId() };
      change({ request, busy: true });
      await sendChange(`/api/delegation/peers/${encodeURIComponent(selected)}/propose`, "POST",
        { ...body, request_id: request.id });
      change({ title: "", note: "", edited: false, picked: undefined, busy: false, request: undefined });
      if (!slot.publish) return;
      toast(t("proposeSentToast"));
      void reload();
    } catch (err) {
      const uncertain = !(err instanceof ApiError) || err.status >= 500;
      change({ busy: false, request: uncertain ? slot.value.request : undefined });
      if (err instanceof ApiError && err.status === 409 && err.message === "slot_changed" && picked) {
        change({ picked: { ...picked, rejected: true } });
        if (slot.publish) retry();
      } else if (err instanceof ApiError && (err.status === 403 || err.status === 404 || err.message === "delegation_changed")) {
        clear();
        if (!slot.publish) return;
        setRead({ key: readKey, denied: true });
        toast(t("delegationChanged"));
        void reload();
      } else if (!slot.publish) return;
      else if (uncertain) {
        toast(t("proposeRetryUnchanged"));
      } else toast(t(err.message === "proposal-time-window" ? "proposeTimeWindow" : "actionFailed"));
    }
  }

  const nowMs = useNowTick();
  const hostTz = data ? liveTzSnap(data.host.timezone, nowMs) : null;
  const weekdayFmt = new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" });
  const dateFmt = new Intl.DateTimeFormat(locale, { month: "short", day: "numeric", timeZone: "UTC" });

  return (
    <section className="card pad stack-lg delegation-drawer" ref={panel} tabIndex={-1} aria-label={t("peerSchedulesTitle")}>
      <div className="row-gap wrap">
        <div className="grow delegation-heading">
          <h3><Users size={16} strokeWidth={1.65} /> {t("peerSchedulesTitle")}</h3>
          <p className="muted small">{t("peerSchedulesHint")}</p>
        </div>
        {peers.length > 0 && (
          <Select
            ariaLabel={t("peerSelectHost")}
            value={selected}
            disabled={busy}
            onChange={name => {
              if (name === selected) return;
              // Explicitly changing recipients starts a clean form. Keep
              // an unresolved receipt bound to its original recipient.
              if (edited && !form.request) clear();
              setSelected(name);
            }}
            options={[
              ...(!selected ? [{ value: "", label: t("peerSelectHost") }] : []),
              ...peers.map((p) => ({ value: p.username, label: memberName(p) })),
            ]}
          />
        )}
      </div>

      {peer && verified && !paused && !offline && !current?.denied && <SentMeetings username={peer.username} />}
      {target && !peer ? <div className="notice" role="alert">{t("delegationChanged")}</div>
        : peers.length === 0 && <Empty>{t("peerSchedulesEmpty")}</Empty>}
      {peer && !peer.version && <div className="notice row-gap wrap" role="alert">
        <span className="grow">{t("delegationRefreshFirst")}</span>
        <button type="button" className="btn sm" onClick={() => void reload()}>{t("weekRetry")}</button>
      </div>}

      {peer?.version && !data && (
        offline || current ? <div className="row-gap wrap notice" role="alert">
          <span className="grow">{t(current?.denied ? "delegationChanged" : "weekLoadFailed")}</span>
          <button type="button" className="btn sm" onClick={() => { if (offline) void reload(); else retry(); }}>{t("weekRetry")}</button>
        </div> : <div className="muted small" role="status">{t("weekLoading")}</div>
      )}

      {data && (
        <div className="stack-lg">
          <div className="row-gap wrap">
            {hostTz && (
              <span className="badge tnum">
                <TzDot state={hostTz.state} /> {tzCity(hostTz, locale)} {hostTz.local_time} ({hostTz.offset})
              </span>
            )}
            {data.permissions.allow_view_schedule && (
              <span className="badge shield">
                {data.permissions.schedule_detail_tier === "full" ? t("delegationTierFull") : t("delegationTierBusy")}
              </span>
            )}
            <div className="grow" />
            {data.permissions.allow_view_schedule && (
              <div className="row-gap wrap">
                <button type="button" className="btn sm ghost" disabled={busy} aria-label={t("previousWeek")} onClick={() => change({ weekStart: shiftDate(data.start_date, -7) })}>
                  <ChevronLeft size={15} strokeWidth={1.65} />
                </button>
                <button type="button" className="btn sm" disabled={busy} onClick={() => change({ weekStart: "" })}>{t("thisWeek")}</button>
                <button type="button" className="btn sm ghost" disabled={busy} aria-label={t("nextWeek")} onClick={() => change({ weekStart: shiftDate(data.start_date, 7) })}>
                  <ChevronRight size={15} strokeWidth={1.65} />
                </button>
              </div>
            )}
          </div>

          {data.trips.length > 0 && (
            <div className="portal-trip-grid">
              {data.trips.map((tr) => (
                <article key={tr.id} className="portal-trip-card stack">
                  <div className="row-gap wrap">
                    <strong className="grow"><MapPin size={13} strokeWidth={1.65} /> {b(tr.destination)}</strong>
                    <span className={`badge ${tr.active ? "shield" : ""}`}>
                      {tr.active ? t("peerTripActive") : t("peerTripUpcoming")}
                    </span>
                  </div>
                  <div className="muted small tnum">
                    <CalendarDays size={13} strokeWidth={1.65} /> {tr.start_date} – {tr.end_date} · {tr.city} ({tr.offset})
                  </div>
                </article>
              ))}
            </div>
          )}

          {data.permissions.allow_view_schedule && (
            <div className="muted small">
              {data.viewer_tz !== data.host.timezone.tz
                ? t("portalWeekZones", { host: tzCity(data.host.timezone, locale), viewer: viewerCity })
                : data.permissions.allow_propose && <>{t("peerFreeSlots")} · {viewerCity}</>}
            </div>
          )}
          {data.permissions.allow_view_schedule ? (
            <div className="shared-week-grid" ref={weekRef} tabIndex={-1}>
              {data.days.map((day) => {
                const dt = new Date(`${day.date}T00:00:00Z`);
                return (
                  <article key={day.date} className="shared-day-card" data-target-day={target?.day === day.date || undefined}>
                    <header className="shared-day-head">
                      <strong>{weekdayFmt.format(dt)}</strong>
                      <time dateTime={day.date} className="tnum muted small">{dateFmt.format(dt)}</time>
                    </header>
                    {day.blocks.length > 0 ? (
                      <ul className="shared-blocks">
                        {day.blocks.map((blk) => (
                          <li key={blk.id} className="shared-block" data-kind={blk.kind}>
                            <SharedCalendarTime date={day.date} slot={blk} city={viewerCity} />
                            <strong>{b(blk.title)}</strong>
                            {data.viewer_tz !== data.host.timezone.tz && (
                              <small className="tnum muted">{blk.start}–{blk.end} {data.host.timezone.city}</small>
                            )}
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <div className="muted small">{t("weekNoBlocks")}</div>
                    )}
                    {data.permissions.allow_propose && day.free_slots.length > 0 && (
                      <div className="shared-free-wrap">
                        <div className="chips">
                          {day.free_slots.slice(0, 2).map((sl) => (
                            <button
                              key={sl.start}
                              type="button"
                              disabled={busy}
                              aria-pressed={kind === "schedule" && picked?.day === day.date && !slotChanged && sl.viewer_start === startVal && sl.viewer_end === endVal}
                              aria-label={`${shiftDate(day.date, sl.day_delta)} · ${sl.viewer_start}–${sl.viewer_end} ${viewerCity}`}
                              className="chip pick tnum"
                              onClick={() => {
                                edit({ kind: "schedule", picked: { day: day.date }, dateVal: shiftDate(day.date, sl.day_delta),
                                  startVal: sl.viewer_start, endVal: sl.viewer_end });
                                requestAnimationFrame(() => {
                                  const form = formRef.current;
                                  form?.scrollIntoView({ block: "center", behavior: "instant" });
                                  form?.querySelector<HTMLInputElement>('input[type="text"]')?.focus({ preventScroll: true });
                                });
                              }}
                            >
                              <SharedCalendarTime date={day.date} slot={sl} />
                            </button>
                          ))}
                        </div>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          ) : (
            <div className="notice">{t("peerViewDisabled")}</div>
          )}
        </div>
      )}

      {peer?.version && peer.allow_propose && !paused && !offline && !current?.denied && (verified || !edited) && (
        <form
          ref={formRef}
          className="delegation-pane stack"
          onSubmit={(e) => {
            e.preventDefault();
            void submitPeerProposal();
          }}
        >
          <fieldset className="stack" disabled={busy || !verified} aria-busy={busy}>
            {restored && edited && <div className="row-gap wrap">
              <span className="muted small grow" role="status">{t(form.request && !busy ? "proposeRetryUnchanged" : "peerRestored")}</span>
              <button className="btn sm ghost" type="button" onClick={clear}>{t("peerClear")}</button>
            </div>}
            <div className="row-gap wrap">
              <strong className="grow">{t("proposeSectionTitle", { name: memberName(peer) })}</strong>
              <Seg
                value={kind}
                label={t("proposeSectionTitle", { name: memberName(peer) })}
                onChange={kind => edit({ kind })}
                options={[
                  { id: "schedule", label: t("proposeKindSchedule") },
                  { id: "task", label: t("proposeKindTask") },
                ]}
              />
            </div>
            <label className="field">
              <span>{t("portalMatter")}</span>
              <input type="text" value={title} onChange={(e) => edit({ title: e.target.value })}
                placeholder={t("portalExample")} maxLength={120} required />
            </label>
            {kind === "schedule" ? (
              <div className="delegation-time-grid">
                <label className="field">
                  <span>{t("proposeDateLabel")} · {viewerCity}</span>
                  <input type="date" value={dateVal} onChange={(e) => edit({ picked: undefined, dateVal: e.target.value })} required />
                </label>
                <label className="field">
                  <span>{t("start")}</span>
                  <input type="time" value={startVal} onChange={(e) => edit({ picked: undefined, startVal: e.target.value })} required />
                </label>
                <label className="field">
                  <span>{t("end")}</span>
                  <input type="time" value={endVal} onChange={(e) => edit({ picked: undefined, endVal: e.target.value })} required />
                </label>
              </div>
            ) : (
              <div className="delegation-time-grid">
                <div className="field">
                  <span>{t("priority")}</span>
                  <Select
                    ariaLabel={t("priority")}
                    value={priority}
                    onChange={(v) => edit({ priority: v as "P0" | "P1" | "P2" })}
                    options={[
                      { value: "P0", label: "P0" },
                      { value: "P1", label: "P1" },
                      { value: "P2", label: "P2" },
                    ]}
                  />
                </div>
                <div className="field">
                  <span>{t("proposeEstimateLabel")}</span>
                  <Select
                    ariaLabel={t("proposeEstimateLabel")}
                    value={estimateMin}
                    onChange={estimateMin => edit({ estimateMin })}
                    options={ESTIMATE_OPTIONS}
                  />
                </div>
                <label className="field">
                  <span>{t("proposeDueLabel")}</span>
                  <input type="date" value={dueDate} onChange={(e) => edit({ dueDate: e.target.value })} />
                </label>
              </div>
            )}
            {picked && data && kind === "schedule" && (
              <div className="row-gap wrap small" role={slotChanged ? "alert" : "status"}>
                {slotChanged ? <span className="grow">{t("peerSlotChanged")}</span> :
                  selectedSlot && data.viewer_tz !== data.host.timezone.tz && (
                    <span className="grow tnum">{tzCity(data.host.timezone, locale)} · {picked.day}　{selectedSlot.start}–{selectedSlot.end}</span>
                  )}
                <button type="button" className="btn sm ghost" onClick={chooseAgain}>{t("portalPickAgain")}</button>
              </div>
            )}
            <div className="form-row">
              <label className="field grow">
                <span>{t("portalNote")}</span>
                <input value={note} onChange={(e) => edit({ note: e.target.value })} maxLength={240} />
              </label>
              <button className="btn primary sm" disabled={!canSubmit}>
                <Send size={13} strokeWidth={1.65} /> {t("proposeSubmit")}
              </button>
            </div>
          </fieldset>
        </form>
      )}
    </section>
  );
}
