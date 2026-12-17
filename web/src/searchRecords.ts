import type { Ctx, RecordTarget } from "./ctx";
import { tzCity } from "./time";
import type { Bi } from "./types";

interface Match {
  id: string;
  label: string;
  sub?: string;
  badge: string;
  cabin?: RecordTarget["cabin"];
  run: () => void;
}

type SearchContext = Pick<Ctx, "state" | "locale" | "t" | "b" | "openRecord" | "openScheduleDay">;

export type HistoryHit = { ledger_id: number; id: number; title: Bi; spent_date: string; rank: number };

export const isRecordQuery = (needle: string) => !!needle && !/^(?:[+@＠]|tz\s)/i.test(needle);

function relevance(needle: string, name: Bi | string, aliases: (string | undefined)[]) {
  const titles = (typeof name === "string" ? [name] : [name.zh, name.en]).map(text => text.toLowerCase());
  if (titles.includes(needle)) return 0;
  if (titles.some(text => text.startsWith(needle))) return 1;
  if (titles.some(text => text.includes(needle))) return 2;
  if (aliases.some(text => text?.toLowerCase().includes(needle))) return 3;
  return 4;
}

// Notes can match, but never enter the subtitle, URL or browser storage.
export function searchRecords(needle: string, { state, locale, t, b, openRecord, openScheduleDay }: SearchContext,
                              history: HistoryHit[] = []): Match[] {
  if (!isRecordQuery(needle)) return [];
  const matches: Match[][] = [[], [], [], []];
  function add(id: string, name: Bi | string, badge: string, sub: string | undefined,
               target: RecordTarget | (() => void), ...aliases: (string | undefined)[]) {
    const rank = relevance(needle, name, aliases);
    if (rank === 4) return;
    matches[rank].push({ cabin: id.startsWith("omni-proj-") && typeof target !== "function" ? target.cabin : undefined, id, label: typeof name === "string" ? name : b(name), badge, sub,
      run: typeof target === "function" ? target : () => openRecord(target) });
  }

  const projects = new Map(state.projects.map(project => [project.id, project]));
  for (const p of state.projects) {
    if (p.domain === "trip") {
      add(`omni-proj-${p.id}`, p.name, t("navTrips"), [b(p.destination), p.start_date].filter(Boolean).join(" · "),
        { cabin: "trips", id: p.id }, p.destination.zh, p.destination.en);
    } else {
      add(`omni-proj-${p.id}`, p.name, t(p.domain === "life" ? "navLife" : "navWork"), p.cycle,
        { cabin: p.domain, kind: "project", id: p.id });
    }
  }
  for (const task of state.tasks) {
    const project = task.project_id == null ? null : projects.get(task.project_id);
    const sub = [project && b(project.name), task.priority, task.due_date].filter(Boolean).join(" · ");
    const life = project?.domain === "life";
    add(`omni-task-${task.id}`, task.title, t(life ? "navLife" : "navWork"), sub,
      life ? { cabin: "life", kind: "routine", id: task.id, projectId: project.id }
           : { cabin: "work", kind: "task", id: task.id }, task.priority);
  }
  for (const item of state.trip_items) {
    const sub = [item.badge, item.date || `D${item.day}`, item.start].filter(Boolean).join(" · ");
    add(`omni-tripitem-${item.id}`, item.title, t("navTrips"), sub,
      { cabin: "trips", id: item.project_id, itemId: item.id }, item.badge, item.meta.zh, item.meta.en);
  }
  for (const block of state.schedule) {
    const day = block.date || state.schedule_date || state.today;
    add(`omni-blk-${block.id}`, block.title, t("navSchedule"), `${day} · ${block.start}–${block.end}`,
      () => openScheduleDay(day, block.id));
  }
  for (const book of state.ledgers ?? []) {
    add(`omni-book-${book.id}`, book.name, t("navLedger"), t(`ledgerKind_${book.kind}`),
      { cabin: "ledger", id: book.id });
  }
  // Keep matching, ranking and paging consistent across the preview boundary.
  const books = new Map(state.ledgers?.map(book => [book.id, book]));
  const entries = new Map<number, HistoryHit>();
  for (const hit of history) {
    if (books.has(hit.ledger_id)) entries.set(hit.id, hit);
  }
  for (const book of books.values()) {
    for (const e of book.entries) {
      const rank = needle === "#" + e.id ? 0 : relevance(needle, e.title, [e.note]);
      if (rank < 4) entries.set(e.id, { id: e.id, title: e.title, spent_date: e.spent_date, ledger_id: book.id, rank });
    }
  }
  for (const hit of [...entries.values()].sort((a, b) => b.spent_date.localeCompare(a.spent_date) || b.id - a.id)) {
    const book = books.get(hit.ledger_id)!;
    matches[hit.rank].push({
      id: `omni-entry-${book.id}-${hit.id}`, label: b(hit.title), badge: t("navLedger"),
      sub: [b(book.name), hit.spent_date, hit.rank === 3 && t("searchInNote")].filter(Boolean).join(" · "),
      run: () => openRecord({ cabin: "ledger", id: book.id, entryId: hit.id }),
    });
  }
  for (const v of state.life_vault) {
    add(`omni-vault-${v.id}`, v.title, t("navLife"), v.expiry_date,
      { cabin: "life", kind: "vault", id: v.id }, v.note.zh, v.note.en);
  }
  for (const h of state.habits) {
    add(`omni-habit-${h.id}`, h.title, t("habitsTab"), h.active ? t("searchStreak", { n: h.current_streak }) : t("lifeHabitArchived"),
      { cabin: "life", kind: "habit", id: h.id });
  }
  for (const j of state.journal_entries) {
    add(`omni-journal-${j.id}`, j.title || j.body.slice(0, 48), t("journalTab"), j.entry_date,
      { cabin: "life", kind: "journal", id: j.id }, j.body);
  }
  for (const m of state.memories) {
    add(`omni-mem-${m.id}`, m.content.slice(0, 64), t("navAgents"), t(`memoryCategory_${m.category}`),
      { cabin: "agents", kind: "memory", id: m.id }, m.content);
  }
  for (const f of state.connections?.friends ?? []) {
    add(`omni-contact-f-${f.friendship_id}`, f.alias || f.display_name, t("navConnections"),
      `@${f.username} · ${tzCity(f.timezone, locale)} · ${f.timezone.local_time}`,
      { cabin: "connections", kind: "friend", id: f.friendship_id }, f.display_name, f.username, f.role_title);
  }
  for (const c of state.connections?.external_contacts ?? []) {
    add(`omni-contact-c-${c.id}`, c.display_name, t("navConnections"),
      [c.handle, c.role_title, tzCity(c.timezone, locale)].filter(Boolean).join(" · "),
      { cabin: "connections", kind: "external", id: c.id }, c.handle, c.role_title, c.preferences);
  }
  return matches.flat();
}
