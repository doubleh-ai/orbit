import { useState, type FormEvent } from "react";
import { ChevronRight } from "lucide-react";
import { api, ApiError } from "../api";
import { useApp } from "../ctx";
import { expectedSettings } from "../preferenceSync";
import { Modal, Switch } from "../ui";
import type { UserInfo } from "../types";

function QuietEditor({ close }: { close: () => void }) {
  const { state, t, offline, reload, toast } = useApp();
  const user = state.user;
  const latest = { quiet_hours: user.quiet_hours, home_timezone: user.home_timezone };
  const [original, setOriginal] = useState(latest);
  const [start, end] = (original.quiet_hours || "23:00-08:00").split("-");
  const [from, setFrom] = useState(start);
  const [to, setTo] = useState(end);
  const [active, setActive] = useState(!!original.quiet_hours);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const value = active ? `${from}-${to}` : "";
  const changed = original.home_timezone !== user.home_timezone || original.quiet_hours !== user.quiet_hours;
  const invalid = active && (!from || !to || from === to);
  const verified = !busy && !offline && changed && !invalid && user.quiet_hours === value &&
    original.home_timezone === user.home_timezone;
  const conflict = !busy && !verified && (changed || error === "settingsConflict");
  const locked = busy || offline || conflict || verified;
  const canSave = !locked && !invalid && original.quiet_hours !== value;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!canSave) return;
    setBusy(true);
    setError("");
    try {
      const result = await api<{ user: UserInfo }>("/api/me/preferences", "PATCH", { quiet_hours: value },
        expectedSettings(original));
      if (result.user.quiet_hours !== value) throw new Error("unconfirmed");
      await reload();
      close();
      toast(t("settingsSaved"), { dismissOnAction: true });
    } catch (e) {
      const stale = e instanceof ApiError && e.status === 412;
      setError(stale ? "settingsConflict" : "accountPrefUnknown");
      await reload();
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={t("quietTitle")} closeLabel={t("close")} onClose={() => { if (!busy) close(); }}>
      <form className="stack quiet-editor" onSubmit={submit} aria-busy={busy}>
        <label className="switch">{t("quietEnable")}
          <Switch checked={active} disabled={locked} label={t("quietEnable")}
            onChange={(v) => { setActive(v); setError(""); }} />
        </label>
        {active && <>
          <div className="quiet-times">
            <label className="field"><span>{t("quietFrom")}</span>
              <input type="time" required disabled={locked} value={from} aria-invalid={invalid}
                onChange={e => { setFrom(e.currentTarget.value); setError(""); }} />
            </label>
            <label className="field"><span>{t("quietTo")}</span>
              <input type="time" required disabled={locked} value={to} aria-invalid={invalid}
                onChange={e => { setTo(e.currentTarget.value); setError(""); }} />
            </label>
          </div>
          {invalid && !conflict && <p role="alert" className="settings-error">{t("quietInvalid")}</p>}
          <div className="small muted" aria-live="polite">
            {t("homeZone")} · {original.home_timezone}
            {!invalid && from > to && <strong> · {t("quietOvernight", { time: to })}</strong>}
          </div>
        </>}
        <p className="small muted">{t(!active ? "quietDisabledHint" :
          state.notification_policy?.summary_only ? "quietDigestHint" : "quietHint")}</p>
        {active && state.notification_policy && <div className="small muted">{t("quietExceptions")} · <strong>
          {t(`care_${state.notification_policy.urgent}`)}</strong></div>}
        {verified ? <div role="status">{t("quietVerified")}</div> :
          conflict ? <p className="settings-error" role="alert">{changed ? t("quietConflict", {
            zone: user.home_timezone, range: user.quiet_hours || t("quietOff"),
          }) : t("settingsConflict")}</p> : error && <p className="settings-error" role="alert">{t(error)}</p>}
        <div className="row-gap end wrap">
          {verified ? <button type="button" className="btn primary" onClick={close}>{t("close")}</button> : <>
            <button type="button" className="btn" disabled={busy} onClick={close}>{t("cancel")}</button>
            {conflict && changed ? <button type="button" className="btn primary" disabled={offline}
              onClick={event => { event.preventDefault(); setOriginal(latest); setError(""); }}>{t("quietKeepDraft")}</button> :
              <button type="submit" className="btn primary" disabled={!canSave}>{t("save")}</button>}
          </>}
        </div>
      </form>
    </Modal>
  );
}

export function QuietHours() {
  const { state, t, offline } = useApp();
  const [open, setOpen] = useState(false);
  const [from, to] = state.user.quiet_hours.split("-");
  return <>
    <button type="button" className="quiet-summary" disabled={offline} aria-haspopup="dialog" onClick={() => setOpen(true)}>
      <span>{t("quietTitle")}</span>
      <strong>{to ? `${from} – ${from > to ? t("quietNext", { time: to }) : to}` : t("quietOff")}</strong>
      <ChevronRight size={16} aria-hidden="true" />
    </button>
    {open && <QuietEditor close={() => setOpen(false)} />}
  </>;
}
