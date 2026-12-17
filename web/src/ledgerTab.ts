import { LEDGER_TAB, isTemporaryDevice } from "./devicePrivacy";
import { currentOfflineEpoch } from "./offlineVault";
import { openForSession, sealForSession } from "./sessionSeal";
import type { EntryDraft } from "./components/useLedgerEntryDraft";

// Opt in for one entry at a time. Never cache a file, capture, OCR text or
// microphone transcript. The title and note are part of the editable form.
export function hasLedgerTab(id: number) {
  try { return !isTemporaryDevice() && !!sessionStorage.getItem(LEDGER_TAB + id); }
  catch { return false; }
}

export function dropLedgerTab(id: number) {
  try { sessionStorage.removeItem(LEDGER_TAB + id); } catch { /* unavailable */ }
}

const scope = (owner: number, id: number) => "ledger/tab/v1/" + owner + "/" + id;
const ttl = 24 * 60 * 60 * 1000;

export async function keepLedgerTab(owner: number, id: number, draft: EntryDraft, active: () => boolean) {
  const epoch = currentOfflineEpoch();
  const { busy, recognition, tab, restored, ...fields } = draft;
  const data = await sealForSession(scope(owner, id), { at: Date.now(), fields });
  if (!active() || isTemporaryDevice() || epoch !== currentOfflineEpoch()) return;
  if (!data) throw new Error("Tab draft unavailable");
  sessionStorage.setItem(LEDGER_TAB + id, data);
}

export async function readLedgerTab(owner: number, id: number): Promise<EntryDraft | undefined> {
  const epoch = currentOfflineEpoch();
  if (isTemporaryDevice()) return;
  const sealed = sessionStorage.getItem(LEDGER_TAB + id);
  if (!sealed) return;
  const data = await openForSession(scope(owner, id), sealed) as { at: number; fields: EntryDraft } | undefined;
  if (!data || !Number.isFinite(data.at) || Math.abs(Date.now() - data.at) >= ttl) return;
  if (!isTemporaryDevice() && epoch === currentOfflineEpoch() && sessionStorage.getItem(LEDGER_TAB + id) === sealed)
    return data.fields;
}
