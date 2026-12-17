import type { ReactNode } from "react";
import { useApp } from "../ctx";
import "../styles/missing-scope.css";

export function MissingScope({ kind, children }: { kind: "work" | "trips" | "life"; children: ReactNode }) {
  const { t } = useApp();
  const prefix = kind === "trips" ? "trip" : kind;
  return <section className="missing-scope stack">
    <div role="status">
      <h2>{t(`${prefix}Unavailable`)}</h2>
      <p className="muted">{t(`${prefix}ChooseAgain`)}</p>
    </div>
    {children}
  </section>;
}
