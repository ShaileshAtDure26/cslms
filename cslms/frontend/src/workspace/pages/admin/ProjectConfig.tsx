/** Phase 7 — per-project configuration: custom fields (7.1) and workflow rules (7.2). */
import { useEffect, useMemo, useState } from "react";
import { api, ApiError } from "../../../shared/api/api";
import { FIELD_TYPES, type FieldDef, type FieldType } from "../../../shared/components/CustomFields";
import { dateTime, humanize } from "../../../shared/utils/format";
import { ErrorBanner, useAsync } from "../../../shared/components/ui";

const ITEM_TYPES = ["request", "defect", "enhancement", "incident", "epic", "story", "task", "subtask"];
const BLANK = { key: "", label: "", help_text: "", field_type: "text" as FieldType, options: "", applies_to: [] as string[],
                required_on_create: false, audience: "internal" as "internal" | "customer", customer_editable: false };

export function ProjectFields({ projectId }: { projectId: string }) {
  const defs = useAsync(() => api<FieldDef[]>(`/api/v1/projects/${projectId}/fields?include_inactive=true`), [projectId]);
  const [n, setN] = useState(BLANK);
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const choice = n.field_type === "select" || n.field_type === "multi_select";
  const opts = (s: string) => s.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);
  const run = (p: Promise<unknown>, ok: string, after?: () => void) => {
    setError(null); setMsg(null);
    p.then(() => { setMsg(ok); defs.reload(); after?.(); }, setError);
  };
  const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").replace(/^(\d)/, "f_$1").slice(0, 40);
  const create = () => run(api(`/api/v1/projects/${projectId}/fields`, { json: {
    ...n, key: n.key.trim() || slug(n.label), options: choice ? opts(n.options) : [], customer_editable: n.audience === "customer" && n.customer_editable,
    position: (defs.data?.length ?? 0) * 10 } }), "Field added.", () => setN(BLANK));
  const patch = (d: FieldDef, json: Record<string, unknown>, ok: string) =>
    api(`/api/v1/fields/${d.id}`, { method: "PATCH", json }).then(() => { setMsg(ok); defs.reload(); }, async (e) => {
      if (e instanceof ApiError && e.status === 409 && json.audience === "customer" &&
          window.confirm(`${e.message}\n\nMake existing values visible to customers?`)) {
        await api(`/api/v1/fields/${d.id}`, { method: "PATCH", json: { ...json, confirm_expose: true } });
        setMsg(ok); defs.reload();
      } else setError(e);
    });

  return (
    <div className="stack">
      <h4 style={{ margin: 0 }}>Custom fields</h4>
      <p className="small muted" style={{ margin: 0 }}>Extra data captured on this project's items. Internal fields are never shown to customers.
        Fields are archived rather than deleted, and the type cannot change once created.</p>
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      {(defs.data ?? []).length > 0 && (
        <div className="table-wrap"><table className="list small">
          <thead><tr><th>Field</th><th>Type</th><th>Visible to</th><th>Applies to</th><th>Required</th><th /></tr></thead>
          <tbody>{defs.data?.map((d) => (
            <tr key={d.id} className={d.is_active ? undefined : "muted"}>
              <td><strong>{d.label}</strong> <span className="mono muted">{d.key}</span>{!d.is_active && " (archived)"}
                {d.options.length > 0 && <div className="muted">{d.options.join(" · ")}</div>}</td>
              <td>{FIELD_TYPES[d.field_type]}</td>
              <td>{d.audience === "customer" ? (d.customer_editable ? "Customers (can edit)" : "Customers (read only)") : "Staff only"}</td>
              <td>{d.applies_to.length ? d.applies_to.map(humanize).join(", ") : "All types"}</td>
              <td>{d.required_on_create ? "On create" : "—"}</td>
              <td className="row">
                <button className="btn btn-sm" onClick={() => setEditing(editing === d.id ? null : d.id)}>Edit</button>
                <button className="btn btn-sm" onClick={() => patch(d, { is_active: !d.is_active }, d.is_active ? "Field archived." : "Field restored.")}>
                  {d.is_active ? "Archive" : "Restore"}</button>
              </td>
            </tr>))}
          </tbody></table></div>
      )}
      {editing && defs.data?.find((d) => d.id === editing) && (
        <FieldEditor d={defs.data.find((d) => d.id === editing)!} onSave={(json) => patch(defs.data!.find((d) => d.id === editing)!, json, "Field updated.").then(() => setEditing(null))} />
      )}
      <details>
        <summary className="small">Add a field</summary>
        <div className="form-grid" style={{ marginTop: "0.5rem" }}>
          <label className="field"><span>Label</span><input value={n.label} maxLength={80}
            onChange={(e) => setN({ ...n, label: e.target.value })} /></label>
          <label className="field"><span>Key <span className="hint">— lower_case, used in search and import</span></span>
            <input value={n.key} maxLength={40} placeholder={slug(n.label)}
              onChange={(e) => setN({ ...n, key: e.target.value })} /></label>
          <label className="field"><span>Type</span><select value={n.field_type}
            onChange={(e) => setN({ ...n, field_type: e.target.value as FieldType, audience: e.target.value === "user" ? "internal" : n.audience })}>
            {Object.entries(FIELD_TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label className="field"><span>Visible to</span><select value={n.audience} disabled={n.field_type === "user"}
            onChange={(e) => setN({ ...n, audience: e.target.value as "internal" | "customer" })}>
            <option value="internal">Staff only</option><option value="customer">Staff and customers</option></select></label>
          {choice && <label className="field full"><span>Options <span className="hint">— one per line or comma separated</span></span>
            <textarea rows={3} value={n.options} onChange={(e) => setN({ ...n, options: e.target.value })} /></label>}
          <label className="field full"><span>Help text <span className="hint">(optional)</span></span>
            <input value={n.help_text} maxLength={300} onChange={(e) => setN({ ...n, help_text: e.target.value })} /></label>
          <fieldset className="field full" style={{ border: 0, padding: 0, margin: 0 }}><legend className="small">Applies to <span className="hint">— none ticked = all types</span></legend>
            <div className="row">{ITEM_TYPES.map((t) => <label key={t} className="row small"><input type="checkbox" checked={n.applies_to.includes(t)}
              onChange={(e) => setN({ ...n, applies_to: e.target.checked ? [...n.applies_to, t] : n.applies_to.filter((x) => x !== t) })} /> {humanize(t)}</label>)}</div>
          </fieldset>
          <label className="row small"><input type="checkbox" checked={n.required_on_create}
            onChange={(e) => setN({ ...n, required_on_create: e.target.checked })} /> Required when creating an item</label>
          {n.audience === "customer" && <label className="row small"><input type="checkbox" checked={n.customer_editable}
            onChange={(e) => setN({ ...n, customer_editable: e.target.checked })} /> Customers can fill it in</label>}
        </div>
        <button className="btn btn-sm btn-primary" style={{ marginTop: "0.5rem" }}
          disabled={!n.label.trim() || (choice && !opts(n.options).length)}
          onClick={create}>
          Add field</button>
      </details>
    </div>
  );
}

function FieldEditor({ d, onSave }: { d: FieldDef; onSave: (json: Record<string, unknown>) => void }) {
  const [f, setF] = useState({ label: d.label, help_text: d.help_text, options: d.options.join("\n"), required_on_create: d.required_on_create,
                               audience: d.audience, customer_editable: d.customer_editable, applies_to: d.applies_to });
  const choice = d.field_type === "select" || d.field_type === "multi_select";
  return (
    <div className="card stack" style={{ background: "var(--surface-2, transparent)" }}>
      <strong className="small">Edit “{d.label}” ({FIELD_TYPES[d.field_type]})</strong>
      <div className="form-grid">
        <label className="field"><span>Label</span><input value={f.label} maxLength={80} onChange={(e) => setF({ ...f, label: e.target.value })} /></label>
        <label className="field"><span>Visible to</span><select value={f.audience} disabled={d.field_type === "user"}
          onChange={(e) => setF({ ...f, audience: e.target.value as "internal" | "customer" })}>
          <option value="internal">Staff only</option><option value="customer">Staff and customers</option></select></label>
        <label className="field full"><span>Help text</span><input value={f.help_text} maxLength={300} onChange={(e) => setF({ ...f, help_text: e.target.value })} /></label>
        {choice && <label className="field full"><span>Options <span className="hint">— options in use cannot be removed</span></span>
          <textarea rows={3} value={f.options} onChange={(e) => setF({ ...f, options: e.target.value })} /></label>}
        <fieldset className="field full" style={{ border: 0, padding: 0, margin: 0 }}><legend className="small">Applies to</legend>
          <div className="row">{ITEM_TYPES.map((t) => <label key={t} className="row small"><input type="checkbox" checked={f.applies_to.includes(t)}
            onChange={(e) => setF({ ...f, applies_to: e.target.checked ? [...f.applies_to, t] : f.applies_to.filter((x) => x !== t) })} /> {humanize(t)}</label>)}</div>
        </fieldset>
        <label className="row small"><input type="checkbox" checked={f.required_on_create} onChange={(e) => setF({ ...f, required_on_create: e.target.checked })} /> Required on create</label>
        {f.audience === "customer" && <label className="row small"><input type="checkbox" checked={f.customer_editable}
          onChange={(e) => setF({ ...f, customer_editable: e.target.checked })} /> Customers can fill it in</label>}
      </div>
      <div><button className="btn btn-sm btn-primary" onClick={() => onSave({
        label: f.label, help_text: f.help_text, required_on_create: f.required_on_create, audience: f.audience, applies_to: f.applies_to,
        customer_editable: f.audience === "customer" && f.customer_editable,
        ...(choice ? { options: f.options.split(/[\n,]/).map((x) => x.trim()).filter(Boolean) } : {}) })}>Save field</button></div>
    </div>
  );
}

// ---------------------------------------------------------------------------- workflow rules

interface BaseT { key: string; from: string; to: string; roles: string[]; guards: string[]; protected: boolean }
interface TRule { disabled?: boolean; roles?: string[] | null; require_reason?: boolean; require_fields?: string[] }
interface SRule { label?: string | null; require_fields?: string[] }
interface Rules { statuses: Record<string, SRule>; transitions: Record<string, TRule> }
interface Wf { version: number; rules: Rules; base: BaseT[]; statuses: string[] }

export function ProjectWorkflow({ projectId }: { projectId: string }) {
  const wf = useAsync(() => api<Wf>(`/api/v1/projects/${projectId}/workflow`), [projectId]);
  const fields = useAsync(() => api<FieldDef[]>(`/api/v1/projects/${projectId}/fields`), [projectId]);
  const history = useAsync(() => api<{ version: number; note: string; changed_at: string; changed_by: string | null }[]>(
    `/api/v1/projects/${projectId}/workflow/history`), [projectId]);
  const [r, setR] = useState<Rules | null>(null);
  const [from, setFrom] = useState("new");
  const [note, setNote] = useState("");
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => { if (wf.data) setR(structuredClone(wf.data.rules)); }, [wf.data]);
  const dirty = useMemo(() => !!r && !!wf.data && JSON.stringify(r) !== JSON.stringify(wf.data.rules), [r, wf.data]);
  if (!wf.data || !r) return null;
  const keys = (fields.data ?? []).map((f) => f.key);
  const fieldLabel = (k: string) => fields.data?.find((f) => f.key === k)?.label ?? k;
  const st = (s: string) => r.statuses[s] ?? {};
  const tr = (k: string) => r.transitions[k] ?? {};
  const setS = (s: string, v: SRule) => { setProblems([]); setR({ ...r, statuses: { ...r.statuses, [s]: { ...st(s), ...v } } }); };
  const setT = (k: string, v: TRule) => { setProblems([]); setR({ ...r, transitions: { ...r.transitions, [k]: { ...tr(k), ...v } } }); };
  const name = (s: string) => st(s).label || humanize(s);
  const clean = (x: Rules): Rules => ({
    statuses: Object.fromEntries(Object.entries(x.statuses).map(([k, v]) => [k, { ...v, label: v.label?.trim() || null }])),
    transitions: x.transitions,
  });
  const save = async () => {
    setError(null); setMsg(null);
    const body = { rules: clean(r), note, base_version: wf.data!.version };
    const v = await api<{ problems: string[] }>(`/api/v1/projects/${projectId}/workflow/validate`, { json: body }).catch((e) => { setError(e); return null; });
    if (!v) return;
    setProblems(v.problems);
    if (v.problems.length) return;
    api(`/api/v1/projects/${projectId}/workflow`, { method: "PUT", json: body })
      .then(() => { setMsg("Workflow rules saved. They apply to the next transition."); setNote(""); wf.reload(); history.reload(); }, setError);
  };
  const outgoing = wf.data.base.filter((b) => b.from === from);
  const fieldPick = (value: string[], onChange: (v: string[]) => void) => (
    keys.length === 0 ? <span className="small muted">No custom fields yet</span> :
      <span className="row small">{keys.map((k) => <label key={k} className="row"><input type="checkbox" checked={value.includes(k)}
        onChange={(e) => onChange(e.target.checked ? [...value, k] : value.filter((x) => x !== k))} /> {fieldLabel(k)}</label>)}</span>
  );

  return (
    <div className="stack">
      <h4 style={{ margin: 0 }}>Workflow rules <span className="small muted">version {wf.data.version}</span></h4>
      <p className="small muted" style={{ margin: 0 }}>Project rules can only make the standard lifecycle stricter: rename statuses for staff, switch off
        optional transitions, narrow who may perform them, and require a reason or fields. Compliance checks (CCB approval, linked pull request,
        independent test evidence, release manifest, reopen window) always apply and cannot be changed. Customers keep seeing the standard stages.</p>
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      {problems.length > 0 && <div className="alert alert-warn small" role="alert"><strong>Not saved:</strong>
        <ul style={{ margin: 0 }}>{problems.map((p) => <li key={p}>{p}</li>)}</ul></div>}

      <label className="field" style={{ maxWidth: 320 }}><span>Status</span>
        <select value={from} onChange={(e) => setFrom(e.target.value)}>
          {wf.data.statuses.map((s) => <option key={s} value={s}>{name(s)}{st(s).label ? ` (${humanize(s)})` : ""}</option>)}</select></label>
      <div className="form-grid">
        <label className="field"><span>Staff label for “{humanize(from)}”</span>
          <input value={st(from).label ?? ""} maxLength={40} placeholder={humanize(from)} onChange={(e) => setS(from, { label: e.target.value })} /></label>
        {from !== "new" && <div className="field"><span className="small">Required on entering this status</span>
          {fieldPick(st(from).require_fields ?? [], (v) => setS(from, { require_fields: v }))}</div>}
      </div>
      <div className="table-wrap"><table className="list small">
        <thead><tr><th>Transition</th><th>Always checked</th><th>Enabled</th><th>Allowed roles</th><th>Also require</th></tr></thead>
        <tbody>{outgoing.length === 0 && <tr><td colSpan={5} className="muted">No transitions leave this status.</td></tr>}
          {outgoing.map((b) => {
            const t = tr(b.key);
            const roles = t.roles ?? b.roles;
            const baseReason = b.guards.some((g) => /Reason required|Block reason|reopen window/.test(g));
            return (
              <tr key={b.key} className={t.disabled ? "muted" : undefined}>
                <td>→ <strong>{name(b.to)}</strong>{b.protected && <div className="muted">protected (customer rights)</div>}</td>
                <td>{b.guards.length ? b.guards.join("; ") : "—"}</td>
                <td><input type="checkbox" aria-label={`Enable ${name(b.from)} to ${name(b.to)}`} checked={!t.disabled} disabled={b.protected}
                  onChange={(e) => setT(b.key, { disabled: !e.target.checked })} /></td>
                <td>{b.roles.map((role) => (
                  <label key={role} className="row"><input type="checkbox" disabled={b.protected || !!t.disabled} checked={roles.includes(role)}
                    onChange={(e) => { const next = e.target.checked ? [...roles, role] : roles.filter((x) => x !== role);
                      setT(b.key, { roles: next.length === b.roles.length ? null : next }); }} /> {humanize(role)}</label>))}</td>
                <td className="stack">
                  <label className="row"><input type="checkbox" disabled={!!t.disabled || baseReason} checked={baseReason || !!t.require_reason}
                    title={baseReason ? "Always required by the standard lifecycle" : undefined}
                    onChange={(e) => setT(b.key, { require_reason: e.target.checked })} /> Reason</label>
                  {fieldPick(t.require_fields ?? [], (v) => setT(b.key, { require_fields: v }))}
                </td>
              </tr>);
          })}
        </tbody></table></div>
      <div className="row">
        <input aria-label="Change note" placeholder="What changed and why (kept in history)" value={note} maxLength={300}
          onChange={(e) => setNote(e.target.value)} style={{ maxWidth: 380 }} />
        <button className="btn btn-sm btn-primary" disabled={!dirty} onClick={save}>Validate and save</button>
        {dirty && <button className="btn btn-sm" onClick={() => { setR(structuredClone(wf.data!.rules)); setProblems([]); }}>Discard changes</button>}
      </div>
      {(history.data ?? []).length > 0 && (
        <details><summary className="small">History</summary>
          <ol className="small" style={{ paddingLeft: "1.2rem" }}>{history.data?.map((h) => (
            <li key={h.version}>v{h.version} · {dateTime(h.changed_at)} · {h.changed_by ?? "—"}{h.note && <> — {h.note}</>}</li>))}</ol>
        </details>
      )}
    </div>
  );
}
