import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, problemMessage } from "../api/api";
import { useAuth } from "../auth/auth";
import { relativeTime, STAGE_TONE } from "../utils/format";
import type { Notification } from "../api/types";

export function Spinner({ label = "Loading" }: { label?: string }) {
  return (
    <span role="status" className="row muted">
      <span className="spinner" aria-hidden="true" /> {label}…
    </span>
  );
}

export function ErrorBanner({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <div role="alert" className="alert alert-error">
      {problemMessage(error)}
    </div>
  );
}

export function StageBadge({ stage }: { stage: string }) {
  return <span className={`badge ${STAGE_TONE[stage] ?? ""}`}>{stage}</span>;
}

export function AudienceBadge({ audience }: { audience: "public" | "internal" }) {
  return audience === "internal" ? (
    <span className="badge badge-internal" title="Visible to staff only">🔒 Internal</span>
  ) : (
    <span className="badge badge-info" title="Visible to the customer">Customer-visible</span>
  );
}

export function TimeAgo({ iso }: { iso: string }) {
  return (
    <time dateTime={iso} title={new Date(iso).toLocaleString()}>
      {relativeTime(iso)}
    </time>
  );
}

/** Native <dialog>: focus trap, Esc to close and inert background come from the browser. */
export function Dialog({ open, title, onClose, children, footer }: {
  open: boolean; title: string; onClose: () => void; children: ReactNode; footer: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} onClose={onClose} aria-labelledby="dlg-title">
      <div className="dlg-body stack">
        <h2 id="dlg-title">{title}</h2>
        {children}
      </div>
      <div className="dlg-foot">{footer}</div>
    </dialog>
  );
}

export function useAsync<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [state, set] = useState<{ data?: T; error?: unknown; loading: boolean }>({ loading: true });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    set((s) => ({ ...s, loading: true }));
    fn().then(
      (data) => live && set({ data, loading: false }),
      (error) => live && set({ error, loading: false }),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { ...state, reload: () => setTick((t) => t + 1) };
}

const SSO_ERRORS: Record<string, string> = {
  expired: "The sign-in attempt expired or was already used. Please try again.",
  no_account: "Your company account is not linked to a CSLMS account. Ask your administrator to invite you.",
  suspended: "Your account is not active. Contact your administrator.",
  email_unverified: "Your identity provider did not confirm your e-mail address.",
  domain: "Your e-mail domain is not allowed for this organization's single sign-on.",
  invalid_token: "Single sign-on failed a security check. Please try again or contact your administrator.",
  idp_error: "Your identity provider did not complete the sign-in.",
  idp_unreachable: "Your identity provider could not be reached. Please try again shortly.",
  not_configured: "Single sign-on is not set up for this e-mail address.",
};

export function LoginScreen({ title, subtitle, forgotHref, app = "portal" }: {
  title: string; subtitle: string; forgotHref?: string; app?: "portal" | "workspace";
}) {
  const { signIn } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [totp, setTotp] = useState("");
  const [showTotp, setShowTotp] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [sso, setSso] = useState<{ sso: boolean; provider?: string; required?: boolean } | null>(null);
  const [ssoError] = useState(() => {
    const code = new URLSearchParams(window.location.search).get("sso_error");
    if (code) history.replaceState(null, "", window.location.pathname);
    return code ? SSO_ERRORS[code] ?? "Single sign-on failed. Please try again." : null;
  });

  const discover = (value: string) => {
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(value.trim())) { setSso(null); return; }
    api<{ sso: boolean; provider?: string; required?: boolean }>("/api/v1/auth/sso/discover", { json: { email: value.trim() } })
      .then(setSso, () => setSso(null));
  };
  const goSso = () => { window.location.href = `/api/v1/auth/sso/start?${new URLSearchParams({ email: email.trim(), app })}`; };

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (sso?.required) { goSso(); return; }
    setBusy(true);
    setError(null);
    try {
      await signIn(email.trim(), password, showTotp ? totp.trim() : undefined);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-wrap">
      <form className="card auth-card stack" onSubmit={submit} noValidate>
        <div>
          <h1>{title}</h1>
          <p className="muted">{subtitle}</p>
        </div>
        {ssoError && <div role="alert" className="alert alert-error">{ssoError}</div>}
        <ErrorBanner error={error} />
        <label className="field">
          <span>Email</span>
          <input type="email" autoComplete="username" required value={email} onChange={(e) => { setEmail(e.target.value); setSso(null); }}
                 onBlur={(e) => discover(e.target.value)} />
        </label>
        {sso?.sso && (
          <button type="button" className="btn btn-primary" onClick={goSso}>Continue with {sso.provider}</button>
        )}
        {!sso?.required && (
          <>
            {sso?.sso && <p className="small muted" style={{ margin: 0, textAlign: "center" }}>or sign in with your CSLMS password</p>}
            <label className="field">
              <span>Password</span>
              <input type="password" autoComplete="current-password" required value={password}
                     onChange={(e) => setPassword(e.target.value)} />
            </label>
            <label className="row small">
              <input type="checkbox" checked={showTotp} onChange={(e) => setShowTotp(e.target.checked)} />
              I use an authenticator app
            </label>
            {showTotp && (
              <label className="field">
                <span>Verification code</span>
                <input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]*" maxLength={8} value={totp}
                       onChange={(e) => setTotp(e.target.value)} />
              </label>
            )}
            <button className={`btn ${sso?.sso ? "" : "btn-primary"}`} type="submit" disabled={busy || !email || !password}>
              {busy ? "Signing in…" : "Sign in"}
            </button>
            {forgotHref && <a className="small" href={forgotHref}>Forgot your password?</a>}
          </>
        )}
        {sso?.required && <p className="small muted" style={{ margin: 0 }}>Your organization signs in with single sign-on.</p>}
      </form>
    </main>
  );
}

export function NotificationBell() {
  const [open, setOpen] = useState(false);
  const { data, reload } = useAsync(() => api<Notification[]>("/api/v1/notifications?limit=20"), []);
  useEffect(() => {
    const t = setInterval(reload, 60_000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const unread = (data ?? []).filter((n) => !n.read_at).length;

  async function markRead(n: Notification) {
    if (!n.read_at) {
      await api(`/api/v1/notifications/${n.id}/read`, { method: "POST" }).catch(() => undefined);
      reload();
    }
  }

  return (
    <div className="bell">
      <button className="btn btn-sm" aria-expanded={open} aria-haspopup="true" onClick={() => setOpen((o) => !o)}>
        🔔 <span className="sr-only">Notifications</span>
        {unread > 0 && <span className="count" aria-label={`${unread} unread`}>{unread}</span>}
      </button>
      {open && (
        <div className="popover" role="region" aria-label="Notifications">
          {(data ?? []).length === 0 && <div className="empty small">No notifications yet.</div>}
          {(data ?? []).map((n) => (
            <button key={n.id} className={`item btn ${n.read_at ? "" : "unread"}`} onClick={() => markRead(n)}
                    style={{ display: "block", width: "100%", textAlign: "left", border: 0, borderRadius: 0 }}>
              <div><strong className="small">{n.subject}</strong></div>
              <div className="small muted"><TimeAgo iso={n.created_at} /></div>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function Attachments({ items, onDownload }: {
  items: { id: string; file_name: string; size_bytes: number; available: boolean; audience?: "public" | "internal" }[];
  onDownload: (id: string, name: string) => void;
}) {
  if (!items.length) return <p className="muted small">No attachments.</p>;
  return (
    <ul className="stack" style={{ listStyle: "none", padding: 0, margin: 0 }}>
      {items.map((a) => (
        <li key={a.id} className="row">
          <button className="btn btn-sm" disabled={!a.available} onClick={() => onDownload(a.id, a.file_name)}>
            ⬇ {a.file_name}
          </button>
          <span className="small muted">{Math.max(1, Math.round(a.size_bytes / 1024))} KB</span>
          {a.audience && <AudienceBadge audience={a.audience} />}
          {!a.available && <span className="badge badge-warn">scanning</span>}
        </li>
      ))}
    </ul>
  );
}
