/** Parse only Google's own file URLs. Never send the original link, keys or tracking parameters. */
export type DriveTarget = { id: string; gid?: number; area?: string };
const fileId = /^[A-Za-z0-9_-]{5,200}$/;
const a1 = /^(?:[^!:?*\[\]/\\\r\n]{1,64}!)?\$?[A-Za-z]{1,3}\$?[1-9]\d{0,5}(?::\$?[A-Za-z]{1,3}\$?[1-9]\d{0,5})?$/;

export function driveTarget(input: string): DriveTarget | undefined {
  const raw = input.trim();
  if (fileId.test(raw)) return { id: raw };
  let url: URL;
  try { url = new URL(raw); } catch { return; }
  if (!["https://docs.google.com", "https://drive.google.com"].includes(url.origin)
      || url.username || url.password) return;
  const path = /^\/(?:document|spreadsheets|file)\/(?:u\/\d+\/)?d\/([\w-]+)(?:\/|$)/.exec(url.pathname);
  const id = path?.[1] ?? (url.pathname === "/open" ? url.searchParams.get("id") : null);
  if (!id || !fileId.test(id)) return;

  // Google may repeat gid in both the query and fragment. Contradictory
  // targets must never silently fall back to B2 or to another worksheet.
  const params = new URLSearchParams(url.search);
  new URLSearchParams(url.hash.slice(1)).forEach((value, name) => params.append(name, value));
  const unique = (key: string) => Array.from(new Set(params.getAll(key)));
  const gids = unique("gid"), areas = unique("range");
  if (gids.length > 1 || areas.length > 1 || params.has("rangeid")
      || unique("id").some(other => other !== id)) return;
  const target: DriveTarget = { id };
  if (gids.length) {
    if (!/^\d{1,10}$/.test(gids[0]) || Number(gids[0]) > 2147483647) return;
    target.gid = Number(gids[0]);
  }
  if (areas.length) {
    if (!a1.test(areas[0])) return;
    const split = areas[0].lastIndexOf("!") + 1;
    target.area = areas[0].slice(0, split) + areas[0].slice(split).replace(/\$/g, "");
  }
  return target;
}
