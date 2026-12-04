/**
 * Public account pages (no session needed): accept invitation, forgot password, reset password,
 * plus the MFA enrolment screen used when an organisation/system policy requires 2FA.
 * Tokens arrive in the URL *fragment* (#token=...), which browsers never send to the server.
 */
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { api, problemMessage } from "../api/api";
import { useAuth } from "./auth";
import { ErrorBanner, Spinner } from "../components/ui";

export const PUBLIC_PATHS = ["/accept-invite", "/forgot-password", "/reset-password"];

export interface Branding { product_name: string; portal_title: string; portal_welcome: string; support_email: string }

export function useBranding(): Branding | null {
  const [b, setB] = useState<Branding | null>(null);
  useEffect(() => {
    fetch("/api/v1/auth/branding").then((r) => (r.ok ? r.json() : null)).then(setB).catch(() => undefined);
  }, []);
  return b;
}

function tokenFromHash(): string {
  return new URLSearchParams(window.location.hash.replace(/^#/, "")).get("token") ?? "";
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="auth-wrap">
      <div className="card auth-card stack">
        <h1>{title}</h1>
        {children}
      </div>
    </main>
  );
}

function PasswordFields({ min, pw, setPw, pw2, setPw2 }: {
  min: number; pw: string; setPw: (v: string) => void; pw2: string; setPw2: (v: string) => void;
}) {
  return (
    <>
      <label className="field"><span>New password <span className="hint">— at least {min} characters, upper and lower case and a digit</span></span>
        <input type="password" autoComplete="new-password" value={pw} onChange={(e) => setPw(e.target.value)} /></label>
      <label className="field"><span>Repeat password</span>
        <input type="password" autoComplete="new-password" value={pw2} onChange={(e) => setPw2(e.target.value)} /></label>
      {pw2 && pw !== pw2 && <p className="small" role="alert" style={{ color: "var(--danger)" }}>Passwords do not match.</p>}
    </>
  );
}

export function AcceptInvitePage({ homeHref }: { homeHref: string }) {
  const token = tokenFromHash();
  const [info, setInfo] = useState<{ email: string; display_name: string; organization: string; password_min_length: number;
                                     sso_required?: boolean } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!token) { setError(new Error("This link is invalid or has expired. Ask for a new one.")); return; }
    api<typeof info>("/api/v1/auth/invite/inspect", { json: { token } }).then(setInfo, setError);
  }, [token]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try { await api("/api/v1/auth/invite/accept", { json: { token, password: pw } }); setDone(true); history.replaceState(null, "", window.location.pathname); }
    catch (err) { setError(err); } finally { setBusy(false); }
  }
  if (done) return <Card title="You're all set"><p>Your account is active.</p><a className="btn btn-primary" href={homeHref}>Sign in</a></Card>;
  return (
    <Card title="Accept your invitation">
      {!info && !error && <Spinner />}
      {error && !info ? <p role="alert" className="alert alert-error">{problemMessage(error)}</p> : null}
      {info?.sso_required && (
        <div className="stack">
          <p>Welcome <strong>{info.display_name}</strong> ({info.email}). <strong>{info.organization}</strong> signs in with your company account, so there is no password to set.</p>
          <a className="btn btn-primary" href={`/api/v1/auth/sso/start?${new URLSearchParams({
            email: info.email, app: homeHref.includes("workspace") ? "workspace" : "portal" })}`}>Continue with single sign-on</a>
        </div>
      )}
      {info && !info.sso_required && (
        <form className="stack" onSubmit={submit}>
          <p>Welcome <strong>{info.display_name}</strong> ({info.email}). You have been invited to <strong>{info.organization}</strong>. Choose a password to activate your account.</p>
          <ErrorBanner error={error} />
          <PasswordFields min={info.password_min_length} pw={pw} setPw={setPw} pw2={pw2} setPw2={setPw2} />
          <button className="btn btn-primary" disabled={busy || !pw || pw !== pw2}>{busy ? "Activating…" : "Activate account"}</button>
        </form>
      )}
    </Card>
  );
}

export function ForgotPasswordPage({ homeHref }: { homeHref: string }) {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function submit(e: FormEvent) {
    e.preventDefault();
    try { await api("/api/v1/auth/password/forgot", { json: { email: email.trim() } }); setSent(true); } catch (err) { setError(err); }
  }
  return (
    <Card title="Forgot your password?">
      {sent ? (
        <><p>If that address belongs to an active account, we've e-mailed a reset link. It is valid for a limited time.</p>
          <a className="btn" href={homeHref}>Back to sign in</a></>
      ) : (
        <form className="stack" onSubmit={submit}>
          <ErrorBanner error={error} />
          <label className="field"><span>Email</span>
            <input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
          <button className="btn btn-primary" disabled={!email.trim()}>Send reset link</button>
          <a className="small" href={homeHref}>Back to sign in</a>
        </form>
      )}
    </Card>
  );
}

export function ResetPasswordPage({ homeHref }: { homeHref: string }) {
  const token = tokenFromHash();
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try { await api("/api/v1/auth/password/reset", { json: { token, password: pw } }); setDone(true); history.replaceState(null, "", window.location.pathname); }
    catch (err) { setError(err); }
  }
  if (done) return <Card title="Password updated"><p>All your other sessions were signed out.</p><a className="btn btn-primary" href={homeHref}>Sign in</a></Card>;
  return (
    <Card title="Choose a new password">
      <form className="stack" onSubmit={submit}>
        <ErrorBanner error={error} />
        <PasswordFields min={12} pw={pw} setPw={setPw} pw2={pw2} setPw2={setPw2} />
        <button className="btn btn-primary" disabled={!token || !pw || pw !== pw2}>Set password</button>
      </form>
    </Card>
  );
}

/** Renders a public page for the current path, or null. */
export function publicPage(path: string, homeHref: string) {
  if (path.endsWith("/accept-invite")) return <AcceptInvitePage homeHref={homeHref} />;
  if (path.endsWith("/forgot-password")) return <ForgotPasswordPage homeHref={homeHref} />;
  if (path.endsWith("/reset-password")) return <ResetPasswordPage homeHref={homeHref} />;
  return null;
}

/** TOTP enrolment (forced by policy, or voluntary from "My account"). */
export function MfaEnrol({ forced, onDone }: { forced?: boolean; onDone: () => void }) {
  const { signOut } = useAuth();
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<unknown>(null);
  async function start() {
    setError(null);
    try { setSetup(await api("/api/v1/auth/mfa/setup", { method: "POST" })); } catch (e) { setError(e); }
  }
  async function verify(e: FormEvent) {
    e.preventDefault();
    try { await api("/api/v1/auth/mfa/verify", { json: { code: code.trim() } }); onDone(); } catch (err) { setError(err); }
  }
  const body = (
    <div className="stack">
      {forced && <div className="alert alert-warn">Your organization requires two-factor authentication. Set it up to continue.</div>}
      <ErrorBanner error={error} />
      {!setup ? (
        <button className="btn btn-primary" onClick={start}>Set up authenticator app</button>
      ) : (
        <form className="stack" onSubmit={verify}>
          <ol className="small" style={{ paddingLeft: "1.2rem", margin: 0 }}>
            <li>Open an authenticator app (e.g. Aegis, FreeOTP, Google/Microsoft Authenticator).</li>
            <li>Add an account by entering this key: <code className="mono">{setup.secret.replace(/(.{4})/g, "$1 ").trim()}</code>
              {" "}or <a href={setup.otpauth_uri}>open in authenticator</a>.</li>
            <li>Enter the 6-digit code it shows.</li>
          </ol>
          <label className="field"><span>Verification code</span>
            <input inputMode="numeric" autoComplete="one-time-code" maxLength={8} value={code} onChange={(e) => setCode(e.target.value)} /></label>
          <button className="btn btn-primary" disabled={code.trim().length < 6}>Verify and enable</button>
        </form>
      )}
      {forced && <button className="btn" onClick={signOut}>Sign out</button>}
    </div>
  );
  return forced ? <Card title="Two-factor authentication">{body}</Card> : body;
}
