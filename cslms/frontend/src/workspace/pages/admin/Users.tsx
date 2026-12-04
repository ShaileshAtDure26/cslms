import { useState, type FormEvent } from "react";
import { api, downloadFile } from "../../../shared/api/api";
import { can, useMe } from "../../../shared/auth/auth";
import { UserPrivacy } from "./Privacy";
import { dateTime, humanize } from "../../../shared/utils/format";
import { Dialog, ErrorBanner, Spinner, useAsync } from "../../../shared/components/ui";

export interface UserRow { id: string; organization_id: string; email: string; display_name: string; kind: string;
  status: string; mfa_enabled: boolean; last_login_at: string | null; created_at: string; roles: string[] }
interface Grant { id: string; role: string; role_name: string; scope_type: string; scope_id: string | null; valid_to: string | null }
interface UserDetail extends UserRow { organization_name: string; timezone: string; locked: boolean; grants: Grant[] }
interface Role { code: string; name: string; kind: string; description: string }
interface Org { id: string; name: string; short_code: string; kind: string }

const STATUS_TONE: Record<string, string> = { active: "badge-ok", invited: "badge-info", suspended: "badge-warn", deactivated: "badge-danger" };
export const StatusBadge = ({ s }: { s: string }) => <span className={`badge ${STATUS_TONE[s] ?? ""}`}>{s}</span>;

export function UsersTab() {
  const orgs = useAsync(() => api<Org[]>("/api/v1/organizations?limit=100"), []);
  const [org, setOrg] = useState("");
  const [kind, setKind] = useState("");
  return (
    <div className="stack">
      <div className="row">
        <select aria-label="Organization" value={org} onChange={(e) => setOrg(e.target.value)} style={{ width: "auto" }}>
          <option value="">All organizations</option>
          {orgs.data?.map((o) => <option key={o.id} value={o.id}>{o.name}{o.kind === "internal" ? " (staff)" : ""}</option>)}
        </select>
        <select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)} style={{ width: "auto" }}>
          <option value="">Staff and customers</option><option value="staff">Staff</option><option value="customer">Customers</option>
        </select>
      </div>
      <UserTable orgId={org || undefined} kind={kind || undefined} allowInvite={!!org} />
    </div>
  );
}

/** Shared by the admin console (any org) and reused for one organization's detail page. */
export function UserTable({ orgId, kind, allowInvite, customerAdmin }: { orgId?: string; kind?: string; allowInvite?: boolean; customerAdmin?: boolean }) {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [invite, setInvite] = useState(false);
  const list = useAsync(() => {
    const qs = new URLSearchParams({ limit: "100" });
    if (orgId) qs.set("organization_id", orgId);
    if (kind) qs.set("kind", kind);
    if (query) qs.set("q", query);
    return api<UserRow[]>(`/api/v1/users?${qs}`);
  }, [orgId, kind, query]);
  return (
    <div className="stack">
      <form className="row" onSubmit={(e) => { e.preventDefault(); setQuery(q.trim()); }}>
        <input aria-label="Search users" placeholder="Search name or e-mail" value={q} onChange={(e) => setQ(e.target.value)} style={{ maxWidth: 280 }} />
        <button className="btn btn-sm">Search</button>
        <span className="spacer" />
        {allowInvite && orgId && <button type="button" className="btn btn-sm btn-primary" onClick={() => setInvite(true)}>+ Invite user</button>}
      </form>
      <ErrorBanner error={list.error} />
      {list.loading && <Spinner />}
      <div className="table-wrap">
        <table className="list small">
          <thead><tr><th>Name</th><th>E-mail</th><th>Roles</th><th>Status</th><th>MFA</th><th>Last sign-in</th></tr></thead>
          <tbody>{list.data?.map((u) => (
            <tr key={u.id}>
              <td><button className="btn btn-sm" onClick={() => setOpen(u.id)}>{u.display_name}</button></td>
              <td>{u.email}</td><td>{u.roles.map(humanize).join(", ") || <span className="muted">none</span>}</td>
              <td><StatusBadge s={u.status} /></td><td>{u.mfa_enabled ? "✓" : "—"}</td>
              <td className="muted">{u.last_login_at ? dateTime(u.last_login_at) : "never"}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      {open && <UserDialog id={open} customerAdmin={customerAdmin} onClose={() => { setOpen(null); list.reload(); }} />}
      {invite && orgId && <InviteDialog orgId={orgId} customerAdmin={customerAdmin} onClose={() => { setInvite(false); list.reload(); }} />}
    </div>
  );
}

export function InviteDialog({ orgId, customerAdmin, onClose }: { orgId?: string; customerAdmin?: boolean; onClose: () => void }) {
  const roles = useAsync(() => api<Role[]>("/api/v1/roles"), []);
  const org = useAsync(() => (orgId && !customerAdmin ? api<Org>(`/api/v1/organizations/${orgId}`) : Promise.resolve(null)), [orgId]);
  const [f, setF] = useState({ email: "", display_name: "", role: "" });
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState(false);
  const staffOrg = org.data?.kind === "internal";
  const options = (roles.data ?? []).filter((r) => (customerAdmin || !staffOrg ? r.kind === "customer" : r.kind === "staff"));
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await api("/api/v1/users", { json: { email: f.email.trim(), display_name: f.display_name.trim(),
        role: f.role || options[0]?.code, ...(customerAdmin ? {} : { organization_id: orgId }) } });
      setDone(true);
    } catch (err) { setError(err); }
  }
  return (
    <Dialog open title={done ? "Invitation sent" : "Invite a user"} onClose={onClose}
            footer={<button className="btn" onClick={onClose}>{done ? "Close" : "Cancel"}</button>}>
      {done ? <p>An invitation e-mail with a link to set their password is on its way to {f.email}.</p> : (
        <form className="stack" onSubmit={submit}>
          <ErrorBanner error={error} />
          <label className="field"><span>Full name</span><input value={f.display_name} onChange={(e) => setF({ ...f, display_name: e.target.value })} required /></label>
          <label className="field"><span>E-mail</span><input type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} required /></label>
          <label className="field"><span>Role</span>
            <select value={f.role || options[0]?.code || ""} onChange={(e) => setF({ ...f, role: e.target.value })}>
              {options.map((r) => <option key={r.code} value={r.code}>{r.name}</option>)}</select></label>
          <p className="small muted">{options.find((r) => r.code === (f.role || options[0]?.code))?.description}</p>
          <button className="btn btn-primary" disabled={!f.email || !f.display_name}>Send invitation</button>
        </form>
      )}
    </Dialog>
  );
}

export function UserDialog({ id, customerAdmin, onClose }: { id: string; customerAdmin?: boolean; onClose: () => void }) {
  const me = useMe();
  const u = useAsync(() => api<UserDetail>(`/api/v1/users/${id}`), [id]);
  const roles = useAsync(() => api<Role[]>("/api/v1/roles"), []);
  const [addRole, setAddRole] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const d = u.data;
  const self = d?.id === me.id;
  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setError(null); setMsg(null);
    try { await fn(); setMsg(ok); u.reload(); } catch (e) { setError(e); }
  };
  const status = (s: string, reason: string) => run(() => api(`/api/v1/users/${id}/status`, { json: { status: s, reason } }), `User ${s}.`);
  const roleOptions = (roles.data ?? []).filter((r) => d && (d.kind === "customer" ? r.kind === "customer" : r.kind === "staff")
                                                    && !d.grants.some((g) => g.role === r.code));
  return (
    <Dialog open title={d ? d.display_name : "User"} onClose={onClose} footer={<button className="btn" onClick={onClose}>Close</button>}>
      {!d && <Spinner />}
      {d && (
        <div className="stack">
          <dl className="meta">
            <dt>E-mail</dt><dd>{d.email}</dd>
            <dt>Organization</dt><dd>{d.organization_name}</dd>
            <dt>Status</dt><dd><StatusBadge s={d.status} />{d.locked && <span className="badge badge-warn"> locked</span>}</dd>
            <dt>MFA</dt><dd>{d.mfa_enabled ? "enabled" : "not set up"}</dd>
            <dt>Last sign-in</dt><dd>{d.last_login_at ? dateTime(d.last_login_at) : "never"}</dd>
          </dl>
          <ErrorBanner error={error} />
          {msg && <div className="alert alert-info small" role="status">{msg}</div>}
          <div>
            <strong className="small">Roles</strong>
            <ul className="small" style={{ margin: "0.3rem 0", paddingLeft: "1.1rem" }}>
              {d.grants.map((g) => (
                <li key={g.id}>{g.role_name} <span className="muted">({g.scope_type})</span>{" "}
                  {!self && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/users/${id}/roles/${g.id}`, { method: "DELETE" }), "Role removed.")}>Remove</button>}</li>
              ))}
            </ul>
            {!self && roleOptions.length > 0 && (
              <div className="row">
                <select aria-label="Add role" value={addRole} onChange={(e) => setAddRole(e.target.value)} style={{ width: "auto" }}>
                  <option value="">Add role…</option>{roleOptions.map((r) => <option key={r.code} value={r.code}>{r.name}</option>)}</select>
                <button className="btn btn-sm" disabled={!addRole} onClick={() => run(async () => {
                  await api(`/api/v1/users/${id}/roles`, { json: d.kind === "customer"
                    ? { role: addRole, scope_type: "organization", scope_id: d.organization_id, reason: "granted in console" }
                    : { role: addRole, scope_type: "global", reason: "granted in admin console" } });
                  setAddRole(""); }, "Role added.")}>Add</button>
              </div>
            )}
          </div>
          {!self && (
            <div className="row">
              {d.status === "invited" && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/users/${id}/resend-invitation`, { method: "POST" }), "Invitation re-sent; the previous link no longer works.")}>Resend invitation</button>}
              {d.status === "active" && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/users/${id}/send-password-reset`, { method: "POST" }), "Password reset link sent.")}>Send password reset</button>}
              {d.locked && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/users/${id}/unlock`, { method: "POST" }), "Account unlocked.")}>Unlock</button>}
              {!customerAdmin && d.mfa_enabled && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/users/${id}/mfa-reset`, { method: "POST" }), "MFA removed; the user must enrol again.")}>Reset MFA</button>}
              {d.status === "active" && <button className="btn btn-sm btn-danger" onClick={() => status("suspended", "suspended in console")}>Suspend</button>}
              {(d.status === "suspended" || d.status === "deactivated") && <button className="btn btn-sm" onClick={() => status("active", "reactivated in console")}>Reactivate</button>}
              {d.status !== "deactivated" && <button className="btn btn-sm btn-danger" onClick={() => status("deactivated", "deactivated in console")}>Deactivate</button>}
            </div>
          )}
          {self && <p className="small muted">You cannot change your own roles or status.</p>}
          <div className="row small">
            <button className="btn btn-sm" onClick={() => downloadFile(`/api/v1/users/${id}/data-export`, "personal-data.zip").catch(setError)}>
              Export personal data</button>
            <span className="muted">GDPR access request: a signed archive of this person's data.</span>
          </div>
          {!self && can(me, "user.manage") && <UserPrivacy userId={id} email={d.email} onChanged={u.reload} />}
        </div>
      )}
    </Dialog>
  );
}
