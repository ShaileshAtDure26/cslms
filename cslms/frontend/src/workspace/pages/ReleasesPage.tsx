import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { dateTime, humanize } from "../../shared/utils/format";
import type { Project } from "../../shared/api/types";
import { ErrorBanner, Spinner, useAsync } from "../../shared/components/ui";

interface RelRow { id: string; version: string; name: string; status: string; target_date: string | null; items: number }
interface Item { id: string; key: string; title: string; type: string; status: string; organization_name: string; org_kind: string;
  organization_id: string; arch_risk_score: number }
interface Rel { id: string; project_id: string; version: string; name: string; status: string; notes_public: string;
  notes_internal: string; released_at: string | null; approved_at: string | null; items: Item[];
  deployments: { id: string; environment: string; environment_kind: string; git_sha: string; deployed_at: string; manifest_sha256: string }[] }
interface Readiness { ready: boolean; checks: { key: string; label: string; passed: boolean; blockers: string[] }[] }
interface CustNotes { general: string; enhancements: { key: string; summary: string }[]; fixes: { key: string; summary: string }[]; security: string | null }

export function ReleasesPage() {
  const me = useMe();
  const projects = useAsync(() => api<Project[]>("/api/v1/projects"), []);
  const [pid, setPid] = useState("");
  useEffect(() => { if (!pid && projects.data?.length) setPid(projects.data[0].id); }, [projects.data, pid]);
  const list = useAsync(() => (pid ? api<RelRow[]>(`/api/v1/projects/${pid}/releases`) : Promise.resolve([])), [pid]);
  const [sel, setSel] = useState<string | null>(null);
  const [version, setVersion] = useState("");
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { if (!sel && list.data?.length) setSel(list.data[0].id); }, [list.data, sel]);

  async function create() {
    try {
      const r = await api<{ id: string }>(`/api/v1/projects/${pid}/releases`, { json: { version } });
      setVersion(""); list.reload(); setSel(r.id);
    } catch (e) { setError(e); }
  }

  if (projects.loading) return <main className="page"><Spinner /></main>;
  return (
    <main className="page">
      <div className="page-head">
        <h1>Releases</h1><span className="spacer" />
        <select aria-label="Product" value={pid} onChange={(e) => { setPid(e.target.value); setSel(null); }} style={{ width: "auto" }}>
          {projects.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </div>
      <ErrorBanner error={error} />
      <div className="row" style={{ marginBottom: "1rem" }}>
        {list.data?.map((r) => (
          <button key={r.id} className={`chip`} aria-pressed={sel === r.id} onClick={() => setSel(r.id)}>
            {r.version} <span className="muted">· {humanize(r.status)} · {r.items}</span>
          </button>
        ))}
        {can(me, "release.manage") && (
          <span className="row">
            <input aria-label="New version" placeholder="e.g. 3.1.0" value={version} onChange={(e) => setVersion(e.target.value)} style={{ width: 120 }} />
            <button className="btn btn-sm" disabled={!version.trim()} onClick={create}>+ Release</button>
          </span>
        )}
      </div>
      {sel && <ReleaseDetail key={sel} id={sel} onChange={list.reload} />}
    </main>
  );
}

function ReleaseDetail({ id, onChange }: { id: string; onChange: () => void }) {
  const me = useMe();
  const manage = can(me, "release.manage");
  const rel = useAsync(() => api<Rel>(`/api/v1/releases/${id}`), [id]);
  const ready = useAsync(() => api<Readiness>(`/api/v1/releases/${id}/readiness`), [id, rel.data?.items.length, rel.data?.status]);
  const envs = useAsync(() => (rel.data ? api<{ id: string; name: string; kind: string }[]>(`/api/v1/projects/${rel.data.project_id}/environments`) : Promise.resolve([])), [rel.data?.project_id]);
  const builds = useAsync(() => (rel.data ? api<{ id: string; version: string; git_sha: string }[]>(`/api/v1/projects/${rel.data.project_id}/builds`) : Promise.resolve([])), [rel.data?.project_id]);
  const [keys, setKeys] = useState("");
  const [general, setGeneral] = useState<string | null>(null);
  const [previewOrg, setPreviewOrg] = useState("");
  const [preview, setPreview] = useState<CustNotes | null>(null);
  const [dep, setDep] = useState({ env: "", build: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  const r = rel.data;
  useEffect(() => { if (r && general === null) setGeneral(r.notes_public ?? ""); }, [r, general]);
  if (!r) return rel.loading ? <Spinner /> : <ErrorBanner error={rel.error} />;
  const editable = manage && ["planning", "readiness_review"].includes(r.status);
  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setError(null); setMsg(null);
    try { await fn(); if (ok) setMsg(ok); rel.reload(); ready.reload(); onChange(); } catch (e) { setError(e); }
  };
  const customerOrgs = [...new Map(r.items.filter((i) => i.org_kind === "customer").map((i) => [i.organization_id, i.organization_name])).entries()];

  return (
    <div className="stack">
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      <div className="grid-2">
        <section className="card stack" aria-labelledby="scope-h">
          <div className="row"><h2 id="scope-h" style={{ margin: 0 }}>{r.version} {r.name}</h2>
            <span className={`badge ${r.status === "released" ? "badge-ok" : r.status === "approved" ? "badge-info" : ""}`}>{humanize(r.status)}</span>
            {r.released_at && <span className="small muted">released {dateTime(r.released_at)}</span>}</div>
          <table className="list small">
            <thead><tr><th>Item</th><th>Customer</th><th>Type</th><th>Status</th>{editable && <th />}</tr></thead>
            <tbody>{r.items.map((i) => (
              <tr key={i.id}><td><Link className="mono" to={`/tickets/${i.key}`}>{i.key}</Link> {i.title}</td>
                <td>{i.org_kind === "customer" ? i.organization_name : <span className="muted">internal</span>}</td>
                <td>{humanize(i.type)}</td><td>{humanize(i.status)}</td>
                {editable && <td><button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/releases/${id}/items/${i.id}`, { method: "DELETE" }))}>Remove</button></td>}</tr>
            ))}</tbody>
          </table>
          {r.items.length === 0 && <p className="small muted">No scope yet.</p>}
          {editable && (
            <div className="row">
              <input aria-label="Item keys" placeholder="Keys, comma separated" value={keys} onChange={(e) => setKeys(e.target.value)} style={{ flex: 1 }} />
              <button className="btn btn-sm" disabled={!keys.trim()} onClick={() => run(async () => {
                await api(`/api/v1/releases/${id}/items`, { json: { tickets: keys.split(/[\s,]+/).filter(Boolean) } }); setKeys(""); })}>Add to scope</button>
            </div>
          )}
          {can(me, "qa.execute") && r.items.length > 0 && (
            <div><button className="btn btn-sm" onClick={() => run(async () => {
              const x = await api<{ cases: number }>(`/api/v1/releases/${id}/regression-run`, { method: "POST" });
              setMsg(`Regression run created with ${x.cases} cases (see QA).`); })}>Compile regression run</button></div>
          )}
        </section>

        <section className="card stack" aria-labelledby="ready-h">
          <h2 id="ready-h">Readiness {ready.data && (ready.data.ready ? <span className="badge badge-ok">ready</span> : <span className="badge badge-danger">blocked</span>)}</h2>
          {ready.data?.checks.map((c) => (
            <div key={c.key} className="small">
              <span className={c.passed ? "check-pass" : "check-fail"} aria-hidden="true">{c.passed ? "✓" : "✗"}</span>{" "}
              <span className="sr-only">{c.passed ? "Passed:" : "Failed:"}</span>{c.label}
              {!c.passed && <ul style={{ margin: "0.2rem 0 0", paddingLeft: "1.2rem" }}>{c.blockers.map((b) => <li key={b} className="muted">{b}</li>)}</ul>}
            </div>
          ))}
          {manage && (
            <div className="row">
              {r.status === "planning" && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/releases/${id}/status`, { json: { to: "readiness_review" } }))}>Start readiness review</button>}
              {r.status === "readiness_review" && <button className="btn btn-sm btn-primary" disabled={!ready.data?.ready}
                onClick={() => run(() => api(`/api/v1/releases/${id}/status`, { json: { to: "approved" } }), "Release approved; readiness evidence frozen.")}>Approve release</button>}
              {["readiness_review", "approved"].includes(r.status) && <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/releases/${id}/status`, { json: { to: "planning" } }))}>Back to planning</button>}
            </div>
          )}
        </section>
      </div>

      <div className="grid-2">
        <section className="card stack" aria-labelledby="notes-h">
          <h2 id="notes-h">Release notes</h2>
          <label className="field"><span>General notes <span className="hint">— shown to every subscribed customer</span></span>
            <textarea value={general ?? ""} disabled={!manage || r.status === "released"} onChange={(e) => setGeneral(e.target.value)} /></label>
          {manage && r.status !== "released" && (
            <div className="row">
              <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/releases/${id}`, { method: "PATCH", json: { notes_public: general } }), "General notes saved.")}>Save general notes</button>
              <button className="btn btn-sm" onClick={() => run(() => api(`/api/v1/releases/${id}/notes/generate`, { method: "POST" }), "Internal notes regenerated.")}>Generate internal notes</button>
            </div>
          )}
          {customerOrgs.length > 0 && (
            <div className="row small">
              Customer preview:
              <select aria-label="Preview as customer" value={previewOrg} style={{ width: "auto" }} onChange={async (e) => {
                setPreviewOrg(e.target.value);
                setPreview(e.target.value ? await api<CustNotes>(`/api/v1/releases/${id}/notes?audience=customer&org_id=${e.target.value}`) : null);
              }}>
                <option value="">Select customer…</option>
                {customerOrgs.map(([oid, name]) => <option key={oid} value={oid}>{name}</option>)}
              </select>
            </div>
          )}
          {preview && (
            <div className="comment small">
              {preview.general && <p className="prewrap">{preview.general}</p>}
              {preview.enhancements.length > 0 && <><strong>Enhancements</strong><ul>{preview.enhancements.map((x) => <li key={x.key}>{x.key}: {x.summary}</li>)}</ul></>}
              {preview.fixes.length > 0 && <><strong>Fixes</strong><ul>{preview.fixes.map((x) => <li key={x.key}>{x.key}: {x.summary}</li>)}</ul></>}
              {preview.security && <p>{preview.security}</p>}
              <p className="muted">Only this customer's own items are shown to them.</p>
            </div>
          )}
          {r.notes_internal && <details><summary className="small">Internal notes</summary><pre className="small prewrap">{r.notes_internal}</pre></details>}
        </section>

        <section className="card stack" aria-labelledby="dep-h2">
          <h2 id="dep-h2">Deployments</h2>
          {r.deployments.length === 0 && <p className="small muted">Not deployed yet.</p>}
          <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
            {r.deployments.map((d) => (
              <li key={d.id}><strong>{d.environment}</strong> ({d.environment_kind}) · <span className="mono">{d.git_sha.slice(0, 10)}</span> · {dateTime(d.deployed_at)}
                <div className="muted mono">manifest {d.manifest_sha256.slice(0, 16)}…</div></li>
            ))}
          </ul>
          {manage && ["approved", "released", "readiness_review", "planning"].includes(r.status) && (
            <div className="stack">
              <div className="row">
                <select aria-label="Environment" value={dep.env} onChange={(e) => setDep({ ...dep, env: e.target.value })} style={{ width: "auto" }}>
                  <option value="">Environment…</option>
                  {envs.data?.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.kind})</option>)}
                </select>
                <select aria-label="Build" value={dep.build} onChange={(e) => setDep({ ...dep, build: e.target.value })} style={{ width: "auto" }}>
                  <option value="">Build…</option>
                  {builds.data?.map((b) => <option key={b.id} value={b.id}>{b.version} ({b.git_sha.slice(0, 8)})</option>)}
                </select>
                <button className="btn btn-sm btn-primary" disabled={!dep.env || !dep.build} onClick={() => run(async () => {
                  const x = await api<{ production: boolean; released_items: string[] }>(`/api/v1/releases/${id}/deployments`,
                    { json: { environment_id: dep.env, build_id: dep.build } });
                  setMsg(x.production ? `Deployed to production; released ${x.released_items.length} items and notified customers.` : "Deployment recorded.");
                })}>Record deployment</button>
              </div>
              <p className="small muted">Production deployments require an approved release and move every verified item to Released.</p>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
