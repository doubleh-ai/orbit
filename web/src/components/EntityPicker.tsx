import { useState, type ReactNode } from "react";
import { ChevronDown, MoreHorizontal, Search } from "lucide-react";
import { Modal, Select } from "../ui";
import { useApp } from "../ctx";

export type PickerItem = { id: number; name: string; detail?: string; date?: string; dateIsCreated?: boolean; type?: string; group?: string; groupCollapsed?: boolean };

export function EntityPicker({ items, activeId, onPick, label, leading, beforeMore, afterMore, compactLabel, maxVisible = 9 }: {
  items: PickerItem[]; activeId?: number; onPick: (id: number) => void; label: string; leading?: ReactNode; beforeMore?: ReactNode; afterMore?: ReactNode; compactLabel?: string; maxVisible?: number;
}) {
  const { t } = useApp();
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [kind, setKind] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const active = items.find((item) => item.id === activeId);
  const shortcuts = items.filter((item) => !item.groupCollapsed);
  const visible = active ? [active, ...shortcuts.filter((item) => item.id !== active.id)] : shortcuts;
  const types = Array.from(new Set(items.map((item) => item.type).filter((value): value is string => Boolean(value))));
  const results = items.filter((item) => {
    const matchName = item.name.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase());
    return matchName && (!kind || item.type === kind) && (!from || !!item.date && item.date >= from) && (!to || !!item.date && item.date <= to);
  });
  return (
    <div className="entity-switcher" data-compact-trigger={compactLabel ? true : undefined}>
      {compactLabel && <button type="button" className="entity-pill entity-compact-trigger" data-active="true"
        aria-haspopup="dialog" title={t("entityBrowse", { label })} onClick={() => setOpen(true)}>
        <span className="entity-pill-name">{compactLabel}</span><ChevronDown size={15} strokeWidth={1.7} />
      </button>}
      <div className="entity-switcher-items" aria-label={label}>
        {leading}
        {visible.slice(0, maxVisible).map((item) => (
          <button key={item.id} type="button" className="entity-pill" data-active={item.id === activeId} aria-pressed={item.id === activeId}
            title={item.name} onClick={() => onPick(item.id)}>
            <span className="entity-pill-name">{item.name}</span>{item.detail && <small>{item.detail}</small>}
          </button>
        ))}
      </div>
      {(beforeMore || afterMore) ? <div className="entity-switcher-tools">{beforeMore}
        {items.length > 1 && <button type="button" className="btn sm entity-more" onClick={() => setOpen(true)}
          aria-label={t("entityBrowse", { label })} title={t("entityBrowse", { label })}><MoreHorizontal size={16} /> <span>{t("entityMore")}</span></button>}{afterMore}
      </div> : items.length > 1 && <button type="button" className="btn sm entity-more" onClick={() => setOpen(true)}
        aria-label={t("entityBrowse", { label })} title={t("entityBrowse", { label })}><MoreHorizontal size={16} /> <span>{t("entityMore")}</span></button>}
      {open && <Modal title={t("entityBrowse", { label })} closeLabel={t("close")} onClose={() => setOpen(false)}>
        <div className="stack entity-dialog">
          {compactLabel && leading && <div className="row-gap wrap entity-quick-scopes" onClick={(event) => { if ((event.target as Element).closest("button")) setOpen(false); }}>{leading}</div>}
          <label className="entity-search"><Search size={15} /><input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder={t("entitySearch")} aria-label={t("entitySearch")} /></label>
          <div className="entity-filters">
            {types.length > 1 && <Select ariaLabel={t("entityType")} value={kind} onChange={setKind}
              options={[{ value: "", label: t("entityAllTypes") }, ...types.map((type) => ({ value: type, label: type }))]} />}
            <label><span>{t("entityDateFrom")}</span><input type="date" value={from} onChange={(event) => setFrom(event.target.value)} /></label>
            <label><span>{t("entityDateTo")}</span><input type="date" value={to} onChange={(event) => setTo(event.target.value)} /></label>
          </div>
          {(from || to) && <p className="small muted">{t("entityDateHint")}</p>}
          <div className="entity-results">
            {Array.from(new Set(results.map((item) => item.group || ""))).map((group) => {
              const entries = results.filter((item) => (item.group || "") === group);
              const rows = entries.map((item) => <button key={item.id} type="button" className="entity-result" data-active={item.id === activeId}
                onClick={() => { onPick(item.id); setOpen(false); }}>
                <span><strong>{item.name}</strong>{item.detail && <small>{item.detail}</small>}</span>
                {item.date && <time className="tnum">{item.dateIsCreated && <span>{t("entityCreatedAt")} </span>}{item.date}</time>}
              </button>);
              return group ? <details key={group} open={!entries[0].groupCollapsed || !!search || undefined} className="entity-group"><summary className="entity-group-label">{group} <span>{entries.length}</span></summary>{rows}</details> : <div key="ungrouped">{rows}</div>;
            })}
            {!results.length && <p className="muted small">{t("entityNoResults")}</p>}
          </div>
        </div>
      </Modal>}
    </div>
  );
}
