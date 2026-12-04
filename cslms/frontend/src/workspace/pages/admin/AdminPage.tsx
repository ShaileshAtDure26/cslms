import { NavLink, Navigate, Route, Routes } from "react-router-dom";
import { useState } from "react";
import { api } from "../../../shared/api/api";
import { can, useMe } from "../../../shared/auth/auth";
import { dateTime } from "../../../shared/utils/format";
import { ErrorBanner, Spinner, useAsync } from "../../../shared/components/ui";
import { CustomersTab } from "./Customers";
import { IntegrationsTab, SettingsTab } from "./Integrations";
import { MasterDataTab } from "./MasterData";
import { UsersTab } from "./Users";

interface Overview { [k: string]: number }

const TABS = [
  { to: "overview", label: "Overview", perm: ["org.manage", "user.manage", "admin.config"] },
  { to: "customers", label: "Customers", perm: ["org.manage"] },
  { to: "users", label: "Users & access", perm: ["user.manage"] },
  { to: "master-data", label: "Master data", perm: ["project.manage", "sla.manage"] },
  { to: "integrations", label: "Integrations", perm: ["admin.config"] },
  { to: "settings", label: "Settings", perm: ["admin.config"] },
  { to: "audit", label: "Audit log", perm: ["audit.read"] },
] as const;

export function AdminPage() {
  const me = useMe();
  const tabs = TABS.filter((t) => t.perm.some((p) => can(me, p)));
  const allowed = new Set<string>(tabs.map((t) => t.to));
  const guard = (to: string, el: JSX.Element) => (allowed.has(to) ? el : <Navigate to={tabs[0] ? `/admin/${tabs[0].to}` : "/"} replace />);
  return (
    <main className="page">
      <h1>Administration</h1>
      <nav className="tabs" aria-label="Administration sections">
        {tabs.map((t) => <NavLink key={t.to} to={`/admin/${t.to}`}>{t.label}</NavLink>)}
      </nav>
      <Routes>
        <Route index element={<Navigate to={tabs[0] ? `/admin/${tabs[0].to}` : "/"} replace />} />
        <Route path="overview" element={guard("overview", <OverviewTab />)} />
        <Route path="customers/*" element={guard("customers", <CustomersTab />)} />
        <Route path="users/*" element={guard("users", <UsersTab />)} />
        <Route path="master-data" element={guard("master-data", <MasterDataTab />)} />
        <Route path="integrations" element={guard("integrations", <IntegrationsTab />)} />
        <Route path="settings" element={guard("settings", <SettingsTab />)} />
        <Route path="audit" element={guard("audit", <AuditTab />)} />
      </Routes>
    </main>
  );
}

function Tile({ label, value, tone }: { label: string; value: number | string; tone?: "warn" | "danger" }) {
  return (
    <div className="card kpi">
      <div className="label">{label}</div>
      <div className={`stat ${tone === "danger" ? "check-fail" : tone === "warn" ? "warn-text" : ""}`}>{value}</div>
    </div>
  );
}

function OverviewTab() {
  const o = useAsync(() => api<Overview>("/api/v1/admin/overview"), []);
  if (o.loading) return <Spinner />;
  if (!o.data) return <ErrorBanner error={o.error} />;
  const d = o.data;
  return (
    <div className="stack">
      <div className="kpis">
        <Tile label="Customer organizations" value={d.customers} />
        <Tile label="Active staff" value={d.staff_active} />
        <Tile label="Active customer users" value={d.customer_users_active} />
        <Tile label="Pending invitations" value={d.invitations_pending} />
        <Tile label="Suspended users" value={d.suspended} tone={d.suspended ? "warn" : undefined} />
        <Tile label="Locked accounts" value={d.locked} tone={d.locked ? "warn" : undefined} />
      </div>
      <div className="kpis">
        <Tile label="Staff without MFA" value={d.staff_without_mfa} tone={d.staff_without_mfa ? "warn" : undefined} />
        <Tile label="Active API tokens" value={d.api_tokens_active} />
        <Tile label="Tokens expiring ≤ 14 days" value={d.api_tokens_expiring} tone={d.api_tokens_expiring ? "warn" : undefined} />
        <Tile label="Webhook subscriptions" value={d.webhooks} />
        <Tile label="Failed webhook deliveries" value={d.webhook_failures} tone={d.webhook_failures ? "danger" : undefined} />
        <Tile label="Notification backlog" value={d.outbox_backlog} tone={d.outbox_backlog > 100 ? "warn" : undefined} />
      </div>
      <p className="small muted">Audit log: {d.audit_entries} entries, {d.audit_unsealed} awaiting sealing (sealed every few seconds by the worker).</p>
    </div>
  );
}

interface AuditRow { seq: number; created_at: string; actor_id: string | null; actor_kind: string; action: string;
  entity_type: string; entity_id: string | null; organization_id: string | null; before: unknown; after: unknown; correlation_id: string | null }

function AuditTab() {
  const [action, setAction] = useState("");
  const [entity, setEntity] = useState("");
  const [query, setQuery] = useState({ action: "", entity: "" });
  const [verify, setVerify] = useState<{ intact: boolean; entries_checked: number; first_broken_seq: number | null } | null>(null);
  const logs = useAsync(() => {
    const qs = new URLSearchParams({ limit: "100" });
    if (query.action) qs.set("action", query.action);
    if (query.entity) qs.set("entity_type", query.entity);
    return api<AuditRow[]>(`/api/v1/audit-logs?${qs}`);
  }, [query]);
  return (
    <div className="stack">
      <form className="row" onSubmit={(e) => { e.preventDefault(); setQuery({ action: action.trim(), entity: entity.trim() }); }}>
        <input aria-label="Action" placeholder="action, e.g. user.invited" value={action} onChange={(e) => setAction(e.target.value)} style={{ width: 220 }} />
        <input aria-label="Entity type" placeholder="entity, e.g. user" value={entity} onChange={(e) => setEntity(e.target.value)} style={{ width: 160 }} />
        <button className="btn">Filter</button>
        <span className="spacer" />
        <button type="button" className="btn" onClick={() => api<typeof verify>("/api/v1/audit-logs/verify").then(setVerify, () => undefined)}>
          Verify integrity</button>
      </form>
      {verify && (
        <div className={`alert ${verify.intact ? "alert-info" : "alert-error"}`} role="status">
          {verify.intact ? `Hash chain intact: ${verify.entries_checked} entries verified.` : `Chain broken at entry #${verify.first_broken_seq}.`}
        </div>
      )}
      <ErrorBanner error={logs.error} />
      <div className="table-wrap">
        <table className="list small">
          <thead><tr><th>#</th><th>When</th><th>Action</th><th>Entity</th><th>Actor</th><th>Change</th></tr></thead>
          <tbody>{logs.data?.map((l) => (
            <tr key={l.seq}>
              <td className="mono">{l.seq}</td><td>{dateTime(l.created_at)}</td><td className="mono">{l.action}</td>
              <td>{l.entity_type}</td><td>{l.actor_kind}</td>
              <td><details><summary>view</summary><pre className="small prewrap">{JSON.stringify({ before: l.before, after: l.after }, null, 1)}</pre></details></td>
            </tr>
          ))}</tbody>
        </table>
      </div>
    </div>
  );
}
