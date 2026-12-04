import { useEffect, useState } from "react";
import { ProjectFields, ProjectWorkflow } from "./ProjectConfig";
import { api } from "../../../shared/api/api";
import { humanize } from "../../../shared/utils/format";
import { ErrorBanner, useAsync } from "../../../shared/components/ui";

interface Product { id: string; key: string; name: string; description: string; projects: number }
interface Project { id: string; key: string; name: string; description: string; is_active: boolean; product_id: string | null;
  product_name: string | null; customers: number; components: number; environments: number }
interface Calendar { id: string; name: string; timezone: string; working_hours: Record<string, string[][]> }
interface Policy { id: string; name: string; tenant_tier: string; priority: string; first_response_minutes: number;
  resolution_minutes: number; calendar_id: string | null; is_active: boolean }

function useRun() {
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const run = async (fn: () => Promise<unknown>, ok: string, after?: () => void) => {
    setError(null); setMsg(null);
    try { await fn(); setMsg(ok); after?.(); } catch (e) { setError(e); }
  };
  const banner = <>{<ErrorBanner error={error} />}{msg && <div className="alert alert-info small" role="status">{msg}</div>}</>;
  return { run, banner };
}

export function MasterDataTab() {
  return (
    <div className="stack">
      <ProductsAndProjects />
      <SlaSection />
    </div>
  );
}

function ProductsAndProjects() {
  const products = useAsync(() => api<Product[]>("/api/v1/products"), []);
  const projects = useAsync(() => api<Project[]>("/api/v1/admin/projects"), []);
  const [np, setNp] = useState({ key: "", name: "" });
  const [nproj, setNproj] = useState({ key: "", name: "" });
  const [sel, setSel] = useState<string | null>(null);
  const { run, banner } = useRun();
  const reload = () => { products.reload(); projects.reload(); };
  return (
    <section className="card stack" aria-labelledby="pp-h">
      <h2 id="pp-h">Products & projects</h2>
      {banner}
      <div className="grid-2">
        <div className="stack">
          <h3>Projects</h3>
          <table className="list small">
            <thead><tr><th>Key</th><th>Name</th><th>Product</th><th>Customers</th><th>Status</th></tr></thead>
            <tbody>{projects.data?.map((p) => (
              <tr key={p.id}>
                <td><button className="btn btn-sm mono" onClick={() => setSel(p.id)}>{p.key}</button></td><td>{p.name}</td>
                <td>{p.product_name ?? <span className="muted">—</span>}</td><td>{p.customers}</td>
                <td>{p.is_active ? <span className="badge badge-ok">active</span> : <span className="badge">inactive</span>}</td>
              </tr>
            ))}</tbody>
          </table>
          <div className="row">
            <input aria-label="Project key" placeholder="KEY" value={nproj.key} onChange={(e) => setNproj({ ...nproj, key: e.target.value.toUpperCase() })} style={{ width: 90 }} />
            <input aria-label="Project name" placeholder="Project name" value={nproj.name} onChange={(e) => setNproj({ ...nproj, name: e.target.value })} style={{ flex: 1 }} />
            <button className="btn btn-sm" disabled={!nproj.key || !nproj.name} onClick={() => run(() => api("/api/v1/projects", { json: nproj }), "Project created.", () => { setNproj({ key: "", name: "" }); reload(); })}>+ Project</button>
          </div>
          {sel && <ProjectEditor key={sel} project={projects.data?.find((p) => p.id === sel)} products={products.data ?? []} onChanged={reload} />}
        </div>
        <div className="stack">
          <h3>Products</h3>
          <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
            {products.data?.map((p) => <li key={p.id}><span className="mono">{p.key}</span> {p.name} <span className="muted">({p.projects} projects)</span></li>)}
            {products.data?.length === 0 && <li className="muted">No products yet.</li>}
          </ul>
          <div className="row">
            <input aria-label="Product key" placeholder="KEY" value={np.key} onChange={(e) => setNp({ ...np, key: e.target.value.toUpperCase() })} style={{ width: 90 }} />
            <input aria-label="Product name" placeholder="Product name" value={np.name} onChange={(e) => setNp({ ...np, name: e.target.value })} style={{ flex: 1 }} />
            <button className="btn btn-sm" disabled={!np.key || !np.name} onClick={() => run(() => api("/api/v1/products", { json: np }), "Product created.", () => { setNp({ key: "", name: "" }); reload(); })}>+ Product</button>
          </div>
        </div>
      </div>
    </section>
  );
}

function ProjectEditor({ project, products, onChanged }: { project?: Project; products: Product[]; onChanged: () => void }) {
  const comps = useAsync(() => (project ? api<{ id: string; name: string }[]>(`/api/v1/projects/${project.id}/components`) : Promise.resolve([])), [project?.id]);
  const envs = useAsync(() => (project ? api<{ id: string; name: string; kind: string }[]>(`/api/v1/projects/${project.id}/environments`) : Promise.resolve([])), [project?.id]);
  const [f, setF] = useState({ name: "", description: "", product_id: "" });
  const [nc, setNc] = useState("");
  const [ne, setNe] = useState({ name: "", kind: "qa" });
  const { run, banner } = useRun();
  useEffect(() => { if (project) setF({ name: project.name, description: project.description, product_id: project.product_id ?? "" }); }, [project]);
  if (!project) return null;
  return (
    <div className="card stack">
      <h3>Edit {project.key}</h3>
      {banner}
      <div className="form-grid">
        <label className="field"><span>Name</span><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
        <label className="field"><span>Product</span>
          <select value={f.product_id} onChange={(e) => setF({ ...f, product_id: e.target.value })}>
            <option value="">—</option>{products.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
        <label className="field full"><span>Description</span><input value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></label>
      </div>
      <div className="row">
        <button className="btn btn-sm btn-primary" onClick={() => run(() => api(`/api/v1/projects/${project.id}`, { method: "PATCH",
          json: { name: f.name, description: f.description, ...(f.product_id ? { product_id: f.product_id } : {}) } }), "Saved.", onChanged)}>Save</button>
        <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/projects/${project.id}`, { method: "PATCH", json: { is_active: !project.is_active } }),
          project.is_active ? "Project deactivated (hidden from new requests)." : "Project reactivated.", onChanged)}>
          {project.is_active ? "Deactivate" : "Reactivate"}</button>
      </div>
      <div className="grid-2">
        <div className="stack">
          <strong className="small">Components</strong>
          <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>{comps.data?.map((c) => <li key={c.id}>{c.name}</li>)}</ul>
          <div className="row"><input aria-label="Component name" value={nc} onChange={(e) => setNc(e.target.value)} placeholder="New component" style={{ flex: 1 }} />
            <button className="btn btn-sm" disabled={!nc.trim()} onClick={() => run(() => api(`/api/v1/projects/${project.id}/components`, { json: { name: nc } }), "Component added.", () => { setNc(""); comps.reload(); })}>Add</button></div>
        </div>
        <div className="stack">
          <strong className="small">Environments</strong>
          <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>{envs.data?.map((e) => (
            <li key={e.id}>{e.name} <span className="muted">({e.kind})</span>{" "}
              <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/environments/${e.id}`, { method: "DELETE" }), "Environment removed.", envs.reload)}>Remove</button></li>))}</ul>
          <div className="row"><input aria-label="Environment name" value={ne.name} onChange={(e) => setNe({ ...ne, name: e.target.value })} placeholder="e.g. uat" style={{ width: 120 }} />
            <select aria-label="Environment kind" value={ne.kind} onChange={(e) => setNe({ ...ne, kind: e.target.value })} style={{ width: "auto" }}>
              {["dev", "qa", "staging", "production"].map((k) => <option key={k}>{k}</option>)}</select>
            <button className="btn btn-sm" disabled={!ne.name.trim()} onClick={() => run(() => api(`/api/v1/projects/${project.id}/environments`, { json: ne }), "Environment added.", () => { setNe({ name: "", kind: "qa" }); envs.reload(); })}>Add</button></div>
        </div>
      </div>
      <ProjectFields projectId={project.id} />
      <ProjectWorkflow projectId={project.id} />
    </div>
  );
}

function SlaSection() {
  const cals = useAsync(() => api<Calendar[]>("/api/v1/sla/calendars"), []);
  const pols = useAsync(() => api<Policy[]>("/api/v1/sla/policies"), []);
  const [cal, setCal] = useState("");
  const hol = useAsync(() => (cal ? api<{ day: string; name: string }[]>(`/api/v1/sla/calendars/${cal}/holidays`) : Promise.resolve([])), [cal]);
  const [nh, setNh] = useState({ day: "", name: "" });
  const [edit, setEdit] = useState<Record<string, { f: number; r: number }>>({});
  const [np, setNp] = useState({ tenant_tier: "standard", priority: "p2", first_response_minutes: 60, resolution_minutes: 480 });
  const { run, banner } = useRun();
  const calName = (id: string | null) => cals.data?.find((c) => c.id === id)?.name ?? "24×7";
  return (
    <section className="card stack" aria-labelledby="sla-h">
      <h2 id="sla-h">Service levels</h2>
      {banner}
      <table className="list small">
        <thead><tr><th>Tier</th><th>Priority</th><th>First response (min)</th><th>Resolution (min)</th><th>Calendar</th><th>Active</th><th /></tr></thead>
        <tbody>{pols.data?.map((p) => {
          const e = edit[p.id] ?? { f: p.first_response_minutes, r: p.resolution_minutes };
          const dirty = e.f !== p.first_response_minutes || e.r !== p.resolution_minutes;
          return (
            <tr key={p.id}>
              <td>{p.tenant_tier}</td><td>{p.priority.toUpperCase()}</td>
              <td><input type="number" min={1} value={e.f} onChange={(x) => setEdit({ ...edit, [p.id]: { ...e, f: Number(x.target.value) } })} style={{ width: 90 }} /></td>
              <td><input type="number" min={1} value={e.r} onChange={(x) => setEdit({ ...edit, [p.id]: { ...e, r: Number(x.target.value) } })} style={{ width: 100 }} /></td>
              <td>{calName(p.calendar_id)}</td><td>{p.is_active ? "✓" : "—"}</td>
              <td>{dirty && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/sla/policies/${p.id}`, { method: "PATCH",
                json: { first_response_minutes: e.f, resolution_minutes: e.r } }), "Policy updated.", pols.reload)}>Save</button>}</td>
            </tr>
          );
        })}</tbody>
      </table>
      <div className="row small">
        <strong>New policy:</strong>
        <select aria-label="Tier" value={np.tenant_tier} onChange={(e) => setNp({ ...np, tenant_tier: e.target.value })} style={{ width: "auto" }}>
          {["basic", "standard", "premium", "enterprise"].map((t) => <option key={t}>{t}</option>)}</select>
        <select aria-label="Priority" value={np.priority} onChange={(e) => setNp({ ...np, priority: e.target.value })} style={{ width: "auto" }}>
          {["p1", "p2", "p3", "p4"].map((t) => <option key={t}>{t}</option>)}</select>
        <input aria-label="First response minutes" type="number" value={np.first_response_minutes} onChange={(e) => setNp({ ...np, first_response_minutes: Number(e.target.value) })} style={{ width: 80 }} />
        <input aria-label="Resolution minutes" type="number" value={np.resolution_minutes} onChange={(e) => setNp({ ...np, resolution_minutes: Number(e.target.value) })} style={{ width: 90 }} />
        <button className="btn btn-sm" onClick={() => run(() => api("/api/v1/sla/policies", { json: { ...np, name: `${humanize(np.tenant_tier)} ${np.priority.toUpperCase()}` } }), "Policy created.", pols.reload)}>Add</button>
      </div>
      <h3>Business calendars & holidays</h3>
      <div className="row">
        <select aria-label="Calendar" value={cal} onChange={(e) => setCal(e.target.value)} style={{ width: "auto" }}>
          <option value="">Select calendar…</option>{cals.data?.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.timezone})</option>)}</select>
      </div>
      {cal && (
        <div className="stack">
          <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
            {hol.data?.map((h) => <li key={h.day}>{h.day} — {h.name}{" "}
              <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/sla/calendars/${cal}/holidays/${h.day}`, { method: "DELETE" }), "Holiday removed.", hol.reload)}>Remove</button></li>)}
            {hol.data?.length === 0 && <li className="muted">No holidays.</li>}
          </ul>
          <div className="row">
            <input aria-label="Holiday date" type="date" value={nh.day} onChange={(e) => setNh({ ...nh, day: e.target.value })} style={{ width: "auto" }} />
            <input aria-label="Holiday name" placeholder="Holiday name" value={nh.name} onChange={(e) => setNh({ ...nh, name: e.target.value })} />
            <button className="btn btn-sm" disabled={!nh.day || !nh.name} onClick={() => run(() => api(`/api/v1/sla/calendars/${cal}/holidays`, { json: nh }), "Holiday added.", () => { setNh({ day: "", name: "" }); hol.reload(); })}>Add holiday</button>
          </div>
        </div>
      )}
    </section>
  );
}
