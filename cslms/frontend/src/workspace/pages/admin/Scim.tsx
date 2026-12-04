import { useState } from "react";
import { api } from "../../../shared/api/api";
import { dateTime } from "../../../shared/utils/format";
import { Dialog, ErrorBanner, useAsync } from "../../../shared/components/ui";

interface ScimToken { id: string; name: string; prefix: string; created_at: string; expires_at: string; last_used_at: string | null; revoked: boolean }

/** SCIM 2.0 provisioning: lets the organisation's directory (Entra ID, Okta, …) manage its CSLMS accounts. */
export function ScimCard({ orgId, staff = false }: { orgId: string; staff?: boolean }) {
  const r = useAsync(() => api<{ base_url: string; tokens: ScimToken[] }>(`/api/v1/organizations/${orgId}/scim-tokens`), [orgId]);
  const [name, setName] = useState("");
  const [secret, setSecret] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const live = (r.data?.tokens ?? []).filter((t) => !t.revoked);
  const create = async () => {
    setError(null);
    try {
      const t = await api<{ token: string }>(`/api/v1/organizations/${orgId}/scim-tokens`, { json: { name: name.trim() } });
      setSecret(t.token); setName(""); r.reload();
    } catch (e) { setError(e); }
  };
  return (
    <section className="card stack" aria-labelledby={`scim-h-${orgId}`}>
      <h3 id={`scim-h-${orgId}`} style={{ margin: 0 }}>Directory provisioning (SCIM)</h3>
      <p className="small muted" style={{ margin: 0 }}>
        Connect {staff ? "your staff directory" : "the company directory"} (Microsoft Entra ID, Okta, …) so people are created,
        updated and deactivated automatically. Groups map to roles{staff ? "; System Administrator is never granted this way" : ""}.
      </p>
      <ErrorBanner error={error} />
      {r.data && <div className="small">Tenant URL: <code className="mono" style={{ wordBreak: "break-all" }}>{r.data.base_url}</code></div>}
      <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {live.map((t) => (
          <li key={t.id}><span className="mono">{t.prefix}…</span> {t.name} · expires {dateTime(t.expires_at)} ·
            {t.last_used_at ? ` last used ${dateTime(t.last_used_at)}` : " never used"}{" "}
            <button className="btn btn-sm" onClick={() => api(`/api/v1/organizations/${orgId}/scim-tokens/${t.id}`, { method: "DELETE" })
              .then(r.reload, setError)}>Revoke</button></li>
        ))}
        {r.data && live.length === 0 && <li className="muted">Not connected.</li>}
      </ul>
      <div className="row">
        <input aria-label="Token name" placeholder="e.g. Entra ID provisioning" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn btn-sm" disabled={name.trim().length < 3} onClick={create}>Create token</button>
      </div>
      {secret && (
        <Dialog open title="SCIM secret token" onClose={() => setSecret(null)}
                footer={<button className="btn btn-primary" onClick={() => setSecret(null)}>I have stored it</button>}>
          <div className="alert alert-warn small">Paste this into your directory's provisioning settings now. It will not be shown again.</div>
          <code className="mono prewrap" style={{ display: "block", wordBreak: "break-all" }}>{secret}</code>
          <button className="btn btn-sm" onClick={() => navigator.clipboard?.writeText(secret)}>Copy</button>
        </Dialog>
      )}
    </section>
  );
}
