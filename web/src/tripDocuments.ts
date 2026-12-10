import type { TripDocument, TripItem } from "./types";

export function linkedTripItemIds(doc: TripDocument): number[] {
  return doc.trip_item_ids ?? (doc.trip_item_id == null ? [] : [doc.trip_item_id]);
}

export function tripDocumentsByItem(docs: TripDocument[]) {
  const byItem = new Map<number, TripDocument[]>();
  for (const doc of docs) {
    for (const id of linkedTripItemIds(doc)) {
      const current = byItem.get(id);
      if (current) current.push(doc);
      else byItem.set(id, [doc]);
    }
  }
  return byItem;
}

export function itemStubs(item: TripItem) {
  return item.linked_docs ?? (item.linked_doc ? [item.linked_doc] : []);
}
