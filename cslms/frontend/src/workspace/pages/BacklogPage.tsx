import { useEffect, useState, type DragEvent, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { humanize } from "../../shared/utils/format";
import type { StaffTicket } from "../../shared/api/types";
import { ErrorBanner, Spinner, useAsync } from "../../shared/components/ui";
import { LabelChips, NewItemDialog, useStaffNames, type Brief, type Sprint } from "../components/WorkItemWidgets";
import { ImportDialog } from "../components/ImportDialog";

interface Project { id: string; key: string; name: string }
const PROJECT_KEY = "cslms.backlog.project";

function remember(id: string) { try { localStorage.setItem(PROJECT_KEY, id); } catch { /* storage unavailable */ } }
function recalled(): string { try { return localStorage.getItem(PROJECT_KEY) ?? ""; } catch { return ""; } }

export function BacklogPage() {
  const me = useMe();
  const projects = useAsync(() => api<Project[]>("/api/v1/projects"), []);
  const [pid, setPid] = useState(recalled());
  useEffect(() => {
    if (projects.data?.length && !projects.data.some((p) => p.id === pid)) setPid(projects.data[0].id);
  }, [projects.data, pid]);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);
  const [rev, setRev] = useState(0);
  if (projects.loading) return <main className="page"><Spinner /></main>;
  return (
    <main className="page">
      <div className="page-head">
        <h1>Backlog</h1>
        <select aria-label="Project" value={pid} onChange={(e) => { setPid(e.target.value); remember(e.target.value); }} style={{ width: "auto" }}>
          {projects.data?.map((p) => <option key={p.id} value={p.id}>{p.key} — {p.name}</option>)}
        </select>
        <span className="spacer" />
        {(can(me, "dev.manage") || can(me, "project.manage")) && <button className="btn" onClick={() => setImporting(true)}>Import…</button>}
        {(can(me, "ticket.create_internal") || can(me, "ticket.create")) &&
          <button className="btn btn-primary" onClick={() => setCreating(true)}>+ New item</button>}
      </div>
      {pid && <Planner key={`${pid}-${rev}`} projectId={pid} />}
      {creating && <NewItemDialog projectId={pid} onClose={() => setCreating(false)} />}
      {importing && pid && <ImportDialog projectId={pid} onClose={() => { setImporting(false); setRev((r) => r + 1); }} />}
    </main>
  );
}

function Planner({ projectId }: { projectId: string }) {
  const me = useMe();
  const manage = can(me, "dev.manage");
  const update = can(me, "ticket.update");
  const backlog = useAsync(() => api<Brief[]>(`/api/v1/projects/${projectId}/backlog`), [projectId]);
  const sprints = useAsync(() => api<Sprint[]>(`/api/v1/projects/${projectId}/sprints`), [projectId]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [dragKey, setDragKey] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const name = useStaffNames();
  const items = backlog.data ?? [];
  const open = (sprints.data ?? []).filter((s) => s.state !== "completed");
  const active = open.find((s) => s.state === "active");
  const reload = () => { backlog.reload(); sprints.reload(); };

  const run = async (fn: () => Promise<unknown>, ok?: string) => {
    setError(null); setMsg(null);
    try { await fn(); if (ok) setMsg(ok); reload(); } catch (e) { setError(e); reload(); }
  };

  /** Move `key` so it sits at position `to` of the list without it. */
  const moveTo = (key: string, to: number) => {
    const rest = items.filter((i) => i.key !== key);
    const above = rest[to - 1]?.key ?? null;
    const below = rest[to]?.key ?? null;
    if (!above && !below) return;
    run(() => api(`/api/v1/tickets/${key}/rank`, { json: { above, below } }));
  };
  const toSprint = (keys: string[], sprintId: string | null) =>
    run(async () => {
      const r = await api<{ succeeded: number; failed: number; results: { key: string; ok: boolean; error?: string }[] }>(
        "/api/v1/tickets/bulk", { json: { keys, set: sprintId ? { sprint_id: sprintId } : { remove_from_sprint: true } } });
      setSelected(new Set());
      if (r.failed) throw new Error(r.results.filter((x) => !x.ok).map((x) => `${x.key}: ${x.error}`).join("; "));
    }, sprintId ? `Moved ${keys.length} item(s) to the sprint.` : "Returned to the backlog.");

  const onDropRow = (e: DragEvent, index: number) => {
    e.preventDefault();
    const key = e.dataTransfer.getData("text/plain");
    if (!key) return;
    const from = items.findIndex((i) => i.key === key);
    if (from === -1) toSprint([key], null);           // dragged from a sprint back into the backlog
    else moveTo(key, from < index ? index - 1 : index);
    setDragKey(null);
  };

  const points = (xs: { story_points: string | null }[]) => xs.reduce((s, x) => s + Number(x.story_points ?? 0), 0);

  return (
    <div className="stack">
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      <div className="grid-2 backlog-grid">
        <section className="card stack" aria-labelledby="bl-h">
          <div className="row">
            <h2 id="bl-h" style={{ margin: 0 }}>Backlog</h2>
            <span className="small muted">{items.length} items · {points(items)} points</span>
            <span className="spacer" />
            {selected.size > 0 && open.length > 0 && (
              <select aria-label="Move selected to sprint" value="" style={{ width: "auto" }}
                      onChange={(e) => e.target.value && toSprint([...selected], e.target.value)}>
                <option value="">Move {selected.size} to sprint…</option>
                {open.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            )}
          </div>
          <p className="small muted">Highest priority at the top. Drag rows to reorder, or onto a sprint to plan them. Only triaged, open work appears here.</p>
          {backlog.loading && <Spinner />}
          <ol className="backlog" onDragOver={(e) => e.preventDefault()} onDrop={(e) => onDropRow(e, items.length)}>
            {items.map((t, i) => (
              <li key={t.key} draggable={update} className={dragKey === t.key ? "dragging" : ""}
                  onDragStart={(e) => { e.dataTransfer.setData("text/plain", t.key); setDragKey(t.key); }}
                  onDragEnd={() => setDragKey(null)}
                  onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.stopPropagation(); onDropRow(e, i); }}>
                <input type="checkbox" aria-label={`Select ${t.key}`} checked={selected.has(t.key)}
                       onChange={(e) => { const s = new Set(selected); if (e.target.checked) s.add(t.key); else s.delete(t.key); setSelected(s); }} />
                <span className={`type-dot type-${t.type}`} title={humanize(t.type)} aria-hidden="true" />
                <Link className="mono" to={`/tickets/${t.key}`}>{t.key}</Link>
                <span className="grow">{t.title} <LabelChips labels={t.labels} /></span>
                {t.priority && <span className="badge">{t.priority.toUpperCase()}</span>}
                <span className="small muted">{name(t.assignee_id)}</span>
                <span className="small" style={{ minWidth: 34, textAlign: "right" }}>{t.story_points ? `${Number(t.story_points)} pt` : ""}</span>
                {update && <span className="row" style={{ gap: 2 }}>
                  <button className="btn btn-sm" aria-label={`Move ${t.key} up`} disabled={i === 0} onClick={() => moveTo(t.key, i - 1)}>↑</button>
                  <button className="btn btn-sm" aria-label={`Move ${t.key} down`} disabled={i === items.length - 1} onClick={() => moveTo(t.key, i + 1)}>↓</button>
                </span>}
              </li>
            ))}
          </ol>
          {!backlog.loading && items.length === 0 && <p className="muted small">The backlog is empty.</p>}
        </section>

        <aside className="stack">
          {open.map((s) => (
            <SprintCard key={s.id} sprint={s} projectId={projectId} canStart={manage && s.state === "planned" && !active}
                        manage={manage} onDropKey={(k) => toSprint([k], s.id)} onRemove={(k) => toSprint([k], null)}
                        onState={(st) => run(() => api(`/api/v1/sprints/${s.id}/state`, { json: { state: st } }),
                                              st === "active" ? `${s.name} started.` : `${s.name} completed; unfinished work returned to the backlog.`)} />
          ))}
          {manage && sprints.data && <NewSprint projectId={projectId} count={sprints.data.length} onCreated={reload} />}
          {!manage && open.length === 0 && <div className="card small muted">No open sprints.</div>}
        </aside>
      </div>
    </div>
  );
}

function SprintCard({ sprint, projectId, canStart, manage, onDropKey, onRemove, onState }: {
  sprint: Sprint; projectId: string; canStart: boolean; manage: boolean;
  onDropKey: (k: string) => void; onRemove: (k: string) => void; onState: (s: "active" | "completed") => void;
}) {
  const items = useAsync(() => api<{ items: StaffTicket[] }>("/api/v1/tickets/search",
    { json: { project_id: projectId, sprint_id: sprint.id, limit: 100 } }), [sprint.id, sprint.items, sprint.committed_points]);
  const [over, setOver] = useState(false);
  return (
    <section className={`card stack sprint ${over ? "drop-over" : ""}`} aria-label={`Sprint ${sprint.name}`}
             onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
             onDrop={(e) => { e.preventDefault(); setOver(false); const k = e.dataTransfer.getData("text/plain"); if (k) onDropKey(k); }}>
      <div className="row">
        <h3 style={{ margin: 0 }}>{sprint.name}</h3>
        <span className={`badge ${sprint.state === "active" ? "badge-ok" : ""}`}>{sprint.state}</span>
        <span className="spacer" />
        {canStart && <button className="btn btn-sm btn-primary" onClick={() => onState("active")}>Start sprint</button>}
        {manage && sprint.state === "active" && <button className="btn btn-sm" onClick={() => onState("completed")}>Complete sprint</button>}
      </div>
      <span className="small muted">{sprint.starts_on} → {sprint.ends_on} · {sprint.items} items · {Number(sprint.committed_points)} points
        {sprint.state === "active" && ` · ${Number(sprint.done_points)} done`}</span>
      {sprint.goal && <p className="small" style={{ margin: 0 }}>Goal: {sprint.goal}</p>}
      <ul className="sprint-items">
        {items.data?.items.map((t) => (
          <li key={t.key} draggable onDragStart={(e) => e.dataTransfer.setData("text/plain", t.key)}>
            <Link className="mono" to={`/tickets/${t.key}`}>{t.key}</Link> <span className="grow">{t.title}</span>
            <span className="badge">{humanize(t.status)}</span>
            <button className="btn btn-sm" aria-label={`Return ${t.key} to backlog`} onClick={() => onRemove(t.key)}>×</button>
          </li>
        ))}
        {items.data?.items.length === 0 && <li className="muted small">Drag items here to plan them.</li>}
      </ul>
    </section>
  );
}

function NewSprint({ projectId, count, onCreated }: { projectId: string; count: number; onCreated: () => void }) {
  const today = new Date();
  const iso = (d: Date) => d.toISOString().slice(0, 10);
  const [f, setF] = useState({ name: `Sprint ${count + 1}`, goal: "", starts_on: iso(today),
                               ends_on: iso(new Date(today.getTime() + 13 * 864e5)) });
  const [error, setError] = useState<unknown>(null);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try { await api(`/api/v1/projects/${projectId}/sprints`, { json: f }); setF({ ...f, name: `Sprint ${count + 2}`, goal: "" }); onCreated(); }
    catch (err) { setError(err); }
  }
  return (
    <form className="card stack" onSubmit={submit} aria-label="Create sprint">
      <h3 style={{ margin: 0 }}>New sprint</h3>
      <ErrorBanner error={error} />
      <div className="form-grid">
        <label className="field"><span>Name</span><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} required /></label>
        <label className="field"><span>Goal</span><input value={f.goal} onChange={(e) => setF({ ...f, goal: e.target.value })} /></label>
        <label className="field"><span>Starts</span><input type="date" value={f.starts_on} onChange={(e) => setF({ ...f, starts_on: e.target.value })} /></label>
        <label className="field"><span>Ends</span><input type="date" value={f.ends_on} onChange={(e) => setF({ ...f, ends_on: e.target.value })} /></label>
      </div>
      <div><button className="btn btn-sm">Create sprint</button></div>
    </form>
  );
}
