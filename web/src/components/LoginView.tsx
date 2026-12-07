import { useEffect, useRef, useState } from "react";
import { ArrowRight, Eye, EyeOff } from "lucide-react";
import { api, ApiError, setCsrf } from "../api";
import type { Locale, Theme, UserInfo } from "../types";
import { LoginAmbientCanvas } from "./LoginAmbientCanvas";
import { MascotAvatar } from "./MascotAvatar";
import { OrbitMark } from "./Icons";
import "../styles/login.css";

const CREW: [string, string][] = [
  ["Navi", "aby"],
  ["Tempo", "bluegold"],
  ["Forge", "cheetahcub"],
  ["Roam", "bengal"],
  ["Scout", "devon"],
];

interface Props {
  t: (key: string, vars?: Record<string, string | number>) => string;
  locale: Locale;
  theme: Theme;
  toggleLang: () => void;
  toggleTheme: () => void;
  onAuthed: (user: UserInfo, csrf: string) => void;
}

export function LoginView({ t, locale, theme, toggleLang, toggleTheme, onAuthed }: Props) {
  const urlInvite = new URLSearchParams(window.location.search).get("invite") || "";
  const [mode, setMode] = useState<"login" | "register">(urlInvite ? "register" : "login");
  const [invite, setInvite] = useState(urlInvite);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [demo, setDemo] = useState(false);
  const [regMode, setRegMode] = useState<"open" | "invite_only" | "closed" | "bootstrap">("open");
  const [bootstrap, setBootstrap] = useState(false);
  const [showPwd, setShowPwd] = useState(false);
  const [activeCrew, setActiveCrew] = useState<string | null>(null);
  const pwdRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    api<{ demo: boolean; registration_mode?: "open" | "invite_only" | "closed" | "bootstrap"; bootstrap?: boolean }>("/api/health")
      .then((h) => {
        setDemo(Boolean(h.demo));
        const rm = h.registration_mode || "open";
        setRegMode(rm);
        const boot = Boolean(h.bootstrap);
        setBootstrap(boot);
        if (boot) setMode("register");
        else if (rm === "closed") setMode("login");
      })
      .catch(() => undefined);
  }, []);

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

  const crewCaption = activeCrew ? `${activeCrew} · ${t(`crewRole_${activeCrew}`)}` : t("crewStandby");

  return (
    <div className="login-shell">
      <LoginAmbientCanvas theme={theme} />

      <header className="login-topbar">
        <div className="login-topbar-brand">
          <OrbitMark size={22} />
          <span className="login-topbar-word">Orbit</span>
          <em className="login-topbar-badge">{t("loginBadge")}</em>
        </div>
        <div className="login-topbar-controls">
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
              className={theme === "dark" ? "is-active" : ""}
              aria-pressed={theme === "dark"}
              onClick={() => { if (theme !== "dark") toggleTheme(); }}
            >
              {t("themeDark")}
            </button>
            <button
              type="button"
              className={theme === "light" ? "is-active" : ""}
              aria-pressed={theme === "light"}
              onClick={() => { if (theme !== "light") toggleTheme(); }}
            >
              {t("themeLight")}
            </button>
          </div>
        </div>
      </header>

      <main className="login-stage-main">
        <section className="login-card">
          <div className="login-card-head">
            <span className="login-mark" aria-hidden="true">
              <OrbitMark size={25} />
            </span>
            <div className="login-card-titles">
              <h1>doubleh Orbit</h1>
              <p className="login-subtitle">{t("tagline")}</p>
            </div>
          </div>

          <div className="login-crew-bar" onMouseLeave={() => setActiveCrew(null)}>
            <div className="login-crew-avatars">
              {CREW.map(([name, asset]) => (
                <button
                  key={name}
                  type="button"
                  className="login-crew-btn"
                  data-active={activeCrew === name}
                  aria-label={`${name} · ${t(`crewRole_${name}`)}`}
                  onMouseEnter={() => setActiveCrew(name)}
                  onFocus={() => setActiveCrew(name)}
                  onBlur={() => setActiveCrew((cur) => (cur === name ? null : cur))}
                >
                  <MascotAvatar url={`/avatars/cats/bust_matte_${asset}.png`} name={name} size={32} ring={false} />
                </button>
              ))}
            </div>
            <span className="login-crew-caption">
              <i className="login-crew-dot" aria-hidden="true" />
              <span>{crewCaption}</span>
            </span>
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
      </main>
    </div>
  );
}
