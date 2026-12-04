import { useState, type FormEvent } from "react";
import { Link, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { api } from "../../../shared/api/api";
import { dateTime } from "../../../shared/utils/format";
import { ErrorBanner, Spinner, useAsync } from "../../../shared/components/ui";
import { OrgHold } from "./Privacy";
import { ScimCard } from "./Scim";
import { SsoCard } from "./Sso";
import { UserTable } from "./Users";

interface Org { id: string; name: string; short_code: string; kind: string; tenant_tier: string; is_active: boolean; created_at: string;
  legal_hold_reason?: string | null }
interface Proj { id: string; key: string; name: string; is_active: boolean }
const TIERS = ["basic", "standard", "premium", "enterprise"];

export function CustomersTab() {
  return (
    <Routes>
      <Route index element={<CustomerList />} />
      <Route path="new" element={<OnboardWizard />} />
      <Route path=":orgId" element={<CustomerDetail />} />
    </Routes>
  );
}

function CustomerList() {
  const orgs = useAsync(() => api<Org[]>("/api/v1/organizations?limit=100"), []);
  const customers = (orgs.data ?? []).filter((o) => o.kind === "customer");
  return (
    <div className="stack">
      <div className="row"><span className="spacer" /><Link className="btn btn-primary" to="/admin/customers/new">+ Onboard customer</Link></div>
      <ErrorBanner error={orgs.error} />
      {orgs.loading && <Spinner />}
      <div className="table-wrap">
        <table className="list">
          <thead><tr><th>Code</th><th>Name</th><th>Tier</th><th>Status</th><th>Since</th></tr></thead>
          <tbody>{customers.map((o) => (
            <tr key={o.id}>
              <td className="mono"><Link to={`/admin/customers/${o.id}`}>{o.short_code}</Link></td><td>{o.name}</td><td>{o.tenant_tier}</td>
              <td>{o.is_active ? <span className="badge badge-ok">active</span> : <span className="badge badge-danger">inactive</span>}</td>
              <td className="small muted">{dateTime(o.created_at)}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      {!orgs.loading && customers.length === 0 && <div className="card empty">No customers yet.</div>}
    </div>
  );
}

function OnboardWizard() {
  const nav = useNavigate();
  const projects = useAsync(() => api<Proj[]>("/api/v1/admin/projects"), []);
  const [step, setStep] = useState(1);
  const [f, setF] = useState({ name: "", short_code: "", tenant_tier: "standard", admin_name: "", admin_email: "",
                               require_mfa: false, domains: "" });
  const [subs, setSubs] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const r = await api<{ organization_id: string }>("/api/v1/admin/onboard-customer", { json: {
        name: f.name, short_code: f.short_code.toUpperCase(), tenant_tier: f.tenant_tier, project_ids: subs,
        admin_email: f.admin_email, admin_name: f.admin_name, require_mfa: f.require_mfa,
        allowed_email_domains: f.domains.split(/[\s,]+/).filter(Boolean) } });
      nav(`/admin/customers/${r.organization_id}`, { state: { onboarded: true } });
    } catch (err) { setError(err); setBusy(false); }
  }

  return (
    <form className="card stack" onSubmit={submit} style={{ maxWidth: 760 }}>
      <h2>Onboard a customer — step {step} of 3</h2>
      <ErrorBanner error={error} />
      {step === 1 && (
        <div className="form-grid">
          <label className="field full"><span>Organization name</span><input value={f.name} onChange={set("name")} required /></label>
          <label className="field"><span>Short code <span className="hint">— 2–10 letters/digits, prefixes their ticket keys (e.g. ACME-12). Cannot change later.</span></span>
            <input value={f.short_code} onChange={(e) => setF({ ...f, short_code: e.target.value.toUpperCase() })} pattern="[A-Z][A-Z0-9]{1,9}" required /></label>
          <label className="field"><span>Service tier <span className="hint">— selects SLA targets</span></span>
            <select value={f.tenant_tier} onChange={set("tenant_tier")}>{TIERS.map((t) => <option key={t}>{t}</option>)}</select></label>
        </div>
      )}
      {step === 2 && (
        <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
          <legend><strong>Products they can raise requests against</strong></legend>
          {projects.data?.filter((p) => p.is_active).map((p) => (
            <label key={p.id} className="row"><input type="checkbox" checked={subs.includes(p.id)}
              onChange={(e) => setSubs(e.target.checked ? [...subs, p.id] : subs.filter((x) => x !== p.id))} />
              <span className="mono">{p.key}</span> {p.name}</label>
          ))}
        </fieldset>
      )}
      {step === 3 && (
        <div className="form-grid">
          <label className="field"><span>Customer admin name</span><input value={f.admin_name} onChange={set("admin_name")} required /></label>
          <label className="field"><span>Customer admin e-mail <span className="hint">— receives an invitation link</span></span>
            <input type="email" value={f.admin_email} onChange={set("admin_email")} required /></label>
          <label className="field full"><span>Allowed e-mail domains <span className="hint">— optional, comma separated; users must belong to these</span></span>
            <input value={f.domains} onChange={set("domains")} placeholder="acme.com, acme.co.uk" /></label>
          <label className="row full"><input type="checkbox" checked={f.require_mfa} onChange={(e) => setF({ ...f, require_mfa: e.target.checked })} />
            Require two-factor authentication for all of this customer's users</label>
          <div className="alert alert-info small full">
            The customer admin can then invite their own colleagues and assign end-user or admin roles within their organization.
          </div>
        </div>
      )}
      <div className="row">
        {step > 1 && <button type="button" className="btn" onClick={() => setStep(step - 1)}>Back</button>}
        {step < 3 && <button type="button" className="btn btn-primary"
                             disabled={step === 1 && (!f.name.trim() || !/^[A-Z][A-Z0-9]{1,9}$/.test(f.short_code))}
                             onClick={() => setStep(step + 1)}>Next</button>}
        {step === 3 && <button className="btn btn-primary" disabled={busy || !f.admin_email || !f.admin_name}>{busy ? "Creating…" : "Create customer and send invitation"}</button>}
        <Link className="btn" to="/admin/customers">Cancel</Link>
      </div>
    </form>
  );
}

function CustomerDetail() {
  const { orgId = "" } = useParams();
  const org = useAsync(() => api<Org>(`/api/v1/organizations/${orgId}`), [orgId]);
  const settings = useAsync(() => api<{ require_mfa: boolean; allowed_email_domains: string[]; ai_enabled?: boolean }>(`/api/v1/organizations/${orgId}/settings`), [orgId]);
  const subs = useAsync(() => api<Proj[]>(`/api/v1/organizations/${orgId}/subscriptions`), [orgId]);
  const projects = useAsync(() => api<Proj[]>("/api/v1/admin/projects"), []);
  const [domains, setDomains] = useState<string | null>(null);
  const [addSub, setAddSub] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const o = org.data;
  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setError(null); setMsg(null);
    try { await fn(); setMsg(ok); org.reload(); settings.reload(); subs.reload(); } catch (e) { setError(e); }
  };
  if (!o) return org.loading ? <Spinner /> : <ErrorBanner error={org.error} />;
  const subIds = new Set(subs.data?.map((s) => s.id));
  return (
    <div className="stack">
      <p className="small"><Link to="/admin/customers">← Customers</Link></p>
      <div className="row"><h2 style={{ margin: 0 }}>{o.name}</h2><span className="badge">{o.short_code}</span>
        <span className="badge">{o.tenant_tier}</span>
        {o.is_active ? <span className="badge badge-ok">active</span> : <span className="badge badge-danger">inactive</span>}</div>
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      <div className="grid-2">
        <section className="card stack">
          <h3>Users</h3>
          <UserTable orgId={orgId} allowInvite />
        </section>
        <aside className="stack">
          <section className="card stack">
            <h3>Organization</h3>
            <label className="field"><span>Service tier</span>
              <select value={o.tenant_tier} onChange={(e) => run(() => api(`/api/v1/organizations/${orgId}`, { method: "PATCH", json: { tenant_tier: e.target.value } }), "Tier updated.")}>
                {TIERS.map((t) => <option key={t}>{t}</option>)}</select></label>
            <button className={`btn btn-sm ${o.is_active ? "btn-danger" : ""}`}
                    onClick={() => run(() => api(`/api/v1/organizations/${orgId}`, { method: "PATCH", json: { is_active: !o.is_active } }),
                                       o.is_active ? "Organization deactivated: its users can no longer sign in." : "Organization reactivated.")}>
              {o.is_active ? "Deactivate organization" : "Reactivate organization"}</button>
            <OrgHold orgId={orgId} current={o.legal_hold_reason ?? null} onChanged={org.reload} />
          </section>
          <SsoCard orgId={orgId} />
          <ScimCard orgId={orgId} />
          <section className="card stack">
            <h3>Security policy</h3>
            <label className="row"><input type="checkbox" checked={!!settings.data?.require_mfa}
              onChange={(e) => run(() => api(`/api/v1/organizations/${orgId}/settings`, { method: "PATCH", json: { require_mfa: e.target.checked } }), "MFA policy updated.")} />
              Require two-factor authentication</label>
            <label className="row"><input type="checkbox" checked={!!settings.data?.ai_enabled}
              onChange={(e) => run(() => api(`/api/v1/organizations/${orgId}/settings`, { method: "PATCH", json: { ai_enabled: e.target.checked } }),
                                   e.target.checked ? "AI assistance enabled for this customer's requests." : "AI assistance disabled for this customer.")} />
              Allow AI assistance on this customer's requests</label>
            <label className="field"><span>Allowed e-mail domains</span>
              <input value={domains ?? (settings.data?.allowed_email_domains ?? []).join(", ")} onChange={(e) => setDomains(e.target.value)} placeholder="any domain" /></label>
            {domains !== null && <button className="btn btn-sm" onClick={() => run(async () => {
              await api(`/api/v1/organizations/${orgId}/settings`, { method: "PATCH", json: { allowed_email_domains: domains.split(/[\s,]+/).filter(Boolean) } });
              setDomains(null); }, "Domains updated.")}>Save domains</button>}
          </section>
          <section className="card stack">
            <h3>Product subscriptions</h3>
            <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
              {subs.data?.map((s) => (
                <li key={s.id}><span className="mono">{s.key}</span> {s.name}{" "}
                  <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/projects/${s.id}/customers/${orgId}`, { method: "DELETE" }), "Unsubscribed.")}>Remove</button></li>
              ))}
              {subs.data?.length === 0 && <li className="muted">None</li>}
            </ul>
            <div className="row">
              <select aria-label="Add subscription" value={addSub} onChange={(e) => setAddSub(e.target.value)} style={{ width: "auto" }}>
                <option value="">Add product…</option>
                {projects.data?.filter((p) => p.is_active && !subIds.has(p.id)).map((p) => <option key={p.id} value={p.id}>{p.key} — {p.name}</option>)}
              </select>
              <button className="btn btn-sm" disabled={!addSub} onClick={() => run(async () => {
                await api(`/api/v1/projects/${addSub}/customers/${orgId}`, { method: "POST" }); setAddSub(""); }, "Subscribed.")}>Add</button>
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}
