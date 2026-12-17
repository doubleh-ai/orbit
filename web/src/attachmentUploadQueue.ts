// Photos share two slots. PDFs and operations that write itinerary items
// take an exclusive slot in selection order.
export type RunningUpload = { controller: AbortController; bytes: number; exclusive: boolean; resource?: string };
type Transfer = { id: string; exclusive: boolean; resource?: string; run: (slot: RunningUpload) => Promise<void> };

// Compare originals before normalization. Large camera files may still compress
// to a small upload, and local HTTP previews may not have SubtleCrypto.
async function sameFile(a: File, b: File) {
  if (a.size !== b.size || a.name !== b.name) return false;
  const chunk = 512 * 1024;
  try {
    for (let offset = 0; offset < a.size; offset += chunk) {
      const [left, right] = await Promise.all([a, b].map(async file =>
        new Uint8Array(await file.slice(offset, offset + chunk).arrayBuffer())));
      if (left.length !== right.length) return false;
      for (let i = 0; i < left.length; i++) if (left[i] !== right[i]) return false;
    }
    return true;
  } catch {
    return false; // An unreadable file must never silently replace another selection.
  }
}

export async function matchPickedFiles(existing: File[], picked: File[]) {
  const originals = [...existing];
  const matches = new Map<File, File>();
  for (const file of picked) {
    if (originals.includes(file) || matches.has(file)) continue;
    for (const original of originals) {
      if (await sameFile(original, file)) {
        matches.set(file, original);
        break;
      }
    }
    if (!matches.has(file)) originals.push(file);
  }
  return matches;
}

export class AttachmentUploadQueue {
  private picking?: Promise<void>;
  private waiting: Transfer[] = [];
  private running = new Map<string, RunningUpload>();

  constructor(private onIdle?: () => void) {}

  get selecting() { return !!this.picking; }

  has(id: string) {
    return this.running.has(id) || this.waiting.some(other => other.id === id);
  }

  get reservedBytes() {
    let bytes = 0;
    for (const entry of this.running.values()) bytes += entry.bytes;
    return bytes;
  }

  async select(read: () => Promise<void>) {
    const task = (this.picking ?? Promise.resolve()).then(read);
    this.picking = task;
    try {
      await task;
    } finally {
      if (this.picking === task) this.picking = undefined;
      this.drain();
    }
  }

  add(transfers: Transfer[]) {
    for (const item of transfers) {
      if (!this.has(item.id)) this.waiting.push(item);
    }
    this.drain();
  }

  stop(id: string) {
    this.waiting = this.waiting.filter(item => item.id !== id);
    this.running.get(id)?.controller.abort();
    this.drain();
  }

  private drain() {
    while (this.waiting.length && this.running.size < 2) {
      const next = this.waiting[0];
      if (this.running.size && (next.exclusive || [...this.running.values()].some(slot =>
        slot.exclusive || (next.resource && slot.resource === next.resource)))) return;
      this.waiting.shift();
      const slot = { controller: new AbortController(), bytes: 0, exclusive: next.exclusive, resource: next.resource };
      this.running.set(next.id, slot);
      void next.run(slot).finally(() => {
        this.running.delete(next.id);
        this.drain();
      });
    }
    if (!this.picking && !this.running.size) this.onIdle?.();
  }
}
