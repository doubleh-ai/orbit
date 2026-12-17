import { useLayoutEffect, useRef, type MutableRefObject } from "react";
import { Inbox, LayoutGrid } from "lucide-react";
import { useApp } from "../ctx";
import { EntityPicker, type PickerItem } from "./EntityPicker";

// Keep a meaningful end of the name when several projects share a prefix.
// Full names remain available to screen readers and in the selected heading.
function compactNames(items: PickerItem[]) {
  if (items.length === 1) return [items[0].name];
  const names = items.map(({ name }) => name.trim().replace(/(.+)(项目| project)$/i, "$1"));
  const heads = names.map(name => {
    let count = 0;
    return Array.from(name).filter(char => (count += char.charCodeAt(0) > 127 ? 2 : 1) <= 8).join("").trim();
  });
  const labels = heads.map((head, index) => {
    if (heads.indexOf(head) === heads.lastIndexOf(head)) return head;
    return "…" + Array.from(names[index]).slice(-3).join("");
  });
  return labels.map((name, i) => labels.indexOf(name) === labels.lastIndexOf(name)
    ? name : (i + 1) + " " + Array.from(heads[i]).slice(0, 2).join(""));
}

export function WorkProjectTabs({ items, scope, choose, unassigned, previous }: {
  items: PickerItem[];
  scope: string;
  choose: (value: string) => void;
  unassigned: boolean;
  previous: MutableRefObject<string | undefined>;
}) {
  const { t } = useApp();
  const nav = useRef<HTMLElement>(null);
  const visible = items.slice(0, 3);
  const names = compactNames(visible);
  const tabs = [
    { id: "all", name: t("workAllProjects"), label: t("workAllShort"), icon: LayoutGrid, className: "work-all-projects" },
    ...visible.map((item, i) => ({ id: String(item.id), name: item.name, label: names[i], icon: null, className: "work-project-tab" })),
    ...(unassigned ? [{ id: "unassigned", name: t("workNoProject"), label: t("workNoProject"), icon: Inbox, className: "work-unassigned" }] : []),
  ];
  // ProjectBoard remounts to isolate open editors and pending writes.
  // Restore keyboard focus and move the underline without reordering tabs.
  useLayoutEffect(() => {
    const from = previous.current;
    previous.current = undefined;
    if (!from || !nav.current) return;
    const nodes = Array.from(nav.current.querySelectorAll<HTMLButtonElement>("[data-scope]"));
    const current = nodes.find(button => button.getAttribute("aria-pressed") === "true");
    const last = nodes.find(button => button.dataset.scope === from);
    if (!current) return;
    current.focus({ preventScroll: true });
    if (last) {
      current.style.setProperty("--tab-delta", (last.offsetLeft - current.offsetLeft) + "px");
      current.style.setProperty("--tab-length", last.offsetWidth + "px");
      current.dataset.arrived = "true";
    }
  }, [scope, previous]);

  return <nav className="work-project-tabs entity-switcher-items" ref={nav} aria-label={t("workChooseProject")}
    onKeyDown={event => {
      const target = event.target as HTMLElement;
      if (!target.dataset.scope || event.altKey || event.metaKey || event.ctrlKey) return;
      const buttons = Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>("[data-scope]"));
      const idx = buttons.findIndex(item => item === target);
      const next = event.key === "ArrowRight" ? idx + 1 : event.key === "ArrowLeft" ? idx - 1
        : event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : null;
      if (next === null) return;
      event.preventDefault();
      buttons[(next + buttons.length) % buttons.length].click();
    }}>
    {tabs.map(({ id, name, label, icon: Icon, className }) => (
      <button type="button" key={id} className={"work-scope " + className}
        data-scope={id} aria-label={name} title={name} aria-pressed={scope === id}
        onClick={() => {
          if (id === scope) return;
          previous.current = scope;
          choose(id);
        }}>
        {Icon && <Icon aria-hidden="true" size={16} strokeWidth={1.7} />}
        <span className="entity-pill-name">{Icon ? label : name}</span>
        {!Icon && <span className="work-short-name">{label}</span>}
      </button>
    ))}
    {items.length > visible.length && <div className="work-browse" data-selected={!tabs.some(tab => tab.id === scope)}>
      <EntityPicker label={t("navWork")} items={items} maxVisible={0} activeId={Number(scope)}
        onPick={id => choose(String(id))} />
    </div>}
  </nav>;
}
