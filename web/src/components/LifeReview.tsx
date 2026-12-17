import { useApp } from "../ctx";
import "./LifeReview.css";

export function LifeReview({ text, choose }: { text?: string; choose: (keep: boolean) => void }) {
  const { t } = useApp();
  return <div className="notice warn stack life-review" role="alert">
    <strong>{t(text ? "lifeCompare" : "lifeRecordGone")}</strong>
    {text && <>
      <p>{text}</p>
      <div className="row-gap wrap">
        <button type="button" className="btn sm" onClick={() => choose(false)}>{t("tripCompareUseNew")}</button>
        <button type="button" className="btn sm" onClick={() => choose(true)}>{t("lifeKeepChanges")}</button>
      </div>
    </>}
  </div>;
}
