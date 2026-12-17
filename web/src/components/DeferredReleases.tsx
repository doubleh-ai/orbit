import { Check, Sparkles } from "lucide-react";
import { deferredView } from "../deferredView";
import { CURRENT_VERSION } from "../releaseVersion";
import { useModalFocus } from "../ui";
import { useSwipeDismiss } from "../swipeBack";
import { CloseIcon } from "./Icons";
import type { ReleaseProps } from "./ReleaseNotesModal";
import "../styles/release-notes.css";

const History = deferredView(() => import("./ReleaseNotesModal").then(m => m.ReleaseHistory));

// The dialog owns focus and dismissal for the whole download, including retries.
export function ReleaseNotesModal(props: ReleaseProps) {
  const { onClose, t, buildRev } = props;
  const modalRef = useModalFocus(onClose);
  useSwipeDismiss(modalRef, { enabled: true, interactive: true, onDismiss: onClose });
  const revLabel = buildRev && buildRev !== "dev" ? buildRev : "";

  return (
    <div className="scrim" onMouseDown={onClose}>
      <div
        ref={modalRef}
        className="modal rn-modal"
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={t("whatsNewTitle")}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <header className="rn-hd">
          <div className="rn-hd-main">
            <span className="rn-hd-ic" aria-hidden="true"><Sparkles size={17} strokeWidth={1.75} /></span>
            <div className="rn-hd-copy">
              <div className="rn-hd-row">
                <h2>{t("whatsNewTitle")}</h2>
                <span className="rn-ver-tag tnum">
                  {CURRENT_VERSION}{revLabel ? ` · ${revLabel}` : ""}
                </span>
              </div>
              <p className="muted small">{t("whatsNewSub")}</p>
            </div>
          </div>
          <button type="button" className="icon-btn" onClick={onClose} aria-label={t("close")}>
            <CloseIcon size={18} />
          </button>
        </header>

        <History {...props} />

        <footer className="rn-ft">
          <span className="muted small tnum">
            {t("whatsNewBuild", { v: CURRENT_VERSION, rev: buildRev || "dev" })}
          </span>
          <button type="button" className="btn primary sm" onClick={onClose}>
            <Check size={14} strokeWidth={2} aria-hidden="true" />
            <span>{t("whatsNewGotIt")}</span>
          </button>
        </footer>
      </div>
    </div>
  );
}
