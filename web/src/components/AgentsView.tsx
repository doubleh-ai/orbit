import { CabinSectionNav } from "./CabinSectionNav";
import { useEffect, useState, type FormEvent, type KeyboardEvent } from "react";
import { ArrowUpRight, Check, ChevronLeft, ChevronRight, Download, Pencil, ZoomIn } from "lucide-react";
import { api, ApiError } from "../api";
import { expectedSettings, versionHeader } from "../preferenceSync";
import { QuietHours } from "./QuietHours";
import { assistantOf } from "../assistant";
import { useAgentPage, useApp, useRecordTarget, type GoogleTarget } from "../ctx";
import { GoogleConnections } from "./GoogleConnections";
import { GOOGLE_CONNECTIONS_OPEN } from "../googleAvailability";
import { TripVisibilityPreference } from "./TripFileVisibility";
import { tzCity } from "../time";
import type { Agent, Channel, LedgerEntry } from "../types";
import { livePushStatus } from "../directPush";
import { Modal, Seg, Select, Switch } from "../ui";
import { useUiState } from "../uiCache";
import { CompanionThumbnail, MascotAvatar } from "./MascotAvatar";
import { CopyIcon } from "./Icons";
import { MemoryDuty } from "./MemoryDuty";
import { PwaCenterCard } from "./PwaCenterCard";
import { useActionBus } from "./OrbitActionBus";
import "./ConversationPicker.css";
import "./AgentsView.css";

type Tab = "seats" | "finops" | "time" | "memory";

// Keep failures next to the affected control, including while retrying a draft.
function useSettingsPatch() {
  const { reload } = useApp();
  return async (path: string, body: object) => {
    try {
      await api(path, "PATCH", body);
      await reload();
      return true;
    } catch {
      return false;
    }
  };
}

function navigateSettings(event: KeyboardEvent<HTMLDivElement>) {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
  const button = event.target as HTMLElement;
  const group = button.closest(".seg");
  if (!group || !button.matches("button")) return;
  const items = Array.from(group.querySelectorAll<HTMLButtonElement>("button:enabled"));
  const index = items.indexOf(button as HTMLButtonElement);
  if (index < 0) return;
  const next = event.key === "ArrowRight" ? index + 1 : event.key === "ArrowLeft" ? index - 1 :
    event.key === "Home" ? 0 : event.key === "End" ? items.length - 1 : null;
  if (next === null) return;
  event.preventDefault();
  const target = items[(next + items.length) % items.length];
  target.focus();
  // Navigation can change pages. A preference (especially autonomy) still needs Enter or Space.
  if (group.closest(".agent-section-list")) target.click();
}

function IllustratedPicker({ agent, onClose }: { agent: Agent; onClose: () => void }) {
  const { state, t, b, offline } = useApp();
  const saveSettings = useSettingsPatch();
  const animals = state.mascots.animals;
  const [preview, setPreview] = useState(agent.animal_id);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const index = Math.max(0, animals.findIndex((item) => item.id === preview));
  const selected = animals[index];
  if (!selected) return null;
  const current = selected.id === agent.animal_id;
  const choose = (id: string) => {
    setFailed(false);
    setPreview(id);
  };
  const step = (by: number) => choose(animals[(index + by + animals.length) % animals.length].id);
  async function apply() {
    if (offline || saving || current) return;
    setFailed(false);
    setSaving(true);
    const success = await saveSettings(`/api/agents/${agent.id}`, { animal_id: selected.id });
    setSaving(false);
    if (success) onClose();
    else setFailed(true);
  }
  return (
    <Modal title={t("illustratedPick", { name: agent.name })} closeLabel={t("close")} onClose={() => { if (!saving) onClose(); }}>
      <div className="illustrated-picker" onKeyDown={(event) => {
        if (saving || event.altKey || event.ctrlKey || event.metaKey) return;
        const next = event.key === "ArrowRight" ? index + 1 : event.key === "ArrowLeft" ? index - 1 :
          event.key === "Home" ? 0 : event.key === "End" ? animals.length - 1 : null;
        if (next === null) return;
        event.preventDefault();
        const target = (next + animals.length) % animals.length;
        choose(animals[target].id);
        event.currentTarget.querySelectorAll<HTMLButtonElement>(".animal")[target]?.focus();
      }}>
        <div className="illustrated-stage">
          <button type="button" className="icon-btn" aria-label={t("previousAnimal")} disabled={saving} onClick={() => step(-1)}><ChevronLeft size={18} /></button>
          <div className="companion-closeup">
            <MascotAvatar key={selected.id} animal={selected.id} name={b(selected.name)} variant="full"
              shape="floating" size={320} ring={false} motionMode="closeup" />
          </div>
          <button type="button" className="icon-btn" aria-label={t("nextAnimal")} disabled={saving} onClick={() => step(1)}><ChevronRight size={18} /></button>
        </div>
        <div className="illustrated-caption" aria-live="polite" aria-atomic="true">
          <strong>{b(selected.name)}</strong>
          <span>{String(index + 1).padStart(2, "0")} / {animals.length}</span>
        </div>
        <div className="animals" role="group" aria-label={t("pickAnimal")}>
          {animals.map((a) => (
            <button key={a.id} type="button" className="animal" title={b(a.name)} disabled={saving}
              autoFocus={current && selected.id === a.id} tabIndex={selected.id === a.id ? 0 : -1}
              aria-pressed={selected.id === a.id} data-on={selected.id === a.id} onClick={() => choose(a.id)}>
              <CompanionThumbnail animal={a.id} alt={b(a.name)} width={40} height={40} />
            </button>
          ))}
        </div>
        {failed && <p className="settings-error" role="alert">{t("accountPrefUnknown")}</p>}
        <div className="illustrated-actions">
          <button type="button" className="btn" onClick={onClose} disabled={saving}>{t("close")}</button>
          <button type="button" className={current ? "btn" : "btn primary"} onClick={apply} disabled={offline || saving || current}>
            <Check size={15} />{current ? t("currentAnimal") : t("applyAnimal", { name: agent.name })}
          </button>
        </div>
      </div>
    </Modal>
  );
}

function AssistantProfile({ agent }: { agent: Agent }) {
  const { state, t, b, skin, offline } = useApp();
  const saveSettings = useSettingsPatch();
  const [save, setSave] = useState<"saving" | "failed" | null>(null);
  const busy = save === "saving";
  async function changeGear(gear: string) {
    if (busy || offline || gear === agent.gear) return;
    setSave("saving");
    const ok = await saveSettings(`/api/agents/${agent.id}`, { autonomy_gear: gear });
    setSave(ok ? null : "failed");
  }
  const [closeup, setCloseup] = useState(false);
  const curAnimal = state.mascots.animals.find((a) => a.id === agent.animal_id);
  const minimal = skin === "minimal";
  const closeupLabel = t("storyCloseup", { name: curAnimal ? b(curAnimal.name) : agent.name });
  const portrait = (
    <MascotAvatar
      url={agent.avatar_url}
      animal={agent.animal_id}
      variant="full"
      motionMode="still"
      shape="medallion"
      name={agent.name}
      size={minimal ? 42 : 82}
      status="idle"
    />
  );
  return (
    <article className="card seat" data-assistant={agent.slug} data-edition={minimal ? undefined : "story"}>
      <header>
        {!minimal ? (
          <button type="button" className="seat-portrait" aria-label={closeupLabel} title={closeupLabel}
            aria-haspopup="dialog" onClick={() => setCloseup(true)}>
            {portrait}
            <span><ZoomIn size={13} aria-hidden="true" /></span>
          </button>
        ) : portrait}
        <div className="grow seat-meta">
          <div className="row-gap wrap">
            <h3>{agent.name}</h3>
            <span className="muted small">{t("assistantRole")}</span>
          </div>
          {!minimal && <div className="seat-appearance">
            {curAnimal && <span>{b(curAnimal.name)}</span>}
            <button type="button" className="seat-toggle" aria-haspopup="dialog" onClick={() => setCloseup(true)}>
              {t("browseIllustrations")}<ArrowUpRight size={14} aria-hidden="true" />
            </button>
          </div>}
        </div>
        <p className="seat-about">{t("assistantAbout")}</p>
      </header>
      <section className="assistant-setting assistant-permissions" aria-label={t("gear")}>
        <strong>{t("gear")}</strong>
        <fieldset disabled={busy || offline} aria-busy={busy}>
          <Seg value={agent.gear} label={t("gear")} onChange={changeGear}
            options={(["shadow", "copilot", "autopilot"] as const).map((g) => ({ id: g, label: t(`gear_${g}`) }))} />
        </fieldset>
        <p className="small muted" aria-live="polite">{t(`gearHint_${agent.gear}`)}</p>
      </section>
      {save === "failed" && <p className="settings-error" role="alert">{t("accountPrefUnknown")}</p>}
      {closeup && !minimal && <IllustratedPicker agent={agent} onClose={() => setCloseup(false)} />}
    </article>
  );
}

export function AgentsView() {
  const { state, t, b, locale, offline, setHome, setSecondary, openQuickImport, toast, skin, setSkin, minimalTone, setMinimalTone, deviceSkinPin, setDeviceSkinPin } = useApp();
  const actionBus = useActionBus();
  const [tab, setTab] = useUiState<Tab>(state.user.id, "agents.tab", "seats");
  useAgentPage({ tab });
  const assistant = assistantOf(state.agents);
  const [editRouteSeat, setEditRouteSeat] = useState<Agent | null>(null);
  const [webhook, setWebhook] = useState<WebhookDraft | null>(null);
  const [showFeed, setShowFeed] = useState(false);
  const [googleRequest, setGoogleRequest] = useState<GoogleTarget>();

  useEffect(() => {
    const openMemory = () => setTab("memory");
    const openAssistant = () => setTab("seats");
    window.addEventListener("orbit:focus-memory", openMemory);
    window.addEventListener("orbit:focus-assistant", openAssistant);
    return () => {
      window.removeEventListener("orbit:focus-memory", openMemory);
      window.removeEventListener("orbit:focus-assistant", openAssistant);
    };
  }, [setTab]);

  useEffect(() => {
    // A bookmarked link may change only the hash while Settings is mounted.
    if (GOOGLE_CONNECTIONS_OPEN) return;
    const consumeLink = () => {
      if (!window.location.hash.startsWith("#agents?google=")) return;
      setTab("time");
      history.replaceState(history.state, "", "#agents");
    };
    window.addEventListener("hashchange", consumeLink);
    return () => window.removeEventListener("hashchange", consumeLink);
  }, [setTab]);

  useEffect(() => {
    if (window.location.hash.startsWith("#agents?google=")) {
      setTab("time");
      return;
    }
    try {
      const f = sessionStorage.getItem("orbit.focus_agents_tab") as Tab | null;
      if (f && ["seats", "finops", "time", "memory"].includes(f)) {
        sessionStorage.removeItem("orbit.focus_agents_tab");
        setTab(f);
      }
    } catch { /* ignore */ }
  }, []);
  useRecordTarget("agents", target => {
    if (target.kind === "google") {
      setTab("time");
      setGoogleRequest(target);
      return;
    }
    if (target.kind === "notifications") {
      setTab("time");
      return ".settings-view .pwa-card";
    }
    setTab("memory");
    return `.memory-bank [data-memory-id="${CSS.escape(target.id)}"]`;
  });
  const tz = state.timezones;
  const icsUrl = !offline && state.user.ics_path ? `${window.location.origin}${state.user.ics_path}` : "";
  useEffect(() => { if (!icsUrl) setShowFeed(false); }, [icsUrl]);
  const totalToday = state.agents.reduce((acc, a) => acc + a.today_cost_cny, 0);
  const effectiveModel = assistant?.effective_model || assistant?.primary_model || state.llm_gateway.model;
  const origin = assistant?.primary_model ? t("modelPersonal")
    : state.llm_gateway.model_origin === "ops" ? t("modelOps")
    : state.llm_gateway.model_origin === "environment" ? t("modelEnv") : t("modelDefault");
  const copy = async () => {
    if (!icsUrl) return;
    try {
      await navigator.clipboard.writeText(icsUrl);
      toast(t("copied"));
    } catch {
      setShowFeed(true);
      toast(t("settingsCopyManual"), { dismissOnAction: true });
    }
  };
  return (
    <div className="stack-lg settings-view" onKeyDown={navigateSettings}>
      <div className="agents-nav row-gap wrap">
        <CabinSectionNav><div className="agent-section-list"><Seg value={tab} label={t("navAgents")} onChange={setTab} options={[
          { id: "seats", label: t("tabSeats"), shortLabel: t("agentSeatsCompact") },
          { id: "time", label: t("tabTime"), shortLabel: t("agentTimeCompact") },
          { id: "memory", label: t("tabMemoryDuty"), shortLabel: t("agentMemoryCompact") },
          { id: "finops", label: t("agentAdvancedTab") },
        ]} /></div></CabinSectionNav>
      </div>

      {tab === "memory" && <MemoryDuty />}

      {tab === "seats" && (assistant ? (
        <div className="seats assistant-profile stack">
          <AssistantProfile key={assistant.id} agent={assistant} />
        </div>
      ) : <p role="status">{t("assistantUnavailable")}</p>)}

      {tab === "finops" && (
        <div className="stack-lg">
          <section className="card pad stack">
            <div className="row-gap wrap">
              <h3 className="grow">{t("agentActionMode")}</h3>
              <Seg value={actionBus.execMode} label={t("agentActionMode")} onChange={actionBus.setExecMode}
                options={[{ id: "fast", label: t("execFast") }, { id: "guided", label: t("execGuided") }]} />
            </div>
            <p className="small muted">{t(actionBus.execMode === "guided" ? "execGuidedHint" : "execFastHint")}</p>
            {actionBus.execMode === "guided" && <p className="small muted">{t("agentActionNote")}</p>}
          </section>
          <section className="card pad stack">
            <div className="row-gap wrap">
              <h3 className="grow">{t("finops")}</h3>
              {assistant && <button type="button" className="btn sm" onClick={() => setEditRouteSeat(assistant)}>
                <Pencil size={14} strokeWidth={1.65} aria-hidden="true" />{t("seatEditRoute")}
              </button>}
            </div>
            <div className="assistant-finops">
              <div>
                <span className="muted small">{t("assistantActiveModel")}</span>
                <strong className="tnum">{modelName(effectiveModel) || b(state.llm_gateway.label)}</strong>
                <small className="muted">
                  {state.llm_gateway.mode === "local_planner" ? b(state.llm_gateway.label)
                    : [b(state.llm_gateway.label), origin, state.llm_gateway.provider].join(" · ")}
                </small>
              </div>
              <div>
                <span className="muted small">{t("finopsTotalToday")}</span>
                <strong className="tnum">¥{totalToday.toFixed(3)}</strong>
                {assistant && totalToday > assistant.today_cost_cny && <small className="muted">{t("assistantOtherCosts")}</small>}
              </div>
              <div>
                <span className="muted small">{t("budgetMonth")}</span>
                <strong className="tnum">{assistant ? "¥" + assistant.monthly_budget_cny.toFixed(2) : "—"}</strong>
              </div>
            </div>
            {editRouteSeat && <SeatRouteModal agent={editRouteSeat} onClose={() => setEditRouteSeat(null)} />}
            {state.llm_ledger.length > 0 && (
              <div className="stack">
                <h4 className="small muted">{t("recentLedger")}</h4>
                <div className="list">
                  {state.llm_ledger.slice(0, 6).map((r) => (
                    <div key={r.id} className="list-row assistant-cost-row">
                      <ModelReceipt row={r} />
                      <span className="grow small">{r.summary}</span>
                      <span className="small tnum">¥{r.cost_cny.toFixed(4)}</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      {tab === "time" && <GoogleConnections key={state.user.id} request={googleRequest} onHandled={setGoogleRequest}/>}
      {tab === "time" && (
        <div className="grid-2 settings-grid">
          <div className="stack-lg">
            <section className="card pad stack settings-zones">
              <h3>{t("zonesTitle")}</h3>
              <div className="field"><span>{t("homeZone")}</span>
                <Select ariaLabel={t("homeZone")} disabled={offline} value={tz.home.tz} onChange={setHome} options={tz.catalog.map((c) => ({ value: c.tz, label: `${tzCity(c, locale)} · ${c.tz} · ${c.offset}` }))} />
              </div>
              <div className="field"><span>{t("secondaryZone")}</span>
                <Select ariaLabel={t("secondaryZone")} disabled={offline} value={tz.secondary.tz} onChange={setSecondary} options={tz.catalog.map((c) => ({ value: c.tz, label: `${tzCity(c, locale)} · ${c.tz} · ${c.offset}` }))} />
              </div>
              <QuietHours />
              <div className="field">{t("icsTitle")}
                <div className="row-gap wrap">
                  <button type="button" className="btn sm" disabled={!icsUrl} onClick={copy}><CopyIcon size={14} /> {t("copy")}</button>
                  <button type="button" className="btn sm ghost" disabled={!icsUrl} aria-expanded={showFeed}
                    onClick={() => setShowFeed(!showFeed)}>{t(showFeed ? "settingsHideFeed" : "settingsShowFeed")}</button>
                </div>
                {icsUrl && showFeed && <input readOnly aria-label={t("icsTitle")} value={icsUrl} onFocus={(e) => e.target.select()} />}
                <small className="muted">{t(icsUrl ? "icsHint" : "settingsLinkOffline")}</small>
              </div>
            </section>
            <NotificationSettings draft={webhook} setDraft={setWebhook} />
          </div>
          <div className="stack-lg">
            <section className="card pad stack">
              <h3>{t("skinSyncTitle")}</h3>
              <p className="muted small">{t("skinSyncHint")}</p>
              <div className="field"><span>{t("skinLabel")}</span>
                <Seg
                  value={skin}
                  label={t("skinLabel")}
                  onChange={setSkin}
                  options={[
                    { id: "companion", label: t("skinCompanion") },
                    { id: "minimal", label: t("skinMinimal") },
                  ]}
                />
              </div>
              {skin === "minimal" && (
                <div className="field"><span>{t("minimalToneLabel")}</span>
                  <Seg
                    value={minimalTone}
                    label={t("minimalToneLabel")}
                    onChange={setMinimalTone}
                    options={[
                      { id: "graphite", label: t("minimalToneGraphite") },
                      { id: "stone", label: t("minimalToneStone") },
                    ]}
                  />
                </div>
              )}
              <div className="field"><span>{t("skinScopeLabel")}</span>
                <Seg
                  value={deviceSkinPin ? "device" : "account"}
                  label={t("skinScopeLabel")}
                  onChange={(scope) => setDeviceSkinPin(scope === "device" ? skin : null)}
                  options={[
                    { id: "account", label: t("skinScopeAccount") },
                    { id: "device", label: t("skinScopeDevice") },
                  ]}
                />
              </div>
            </section>
            <section className="card pad stack">
              <h3>{t("dataSovereignty")}</h3>
              <TripVisibilityPreference />
              <div>
                <a className="btn" href="/api/me/export.json" download>
                  <Download size={16} strokeWidth={1.65} aria-hidden="true" /> {t("exportMyData")}
                </a>
              </div>
            </section>
            <PwaCenterCard onOpenQuickImport={openQuickImport} onShowPushSettings={() => {
              const row = document.getElementById("device-notifications");
              row?.scrollIntoView({ block: "center" });
              (row?.querySelector<HTMLInputElement>("input[role=switch]:enabled") ?? row)?.focus({ preventScroll: true });
            }} />
          </div>
        </div>
      )}
    </div>
  );
}

type WebhookDraft = { id: number; version: string; original: string; value: string };
type BriefingResult = { results: { provider: string; status: string; outcome?: string; log_id?: number }[] };

function validEndpoint(value: string) {
  if (!value) return true;
  try {
    const url = new URL(value);
    return /^https?:\/\//.test(value) && !!url.hostname && !/\s/.test(value);
  } catch { return false; }
}

function NotificationSettings({ draft, setDraft }: {
  draft: WebhookDraft | null; setDraft: React.Dispatch<React.SetStateAction<WebhookDraft | null>>;
}) {
  const { state, t, reload, offline, locale, toast } = useApp();
  const policy = state.notification_policy;
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const [receipt, setReceipt] = useState<BriefingResult | null>(null);
  useEffect(() => {
    if (!receipt) return;
    const results = receipt.results.map(item => {
      const status = item.outcome ?? item.status;
      const outcome = livePushStatus(status, item.log_id, state.notification_logs);
      return status === outcome ? item : { ...item, outcome };
    });
    if (results.some((item, i) => item !== receipt.results[i])) {
      setReceipt(current => current === receipt ? { results } : current);
    }
  }, [receipt, state.notification_logs]);
  const locked = offline || busy;
  const edited = state.channels.find(c => c.id === draft?.id);
  const changed = !!draft && (!edited || (!edited.enabled && edited.provider !== "webpush") ||
    edited.version !== draft.version || failure === "settingsConflict");
  const value = draft?.value.trim() ?? "";
  const invalid = !validEndpoint(value);
  // Offline snapshots from older builds can still contain intermediate audit events.
  const logs = state.notification_logs.filter(log => !["attempting", "retry_pending"].includes(log.status));
  const earlier = logs.slice(3);
  const needsReview = (status: string) => ["delivery_unknown", "failed", "webpush_error", "browser_rejected"].includes(status);
  const reviewCount = earlier.filter(log => needsReview(log.status)).length;
  const statusLabel = (status: string) => [
    "retry_pending", "delivery_unknown", "summary_queued", "failed", "accepted", "delivered_local", "attempting", "expired",
    "cancelled", "delivered_direct", "delivered_webpush", "webpush_error", "device_fetched",
    "browser_accepted", "browser_rejected",
  ].includes(status) ? t(`care_${status}`) : t("careStatusUnavailable");
  function receiptRow(log: typeof logs[number]) {
    const status = log.status === "accepted" && log.detail === "queued (direct)" ? "delivered_direct" : log.status;
    const sent = new Date(log.created_at * 1000);
    return <li key={log.id}>
      <div className="delivery-heading">
        <strong>{log.device_label || log.provider}</strong>
        <span className={needsReview(status) ? "settings-error" : "muted"}>{statusLabel(status)}</span>
      </div>
      <span>{log.title}</span>
      <small className="muted">
        <time dateTime={sent.toISOString()}>{sent.toLocaleString(locale, {
          timeZone: state.timezones.home.tz, timeZoneName: "short", month: "short", day: "numeric",
          hour: "2-digit", minute: "2-digit",
        })}</time>
        {(log.attempts ?? 0) > 1 && <> · {t("careAttempts", { count: log.attempts! })}</>}
      </small>
      {needsReview(status) && <small>{t(status === "delivery_unknown" ? "careUnknownHelp"
        : status === "browser_rejected" ? "careBrowserHelp" : "careHelp")}</small>}
    </li>;
  }

  async function update(path: string, body: object, headers: Record<string, string>, saveDraft = false) {
    if (locked) return;
    setBusy(true);
    setFailure("");
    setReceipt(null);
    try {
      await api(path, "PATCH", body, headers);
      await reload();
      if (saveDraft) {
        setDraft(current => current === draft ? null : current);
        toast(t("settingsSaved"), { dismissOnAction: true });
      }
    } catch (error) {
      const conflict = error instanceof ApiError && error.status === 412;
      setFailure(conflict ? "settingsConflict" : "accountPrefUnknown");
      if (conflict) await reload();
    } finally {
      setBusy(false);
    }
  }
  function savePolicy(patch: Partial<NonNullable<typeof policy>>) {
    if (policy) void update("/api/notifications/policy", patch, expectedSettings(policy, patch));
  }
  async function testBriefing() {
    if (locked || draft) return;
    setBusy(true);
    setReceipt(null);
    setFailure("");
    try {
      const result = await api<BriefingResult>("/api/notifications/test-briefing", "POST", undefined,
        versionHeader(state.briefing_version));
      setReceipt(result);
    } catch (error) {
      if (error instanceof ApiError && error.status === 409 && error.message === "notification test in progress") {
        setFailure("notificationTestBusy");
      } else setFailure(error instanceof ApiError && error.status === 412 ? "briefingChanged" : "briefingUnknown");
    } finally {
      await reload();
      setBusy(false);
    }
  }
  function edit(channel: Channel | null) {
    const url = channel?.webhook_url ?? "";
    setDraft(channel && { id: channel.id, version: channel.version, original: url, value: url });
    setFailure("");
    setReceipt(null);
  }
  return (
    <section className="card pad stack channels-card" aria-busy={busy}>
      <div className="row-gap wrap">
        <h3 className="grow">{t("channelsTitle")}</h3>
        <button type="button" className="btn sm" disabled={locked || !!draft} onClick={testBriefing}>{t("testBriefing")}</button>
      </div>
      {receipt && (
        <div className="settings-receipt small" role="status">
          <strong>{t("careTestSnapshot")}</strong>
          {receipt.results.length ? receipt.results.map((item, index) => (
            <div key={index}><strong>{item.provider}</strong> · {statusLabel(item.outcome ?? item.status)}</div>
          )) : t("settingsNoChannels")}
        </div>
      )}
      {policy && <div className="stack channel-policy">
        <label className="switch">{t("settingsFocusDnd")}
          <Switch label={t("settingsFocusDnd")} disabled={locked || !!draft} checked={state.user.focus_dnd}
            onChange={(focus_dnd) => void update("/api/me/preferences", { focus_dnd }, expectedSettings(state.user, { focus_dnd }))} />
        </label>
        <label className="switch">{t("careSummary")}
          <Switch label={t("careSummary")} disabled={locked || !!draft} checked={policy.summary_only}
            onChange={(summary_only) => savePolicy({ summary_only })} />
        </label>
        <div className="field"><span>{t("careUrgent")}</span>
          <Select ariaLabel={t("careUrgent")} disabled={locked || !!draft} value={policy.urgent}
            onChange={(v) => savePolicy({ urgent: v as typeof policy.urgent })}
            options={["all", "travel", "none"].map((v) => ({ value: v, label: t(`care_${v}`) }))} />
        </div>
      </div>}
      {failure && !draft && <p className="settings-error" role="alert">{t(failure)}</p>}
      <small className="muted">{t("webhookFallback")}</small>
      {state.channels.map((c) => {
        const path = "/api/channels/" + c.id;
        const devices = c.provider === "webpush";
        const label = devices ? t("settingsDeviceNotifications") : c.label;
        // Existing custom hooks remain editable even while devices are paused.
        const canEditHook = devices ? !!c.webhook_url : c.enabled;
        return (
          <div key={c.id} className="list-row settings-channel" id={devices ? "device-notifications" : undefined}
            tabIndex={devices ? -1 : undefined}>
            <label className="switch"><Switch label={label + " · " + t("enabled")} disabled={locked || !!draft}
              checked={c.enabled} onChange={(enabled) => void update(path, { enabled }, versionHeader(c.version))} />
              <strong>{label}</strong>
            </label>
            {canEditHook && c.id !== draft?.id && <button type="button" className="btn sm ghost"
              disabled={locked || !!draft} onClick={() => edit(c)}>
              {t(offline ? "settingsEditWebhook" : c.webhook_url ? "settingsEditWebhook" : "settingsSetWebhook")}
            </button>}
            {devices && <small className="muted device-channel-hint">
              {t("settingsDeviceHint")}{c.webhook_url && <> {t("settingsDeviceHook")}</>}
            </small>}
            {draft && draft.id === c.id && (
              <form className="stack settings-webhook" onSubmit={(e) => {
                e.preventDefault();
                if (!changed && !invalid && value !== draft.original) void update(path, { webhook_url: value }, versionHeader(draft.version), true);
              }}>
                <input className="webhook-in" disabled={locked || changed} autoFocus value={draft.value}
                  autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={400} inputMode="url"
                  onChange={(e) => { setFailure(""); setDraft({ ...draft, value: e.target.value }); }}
                  placeholder={t("webhookPh")} aria-label={c.label + " webhook"} aria-invalid={invalid} />
                {changed || failure || invalid ? <small role="alert" className="settings-error">
                  {t(changed ? "settingsChannelChanged" : invalid ? "settingsInvalidWebhook" : "accountPrefUnknown")}
                </small> : <small className="muted">{t(!value && draft.original
                  ? devices ? "settingsClearDeviceHook" : "settingsClearWebhook"
                  : "settingsWebhookHint")}</small>}
                <div className="row-gap end">
                  <button type="button" className="btn sm" disabled={busy} onClick={() => edit(null)}>{t("cancel")}</button>
                  <button className="btn sm primary" disabled={locked || changed || invalid || value === draft.original}>{t("save")}</button>
                </div>
              </form>
            )}
          </div>
        );
      })}
      {logs.length > 0 && <section className="delivery-history small" aria-label={t("careHistory")}>
        <h4>{t("careHistory")}</h4>
        <ul>{logs.slice(0, 3).map(receiptRow)}</ul>
        {earlier.length > 0 && <details>
          <summary>{t("careEarlier", { count: earlier.length })}
            {reviewCount > 0 && <span> · {t("careReviewCount", { count: reviewCount })}</span>}
          </summary>
          <ul>{earlier.map(receiptRow)}</ul>
        </details>}
      </section>}
    </section>
  );
}

const ASTRA = "gpt-6.3-astra";
function modelName(id = "") {
  return id === ASTRA ? "GPT-6.3 Astra" : id;
}

function ModelReceipt({ row }: { row: LedgerEntry }) {
  const { t } = useApp();
  const route = row.model_route === "fallback" ? t("modelFallback")
    : row.model_route === "vision" ? t("modelVision") : "";
  const note = row.model_source === "requested" ? t("modelAwaitReport")
    : row.requested_model && row.requested_model !== row.model ? t("modelRequestId", { model: row.requested_model }) : "";
  return <span className="small tnum muted" title={row.model_source === "reported" ? t("modelReported") : undefined}>
    {row.model}
    {(route || note) && <small className="model-receipt-note">{[route, note].filter(Boolean).join(" · ")}</small>}
  </span>;
}

function SeatRouteModal({ agent, onClose }: { agent: Agent; onClose: () => void }) {
  const { state, t, run, toast } = useApp();
  const gateway = state.llm_gateway;
  const [choice, setChoice] = useState(!agent.primary_model ? "inherit" : agent.primary_model === ASTRA ? "astra" : "custom");
  const [customModel, setCustomModel] = useState(agent.primary_model === ASTRA ? "" : agent.primary_model);
  const primaryModel = choice === "inherit" ? "" : choice === "astra" ? ASTRA : customModel.trim();
  const [fallbackModel, setFallbackModel] = useState(agent.fallback_model || "");
  const [budget, setBudget] = useState(String(agent.monthly_budget_cny ?? 10));
  const changes = {
    ...(primaryModel !== agent.primary_model && { primary_model: primaryModel }),
    ...(fallbackModel.trim() !== agent.fallback_model && { fallback_model: fallbackModel.trim() }),
    ...(Number(budget) !== agent.monthly_budget_cny && { monthly_budget_cny: Number(budget) }),
  };
  const invalid = !Object.keys(changes).length || (choice === "custom" && !primaryModel);

  async function save(e: FormEvent) {
    e.preventDefault();
    if (invalid) return;
    const ok = await run(() => api(`/api/agents/${agent.id}`, "PATCH", changes));
    if (ok) { toast(t("settingsSaved"), { dismissOnAction: true }); onClose(); }
  }

  return (
    <Modal title={`${agent.name} · ${t("seatEditRoute")}`} closeLabel={t("close")} onClose={onClose}>
      <form className="stack" onSubmit={(e) => void save(e)}>
        <div className="field">
          <span>{t("seatPrimaryModel")}</span>
          <Select ariaLabel={t("seatPrimaryModel")} value={choice} onChange={setChoice} wrapLabels options={[
            { value: "inherit", label: [t("modelFollow"), modelName(gateway.model)].filter(Boolean).join(" · ") },
            { value: "astra", label: modelName(ASTRA) },
            { value: "custom", label: t("modelCustom") },
          ]} />
          {gateway.mode === "local_planner" && <small className="muted">{t("modelOfflineHint")}</small>}
        </div>
        {choice === "custom" && <label className="field">
          <span>{t("modelIdLabel")}</span>
          <input value={customModel} onChange={(e) => setCustomModel(e.target.value)} maxLength={80} required />
        </label>}
        <label className="field">
          <span>{t("seatFallbackModel")}</span>
          <input value={fallbackModel} onChange={(e) => setFallbackModel(e.target.value)} placeholder={t("seatModelPh")} maxLength={80} />
        </label>
        <label className="field">
          <span>{t("budgetMonth")} (CNY)</span>
          <input type="number" step="0.01" min="0" max="100000" value={budget} onChange={(e) => setBudget(e.target.value)} required />
        </label>
        <div className="row-gap end">
          <button type="button" className="btn" onClick={onClose}>{t("cancel")}</button>
          <button className="btn primary" disabled={invalid}>{t("workSave")}</button>
        </div>
      </form>
    </Modal>
  );
}
