import { api, ApiError } from "./api";
import { currentOfflineEpoch } from "./offlineVault";
import type { UserInfo } from "./types";

type Field = "theme" | "locale" | "skin" | "minimal_tone" | "home_timezone" | "secondary_timezone";

// Conditions are captured at edit time, not after the server has already changed.
export function expectedSettings<T extends object>(current: T, patch: Partial<T> = current) {
  const keys = Object.keys(patch) as (keyof T)[];
  return { "X-Orbit-Expected": JSON.stringify(Object.fromEntries(keys.map(k => [k, current[k]]))) };
}

export function versionHeader(version: string) {
  return { "If-Match": `"${version}"` };
}

// One queue per signed-in session. Keep the last confirmed values separate
// from previews, including when two consecutive changes affect one field.
export class PreferenceSync {
  private readonly epoch = currentOfflineEpoch();
  private tail = Promise.resolve();
  private writing?: { key: Field; saved: boolean; value: string };
  private pending = new Map<Field, object>();
  private preview: Partial<Pick<UserInfo, Field>> = {};

  constructor(private confirmed: UserInfo) {}

  get current() { return { ...this.confirmed, ...this.preview }; }

  refresh(user: UserInfo) {
    this.confirmed = user;
  }

  save<K extends Field>(key: K, value: Required<UserInfo>[K], onFinish: (saved: boolean, conflict: boolean, refreshed: boolean) => void) {
    const token = {};
    const before = this.confirmed[key];
    const previous = this.writing?.key === key ? this.writing : null;
    this.pending.set(key, token);
    this.preview[key] = value;
    const current = () => this.pending.get(key) === token && this.epoch === currentOfflineEpoch();
    this.tail = this.tail.then(async () => {
      if (!current()) return;
      const request = { key, value, saved: false };
      this.writing = request;
      let conflict = false;
      const snapshot = this.confirmed;
      // A second edit can follow a first one still in flight. Skipped queued
      // previews never advance the expected server value.
      const expected = previous?.saved ? previous.value : before;
      try {
        const result = await api<{ user: UserInfo }>("/api/me/preferences", "PATCH", { [key]: value },
          { "X-Orbit-Expected": JSON.stringify({ [key]: expected }) });
        request.saved = result.user.id === snapshot.id && result.user[key] === value;
      } catch (error) {
        conflict = error instanceof ApiError && error.status === 412;
      } finally {
        this.writing = undefined;
      }
      const refreshed = this.confirmed !== snapshot;
      // A workspace refresh might already include a later edit on another device.
      if (request.saved && !refreshed) this.confirmed = { ...snapshot, [key]: value };
      if (!current()) return;
      this.pending.delete(key);
      delete this.preview[key];
      onFinish(request.saved, conflict, refreshed);
    });
  }

  cancel() {
    this.pending.clear();
  }
}
