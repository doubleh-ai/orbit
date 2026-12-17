import type { LedgerParticipant, TripTraveler } from "./types";

type Translate = (key: string, vars?: Record<string, string | number>) => string;
type Person = Pick<LedgerParticipant, "member_key" | "display_name" | "is_virtual" | "historical">;

// Member keys are user input. A missing split or nickname must never resolve
// to an inherited property (e.g. a member named "constructor" or "__proto__").
export function memberValue<T>(values: Record<string, T> | undefined, key: string): T | undefined {
  return values && Object.prototype.hasOwnProperty.call(values, key) ? values[key] : undefined;
}

export function foldedName(value: string) {
  return value.normalize("NFKC").replace(/[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]/g, "")
    .trim().replace(/\s+/g, " ").toLowerCase();
}

// Private UI only. Persist keys, and use the server's independent projection for shared reports.
export function ledgerPeople(participants: Person[], t: Translate, roster: TripTraveler[] = [], guestLabel = "ledgerMemberVirtual") {
  const rows = new Map(participants.map(p => [p.member_key, p]));
  for (const m of roster) {
    if (!rows.has(m.username)) rows.set(m.username, {
      member_key: m.username, display_name: m.display_name, is_virtual: !!m.is_external,
    });
  }
  const groups = new Map<string, Person[]>();
  for (const person of rows.values()) {
    const name = foldedName(person.display_name);
    const group = groups.get(name) ?? [];
    group.push(person);
    groups.set(name, group);
  }
  const labels = new Map<string, string>();
  const review = new Set<string>();
  const used = new Map<string, string>();
  for (const group of groups.values()) {
    const guests = group.filter(p => p.is_virtual && !p.historical);
    let index = 0;
    for (const p of group) {
      const key = p.member_key;
      const name = p.display_name;
      let label = name;
      if (p.historical) label = t("reportFormer", { name });
      else if (group.length > 1) {
        label += " · " + (p.is_virtual ? t(guestLabel) : "@" + key);
        if (p.is_virtual && guests.length > 1) label += " " + (++index);
      }
      if (group.length > 1 || p.historical) review.add(key);
      // A chosen nickname may itself look like another member's qualified label.
      const base = label;
      let suffix = 1;
      while (used.has(foldedName(label))) {
        review.add(key);
        review.add(used.get(foldedName(label))!);
        label = base + " · " + (++suffix);
      }
      used.set(foldedName(label), key);
      labels.set(key, label);
    }
  }
  return {
    label: (key: string, fallback = key) => labels.get(key) ?? fallback,
    needsReview: (key: string) => !labels.has(key) || review.has(key),
  };
}
