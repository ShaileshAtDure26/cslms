import { useState } from "react";
import { MfaEnrol } from "../auth/AccountFlows";
import { api, downloadFile } from "../api/api";
import { useAuth, useMe } from "../auth/auth";
import { humanize } from "../utils/format";
import { ErrorBanner, useAsync } from "../components/ui";

/** "My account": profile summary, voluntary MFA enrolment, password reset link. */
export function AccountPage() {
  const me = useMe();
  const { reload } = useAuth();
  const [enrolling, setEnrolling] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<unknown>(null);
  return (
    <main className="page stack" style={{ maxWidth: 720 }}>
      <h1>My account</h1>
      <section className="card stack">
        <dl className="meta">
          <dt>Name</dt><dd>{me.display_name}</dd>
          <dt>E-mail</dt><dd>{me.email}</dd>
          <dt>Organization</dt><dd>{me.organization_name}</dd>
          <dt>Roles</dt><dd>{[...new Set(me.roles.map((r) => humanize(r.role)))].join(", ") || "—"}</dd>
        </dl>
      </section>
      <section className="card stack" aria-labelledby="mfa-h">
        <h2 id="mfa-h">Two-factor authentication</h2>
        {me.mfa_enabled ? (
          <p><span className="badge badge-ok">enabled</span> Sign-in asks for a code from your authenticator app.
            To move it to a new device, ask an administrator to reset it.</p>
        ) : enrolling ? (
          <MfaEnrol onDone={() => { setEnrolling(false); reload(); }} />
        ) : (
          <div className="stack">
            <p className="muted">Not enabled. We recommend protecting your account with an authenticator app.</p>
            <div><button className="btn btn-primary" onClick={() => setEnrolling(true)}>Enable two-factor authentication</button></div>
          </div>
        )}
      </section>
      <section className="card stack" aria-labelledby="pw-h">
        <h2 id="pw-h">Password</h2>
        <ErrorBanner error={error} />
        {sent ? <p role="status">We've e-mailed you a link to choose a new password.</p> : (
          <div><button className="btn" onClick={() => api("/api/v1/auth/password/forgot", { json: { email: me.email } }).then(() => setSent(true), setError)}>
            E-mail me a password change link</button></div>
        )}
      </section>
      <NotificationPrefs />
      <section className="card stack" aria-labelledby="data-h">
        <h2 id="data-h">Your data</h2>
        <p className="small muted" style={{ margin: 0 }}>Download a copy of the personal data CSLMS holds about you: your profile,
          requests, comments, sessions and account activity, as JSON and CSV files with a signed manifest.</p>
        <div><button className="btn" onClick={() => downloadFile("/api/v1/auth/me/data-export", "my-data.zip").catch(setError)}>
          Download my data</button></div>
      </section>
    </main>
  );
}


interface Pref { category: string; label: string; email: boolean }

function NotificationPrefs() {
  const prefs = useAsync(() => api<Pref[]>("/api/v1/auth/me/notification-preferences"), []);
  const [error, setError] = useState<unknown>(null);
  const toggle = (c: string, on: boolean) =>
    api("/api/v1/auth/me/notification-preferences", { method: "PUT", json: { [c]: on } }).then(prefs.reload, setError);
  return (
    <section className="card stack" aria-labelledby="np-h">
      <h2 id="np-h">E-mail notifications</h2>
      <p className="small muted" style={{ margin: 0 }}>Choose what we e-mail you about. Everything still appears under the bell,
        and security messages (invitations, password resets) are always sent.</p>
      <ErrorBanner error={error} />
      {prefs.data?.map((p) => (
        <label key={p.category} className="row"><input type="checkbox" checked={p.email} onChange={(e) => toggle(p.category, e.target.checked)} />
          {p.label}</label>
      ))}
    </section>
  );
}
