import { useState } from "react";
import { api } from "../../shared/api/api";
import { useMe } from "../../shared/auth/auth";
import { ErrorBanner, useAsync } from "../../shared/components/ui";
import { ScimCard } from "../../workspace/pages/admin/Scim";
import { UserTable } from "../../workspace/pages/admin/Users";

/** Customer admin (customer_manager) self-service: their organization's users and sign-in policy. */
export function OrganizationPage() {
  const me = useMe();
  const settings = useAsync(() => api<{ require_mfa: boolean; allowed_email_domains: string[]; ai_enabled?: boolean }>(
    `/api/v1/organizations/${me.organization_id}/settings`), [me.organization_id]);
  const [error, setError] = useState<unknown>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const toggle = async (v: boolean) => {
    setError(null); setMsg(null);
    try {
      await api(`/api/v1/organizations/${me.organization_id}/settings`, { method: "PATCH", json: { require_mfa: v } });
      setMsg(v ? "Two-factor authentication is now required for everyone in your organization." : "Two-factor authentication is now optional.");
      settings.reload();
    } catch (e) { setError(e); }
  };
  const domains = settings.data?.allowed_email_domains ?? [];
  return (
    <main className="page stack">
      <h1>{me.organization_name}</h1>
      <p className="muted">Invite colleagues, choose who can administer your organization, and suspend people who have left.</p>
      <section className="card stack" aria-labelledby="users-h">
        <h2 id="users-h">People</h2>
        <UserTable orgId={me.organization_id} allowInvite customerAdmin />
      </section>
      <section className="card stack" aria-labelledby="pol-h">
        <h2 id="pol-h">Sign-in policy</h2>
        <ErrorBanner error={error} />
        {msg && <div className="alert alert-info small" role="status">{msg}</div>}
        <label className="row">
          <input type="checkbox" checked={!!settings.data?.require_mfa} disabled={!settings.data}
                 onChange={(e) => toggle(e.target.checked)} />
          Require two-factor authentication for all users in my organization
        </label>
        {!me.mfa_enabled && <p className="small muted">Tip: enable it on your own account first (My account).</p>}
        <p className="small muted">{domains.length ? `New users must have an e-mail address at: ${domains.join(", ")}.`
          : "Users may have any e-mail domain."} Contact support to change allowed domains.</p>
      </section>
      <section className="card stack" aria-labelledby="ai-consent-h">
        <h2 id="ai-consent-h">AI assistance</h2>
        <p className="small muted" style={{ margin: 0 }}>Allow our support team to use AI (Anthropic Claude) to summarise your requests and draft
          replies. Secrets are redacted first, every reply is reviewed by a person before it is sent, and your data is not used to train AI models.
          You can withdraw consent at any time.</p>
        <label className="row"><input type="checkbox" checked={!!settings.data?.ai_enabled} disabled={!settings.data}
          onChange={(e) => api(`/api/v1/organizations/${me.organization_id}/settings`, { method: "PATCH", json: { ai_enabled: e.target.checked } })
            .then(settings.reload, setError)} />
          Allow AI assistance on our requests</label>
      </section>
      <ScimCard orgId={me.organization_id} />
    </main>
  );
}
