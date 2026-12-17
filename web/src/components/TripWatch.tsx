import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Bell, ChevronDown } from "lucide-react";
import { api, ApiError, newUploadId } from "../api";
import { useApp } from "../ctx";
import { localInstants, offsetLabel, wallTimeField } from "../time";
import type { Bi, Project, TripItem } from "../types";
import { Seg, Select } from "../ui";
import { shiftDate } from "./SharedCalendarTime";
import "../styles/trip-watch.css";

type Moment = { at: number; zone: string };
type Span = { start: Moment; end: Moment };
type Leg = Span & { id: number; title: Bi; version: string; basis: "estimate" | "itinerary" };
type Conflict = { local_min: number; local_known: boolean; google: boolean | null };
type Receipt = {
  id: string; kind: "apply" | "undo"; at: number; watch_version: number;
  before: Span; after: Span; source_changed?: boolean;
};
type Watch = {
  id: number; version: number; status: "active" | "paused" | "stopped" | "ended" | "unavailable";
  traveler: string; buffer_min: number; until_at: number; deadline_at: number; pause_until: number | null;
  checked_at: number | null; baseline: Moment; baseline_captured_at: number; arrival_delta: number | null;
  arrival_item_id: number; connection_item_id: number | null; arrival: Leg | null; connection: Leg | null;
  effective: Moment | null; ready: Moment | null; connection_gap_min: number | null;
  connection_state: "missed" | "reachable" | "unknown" | "uncertain" | "departed";
  report: { time: Moment; kind: "estimate" | "arrived"; recorded_at: number; freshness: "current" | "changed" | "old" } | null;
  option: Span & { recorded_at: number; state: "changed" | "too_early" | "departed" | "uncertain" | "unneeded" | "inactive" | "ready" | "other_plan" } | null;
  proposal: { version: string; expires_at: number; before: Span; after: Span; departure_delta: number; arrival_delta: number; conflict: Conflict } | null;
  existing_conflict: Conflict | null; applied: Receipt | null; last_receipt: Receipt | null;
};
type Result = { watches: Watch[]; trip_end: number | null; check_seconds: number };
type Editor = "settings" | "arrival" | "option" | "pause" | null;

const errors: Record<string, string> = {
  watch_stale: "tripWatchErrorStale", watch_inactive: "tripWatchErrorInactive", watch_undo_first: "tripWatchErrorUndo",
  watch_exists: "tripWatchErrorExists", watch_arrival: "tripWatchErrorArrival", watch_connection: "tripWatchErrorConnection",
  watch_time: "tripWatchErrorTime", watch_until: "tripWatchErrorUntil", watch_report: "tripWatchErrorReport",
  watch_option: "tripWatchErrorOption", watch_operation: "tripWatchErrorOperation",
};

function Field({ title, children }: { title: string; children: ReactNode }) {
  return <div className="trip-watch-field"><span>{title}</span>{children}</div>;
}

function formTime(form: FormData, name: string) {
  return String(form.get(name) || "") + String(form.get(name + "Offset") || "");
}

function DateTimeField({ title, name, zone, initial = "", max, disabled }: {
  title: string; name: string; zone: string; initial?: string; max?: string; disabled: boolean;
}) {
  const { t } = useApp();
  const [value, setValue] = useState(initial);
  const [offset, setOffset] = useState("");
  const options = localInstants(value, zone).map(instant => {
    const label = offsetLabel(instant, zone);
    const [hour, minute = "00"] = label.slice(4).split(":");
    return { value: label[3] + hour.padStart(2, "0") + ":" + minute, label };
  });
  return <div className="trip-watch-field">
    <label>{title}<input name={name} type="datetime-local" value={value} onChange={event => {
      setValue(event.target.value);
      setOffset("");
    }} max={max} required disabled={disabled} /></label>
    {options.length > 1 && <>
      <small>{t("tripWatchOffset")}</small>
      <Select ariaLabel={t("tripWatchOffset")} name={name + "Offset"} value={offset} onChange={setOffset}
        disabled={disabled} options={[{ value: "", label: t("tripWatchOffsetChoose") }, ...options]} />
    </>}
    {options.length <= 1 && <input type="hidden" name={name + "Offset"} value={options[0]?.value ?? ""} />}
  </div>;
}

function MomentText({ value, dual = false }: { value: Moment; dual?: boolean }) {
  const { locale, state } = useApp();
  const home = state.user.home_timezone;
  function format(zone: string) {
    const label = new Intl.DateTimeFormat(locale === "zh" ? "zh-CN" : "en-GB", {
      dateStyle: "medium", timeStyle: "short", timeZone: zone, hourCycle: "h23",
    }).format(value.at * 1000);
    return `${label} · ${zone} (${offsetLabel(value.at * 1000, zone)})`;
  }
  return <span className="trip-watch-time"><time dateTime={new Date(value.at * 1000).toISOString()}>{format(value.zone)}</time>
    {dual && value.zone !== home && <small>{format(home)}</small>}
  </span>;
}

function SpanText({ value }: { value: Span }) {
  const { t } = useApp();
  return <div className="trip-watch-span">
    <div><small>{t("tripWatchDepart")}</small><MomentText value={value.start} dual /></div>
    <div><small>{t("tripWatchArrive")}</small><MomentText value={value.end} dual /></div>
  </div>;
}

function Conflicts({ value }: { value: Conflict }) {
  const { t } = useApp();
  return <p className="trip-watch-hint">
    {value.local_min > 0 ? t("tripWatchLocalOverlap", { min: value.local_min })
      : t(value.local_known ? "tripWatchLocalClear" : "tripWatchLocalUnknown")}
    {" · "}{t(value.google === null ? "tripWatchGoogleUnknown" : value.google ? "tripWatchGoogleBusy" : "tripWatchGoogleClear")}
  </p>;
}

type LegChoice = Pick<TripItem, "id" | "version">;

function reviewKey(row: Watch | null) {
  // Rebooking can change just the leg revision, without updating watch.version.
  return row && JSON.stringify([row.id, row.version, row.status, row.arrival?.version, row.connection?.version]);
}

export function TripWatch({ trip, items, hint, onHintConsumed }: {
  trip: Project; items: TripItem[]; hint?: LegChoice & { reveal?: boolean; connection?: LegChoice }; onHintConsumed: (hint: undefined) => void;
}) {
  const { t, b, offline, state, reload } = useApp();
  const home = state.user.home_timezone;
  const user = state.user.username.toLowerCase();
  const endpoint = `/api/trips/${trip.id}/watches`;
  const legs = items.filter(item => item.kind === "transit" && item.start && item.end
    && (!item.travelers?.length || item.travelers.includes(user)));
  const itemRevision = legs.map(item => item.version || item.id).join(",");
  const [open, setOpen] = useState(false);
  const source = JSON.stringify([endpoint, home, user, itemRevision, trip.version, trip.status]);
  const [snapshot, setSnapshot] = useState<{ source: string; value: Result }>();
  const result = !offline && snapshot?.source === source ? snapshot.value : null;
  const [selection, setSelection] = useState<number | "new" | "mail" | null>(null);
  const [mailReview, setMailReview] = useState(false);
  const [editor, setEditor] = useState<Editor>(null);
  const reviewed = useRef<string | null>(null);
  const section = useRef<HTMLDetailsElement>(null);
  const [incoming, setIncoming] = useState<LegChoice>();
  const [connection, setConnection] = useState<LegChoice>();
  const [reportKind, setReportKind] = useState("estimate");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const readSequence = useRef(0);
  const operation = useRef<{ key: string; id: string } | null>(null);
  const editForm = useRef<HTMLFormElement>(null);
  const sectionId = useId();

  // A mail review can arrive while the panel is closed. Never fall back to
  // another flight between loading the watches and resolving the reviewed leg.
  const selected = selection === "mail" ? result?.watches.find(row => row.arrival_item_id === incoming?.id &&
    (row.status === "active" || row.status === "paused")) ?? null
    : selection === "new" ? null : selection === null ? result?.watches[0] ?? null
    : result?.watches.find(row => row.id === selection) ?? null;
  const staleEditor = !!editor && !!result && (!selected || reviewKey(selected) !== reviewed.current);
  const byId = (id?: number | null) => legs.find(item => item.id === id);
  // A choice is bound to the exact schedule reviewed on this device, not just a reusable row ID.
  const staleChoice = [incoming, connection].some(choice => choice &&
    (!choice.version || byId(choice.id)?.version !== choice.version));

  useLayoutEffect(() => {
    if (!hint) return;
    if (hint.reveal && !offline && !result && !error && !busy && !editor) {
      setOpen(true);
      return;
    }
    onHintConsumed(undefined);
    if (hint.reveal) {
      section.current?.scrollIntoView({ block: "center" });
      section.current?.querySelector("summary")?.focus({ preventScroll: true });
      if (!result || offline || editor || busy) return;
      if (!hint.version || byId(hint.id)?.version !== hint.version) {
        setError("tripWatchErrorStale");
        return;
      }
      const watch = result.watches.find(row => row.arrival_item_id === hint.id &&
        (row.status === "active" || row.status === "paused"));
      if (watch) {
        beginEdit("arrival", watch);
      } else {
        select("new");
        setIncoming(hint);
      }
      return;
    }
    if (editor || busy) return;
    select("new");
    if (hint.connection) {
      setOpen(true);
      section.current?.querySelector("summary")?.focus({ preventScroll: true });
      section.current?.scrollIntoView({ block: "start" });
    }
    if (!hint.version || byId(hint.id)?.version !== hint.version || (hint.connection &&
        (!hint.connection.version || byId(hint.connection.id)?.version !== hint.connection.version))) {
      setError("tripWatchErrorStale");
      return;
    }
    setIncoming(hint);
    setConnection(hint.connection);
    setSelection("mail");
  }, [hint, onHintConsumed, result, error, offline, editor, busy]);

  useLayoutEffect(() => {
    if (selection !== "mail" || !open || !result || staleChoice) return;
    if (connection) {
      section.current?.querySelector("summary")?.focus({ preventScroll: true });
      section.current?.scrollIntoView({ block: "start" });
    }
    if (selected) select(String(selected.id));
    else setSelection("new");
    setMailReview(!!connection);
  }, [selection, open, result, selected, staleChoice, connection]);

  useEffect(() => {
    if (!staleChoice && !staleEditor) return;
    if (staleChoice && selection === "mail") setSelection("new");
    setIncoming(undefined);
    setConnection(undefined);
    setEditor(null);
    setError("tripWatchErrorStale");
  }, [staleChoice, staleEditor, selection]);
  const live = selected?.status === "active" || selected?.status === "paused";
  const enabled = !offline && !busy && !staleEditor;
  const formKey = selected ? `${selected.id}:${selected.version}:${editor}` : "new";
  const archived = ["completed", "archived", "cancelled", "canceled"].includes(trip.status);

  const refresh = useCallback(async () => {
    const ticket = ++readSequence.current;
    try {
      const value = await api<Result>(endpoint);
      if (ticket === readSequence.current) {
        setSnapshot({ source, value });
        setError(previous => previous === "tripWatchLoadError" ? "" : previous);
      }
    } catch (failure) {
      if (ticket === readSequence.current) {
        setSnapshot(undefined);
        setError("tripWatchLoadError");
        throw failure;
      }
    }
  }, [endpoint, source]);

  useEffect(() => {
    if (!open || offline) {
      setSnapshot(undefined);
      return;
    }
    function sync() {
      void refresh().catch(() => undefined);
    }
    sync();
    window.addEventListener("focus", sync);
    return () => {
      readSequence.current += 1;
      window.removeEventListener("focus", sync);
    };
  }, [open, offline, refresh]);

  // Losing a snapshot changes the interval. It must not trigger another immediate read.
  const checkSeconds = result?.check_seconds ?? 300;
  useEffect(() => {
    if (!open || offline) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void refresh().catch(() => undefined);
    }, checkSeconds * 1000);
    return () => window.clearInterval(timer);
  }, [open, offline, refresh, checkSeconds]);

  useEffect(() => {
    if (editor && editForm.current) {
      editForm.current.scrollIntoView({ block: "center" });
      editForm.current.querySelector<HTMLElement>('[aria-selected="true"]')?.focus({ preventScroll: true });
    }
  }, [editor]);
  function select(value: string) {
    setMailReview(false);
    setSelection(value === "new" ? "new" : Number(value));
    setEditor(null);
    setIncoming(undefined);
    setConnection(undefined);
    setError("");
    operation.current = null;
  }

  function beginEdit(value: Editor, watch: Watch) {
    setMailReview(false);
    setSelection(watch.id);
    reviewed.current = reviewKey(watch);
    setIncoming(value === "settings" ? byId(watch.arrival_item_id) : undefined);
    setConnection(value === "settings" ? byId(watch.connection_item_id) : undefined);
    setReportKind(watch.report?.freshness === "current" ? watch.report.kind : "estimate");
    setError("");
    setEditor(value);
  }

  function edit(value: Editor) {
    if (editor === value) setEditor(null);
    else if (selected) beginEdit(value, selected);
  }

  async function mutate(work: () => Promise<{ id: number | string }>, create = false) {
    if (!enabled || !result) return;
    setBusy(true);
    setError("");
    try {
      const updated = await work();
      operation.current = null;
      if (create) select(String(updated.id));
      setEditor(null);
      await refresh().catch(() => undefined);
      if (typeof updated.id === "string") void reload().catch(() => undefined);
    } catch (failure) {
      setError(failure instanceof ApiError
        ? errors[failure.message] || "tripWatchSaveError" : "tripWatchSaveError");
      if (failure instanceof ApiError && failure.status === 409) {
        operation.current = null;
        if (failure.message === "watch_stale") {
          setIncoming(undefined);
          setConnection(undefined);
          setEditor(null);
          void reload().catch(() => undefined);
        }
        await refresh().catch(() => undefined);
      }
    } finally {
      setBusy(false);
    }
  }

  function setup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (staleChoice || !incoming?.version || (selected && incoming.id !== selected.arrival_item_id)) return;
    const form = new FormData(event.currentTarget);
    const values = {
      arrival_item_version: incoming.version, connection_item_version: connection?.version,
      connection_item_id: connection?.id ?? null, buffer_min: Number(form.get("buffer")),
      until_local: formTime(form, "until"),
    };
    if (selected) {
      void mutate(() => api(`${endpoint}/${selected.id}`, "PATCH", { ...values, version: selected.version }));
    } else {
      void mutate(() => api(endpoint, "POST", { ...values, arrival_item_id: incoming.id }), true);
    }
  }

  function change(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected) return;
    const form = new FormData(event.currentTarget);
    const version = selected.version;
    if (editor === "arrival" && selected.arrival) {
      void mutate(() => api(`${endpoint}/${selected.id}/arrival`, "PUT", {
        version, report_kind: reportKind, arrival_local: formTime(form, "arrival"),
        source_version: selected.arrival?.version,
      }));
    } else if (editor === "option" && selected.connection) {
      void mutate(() => api(`${endpoint}/${selected.id}/option`, "PUT", {
        version, departure_local: formTime(form, "departure"), arrival_local: formTime(form, "arrival"),
        connection_version: selected.connection?.version,
      }));
    } else if (editor === "pause") {
      control("pause", formTime(form, "pause"));
    }
  }

  function control(action: "pause" | "resume" | "stop", pauseLocal = "") {
    if (selected) void mutate(() => api(`${endpoint}/${selected.id}/control`, "POST", {
      version: selected.version, action, pause_local: pauseLocal,
    }));
  }

  function decide(kind: "apply" | "undo", target: string) {
    if (!selected) return;
    const key = `${selected.id}:${selected.version}:${kind}:${target}`;
    if (operation.current?.key !== key) operation.current = { key, id: newUploadId() };
    const operationId = operation.current.id;
    void mutate(() => api(`${endpoint}/${selected.id}/${kind}`, "POST", {
      version: selected.version, target, operation_id: operationId,
    }));
  }

  const labelLeg = (item: TripItem, arrival = false) => {
    const day = arrival && item.date ? shiftDate(item.date, item.day_offset) : item.date;
    const zone = arrival ? item.dest_tz : item.origin_tz;
    return [item.badge, day, arrival ? item.end : item.start, zone || t("tripZoneUnknown"), b(item.title)]
      .filter(Boolean).join(" · ");
  };
  const arrivalId = selected?.arrival_item_id ?? incoming?.id;
  const options = legs.filter(item => item.id !== arrivalId).map(item => ({ value: String(item.id), label: labelLeg(item) }));
  const delta = (min: number) => `${min > 0 ? "+" : ""}${min}`;
  const until = selected?.deadline_at ?? result?.trip_end;
  const maxUntil = result?.trip_end ? wallTimeField(result.trip_end, home) : undefined;
  const connectionAssessment = selected && <>
    <p className="trip-watch-hint">{t(`tripWatchConnection_${selected.connection_state}`,
      { min: Math.abs(selected.connection_gap_min ?? 0) })}</p>
    {selected.existing_conflict && <Conflicts value={selected.existing_conflict} />}
  </>;

  return <details ref={section} className="trip-watch card" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><Bell size={17} strokeWidth={1.65} aria-hidden="true" /><span>{t("tripWatchTitle")}</span>
      <ChevronDown size={17} strokeWidth={1.65} aria-hidden="true" /></summary>
    {open && <div className="trip-watch-body">
      {offline && <p className="trip-watch-hint">{t("tripWatchOffline")}</p>}
      {error && <div className="trip-watch-actions" role="alert"><p>{t(error)}</p>
        {error === "tripWatchLoadError" && <button type="button" className="btn sm" disabled={!enabled}
          onClick={() => { setError(""); void refresh().catch(() => undefined); }}>{t("weekRetry")}</button>}
      </div>}
      {!result && !offline && !error && <p role="status">{t("loading")}</p>}
      {result && <>
        {mailReview && <p className="trip-watch-hint">{t(selected ? "tripWatchMailExisting" : "tripWatchMailPlan")}</p>}
        {result.watches.length > 0 && <Field title={t("tripWatchChoose")}>
          <Select ariaLabel={t("tripWatchChoose")} value={selected ? String(selected.id) : "new"}
            disabled={busy} onChange={select} options={[
              ...result.watches.map(row => ({ value: String(row.id), label:
                `${row.arrival ? b(row.arrival.title) : t("tripWatchArrivalLeg")} · ${t(`tripWatchStatus_${row.status}`)}` })),
              ...(!archived && legs.length ? [{ value: "new", label: t("tripWatchNew") }] : []),
            ]} />
        </Field>}
        {!selected && (archived || !legs.length) && <p>{t(archived ? "tripWatchErrorInactive" : "tripWatchNoLegs")}</p>}
        {((!selected && !archived && legs.length > 0) || editor === "settings") &&
          <form className="trip-watch-form" key={formKey} ref={selected ? editForm : null} onSubmit={setup}>
            <p className="trip-watch-hint">{t("tripWatchTraveler", { name: state.user.display_name })}</p>
            <div className="trip-watch-grid">
              {!selected && <Field title={t("tripWatchArrivalLeg")}><Select ariaLabel={t("tripWatchArrivalLeg")}
                wrapLabels disabled={!enabled} value={String(incoming?.id ?? "")} onChange={value => {
                  setMailReview(false); setSelection("new"); setIncoming(byId(Number(value))); setConnection(undefined); setError("");
                }}
                options={[{ value: "", label: t("tripWatchSelectLeg") }, ...legs.map(item => ({
                  value: String(item.id), label: labelLeg(item, true),
                }))]} /></Field>}
              <Field title={t("tripWatchConnection")}><Select ariaLabel={t("tripWatchConnection")}
                wrapLabels disabled={!enabled || !!selected?.applied || !arrivalId} value={String(connection?.id ?? "")}
                onChange={value => setConnection(byId(Number(value)))}
                options={[{ value: "", label: t("tripWatchConnectionNone") }, ...options]} /></Field>
              <label>{t("tripWatchBuffer")}<input name="buffer" type="number" min="0" max="720"
                defaultValue={selected?.buffer_min ?? 50} required disabled={!enabled} /></label>
              <DateTimeField title={t("tripWatchUntil", { zone: home })} name="until" zone={home}
                initial={until ? wallTimeField(until, home) : ""} max={maxUntil} disabled={!enabled} />
            </div>
            <div className="trip-watch-actions"><button type="submit" className="btn sm primary"
              disabled={!enabled || !incoming?.version || staleChoice}>{t(selected ? "save" : "tripWatchStart")}</button>
              {selected && <button type="button" className="btn sm" onClick={() => setEditor(null)}>{t("cancel")}</button>}</div>
          </form>}
        {selected && <>
          <div className="trip-watch-status">
            <strong>{t(`tripWatchStatus_${selected.status}`)} · {selected.arrival ? b(selected.arrival.title) : t("tripWatchArrivalLeg")}</strong>
            <span>{t("tripWatchTraveler", { name: state.user.display_name })}</span>
          </div>
          <p className="trip-watch-hint">{t("tripWatchSources", { min: Math.ceil(result.check_seconds / 60) })}</p>
          <dl className="trip-watch-grid">
            {(!selected.arrival || selected.baseline.at !== selected.arrival.end.at || selected.baseline.zone !== selected.arrival.end.zone) &&
              <div><dt>{t("tripWatchBaseline")}</dt><dd><MomentText value={selected.baseline} dual /></dd>
                <dd className="trip-watch-hint">{t("tripWatchRecorded")} <MomentText value={{ at: selected.baseline_captured_at, zone: home }} /></dd></div>}
            <div><dt>{t(selected.arrival?.basis === "estimate" ? "tripWatchEstimated" : "tripWatchItinerary")}</dt>
              <dd>{selected.arrival ? <MomentText value={selected.arrival.end} dual /> : t("tripWatchNoTime")}</dd></div>
            {selected.report && <div><dt>{t(selected.report.kind === "arrived" ? "tripWatchActual" : "tripWatchReported")}</dt>
              <dd><MomentText value={selected.report.time} dual /></dd>
              <dd className="trip-watch-hint">{t(`tripWatchFresh_${selected.report.freshness}`)} · <MomentText value={{ at: selected.report.recorded_at, zone: home }} /></dd></div>}
            {selected.ready && <div><dt>{t("tripWatchReady", { min: selected.buffer_min })}</dt>
              <dd><MomentText value={selected.ready} dual /></dd>
              {selected.arrival_delta !== null && selected.arrival_delta !== 0 && <dd className="trip-watch-hint">{t("tripWatchBaselineDelta", { min: delta(selected.arrival_delta) })}</dd>}</div>}
            <div><dt>{t("tripWatchDeadline")}</dt><dd><MomentText value={{ at: selected.deadline_at, zone: home }} /></dd></div>
            {selected.checked_at !== null && <div><dt>{t("tripWatchChecked")}</dt><dd><MomentText value={{ at: selected.checked_at, zone: home }} /></dd></div>}
            {selected.pause_until !== null && <div><dt>{t("tripWatchPausedUntil")}</dt><dd><MomentText value={{ at: selected.pause_until, zone: home }} /></dd></div>}
          </dl>
          {selected.connection && <section className="trip-watch-change">
            <strong>{t("tripWatchConnection")} · {b(selected.connection.title)}</strong>
            <SpanText value={selected.connection} />
            {(!selected.applied || selected.applied.source_changed) && connectionAssessment}
          </section>}
          {selected.applied && <section className="trip-watch-change">
            <strong>{t("tripWatchApplied")}</strong>
            <SpanText value={selected.applied.after} />
            {!selected.applied.source_changed && connectionAssessment}
            <p className="trip-watch-hint">{t(selected.applied.source_changed ? "tripWatchAppliedChanged" : "tripWatchLocalOnly")}</p>
            <button type="button" className="btn sm" disabled={!enabled}
              onClick={() => decide("undo", selected.applied!.id)}>{t("tripWatchUndo")}</button>
          </section>}
          {selected.last_receipt && <p className="trip-watch-hint" role="status">
            {t(selected.last_receipt.kind === "apply" ? "tripWatchReceiptApplied" : "tripWatchReceiptUndone",
              { id: selected.last_receipt.id.slice(0, 8) })} · <MomentText value={{ at: selected.last_receipt.at, zone: home }} />
          </p>}
          {selected.proposal && <section className="trip-watch-change trip-watch-proposal" aria-labelledby={sectionId}>
            <strong id={sectionId}>{t("tripWatchProposal")}</strong>
            <div className="trip-watch-grid">
              <div><small>{t("tripWatchBefore")}</small><SpanText value={selected.proposal.before} /></div>
              <div><small>{t("tripWatchAfter")}</small><SpanText value={selected.proposal.after} /></div>
            </div>
            <p>{t("tripWatchOptionDelta", { depart: delta(selected.proposal.departure_delta), arrive: delta(selected.proposal.arrival_delta) })}</p>
            <Conflicts value={selected.proposal.conflict} />
            {selected.option && <p className="trip-watch-hint">{t("tripWatchOptionRecorded")} <MomentText value={{ at: selected.option.recorded_at, zone: home }} /></p>}
            <p className="trip-watch-hint">{t("tripWatchProposalUntil")} <MomentText value={{ at: selected.proposal.expires_at, zone: home }} /></p>
            <p className="trip-watch-hint">{t("tripWatchLocalOnly")}</p>
            <button type="button" className="btn sm primary" disabled={!enabled}
              onClick={() => decide("apply", selected.proposal!.version)}>{t("tripWatchApply")}</button>
          </section>}
          {selected.option && !selected.proposal && live && <section className="trip-watch-change">
            <strong>{t("tripWatchOption")}</strong><SpanText value={selected.option} />
            <p className="trip-watch-hint">{t(`tripWatchOption_${selected.option.state}`)}</p>
          </section>}
          {live && <div className="trip-watch-actions">
            <button type="button" className="btn sm" onClick={() => edit("settings")} disabled={!enabled || !selected.arrival}>{t("tripWatchSettings")}</button>
            <button type="button" className="btn sm" onClick={() => edit("arrival")} disabled={!enabled || !selected.arrival}>{t("tripWatchReport")}</button>
            {selected.connection && <button type="button" className="btn sm" onClick={() => edit("option")} disabled={!enabled}>{t("tripWatchOption")}</button>}
            {selected.status === "paused"
              ? <button type="button" className="btn sm" onClick={() => control("resume")} disabled={!enabled}>{t("tripWatchResume")}</button>
              : <button type="button" className="btn sm" onClick={() => edit("pause")} disabled={!enabled}>{t("tripWatchPause")}</button>}
            <button type="button" className="btn sm" onClick={() => control("stop")} disabled={!enabled}>{t("tripWatchStop")}</button>
          </div>}
          {live && editor && editor !== "settings" && <form className="trip-watch-form" key={formKey} ref={editForm} onSubmit={change}>
            {editor === "arrival" && selected.arrival && <div className="trip-watch-grid">
              <fieldset className="trip-watch-report" disabled={!enabled}>
                <legend>{b(selected.arrival.title)}</legend>
                <Seg label={t("tripWatchReportKind")} value={reportKind} onChange={setReportKind} options={[
                  { id: "estimate", label: t("tripWatchEstimateTab") }, { id: "arrived", label: t("tripWatchArrivedTab") },
                  ...(selected.report ? [{ id: "clear", label: t("tripWatchClearTab") }] : []),
                ]} />
              </fieldset>
              {reportKind !== "clear" && <DateTimeField key={reportKind} title={t("tripWatchArriveAt", { zone: selected.arrival.end.zone })}
                name="arrival" zone={selected.arrival.end.zone} disabled={!enabled}
                initial={wallTimeField(selected.report?.freshness === "current" && selected.report.kind === reportKind
                  ? selected.report.time.at : reportKind === "arrived" ? Math.floor(Date.now() / 1000) : selected.arrival.end.at,
                selected.arrival.end.zone)} />}
            </div>}
            {editor === "option" && selected.connection && <>
              <p className="trip-watch-hint">{t("tripWatchOptionSource")}</p>
              <div className="trip-watch-grid">
                <DateTimeField title={t("tripWatchDepartAt", { zone: selected.connection.start.zone })}
                  name="departure" zone={selected.connection.start.zone} disabled={!enabled}
                  initial={selected.option && selected.option.state !== "changed" ? wallTimeField(selected.option.start.at, selected.connection.start.zone) : ""} />
                <DateTimeField title={t("tripWatchArriveAt", { zone: selected.connection.end.zone })}
                  name="arrival" zone={selected.connection.end.zone} disabled={!enabled}
                  initial={selected.option && selected.option.state !== "changed" ? wallTimeField(selected.option.end.at, selected.connection.end.zone) : ""} />
              </div>
            </>}
            {editor === "pause" && <DateTimeField title={t("tripWatchPauseAt", { zone: home })}
              name="pause" zone={home} disabled={!enabled}
              initial={wallTimeField(Math.floor(Date.now() / 1000) + 3600, home)} />}
            <div className="trip-watch-actions">
              <button type="submit" className="btn sm primary" disabled={!enabled}>{t("save")}</button>
              <button type="button" className="btn sm" onClick={() => setEditor(null)}>{t("cancel")}</button>
            </div>
          </form>}
        </>}
      </>}
    </div>}
  </details>;
}
