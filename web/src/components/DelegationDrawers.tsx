import { useCallback, useEffect, useState } from "react";
import { CalendarDays, ChevronLeft, ChevronRight, Lock, MapPin, RefreshCw, Send, ShieldCheck, Trash2, Users } from "lucide-react";
import { api } from "../api";
import { useApp } from "../ctx";
import { liveTzSnap, tzCity, useNowTick } from "../time";
import type { SharedScheduleData } from "../types";
import { Empty, Seg, Select, TzDot } from "../ui";
import { CopyIcon, ExternalIcon } from "./Icons";

function shiftDate(iso: string, delta: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + delta);
  return d.toISOString().slice(0, 10);
}

const ESTIMATE_OPTIONS = [
  { value: "15", label: "15 min" },
  { value: "30", label: "30 min" },
  { value: "45", label: "45 min" },
  { value: "60", label: "60 min" },
  { value: "90", label: "90 min" },
  { value: "120", label: "120 min" },
];

export function DelegationAccessDrawer() {
  const { state, t, run, toast } = useApp();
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
  const [passcodeInput, setPasscodeInput] = useState("");
  const [pickedUser, setPickedUser] = useState(mergedDirectory[0]?.username ?? "");
  const [grantView, setGrantView] = useState(true);
  const [grantTier, setGrantTier] = useState<"free_busy" | "full">("free_busy");
  const [grantTrips, setGrantTrips] = useState(false);
  const [grantPropose, setGrantPropose] = useState(true);

  useEffect(() => {
    if (!pickedUser && mergedDirectory.length > 0) setPickedUser(mergedDirectory[0].username);
  }, [mergedDirectory, pickedUser]);

  const portalUrl = `${window.location.origin}${settings.link_path}`;

  async function patchSettings(body: Record<string, unknown>, okToast?: string) {
    const res = await run(() => api("/api/delegation/settings", "PATCH", body));
    if (res && okToast) toast(okToast);
  }

  async function rotateLink() {
    const res = await run(() => api("/api/delegation/settings/rotate-token", "POST"));
    if (res) toast(t("delegationLinkRotated"));
  }

  async function saveGrant() {
    if (!pickedUser || (!grantView && !grantPropose)) return;
    const res = await run(() => api(`/api/delegation/grants/${encodeURIComponent(pickedUser)}`, "PUT", {
      allow_view_schedule: grantView,
      schedule_detail_tier: grantTier,
      include_trips: grantTrips,
      allow_propose: grantPropose,
    }));
    if (res) toast(t("delegationGrantSaved"));
  }

  async function revokeGrant(username: string) {
    const res = await run(() => api(`/api/delegation/grants/${encodeURIComponent(username)}`, "DELETE"));
    if (res) toast(t("delegationGrantRevoked"));
  }

  return (
    <section className="card pad stack-lg delegation-drawer">
      <div className="row-gap wrap">
        <div className="grow delegation-heading">
          <h3><ShieldCheck size={16} strokeWidth={1.65} /> {t("delegationAccessTitle")}</h3>
          <p className="muted small">{t("delegationAccessHint")}</p>
        </div>
      </div>

      <div className="delegation-split">
        <div className="delegation-pane stack">
          <div className="row-gap wrap">
            <strong className="grow">{t("delegationLinkTitle")}</strong>
            <label className="switch">
              <input
                type="checkbox"
                checked={settings.link_enabled}
                onChange={(e) => void patchSettings({ link_enabled: e.target.checked })}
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
                onClick={() => {
                  navigator.clipboard?.writeText(portalUrl).catch(() => undefined);
                  toast(t("copied"));
                }}
              >
                <CopyIcon size={13} /> {t("copy")}
              </button>
              <a className="btn sm" href={settings.link_path} target="_blank" rel="noopener noreferrer">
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
                if (passcodeInput.trim().length < 4) return;
                void patchSettings({ passcode: passcodeInput.trim() }, t("delegationPasscodeSaved")).then(() => setPasscodeInput(""));
              }}
            >
              <input
                type="password"
                value={passcodeInput}
                onChange={(e) => setPasscodeInput(e.target.value)}
                placeholder={t("delegationPasscodePh")}
                aria-label={t("delegationPasscodeLabel")}
                maxLength={64}
              />
              <button className="btn sm primary" disabled={passcodeInput.trim().length < 4}>{t("delegationSavePasscode")}</button>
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
                  onChange={setPickedUser}
                  options={mergedDirectory.map((u) => ({
                    value: u.username,
                    label: `${u.display_name} (@${u.username}) · ${u.timezone.city}${u.isFriend ? ` · ${t("connBadgePlatform")}` : ""}`,
                  }))}
                />
              </div>
              <div className="row-gap wrap">
                <label className="switch">
                  <input type="checkbox" checked={grantView} onChange={(e) => setGrantView(e.target.checked)} />
                  {t("delegationPeerViewShort")}
                </label>
                <label className="switch">
                  <input type="checkbox" checked={grantTrips} onChange={(e) => setGrantTrips(e.target.checked)} disabled={!grantView} />
                  {t("delegationPeerTripsShort")}
                </label>
                <label className="switch">
                  <input type="checkbox" checked={grantPropose} onChange={(e) => setGrantPropose(e.target.checked)} />
                  {t("delegationPeerProposeShort")}
                </label>
              </div>
              <div className="row-gap wrap">
                {grantView && (
                  <Seg
                    value={grantTier}
                    label={t("delegationTierLabel")}
                    onChange={setGrantTier}
                    options={[
                      { id: "free_busy", label: t("delegationTierBusy") },
                      { id: "full", label: t("delegationTierFull") },
                    ]}
                  />
                )}
                <button type="button" className="btn sm primary" disabled={!pickedUser || (!grantView && !grantPropose)} onClick={() => void saveGrant()}>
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
                    aria-label={`${t("delegationRevoke")} ${g.display_name}`}
                    onClick={() => void revokeGrant(g.username)}
                  >
                    <Trash2 size={13} strokeWidth={1.65} /> {t("delegationRevoke")}
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}

export function PeerSchedulesDrawer() {
  const { state, locale, t, b, toast } = useApp();
  const peers = state.delegation.shared_with_me;
  const [selected, setSelected] = useState(peers[0]?.username ?? "");
  const [weekStart, setWeekStart] = useState("");
  const [data, setData] = useState<SharedScheduleData | null>(null);
  const [loading, setLoading] = useState(false);

  const [kind, setKind] = useState<"schedule" | "task">("schedule");
  const [title, setTitle] = useState("");
  const [dateVal, setDateVal] = useState(state.today);
  const [startVal, setStartVal] = useState("10:00");
  const [endVal, setEndVal] = useState("11:00");
  const [priority, setPriority] = useState<"P0" | "P1" | "P2">("P1");
  const [dueDate, setDueDate] = useState("");
  const [estimateMin, setEstimateMin] = useState("30");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (peers.length > 0 && !peers.some((p) => p.username === selected)) {
      setSelected(peers[0].username);
    }
  }, [peers, selected]);

  const fetchPeer = useCallback(async () => {
    if (!selected) return;
    setLoading(true);
    try {
      const qs = weekStart ? `?start_date=${encodeURIComponent(weekStart)}` : "";
      const res = await api<SharedScheduleData>(`/api/delegation/peers/${encodeURIComponent(selected)}/schedule${qs}`);
      setData(res);
    } catch {
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [selected, weekStart]);

  useEffect(() => {
    void fetchPeer();
  }, [fetchPeer, state.revision]);

  async function submitPeerProposal() {
    if (!selected || !title.trim()) return;
    if (kind === "schedule" && (!dateVal || !startVal || !endVal)) return;
    setBusy(true);
    try {
      await api(`/api/delegation/peers/${encodeURIComponent(selected)}/propose`, "POST", {
        kind,
        title: title.trim(),
        note: note.trim(),
        date: kind === "schedule" ? dateVal : "",
        start: kind === "schedule" ? startVal : "",
        end: kind === "schedule" ? endVal : "",
        proposer_tz: kind === "schedule" ? state.timezones.home.tz : "",
        priority,
        due_date: kind === "task" ? dueDate : "",
        estimate_min: Number(estimateMin) || 30,
      });
      toast(t("proposeSentToast"));
      setTitle("");
      setNote("");
    } catch {
      toast(t("actionFailed"));
    } finally {
      setBusy(false);
    }
  }

  const nowMs = useNowTick();
  const hostTz = data ? liveTzSnap(data.host.timezone, nowMs) : null;
  const weekdayFmt = new Intl.DateTimeFormat(locale, { weekday: "short", timeZone: "UTC" });
  const dateFmt = new Intl.DateTimeFormat(locale, { month: "short", day: "numeric", timeZone: "UTC" });

  return (
    <section className="card pad stack-lg delegation-drawer">
      <div className="row-gap wrap">
        <div className="grow delegation-heading">
          <h3><Users size={16} strokeWidth={1.65} /> {t("peerSchedulesTitle")}</h3>
          <p className="muted small">{t("peerSchedulesHint")}</p>
        </div>
        {peers.length > 0 && (
          <Select
            ariaLabel={t("peerSelectHost")}
            value={selected}
            onChange={(next) => { setSelected(next); setWeekStart(""); }}
            options={peers.map((p) => ({ value: p.username, label: `${p.display_name} · ${tzCity(p.timezone, locale)} ${p.timezone.local_time}` }))}
          />
        )}
      </div>

      {peers.length === 0 && <Empty>{t("peerSchedulesEmpty")}</Empty>}

      {peers.length > 0 && loading && !data && <div className="muted small" role="status">{t("weekLoading")}</div>}

      {data && (
        <div className="stack-lg">
          <div className="row-gap wrap">
            {hostTz && (
              <span className="badge tnum">
                <TzDot state={hostTz.state} /> {data.host.display_name} · {tzCity(hostTz, locale)} {hostTz.local_time} ({hostTz.offset})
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
                <button type="button" className="btn sm ghost" aria-label={t("previousWeek")} onClick={() => setWeekStart(shiftDate(data.start_date, -7))}>
                  <ChevronLeft size={15} strokeWidth={1.65} />
                </button>
                <button type="button" className="btn sm" onClick={() => setWeekStart("")}>{t("thisWeek")}</button>
                <button type="button" className="btn sm ghost" aria-label={t("nextWeek")} onClick={() => setWeekStart(shiftDate(data.start_date, 7))}>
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

          {data.permissions.allow_view_schedule ? (
            <div className="shared-week-grid">
              {data.days.map((day) => {
                const dt = new Date(`${day.date}T00:00:00Z`);
                return (
                  <article key={day.date} className="shared-day-card">
                    <header className="shared-day-head">
                      <strong>{weekdayFmt.format(dt)}</strong>
                      <time dateTime={day.date} className="tnum muted small">{dateFmt.format(dt)}</time>
                    </header>
                    {day.blocks.length > 0 ? (
                      <ul className="shared-blocks">
                        {day.blocks.map((blk) => (
                          <li key={blk.id} className="shared-block" data-kind={blk.kind}>
                            <span className="tnum">{blk.viewer_start}–{blk.viewer_end} {data.viewer_city}</span>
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
                              className="chip pick tnum"
                              onClick={() => {
                                setKind("schedule");
                                setDateVal(day.date);
                                setStartVal(sl.viewer_start);
                                setEndVal(sl.viewer_end);
                              }}
                            >
                              {sl.viewer_start}–{sl.viewer_end}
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

          {data.permissions.allow_propose && (
            <form
              className="delegation-pane stack"
              onSubmit={(e) => {
                e.preventDefault();
                void submitPeerProposal();
              }}
            >
              <div className="row-gap wrap">
                <strong className="grow">{t("proposeSectionTitle", { name: data.host.display_name })}</strong>
                <Seg
                  value={kind}
                  label={t("proposeSectionTitle", { name: data.host.display_name })}
                  onChange={setKind}
                  options={[
                    { id: "schedule", label: t("proposeKindSchedule") },
                    { id: "task", label: t("proposeKindTask") },
                  ]}
                />
              </div>
              <input
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder={t("proposeTitlePh")}
                aria-label={t("proposeTitlePh")}
                maxLength={120}
                required
              />
              {kind === "schedule" ? (
                <div className="delegation-time-grid">
                  <label className="field">
                    <span>{t("proposeDateLabel")}</span>
                    <input type="date" value={dateVal} onChange={(e) => setDateVal(e.target.value)} required />
                  </label>
                  <label className="field">
                    <span>{t("start")}</span>
                    <input type="time" value={startVal} onChange={(e) => setStartVal(e.target.value)} required />
                  </label>
                  <label className="field">
                    <span>{t("end")}</span>
                    <input type="time" value={endVal} onChange={(e) => setEndVal(e.target.value)} required />
                  </label>
                </div>
              ) : (
                <div className="delegation-time-grid">
                  <div className="field">
                    <span>{t("priority")}</span>
                    <Select
                      ariaLabel={t("priority")}
                      value={priority}
                      onChange={(v) => setPriority(v as "P0" | "P1" | "P2")}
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
                      onChange={setEstimateMin}
                      options={ESTIMATE_OPTIONS}
                    />
                  </div>
                  <label className="field">
                    <span>{t("proposeDueLabel")}</span>
                    <input type="date" value={dueDate} onChange={(e) => setDueDate(e.target.value)} />
                  </label>
                </div>
              )}
              <div className="form-row">
                <input
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder={t("proposeNotePh")}
                  aria-label={t("proposeNotePh")}
                  maxLength={240}
                />
                <button className="btn primary sm" disabled={busy || !title.trim() || (kind === "schedule" && (!dateVal || !startVal || !endVal))}>
                  <Send size={13} strokeWidth={1.65} /> {t("proposeSubmit")}
                </button>
              </div>
            </form>
          )}
        </div>
      )}
    </section>
  );
}
