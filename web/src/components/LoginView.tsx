import { useEffect, useState } from "react";
import { api, ApiError, setCsrf } from "../api";
import type { Locale, Theme, UserInfo } from "../types";
import { MascotAvatar } from "./MascotAvatar";
import { MoonIcon, OrbitMark, SunIcon } from "./Icons";

const CREW = [["Navi", "aby"], ["Tempo", "bluegold"], ["Forge", "cheetahcub"], ["Roam", "bengal"], ["Scout", "devon"]];

interface Props {
  t: (key: string, vars?: Record<string, string | number>) => string;
  locale: Locale;
  theme: Theme;
  toggleLang: () => void;
  toggleTheme: () => void;
  onAuthed: (user: UserInfo, csrf: string) => void;
}

export function LoginView({ t, locale, theme, toggleLang, toggleTheme, onAuthed }: Props) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [demo, setDemo] = useState(false);

  useEffect(() => {
    api<{ demo: boolean }>("/api/health").then((h) => setDemo(h.demo)).catch(() => undefined);
  }, []);

  async function submit(form: HTMLFormElement) {
    const d = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";
      const body: Record<string, string> = { username: String(d.get("username")).trim(), password: String(d.get("password")) };
      if (mode === "register") Object.assign(body, { display_name: String(d.get("display") ?? "").trim(), locale, timezone });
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
      setError(status === 401 ? t("badLogin") : status === 409 ? t("nameTaken") : status === 429 ? t("tooMany") : status === 422 ? t("badInput") : t("loginFailed"));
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

  return (
    <div className="login">
      <div className="login-tools">
        <button type="button" className="btn ghost sm" onClick={toggleLang}>{locale === "zh" ? "中 / EN" : "EN / 中"}</button>
        <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>{theme === "dark" ? <SunIcon size={18} /> : <MoonIcon size={18} />}</button>
      </div>
      <main className="login-card card">
        <div className="login-brand"><span className="brand-mark"><OrbitMark size={30} /></span><div><h1>doubleh Orbit</h1><p className="muted">{t("tagline")}</p></div></div>
        <div className="crew-row" aria-hidden="true">
          {CREW.map(([n, a]) => <MascotAvatar key={n} url={`/avatars/cats/bust_matte_${a}.png`} name={n} size={46} ring={false} />)}
        </div>
        <form className="stack" onSubmit={(e) => { e.preventDefault(); void submit(e.currentTarget); }}>
          <label className="field">{t("username")}<input name="username" autoComplete="username" required minLength={3} maxLength={32} autoFocus /></label>
          {mode === "register" && <label className="field">{t("displayName")}<input name="display" maxLength={40} /></label>}
          <label className="field">{t("password")}<input name="password" type="password" autoComplete={mode === "login" ? "current-password" : "new-password"} required minLength={8} maxLength={128} /></label>
          {error && <div className="notice warn" role="alert">{error}</div>}
          <button className="btn primary wide" disabled={busy}>{mode === "login" ? t("signIn") : t("createAccount")}</button>
        </form>
        <div className="login-alt">
          <button type="button" className="link" onClick={() => { setMode(mode === "login" ? "register" : "login"); setError(""); }}>{mode === "login" ? t("toRegister") : t("toLogin")}</button>
          {demo && <button type="button" className="btn wide" onClick={enterDemo} disabled={busy}>{t("demoEnter")}</button>}
        </div>
      </main>
    </div>
  );
}
