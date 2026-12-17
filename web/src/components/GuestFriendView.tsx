import { useLayoutEffect, useState } from "react";
import { useGuestRefresh } from "../useGuestRefresh";
import { ArrowRight, UserCheck } from "lucide-react";
import { ApiError, api, setCsrf } from "../api";
import type { Locale, PublicFriendLinkData, Theme, UserInfo } from "../types";
import { Seg } from "../ui";
import { ConnectionsIcon, MoonIcon, OrbitMark, SunIcon } from "./Icons";
import { Monogram } from "./MascotAvatar";
import "../styles/connections.css";

interface Props {
  token: string;
  bindToken: string;
  inviteCode: string;
  viewer: UserInfo | null;
  locale: Locale;
  theme: Theme;
  t: (key: string, vars?: Record<string, string | number>) => string;
  toggleLang: () => void;
  toggleTheme: () => void;
  onExitToConnections: (authed?: { user: UserInfo; csrf: string }, connectedToast?: boolean) => void;
}

export function GuestFriendView({
  token,
  bindToken,
  inviteCode,
  viewer,
  locale,
  theme,
  t,
  toggleLang,
  toggleTheme,
  onExitToConnections,
}: Props) {
  const [info, setInfo] = useState<PublicFriendLinkData | null>(null);
  const { attempt, retry } = useGuestRefresh();
  const [missing, setMissing] = useState(false);
  const [access, setAccess] = useState<"checking" | "verified" | "failed">("checking");
  const [authMode, setAuthMode] = useState<"login" | "register">(inviteCode ? "register" : "login");
  const [invite, setInvite] = useState(inviteCode);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [signedIn, setSignedIn] = useState<{ user: UserInfo; csrf: string }>();
  const activeUser = signedIn?.user ?? viewer;

  useLayoutEffect(() => {
    let active = true;
    setAccess("checking");
    const qs = bindToken ? `?bind=${encodeURIComponent(bindToken)}` : "";
    api<PublicFriendLinkData>(`/api/public/friend/${encodeURIComponent(token)}${qs}`)
      .then((res) => {
        if (!active) return;
        setMissing(false);
        setInfo(res);
        setAccess("verified");
        if (!attempt && !inviteCode && res.registration_mode === "open") {
          setAuthMode("register");
        }
      })
      .catch(err => {
        if (!active) return;
        if (err instanceof ApiError && [403, 404, 410, 422].includes(err.status)) {
          setInfo(null);
          setMissing(true);
        } else setAccess("failed");
      });
    return () => { active = false; };
  }, [token, bindToken, inviteCode, attempt]);

  async function connectNow(authed?: { user: UserInfo; csrf: string }) {
    setBusy(true);
    setError("");
    try {
      await api(`/api/public/friend/${encodeURIComponent(token)}/connect`, "POST", {
        bind_token: bindToken,
      });
      onExitToConnections(authed, true);
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setMissing(true);
      } else if (e instanceof ApiError && e.status === 422) {
        setError(t("connAlreadyProfile"));
      } else {
        setError(t("actionFailed"));
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleAuthAndConnect(form: HTMLFormElement) {
    const d = new FormData(form);
    setBusy(true);
    setError("");
    try {
      const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";
      const body: Record<string, string> = {
        username: String(d.get("username") ?? "").trim(),
        password: String(d.get("password") ?? ""),
      };
      if (authMode === "register") {
        body.display_name = String(d.get("display") ?? "").trim();
        body.locale = locale;
        body.timezone = timezone;
        if (info?.registration_mode === "invite_only") {
          body.invite_code = invite.trim();
        }
      }
      const res = await api<{ user: UserInfo; csrf: string }>(`/api/auth/${authMode}`, "POST", body);
      setCsrf(res.csrf);
      setSignedIn(res);
      await connectNow(res);
    } catch (e) {
      const status = e instanceof ApiError ? e.status : 0;
      if (status === 403) {
        setError(authMode === "login" ? t("accountDisabled") : info?.registration_mode === "closed" ? t("regClosedHint") : t("badInvite"));
      } else if (status === 401) {
        setError(t("badLogin"));
      } else if (status === 409) {
        setError(t("nameTaken"));
      } else {
        setError(t("loginFailed"));
      }
      setBusy(false);
    }
  }

  const hostCity = info ? (info.host.city_name?.[locale] || info.host.city) : "";
  const isSelf = Boolean(activeUser && info && activeUser.username === info.host.username);

  return (
    <div className="guest-friend-shell">
      <div className="ios-status-cap" aria-hidden="true" />
      <header className="guest-friend-top">
        <a className="guest-friend-brand" href="/#connections">
          <OrbitMark size={20} />
          <span>doubleh Orbit</span>
        </a>
        <div className="row-gap">
          <button type="button" className="top-pill lang" onClick={toggleLang} aria-label={t("language")}>
            <span data-on={locale === "zh"}>中</span><i>/</i><span data-on={locale === "en"}>EN</span>
          </button>
          <button type="button" className="icon-btn" onClick={toggleTheme} aria-label={t("theme")}>
            {theme === "dark" ? <SunIcon size={16} /> : <MoonIcon size={16} />}
          </button>
        </div>
      </header>

      <main className="guest-friend-main">
        <section className="card guest-friend-card">
          <div className="row-gap">
            <span className="conn-kind-pill">
              <ConnectionsIcon size={13} />
              <span>{t("guestFriendBadge")}</span>
            </span>
          </div>

          {!missing && access === "failed" && <div className="stack" role="alert">
            <span>{t("guestCoopOffline")}</span>
            <button type="button" className="btn sm" onClick={retry}>{t("entryRefresh")}</button>
          </div>}
          {!missing && access === "checking" && <p className="muted" role="status">{t("loading")}</p>}
          {missing ? (
            <>
              <h2>{t("guestFriendUnavailable")}</h2>
              <button type="button" className="btn primary" onClick={() => onExitToConnections(signedIn, false)}>
                {t("guestFriendOpenCabin")}
              </button>
            </>
          ) : info && (
            <div style={{ display: access === "verified" ? "contents" : "none" }}>
              <div className="guest-friend-host">
                <Monogram name={info.host.display_name} size={46} />
                <div className="guest-friend-host-meta">
                  <strong>{info.host.display_name}</strong>
                  <small className="tnum">@{info.host.username} · {hostCity} ({info.host.offset})</small>
                </div>
              </div>

              <div>
                <h2 style={{ margin: "0 0 6px" }}>{t("guestFriendTitle", { name: info.host.display_name })}</h2>
                <p className="muted small" style={{ margin: 0, lineHeight: 1.55 }}>{t("guestFriendSub")}</p>
              </div>

              {info.bind_contact_name && (
                <div className="guest-friend-bind-banner">
                  {t("guestFriendBindNotice", { name: info.bind_contact_name })}
                </div>
              )}

              {activeUser ? (
                isSelf ? (
                  <div className="stack">
                    <p className="muted small">{t("guestFriendSelfHint")}</p>
                    <button type="button" className="btn primary" onClick={() => onExitToConnections(signedIn, false)}>
                      <span>{t("guestFriendOpenCabin")}</span>
                    </button>
                  </div>
                ) : (
                  <div className="stack">
                    <p className="muted small">@{activeUser.username}</p>
                    {error && <p className="chat-error" role="alert">{error}</p>}
                    <button type="button" className="btn primary" disabled={busy} onClick={() => void connectNow(signedIn)}>
                      <UserCheck size={15} strokeWidth={1.85} />
                      <span>{t("guestFriendConnectBtn")}</span>
                    </button>
                  </div>
                )
              ) : (
                <div className="stack">
                  <p className="muted small" style={{ margin: 0 }}>{t("guestFriendAuthHint")}</p>
                  {info.registration_mode !== "closed" && (
                    <Seg
                      value={authMode}
                      label={t("signIn")}
                      onChange={(m) => {
                        setAuthMode(m);
                        setError("");
                      }}
                      options={[
                        { id: "login", label: t("signIn") },
                        { id: "register", label: t("createAccount") },
                      ]}
                    />
                  )}
                  <form
                    className="stack"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void handleAuthAndConnect(e.currentTarget);
                    }}
                  >
                    <label className="field">
                      <span>{t("username")}</span>
                      <input name="username" placeholder={t("usernamePh")} required minLength={3} maxLength={32} />
                    </label>
                    {authMode === "register" && (
                      <label className="field">
                        <span>{t("displayName")}</span>
                        <input
                          name="display"
                          defaultValue={info.bind_contact_name || ""}
                          placeholder={t("displayNamePh")}
                          maxLength={40}
                        />
                      </label>
                    )}
                    {authMode === "register" && info.registration_mode === "invite_only" && (
                      <label className="field">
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
                    <label className="field">
                      <span>{t("password")}</span>
                      <input name="password" type="password" placeholder={t("passwordPh")} required minLength={8} maxLength={128} />
                    </label>
                    {error && <p className="chat-error" role="alert">{error}</p>}
                    <button type="submit" className="btn primary" disabled={busy}>
                      <span>{busy ? t("verifyingAuth") : t("guestFriendConnectBtn")}</span>
                      <ArrowRight size={14} strokeWidth={1.85} />
                    </button>
                  </form>
                </div>
              )}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
