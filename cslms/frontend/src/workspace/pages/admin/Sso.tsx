import { useEffect, useState, type FormEvent } from "react";
import { api } from "../../../shared/api/api";
import { ErrorBanner, useAsync } from "../../../shared/components/ui";

interface Idp { id: string; kind: "oidc" | "saml"; display_name: string; issuer: string | null; client_id: string | null; scopes: string;
  email_domains: string[]; trust_email: boolean; enforce_sso: boolean; jit_provisioning: boolean; is_enabled: boolean; updated_at: string;
  saml_entity_id: string | null; saml_sso_url: string | null; has_certificate: boolean }
interface IdpResponse { identity_provider: Idp | null; redirect_uri: string;
  saml: { sp_entity_id: string; acs_url: string; metadata_url: string } }

const EMPTY = { kind: "oidc" as "oidc" | "saml", display_name: "", issuer: "", client_id: "", client_secret: "",
                scopes: "openid email profile", domains: "", saml_entity_id: "", saml_sso_url: "", saml_certificate: "",
                trust_email: false, enforce_sso: false, jit_provisioning: false, is_enabled: true };

/** Single sign-on (OpenID Connect) for one organisation: customers, or the internal staff organisation. */
export function SsoCard({ orgId, staff = false }: { orgId: string; staff?: boolean }) {
  const r = useAsync(() => api<IdpResponse>(`/api/v1/organizations/${orgId}/identity-provider`), [orgId]);
  const [f, setF] = useState(EMPTY);
  const [editing, setEditing] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const idp = r.data?.identity_provider ?? null;
  useEffect(() => {
    if (idp) setF({ kind: idp.kind, display_name: idp.display_name, issuer: idp.issuer ?? "", client_id: idp.client_id ?? "",
                    client_secret: "", scopes: idp.scopes, domains: idp.email_domains.join(", "),
                    saml_entity_id: idp.saml_entity_id ?? "", saml_sso_url: idp.saml_sso_url ?? "", saml_certificate: "",
                    trust_email: idp.trust_email, enforce_sso: idp.enforce_sso, jit_provisioning: idp.jit_provisioning,
                    is_enabled: idp.is_enabled });
  }, [idp]);
  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setError(null); setMsg(null);
    try { await fn(); setMsg(ok); r.reload(); } catch (e) { setError(e); }
  };
  async function save(e: FormEvent) {
    e.preventDefault();
    await run(async () => {
      const common = { kind: f.kind, display_name: f.display_name, email_domains: f.domains.split(/[\s,]+/).filter(Boolean),
        trust_email: f.trust_email, enforce_sso: f.enforce_sso, jit_provisioning: staff ? false : f.jit_provisioning, is_enabled: f.is_enabled };
      const specific = f.kind === "oidc"
        ? { issuer: f.issuer, client_id: f.client_id, scopes: f.scopes, ...(f.client_secret ? { client_secret: f.client_secret } : {}) }
        : { saml_entity_id: f.saml_entity_id, saml_sso_url: f.saml_sso_url, ...(f.saml_certificate ? { saml_certificate: f.saml_certificate } : {}) };
      await api(`/api/v1/organizations/${orgId}/identity-provider`, { method: "PUT", json: { ...common, ...specific } });
      setEditing(false);
    }, "Single sign-on saved.");
  }
  const test = () => run(async () => {
    const t = await api<{ ok: boolean; problem: string | null; signing_keys?: number }>(`/api/v1/organizations/${orgId}/identity-provider/test`, { method: "POST" });
    if (!t.ok) throw new Error(`Identity provider check failed: ${t.problem}`);
  }, "Identity provider reachable; signing keys published.");
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const tick = (k: "trust_email" | "enforce_sso" | "jit_provisioning" | "is_enabled") => (e: { target: { checked: boolean } }) => setF({ ...f, [k]: e.target.checked });

  return (
    <section className="card stack" aria-labelledby={`sso-h-${orgId}`}>
      <div className="row"><h3 id={`sso-h-${orgId}`} style={{ margin: 0 }}>Single sign-on</h3><span className="spacer" />
        {idp && <span className={`badge ${idp.is_enabled ? "badge-ok" : ""}`}>{idp.is_enabled ? (idp.enforce_sso ? "required" : "enabled") : "disabled"}</span>}</div>
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      {!editing && (idp ? (
        <div className="stack small">
          <span><strong>{idp.display_name}</strong> · {idp.email_domains.join(", ") || "no domains"}</span>
          <span className="muted mono" style={{ wordBreak: "break-all" }}>{idp.kind === "saml" ? `SAML · ${idp.saml_entity_id}` : idp.issuer}</span>
          <div className="row">
            <button className="btn btn-sm" onClick={() => setEditing(true)}>Edit</button>
            <button className="btn btn-sm" onClick={test}>Test connection</button>
            <button className="btn btn-sm btn-danger" onClick={() => run(() => api(`/api/v1/organizations/${orgId}/identity-provider`, { method: "DELETE" }),
              "Single sign-on removed; people sign in with passwords again.")}>Remove</button>
          </div>
        </div>
      ) : (
        <div className="stack small">
          <span className="muted">{staff ? "Staff" : "This customer's people"} sign in with CSLMS passwords.</span>
          <div><button className="btn btn-sm" onClick={() => setEditing(true)}>Set up single sign-on</button></div>
        </div>
      ))}
      {editing && (
        <form className="stack" onSubmit={save}>
          <div className="row" role="radiogroup" aria-label="Protocol">
            <label className="row small"><input type="radio" checked={f.kind === "oidc"} onChange={() => setF({ ...f, kind: "oidc" })} /> OpenID Connect (Entra ID, Okta, Google)</label>
            <label className="row small"><input type="radio" checked={f.kind === "saml"} onChange={() => setF({ ...f, kind: "saml" })} /> SAML 2.0 (ADFS, Shibboleth, …)</label>
          </div>
          {f.kind === "oidc" ? (
            <div className="alert alert-info small">
              Register this redirect URI with the identity provider:<br /><code className="mono" style={{ wordBreak: "break-all" }}>{r.data?.redirect_uri}</code>
            </div>
          ) : (
            <div className="alert alert-info small">Give the identity provider these values (or the metadata URL):<br />
              Entity ID: <code className="mono" style={{ wordBreak: "break-all" }}>{r.data?.saml.sp_entity_id}</code><br />
              Assertion Consumer Service (POST): <code className="mono" style={{ wordBreak: "break-all" }}>{r.data?.saml.acs_url}</code><br />
              Sign the assertion; send the e-mail address as NameID or an <code>email</code> attribute; do not encrypt.</div>
          )}
          <label className="field"><span>Name shown on the sign-in button</span><input value={f.display_name} onChange={set("display_name")} placeholder="e.g. Acme Microsoft account" required /></label>
          {f.kind === "oidc" ? <>
            <label className="field"><span>Issuer URL</span><input value={f.issuer} onChange={set("issuer")} placeholder="https://login.microsoftonline.com/<tenant-id>/v2.0" required /></label>
            <label className="field"><span>Client ID</span><input value={f.client_id} onChange={set("client_id")} required /></label>
            <label className="field"><span>Client secret {idp?.kind === "oidc" && <span className="hint">— leave blank to keep the stored one</span>}</span>
              <input type="password" autoComplete="new-password" value={f.client_secret} onChange={set("client_secret")} required={idp?.kind !== "oidc"} /></label>
          </> : <>
            <label className="field"><span>Identity provider entity ID</span><input value={f.saml_entity_id} onChange={set("saml_entity_id")} placeholder="http://adfs.acme.com/adfs/services/trust" required /></label>
            <label className="field"><span>Single sign-on URL (HTTP-Redirect)</span><input value={f.saml_sso_url} onChange={set("saml_sso_url")} placeholder="https://adfs.acme.com/adfs/ls/" required /></label>
            <label className="field"><span>Signing certificate {idp?.has_certificate && <span className="hint">— leave blank to keep the stored one</span>}</span>
              <textarea rows={4} value={f.saml_certificate} onChange={set("saml_certificate")} placeholder="-----BEGIN CERTIFICATE----- …"
                        required={!idp?.has_certificate} className="mono" /></label>
          </>}
          <label className="field"><span>E-mail domains <span className="hint">— comma separated; people with these addresses are offered SSO</span></span>
            <input value={f.domains} onChange={set("domains")} placeholder="acme.com" /></label>
          <label className="row small"><input type="checkbox" checked={f.trust_email} onChange={tick("trust_email")} />
            The provider guarantees e-mail addresses (tick for Microsoft Entra ID, which does not send <code>email_verified</code>)</label>
          <label className="row small"><input type="checkbox" checked={f.enforce_sso} onChange={tick("enforce_sso")} />
            Require single sign-on: disable CSLMS passwords for {staff ? "staff" : "this organization"} (two-factor authentication becomes the provider's responsibility)</label>
          {!staff && <label className="row small"><input type="checkbox" checked={f.jit_provisioning} onChange={tick("jit_provisioning")} />
            Create an account automatically (as an end-user) the first time someone from these domains signs in</label>}
          <label className="row small"><input type="checkbox" checked={f.is_enabled} onChange={tick("is_enabled")} /> Enabled</label>
          {f.enforce_sso && <div className="alert alert-warn small">Saving with "Require single sign-on" signs out everyone in {staff ? "the staff organization (except you)" : "this organization"} who used a password.</div>}
          <div className="row"><button className="btn btn-primary btn-sm">Save</button>
            <button type="button" className="btn btn-sm" onClick={() => setEditing(false)}>Cancel</button></div>
        </form>
      )}
    </section>
  );
}
