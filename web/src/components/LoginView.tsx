import { useEffect, useRef, useState } from "react";
import { ArrowRight, Briefcase, Eye, EyeOff, Sparkles, X } from "lucide-react";
import { api, ApiError, setCsrf } from "../api";
import { useCompanionEdition } from "../companionEdition";
import { isTemporaryDevice, setTemporaryDevice } from "../devicePrivacy";
import { CURRENT_VERSION } from "../releases";
import type { Locale, Skin, Theme, UserInfo } from "../types";
import type { CompanionPose } from "../vendor/dh-companion/types";
import { CompanionThumbnail, MascotAvatar } from "./MascotAvatar";
import { ReleaseNotesModal } from "./ReleaseNotesModal";
import { OrbitMark } from "./Icons";
import "../styles/login.css";

interface CastMember {
  name: string;
  animal: string;
}

const CAST: CastMember[] = [
  { name: "Navi", animal: "devon" },
  { name: "Tempo", animal: "bluegold" },
  { name: "Forge", animal: "cheetahcub" },
  { name: "Roam", animal: "bengal" },
  { name: "Iggy", animal: "iggy" },
  { name: "Scout", animal: "aby" },
];

const POSES: { id: Exclude<CompanionPose, "auto">; key: string }[] = [
  { id: "sit", key: "poseSit" },
  { id: "work", key: "poseWork" },
  { id: "rest", key: "poseRest" },
];

interface Props {
  t: (key: string, vars?: Record<string, string | number>) => string;
  locale: Locale;
  theme: Theme;
  skin: Skin;
  toggleLang: () => void;
  toggleTheme: () => void;
  toggleSkin: () => void;
  onAuthed: (user: UserInfo, csrf: string) => void;
}

export function LoginView({ t, locale, theme, skin, toggleLang, toggleTheme, toggleSkin, onAuthed }: Props) {
  const urlInvite = new URLSearchParams(window.location.search).get("invite") || "";
  const [mode, setMode] = useState<"login" | "register">(urlInvite ? "register" : "login");
  const [invite, setInvite] = useState(urlInvite);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [demo, setDemo] = useState(false);
  const [regMode, setRegMode] = useState<"open" | "invite_only" | "closed" | "bootstrap">("open");
  const [bootstrap, setBootstrap] = useState(false);
  const [showPwd, setShowPwd] = useState(false);
  const [buildRev, setBuildRev] = useState("");
  const [releasesOpen, setReleasesOpen] = useState(false);
  const [heroIdx, setHeroIdx] = useState(0);
  const [pose, setPose] = useState<Exclude<CompanionPose, "auto">>("sit");
  const [celebrating, setCelebrating] = useState(false);
  const celebrateTimer = useRef<number>(0);
  const pwdRef = useRef<HTMLInputElement | null>(null);
  const crewDialogRef = useRef<HTMLDialogElement | null>(null);

  useEffect(() => {
    api<{ demo: boolean; registration_mode?: "open" | "invite_only" | "closed" | "bootstrap"; bootstrap?: boolean; version?: string }>("/api/health")
      .then((h) => {
        setDemo(Boolean(h.demo));
        if (h.version) setBuildRev(h.version);
        const rm = h.registration_mode || "open";
        setRegMode(rm);
        const boot = Boolean(h.bootstrap);
        setBootstrap(boot);
        if (boot) setMode("register");
        else if (rm === "closed") setMode("login");
      })
      .catch(() => undefined);
    return () => window.clearTimeout(celebrateTimer.current);
  }, []);

  function triggerPet() {
    window.clearTimeout(celebrateTimer.current);
    setCelebrating(true);
    celebrateTimer.current = window.setTimeout(() => setCelebrating(false), 1550);
  }

  function togglePasswordVisibility() {
    const input = pwdRef.current;
    const start = input?.selectionStart ?? null;
    const end = input?.selectionEnd ?? null;
    const dir = input?.selectionDirection ?? undefined;
    setShowPwd((prev) => !prev);
    window.requestAnimationFrame(() => {
      if (input && start !== null && end !== null) {
        try {
          input.setSelectionRange(start, end, dir);
        } catch {
          /* ignore unsupported selection restore */
        }
      }
    });
  }

  async function submit(form: HTMLFormElement) {
    const d = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";
      const body: Record<string, string> = {
        username: String(d.get("username")).trim(),
        password: String(d.get("password")),
      };
      if (mode === "register") {
        Object.assign(body, { display_name: String(d.get("display") ?? "").trim(), locale, timezone });
        if (regMode === "invite_only") body.invite_code = invite.trim();
      }
      let res;
      try {
        res = await api<{ user: UserInfo; csrf: string }>(`/api/auth/${mode}`, "POST", body);
      } catch (e) {
        if (mode === "register" && e instanceof ApiError && e.status === 422) {
          delete body.timezone;
          res = await api<{ user: UserInfo; csrf: string }>(`/api/auth/${mode}`, "POST", body);
        } else throw e;
      }
      setCsrf(res.csrf);
      onAuthed(res.user, res.csrf);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0;
      if (status === 403) {
        setError(mode === "login" ? t("accountDisabled") : regMode === "closed" ? t("regClosedHint") : t("badInvite"));
      } else {
        setError(
          status === 401
            ? t("badLogin")
            : status === 409
              ? t("nameTaken")
              : status === 429
                ? t("tooMany")
                : status === 422
                  ? t("badInput")
                  : t("loginFailed"),
        );
      }
    } finally {
      setBusy(false);
    }
  }

  async function enterDemo() {
    setBusy(true);
    try {
      const res = await api<{ user: UserInfo; csrf: string }>("/api/auth/demo", "POST");
      setCsrf(res.csrf);
      onAuthed(res.user, res.csrf);
    } catch {
      setError(t("loginFailed"));
    } finally {
      setBusy(false);
    }
  }

  const edition = useCompanionEdition();
  const hero = CAST[heroIdx];
  const heroStatus = celebrating ? "celebrate" : pose === "work" ? "working" : pose === "rest" ? "resting" : "idle";

  return (
    <div className="login-shell" data-skin={skin}>
      <div className="ios-status-cap" aria-hidden="true" />

      <header className="login-topbar">
        <div className="login-topbar-brand">
          <span className="login-topbar-logo" aria-hidden="true">
            <OrbitMark size={22} />
          </span>
          <span className="login-topbar-word">Orbit<small>DOUBLEH · OS</small></span>
        </div>
        <div className="login-topbar-controls">
          <button
            type="button"
            className="login-skin-btn"
            data-minimal={skin === "minimal" || undefined}
            onClick={toggleSkin}
            title={t(skin === "minimal" ? "skinSwitchToCompanion" : "skinSwitchToMinimal")}
            aria-label={t(skin === "minimal" ? "skinSwitchToCompanion" : "skinSwitchToMinimal")}
          >
            {skin === "minimal" ? <Briefcase size={14} aria-hidden="true" /> : <Sparkles size={14} aria-hidden="true" />}
            <span>{t(skin === "minimal" ? "skinShortMinimal" : "skinShortCompanion")}</span>
          </button>
          <div className="login-pill-seg" role="group" aria-label={t("language")}>
            <button
              type="button"
              className={locale === "zh" ? "is-active" : ""}
              aria-pressed={locale === "zh"}
              onClick={() => { if (locale !== "zh") toggleLang(); }}
            >
              中文
            </button>
            <button
              type="button"
              className={locale === "en" ? "is-active" : ""}
              aria-pressed={locale === "en"}
              onClick={() => { if (locale !== "en") toggleLang(); }}
            >
              EN
            </button>
          </div>
          <div className="login-pill-seg" role="group" aria-label={t("theme")}>
            <button
              type="button"
              className={theme === "light" ? "is-active" : ""}
              aria-pressed={theme === "light"}
              onClick={() => { if (theme !== "light") toggleTheme(); }}
            >
              {t("themeLight")}
            </button>
            <button
              type="button"
              className={theme === "dark" ? "is-active" : ""}
              aria-pressed={theme === "dark"}
              onClick={() => { if (theme !== "dark") toggleTheme(); }}
            >
              {t("themeDark")}
            </button>
          </div>
        </div>
      </header>

      <main className="login-stage-main">
        <div className="login-stage-card">
          <section className="login-form-pane">
            <div className="login-card-head">
              <div className="login-card-titles"><h1>{mode === "login" ? t("loginNewWelcome") : t("loginRegisterTitle")}</h1></div>
            </div>

            {bootstrap && <div className="login-notice">{t("bootstrapClaimHint")}</div>}

            <form
              className="login-form"
              onSubmit={(e) => {
                e.preventDefault();
                void submit(e.currentTarget);
              }}
            >
              <label className="login-field">
                <span>{t("username")}</span>
                <input
                  name="username"
                  placeholder={t("usernamePh")}
                  autoComplete="username"
                  required
                  minLength={3}
                  maxLength={32}
                  autoFocus
                />
              </label>

              {mode === "register" && (
                <label className="login-field">
                  <span>{t("displayName")}</span>
                  <input name="display" placeholder={t("displayNamePh")} maxLength={40} />
                </label>
              )}

              {mode === "register" && regMode === "invite_only" && (
                <label className="login-field">
                  <span>{t("inviteCode")}</span>
                  <input
                    name="invite_code"
                    value={invite}
                    onChange={(e) => setInvite(e.target.value)}
                    placeholder={t("inviteCodePh")}
                    required
                    maxLength={64}
                  />
                </label>
              )}

              <label className="login-field">
                <span>{t("password")}</span>
                <div className="login-password">
                  <input
                    ref={pwdRef}
                    name="password"
                    type={showPwd ? "text" : "password"}
                    placeholder={t("passwordPh")}
                    autoComplete={mode === "login" ? "current-password" : "new-password"}
                    required
                    minLength={8}
                    maxLength={128}
                  />
                  <button
                    type="button"
                    className="login-password-toggle"
                    aria-label={showPwd ? t("hidePassword") : t("showPassword")}
                    aria-pressed={showPwd}
                    onClick={togglePasswordVisibility}
                  >
                    {showPwd ? <EyeOff size={18} /> : <Eye size={18} />}
                  </button>
                </div>
              </label>

              {error && (
                <div className="login-notice warn" role="alert">
                  {error}
                </div>
              )}

              <label className="switch small login-device">
                <input type="checkbox" defaultChecked={isTemporaryDevice()} disabled={busy} onChange={(event) => setTemporaryDevice(event.target.checked)} />
                {t("deviceTemp")}
              </label>
              <button type="submit" className="login-submit" disabled={busy}>
                <span>{busy ? t("verifyingAuth") : mode === "login" ? t("signIn") : t("createAccount")}</span>
                {!busy && (
                  <span className="login-submit-arr" aria-hidden="true">
                    <ArrowRight size={15} />
                  </span>
                )}
              </button>
            </form>

            {(regMode !== "closed" || demo) && (
              <div className="login-alt">
                {regMode !== "closed" && (
                  <button
                    type="button"
                    className="login-mode-link"
                    onClick={() => {
                      setMode(mode === "login" ? "register" : "login");
                      setError("");
                    }}
                  >
                    {mode === "login" ? t("toRegister") : t("toLogin")}
                  </button>
                )}
                {demo && (
                  <button type="button" className="login-demo-btn" onClick={enterDemo} disabled={busy}>
                    {t("demoEnter")}
                  </button>
                )}
              </div>
            )}
          </section>
          {skin !== "minimal" && <aside className="login-companion-pane">
            <span className="login-companion-ring" aria-hidden="true" />
            <button type="button" className="login-greeting-pet" data-edition={edition} data-celebrate={celebrating} onClick={triggerPet} aria-label={`Navi · ${t("posePet")}`}>
              <MascotAvatar animal="devon" artStyle="cel" variant="full" pose="sit" shape="floating" motionMode="daily"
                status={celebrating ? "celebrate" : "idle"} ring={false} size={190} name="Navi" />
              {edition === "story" && celebrating && <Sparkles aria-hidden="true" className="login-pet-spark" size={20} />}
            </button>
            <p className="login-companion-greeting">{t("loginHelloNavi")}</p>
            <button type="button" className="login-meet-crew" onClick={() => crewDialogRef.current?.showModal()} aria-haspopup="dialog">
              {t("loginMeetCrew")} <ArrowRight size={14} aria-hidden="true" />
            </button>
          </aside>}
        </div>
        <button
          type="button"
          className="login-version-bar"
          onClick={() => setReleasesOpen(true)}
          aria-label={t("whatsNewOpen", { v: CURRENT_VERSION })}
        >
          <Sparkles size={13} strokeWidth={1.75} aria-hidden="true" />
          <span className="tnum">Orbit {CURRENT_VERSION}{buildRev && buildRev !== "dev" ? ` · ${buildRev}` : ""}</span>
          <span>· {t("whatsNewBtn")}</span>
        </button>
      </main>
      <dialog ref={crewDialogRef} className="login-crew-dialog" aria-labelledby="login-crew-title">
        <div className="login-crew-heading">
          <div><h2 id="login-crew-title">{t("loginMeetCrew")}</h2><p>{t("loginMeetCrewHint")}</p></div>
          <button type="button" className="login-crew-close" aria-label={t("close")} onClick={() => crewDialogRef.current?.close()}><X size={17} /></button>
        </div>
        <div className="login-crew-display">
          <button type="button" className="login-crew-pet" data-edition={edition} data-celebrate={celebrating} onClick={triggerPet} aria-label={`${hero.name} · ${t("posePet")}`}>
            <MascotAvatar key={hero.animal} animal={hero.animal} artStyle="cel" variant="full" pose={pose} shape="floating" engine="rig"
              status={heroStatus} ring={false} size={160} name={hero.name} />
            {edition === "story" && celebrating && <Sparkles aria-hidden="true" className="login-pet-spark" size={20} />}
          </button>
          <div className="login-crew-identity"><strong>{hero.name}</strong><span>{t(`crewRole_${hero.name}`)}</span></div>
        </div>
        {edition === "classic" && <div className="login-pose-bar" role="group" aria-label={t("crewPetHint")}>
          {POSES.map((p) => <button key={p.id} type="button" className={pose === p.id ? "login-pose-btn is-on" : "login-pose-btn"}
            aria-pressed={pose === p.id} onClick={() => setPose(p.id)}>{t(p.key)}</button>)}
          <button type="button" className="login-pose-btn is-pet" onClick={triggerPet}><Sparkles size={13} aria-hidden="true" /> {t("posePet")}</button>
        </div>}
        <div className="login-cast" role="group" aria-label={t("crewStandby")}>
          {CAST.map((member, idx) => <button key={member.animal} type="button" aria-pressed={heroIdx === idx} className="login-cast-btn"
            data-active={heroIdx === idx} title={`${member.name} · ${t(`crewRole_${member.name}`)}`} onClick={() => setHeroIdx(idx)}>
            <CompanionThumbnail animal={member.animal} alt="" width={42} height={42} draggable={false} /><span>{member.name}</span>
          </button>)}
        </div>
      </dialog>
      <ReleaseNotesModal
        open={releasesOpen}
        onClose={() => setReleasesOpen(false)}
        locale={locale}
        t={t}
        buildRev={buildRev}
      />
    </div>
  );
}
