import { useEffect, useState } from "react";
import { api } from "../../../shared/api/api";
import { dateTime, humanize } from "../../../shared/utils/format";
import { useMe } from "../../../shared/auth/auth";
import { Dialog, ErrorBanner, useAsync } from "../../../shared/components/ui";
import { RetentionCard } from "./Privacy";
import { ScimCard } from "./Scim";
import { SsoCard } from "./Sso";

interface Token { id: string; name: string; prefix: string; expires_at: string; last_used_at: string | null; revoked: boolean }
interface Account { id: string; display_name: string; status: string; role: string; scope_type: string; project_id: string | null; tokens: Token[] | null }
interface Hook { id: string; organization_id: string | null; url: string; events: string[]; is_active: boolean; created_at: string;
  format: "cslms" | "slack" | "teams"; name: string; project_id: string | null }
const FORMATS = { cslms: "Signed JSON (CSLMS)", slack: "Slack channel", teams: "Microsoft Teams channel" } as const;
const CUSTOMER_SAFE = ["ticket.created", "ticket.transitioned", "comment.created"];
const EVENTS = ["ticket.created", "ticket.transitioned", "comment.created", "note.created", "attachment.created", "sla.threshold"];
const SA_ROLES = ["qa_engineer", "release_manager", "software_engineer", "engineering_lead", "support_agent"];

export function IntegrationsTab() {
  const accounts = useAsync(() => api<Account[]>("/api/v1/service-accounts"), []);
  const hooks = useAsync(() => api<Hook[]>("/api/v1/webhooks"), []);
  const projects = useAsync(() => api<{ id: string; key: string; name: string }[]>("/api/v1/admin/projects"), []);
  const [na, setNa] = useState({ name: "", role: "qa_engineer", project_id: "" });
  const orgs = useAsync(() => api<{ id: string; name: string; kind: string }[]>("/api/v1/organizations?limit=100"), []);
  const blank = { url: "https://", events: ["ticket.created"] as string[], format: "cslms" as Hook["format"], name: "",
                  project_id: "", organization_id: "" };
  const [nh, setNh] = useState(blank);
  const [tested, setTested] = useState<Record<string, string>>({});
  const [secret, setSecret] = useState<{ title: string; value: string } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const run = async (fn: () => Promise<unknown>, after?: () => void) => {
    setError(null);
    try { await fn(); after?.(); } catch (e) { setError(e); }
  };
  return (
    <div className="stack">
      <ErrorBanner error={error} />
      <section className="card stack" aria-labelledby="sa-h">
        <h2 id="sa-h">Service accounts (CI/CD)</h2>
        <p className="small muted">For pipelines that import test results or record deployments. Each account holds one role; tokens are shown once.</p>
        {accounts.data?.map((a) => (
          <div key={a.id} className="comment stack">
            <div className="row"><strong>{a.display_name}</strong><span className="badge">{humanize(a.role)}</span>
              <span className="small muted">{a.scope_type === "project" ? `project ${projects.data?.find((p) => p.id === a.project_id)?.key ?? ""}` : "global"}</span>
              <span className="spacer" />
              <button className="btn btn-sm" onClick={() => run(async () => {
                const t = await api<{ token: string }>(`/api/v1/service-accounts/${a.id}/tokens`, { json: { name: `token-${new Date().toISOString().slice(0, 10)}`, expires_days: 90 } });
                setSecret({ title: "New API token", value: t.token }); accounts.reload(); })}>+ Token</button></div>
            <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
              {(a.tokens ?? []).map((t) => (
                <li key={t.id}><span className="mono">{t.prefix}…</span> {t.name} · expires {dateTime(t.expires_at)} · {t.last_used_at ? `last used ${dateTime(t.last_used_at)}` : "never used"}
                  {t.revoked ? <span className="badge"> revoked</span> : <> <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/api-tokens/${t.id}`, { method: "DELETE" }), accounts.reload)}>Revoke</button></>}</li>
              ))}
              {!(a.tokens ?? []).length && <li className="muted">No tokens.</li>}
            </ul>
          </div>
        ))}
        <div className="row">
          <input aria-label="Account name" placeholder="e.g. GitLab CI" value={na.name} onChange={(e) => setNa({ ...na, name: e.target.value })} />
          <select aria-label="Role" value={na.role} onChange={(e) => setNa({ ...na, role: e.target.value })} style={{ width: "auto" }}>
            {SA_ROLES.map((r) => <option key={r} value={r}>{humanize(r)}</option>)}</select>
          <select aria-label="Project scope" value={na.project_id} onChange={(e) => setNa({ ...na, project_id: e.target.value })} style={{ width: "auto" }}>
            <option value="">All projects</option>{projects.data?.map((p) => <option key={p.id} value={p.id}>{p.key}</option>)}</select>
          <button className="btn btn-sm" disabled={na.name.trim().length < 3} onClick={() => run(() => api("/api/v1/service-accounts", { json: {
            name: na.name, role: na.role, ...(na.project_id ? { scope_type: "project", project_id: na.project_id } : { scope_type: "global" }) } }),
            () => { setNa({ ...na, name: "" }); accounts.reload(); })}>Create account</button>
        </div>
      </section>

      <section className="card stack" aria-labelledby="wh-h">
        <h2 id="wh-h">Webhooks and chat channels</h2>
        <p className="small muted" style={{ margin: 0 }}>Send events to your systems (signed JSON) or post them to a Slack or Microsoft Teams channel.
          Customer-scoped channels only receive customer-safe events, worded with customer stages and portal links.</p>
        <table className="list small">
          <thead><tr><th>Name</th><th>Type</th><th>Target</th><th>Events</th><th>Scope</th><th>Status</th><th /></tr></thead>
          <tbody>{hooks.data?.map((h) => (
            <tr key={h.id}><td>{h.name || "—"}</td><td>{FORMATS[h.format]}</td><td className="mono" style={{ wordBreak: "break-all" }}>{h.url}</td>
              <td>{h.events.join(", ")}</td>
              <td>{h.organization_id ? `customer: ${orgs.data?.find((o) => o.id === h.organization_id)?.name ?? ""}` : "internal"}
                {h.project_id && ` · ${projects.data?.find((p) => p.id === h.project_id)?.key ?? ""}`}</td>
              <td>{h.is_active ? <span className="badge badge-ok">active</span> : <span className="badge">disabled</span>}
                {tested[h.id] && <div className="small muted">{tested[h.id]}</div>}</td>
              <td className="row" style={{ gap: 4 }}>
                {h.is_active && h.format !== "cslms" && <button className="btn btn-sm" onClick={() => run(async () => {
                  const t = await api<{ ok: boolean; status: number | null; problem?: string }>(`/api/v1/webhooks/${h.id}/test`, { method: "POST" });
                  setTested({ ...tested, [h.id]: t.ok ? "Test message delivered." : `Test failed: ${t.problem ?? `HTTP ${t.status}`}` }); })}>Send test</button>}
                {h.is_active && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/webhooks/${h.id}`, { method: "DELETE" }), hooks.reload)}>Disable</button>}</td></tr>
          ))}</tbody>
        </table>
        <div className="stack">
          <div className="row">
            <select aria-label="Type" value={nh.format} onChange={(e) => setNh({ ...nh, format: e.target.value as Hook["format"] })} style={{ width: "auto" }}>
              {Object.entries(FORMATS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
            <input aria-label="Name" placeholder={nh.format === "cslms" ? "Name (optional)" : "Channel, e.g. #support-escalations"}
                   value={nh.name} onChange={(e) => setNh({ ...nh, name: e.target.value })} style={{ maxWidth: 260 }} />
            <select aria-label="Scope" value={nh.organization_id} style={{ width: "auto" }}
                    onChange={(e) => setNh({ ...nh, organization_id: e.target.value, events: e.target.value ? nh.events.filter((x) => CUSTOMER_SAFE.includes(x)) : nh.events })}>
              <option value="">Internal (all events)</option>
              {orgs.data?.filter((o) => o.kind === "customer").map((o) => <option key={o.id} value={o.id}>Customer: {o.name}</option>)}</select>
            <select aria-label="Project" value={nh.project_id} onChange={(e) => setNh({ ...nh, project_id: e.target.value })} style={{ width: "auto" }}>
              <option value="">All projects</option>{projects.data?.map((p) => <option key={p.id} value={p.id}>{p.key}</option>)}</select>
          </div>
          <input aria-label="Webhook URL" value={nh.url} onChange={(e) => setNh({ ...nh, url: e.target.value })}
                 placeholder={nh.format === "slack" ? "https://hooks.slack.com/services/…" : nh.format === "teams"
                   ? "Teams Workflows webhook URL (https://….logic.azure.com/…)" : "https://hooks.example.com/cslms"} />
          {nh.format !== "cslms" && <p className="small muted" style={{ margin: 0 }}>The channel URL is a secret: it is stored encrypted and only shown masked.</p>}
          <div className="chips">{EVENTS.filter((ev) => !nh.organization_id || CUSTOMER_SAFE.includes(ev)).map((ev) => (
            <button type="button" key={ev} className="chip" aria-pressed={nh.events.includes(ev)}
                    onClick={() => setNh({ ...nh, events: nh.events.includes(ev) ? nh.events.filter((x) => x !== ev) : [...nh.events, ev] })}>{ev}</button>
          ))}</div>
          <div><button className="btn btn-sm" disabled={!nh.url.startsWith("https://") || !nh.events.length} onClick={() => run(async () => {
            const r = await api<{ signing_secret?: string }>("/api/v1/webhooks", { json: {
              url: nh.url.trim(), events: nh.events, format: nh.format, name: nh.name.trim(),
              ...(nh.project_id ? { project_id: nh.project_id } : {}), ...(nh.organization_id ? { organization_id: nh.organization_id } : {}) } });
            if (r.signing_secret) setSecret({ title: "Webhook signing secret", value: r.signing_secret });
            setNh(blank); hooks.reload(); })}>{nh.format === "cslms" ? "Add webhook" : "Connect channel"}</button></div>
        </div>
      </section>
      <InboundMailLog />
      {secret && (
        <Dialog open title={secret.title} onClose={() => setSecret(null)} footer={<button className="btn btn-primary" onClick={() => setSecret(null)}>I have stored it</button>}>
          <div className="alert alert-warn small">Copy this now — it will not be shown again.</div>
          <code className="mono prewrap" style={{ display: "block", wordBreak: "break-all" }}>{secret.value}</code>
          <button className="btn btn-sm" onClick={() => navigator.clipboard?.writeText(secret.value)}>Copy</button>
        </Dialog>
      )}
    </div>
  );
}

interface Settings {
  security: { password_min_length: number; login_max_failures: number; lockout_minutes: number; staff_mfa_required: boolean;
    invite_valid_hours: number; reset_valid_minutes: number };
  mail: { from_name: string; from_address: string };
  branding: { product_name: string; portal_title: string; support_email: string; portal_welcome: string };
}

export function SettingsTab() {
  const me = useMe();
  const s = useAsync(() => api<Settings>("/api/v1/settings"), []);
  const [draft, setDraft] = useState<Settings | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { if (s.data) setDraft(structuredClone(s.data)); }, [s.data]);
  if (!draft) return <ErrorBanner error={s.error} />;
  const save = async (section: keyof Settings) => {
    setError(null); setMsg(null);
    try { await api(`/api/v1/settings/${section}`, { method: "PUT", json: draft[section] }); setMsg(`${humanize(section)} settings saved.`); s.reload(); }
    catch (e) { setError(e); }
  };
  const num = (sec: "security", k: keyof Settings["security"]) => (e: { target: { value: string } }) =>
    setDraft({ ...draft, [sec]: { ...draft[sec], [k]: Number(e.target.value) } });
  const str = <S extends "mail" | "branding">(sec: S, k: keyof Settings[S]) => (e: { target: { value: string } }) =>
    setDraft({ ...draft, [sec]: { ...draft[sec], [k]: e.target.value } });
  const sec = draft.security;
  return (
    <div className="stack">
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      <div className="grid-2">
        <SsoCard orgId={me.organization_id} staff />
        <ScimCard orgId={me.organization_id} staff />
      </div>
      <section className="card stack" aria-labelledby="sec-h">
        <h2 id="sec-h">Security policy</h2>
        <div className="form-grid">
          <label className="field"><span>Minimum password length <span className="hint">(≥ 12)</span></span><input type="number" min={12} value={sec.password_min_length} onChange={num("security", "password_min_length")} /></label>
          <label className="field"><span>Failed sign-ins before lockout</span><input type="number" min={3} value={sec.login_max_failures} onChange={num("security", "login_max_failures")} /></label>
          <label className="field"><span>Lockout duration (minutes)</span><input type="number" min={1} value={sec.lockout_minutes} onChange={num("security", "lockout_minutes")} /></label>
          <label className="field"><span>Invitation link validity (hours)</span><input type="number" min={1} value={sec.invite_valid_hours} onChange={num("security", "invite_valid_hours")} /></label>
          <label className="field"><span>Password reset link validity (minutes)</span><input type="number" min={10} value={sec.reset_valid_minutes} onChange={num("security", "reset_valid_minutes")} /></label>
          <label className="row full"><input type="checkbox" checked={sec.staff_mfa_required} onChange={(e) => setDraft({ ...draft, security: { ...sec, staff_mfa_required: e.target.checked } })} />
            Require two-factor authentication for all staff <span className="small muted">(enrol your own MFA first)</span></label>
        </div>
        <div><button className="btn btn-primary" onClick={() => save("security")}>Save security policy</button></div>
      </section>
      <div className="grid-2">
        <section className="card stack" aria-labelledby="br-h">
          <h2 id="br-h">Branding</h2>
          <label className="field"><span>Product name</span><input value={draft.branding.product_name} onChange={str("branding", "product_name")} /></label>
          <label className="field"><span>Portal title</span><input value={draft.branding.portal_title} onChange={str("branding", "portal_title")} /></label>
          <label className="field"><span>Portal sign-in message</span><input value={draft.branding.portal_welcome} onChange={str("branding", "portal_welcome")} /></label>
          <label className="field"><span>Support e-mail</span><input type="email" value={draft.branding.support_email} onChange={str("branding", "support_email")} /></label>
          <div><button className="btn btn-primary" onClick={() => save("branding")}>Save branding</button></div>
        </section>
        <section className="card stack" aria-labelledby="ml-h">
          <h2 id="ml-h">Outgoing mail</h2>
          <label className="field"><span>Sender name</span><input value={draft.mail.from_name} onChange={str("mail", "from_name")} /></label>
          <label className="field"><span>Sender address <span className="hint">(blank = server default)</span></span><input type="email" value={draft.mail.from_address} onChange={str("mail", "from_address")} /></label>
          <p className="small muted">The SMTP server itself is configured by the operator (deployment environment).</p>
          <div><button className="btn btn-primary" onClick={() => save("mail")}>Save mail settings</button></div>
        </section>
      </div>
      <RetentionCard />
      <AiSettingsCard />
    </div>
  );
}


interface MailRow { received_at: string; from_address: string; subject: string; outcome: string; reason: string | null; key: string | null }

function InboundMailLog() {
  const log = useAsync(() => api<{ enabled: boolean; messages: MailRow[] }>("/api/v1/integrations/mail/log?limit=50"), []);
  if (!log.data) return null;
  return (
    <section className="card stack" aria-labelledby="mail-h">
      <h2 id="mail-h">E-mail to request</h2>
      <p className="small muted" style={{ margin: 0 }}>
        {log.data.enabled ? "Enabled. Customers can e-mail the support address; replies with a request key in the subject are threaded."
          : "Disabled. Set CSLMS_INBOUND_MAIL_SECRET and connect your mail provider or deploy/scripts/mail-relay.py."}
        {" "}Only authenticated (DKIM/SPF) mail from known customer users is accepted; everything else is listed here.</p>
      <table className="list small">
        <thead><tr><th>Received</th><th>From</th><th>Subject</th><th>Outcome</th><th>Request</th></tr></thead>
        <tbody>{log.data.messages.map((m, i) => (
          <tr key={i}><td>{dateTime(m.received_at)}</td><td>{m.from_address}</td><td>{m.subject}</td>
            <td>{m.outcome === "rejected" ? <span className="badge badge-warn" title={m.reason ?? ""}>rejected: {m.reason}</span>
                 : <span className="badge badge-ok">{m.outcome}</span>}</td>
            <td className="mono">{m.key ?? "—"}</td></tr>
        ))}</tbody>
      </table>
      {log.data.messages.length === 0 && <p className="small muted">No e-mails received yet.</p>}
    </section>
  );
}


function AiSettingsCard() {
  const s = useAsync(() => api<{ ai: { enabled: boolean; model: string; effort: string } }>("/api/v1/settings"), []);
  const [d, setD] = useState<{ enabled: boolean; model: string; effort: string } | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { if (s.data) setD({ ...s.data.ai }); }, [s.data]);
  if (!d) return null;
  const save = () => { setError(null); setMsg(null);
    api("/api/v1/settings/ai", { method: "PUT", json: d }).then(() => setMsg("AI settings saved."), setError); };
  return (
    <section className="card stack" aria-labelledby="ai-set-h">
      <h2 id="ai-set-h">AI assistance</h2>
      <p className="small muted" style={{ margin: 0 }}>Summaries, triage suggestions and reply drafts for staff, powered by Anthropic Claude.
        Each customer organization must also give consent (on its page, or by its own administrator in the portal).
        Secrets are redacted before sending, reply drafts never see internal notes, nothing is sent automatically,
        and every call is audited. Requires <code>ANTHROPIC_API_KEY</code> on the server.</p>
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      <label className="row"><input type="checkbox" checked={d.enabled} onChange={(e) => setD({ ...d, enabled: e.target.checked })} /> Enable AI assistance</label>
      <div className="form-grid">
        <label className="field"><span>Model</span>
          <select value={d.model} onChange={(e) => setD({ ...d, model: e.target.value })}>
            <option value="claude-opus-5-5">Claude Opus 5.5 (most capable)</option>
            <option value="claude-sonnet-5-5">Claude Sonnet 5.5</option>
            <option value="claude-haiku-5-5">Claude Haiku 5.5 (fastest, lowest cost)</option></select></label>
        <label className="field"><span>Effort</span>
          <select value={d.effort} onChange={(e) => setD({ ...d, effort: e.target.value })}>
            <option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
      </div>
      <div><button className="btn btn-primary" onClick={save}>Save AI settings</button></div>
    </section>
  );
}
