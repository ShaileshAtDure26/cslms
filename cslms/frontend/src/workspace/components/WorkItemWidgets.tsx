/** Phase 6 engineering building blocks used by the item page, backlog and search. */
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { CreateFields } from "../../shared/components/CustomFields";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { humanize } from "../../shared/utils/format";
import { Markdown } from "../../shared/components/Markdown";
import type { StaffTicket } from "../../shared/api/types";
import { Dialog, ErrorBanner, useAsync } from "../../shared/components/ui";

export interface Brief {
  id: string; key: string; type: string; title: string; status: string; priority: string | null;
  assignee_id: string | null; story_points: string | null; labels: string[]; sprint_id: string | null;
  organization_id: string; parent_id: string | null; backlog_rank: number | null;
}
export interface StaffPerson { id: string; display_name: string; email: string }
interface Project { id: string; key: string; name: string }
interface Org { id: string; name: string; kind: string }
export interface Sprint { id: string; name: string; goal: string; starts_on: string; ends_on: string;
  state: "planned" | "active" | "completed"; committed_points: string; done_points: string; items: number }

const INTERNAL_TYPES = ["epic", "story", "task", "subtask"] as const;
const CUSTOMER_TYPES = ["request", "defect", "enhancement", "incident"] as const;
const PARENT_OF: Record<string, string[]> = { story: ["epic"], task: ["story", "epic"], subtask: ["task"] };
export const CHILD_TYPES: Record<string, string> = { epic: "story", story: "task", task: "subtask" };

/** Cache of staff names so lists can show assignees without one request per row. */
const people = new Map<string, string>();
export function useStaffNames(): (id: string | null) => string {
  const [, bump] = useState(0);
  useEffect(() => {
    if (people.size) return;
    api<StaffPerson[]>("/api/v1/staff-directory?limit=50").then((rows) => {
      rows.forEach((p) => people.set(p.id, p.display_name));
      bump((n) => n + 1);
    }, () => undefined);
  }, []);
  return (id) => (id ? people.get(id) ?? "…" : "Unassigned");
}

/** Type-ahead over active staff. */
export function StaffPicker({ value, onChange, label = "Assignee" }: {
  value: string | null; onChange: (id: string | null, name?: string) => void; label?: string;
}) {
  const name = useStaffNames();
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const list = useAsync(() => (open ? api<StaffPerson[]>(`/api/v1/staff-directory?q=${encodeURIComponent(q)}`) : Promise.resolve([])), [q, open]);
  return (
    <div className="picker">
      <label className="field"><span>{label}</span>
        <input value={open ? q : value ? name(value) : ""} placeholder="Unassigned — type to search"
               onFocus={() => { setOpen(true); setQ(""); }} onBlur={() => setTimeout(() => setOpen(false), 150)}
               onChange={(e) => setQ(e.target.value)} role="combobox" aria-expanded={open} aria-autocomplete="list" />
      </label>
      {open && (
        <ul className="picker-list" role="listbox">
          {value && <li><button type="button" onMouseDown={() => onChange(null)}>Unassign</button></li>}
          {list.data?.map((p) => (
            <li key={p.id}><button type="button" onMouseDown={() => { people.set(p.id, p.display_name); onChange(p.id, p.display_name); }}>
              {p.display_name} <span className="muted small">{p.email}</span></button></li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** Textarea with @mention suggestions; reports the ids of people still mentioned in the text. */
export function MentionTextarea({ value, onChange, onMentions, placeholder, label }: {
  value: string; onChange: (v: string) => void; onMentions: (ids: string[]) => void; placeholder?: string; label: string;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const [query, setQuery] = useState<string | null>(null);
  const [picked, setPicked] = useState<StaffPerson[]>([]);
  const [hi, setHi] = useState(0);
  const sugg = useAsync(() => (query !== null ? api<StaffPerson[]>(`/api/v1/staff-directory?limit=6&q=${encodeURIComponent(query)}`)
                                              : Promise.resolve([])), [query]);
  useEffect(() => { onMentions(picked.filter((p) => value.includes(`@${p.display_name}`)).map((p) => p.id)); },
            [value, picked]); // eslint-disable-line react-hooks/exhaustive-deps

  function update(v: string) {
    onChange(v);
    const pos = ref.current?.selectionStart ?? v.length;
    const m = /(?:^|\s)@([\w.'-]{0,30})$/.exec(v.slice(0, pos));
    setQuery(m ? m[1] : null);
    setHi(0);
  }
  function choose(p: StaffPerson) {
    const el = ref.current;
    const pos = el?.selectionStart ?? value.length;
    const start = value.slice(0, pos).lastIndexOf("@");
    const next = `${value.slice(0, start)}@${p.display_name} ${value.slice(pos)}`;
    onChange(next);
    setPicked((xs) => (xs.some((x) => x.id === p.id) ? xs : [...xs, p]));
    setQuery(null);
    setTimeout(() => el?.focus(), 0);
  }
  function keys(e: KeyboardEvent) {
    const n = sugg.data?.length ?? 0;
    if (query === null || !n) return;
    if (e.key === "ArrowDown") { e.preventDefault(); setHi((hi + 1) % n); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setHi((hi - 1 + n) % n); }
    else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); choose(sugg.data![hi]); }
    else if (e.key === "Escape") setQuery(null);
  }
  return (
    <div className="picker">
      <label className="field"><span className="sr-only">{label}</span>
        <textarea ref={ref} value={value} onChange={(e) => update(e.target.value)} onKeyDown={keys} maxLength={50000}
                  placeholder={placeholder} aria-autocomplete="list" aria-expanded={query !== null && !!sugg.data?.length} />
      </label>
      {query !== null && !!sugg.data?.length && (
        <ul className="picker-list" role="listbox" aria-label="Mention a colleague">
          {sugg.data.map((p, i) => (
            <li key={p.id}><button type="button" aria-selected={i === hi} className={i === hi ? "active" : ""}
                                   onMouseDown={(e) => { e.preventDefault(); choose(p); }}>
              @{p.display_name} <span className="muted small">{p.email}</span></button></li>
          ))}
        </ul>
      )}
      <p className="small muted">Formatting: **bold**, *italic*, `code`, lists with "- ", links. Type @ to mention a colleague.</p>
    </div>
  );
}

/** Edit-or-preview wrapper for longer Markdown fields. */
export function MarkdownField({ value, onChange, label, rows = 6 }: { value: string; onChange: (v: string) => void; label: string; rows?: number }) {
  const [preview, setPreview] = useState(false);
  return (
    <div className="field">
      <div className="row"><span>{label}</span><span className="spacer" />
        <button type="button" className="btn btn-sm" aria-pressed={preview} onClick={() => setPreview(!preview)}>{preview ? "Edit" : "Preview"}</button></div>
      {preview ? <div className="card md-preview"><Markdown text={value || "_Nothing to preview._"} linkKeys /></div>
               : <textarea rows={rows} value={value} onChange={(e) => onChange(e.target.value)} maxLength={50000} aria-label={label} />}
    </div>
  );
}

export function parseLabels(s: string): string[] {
  return [...new Set(s.split(/[,\s]+/).map((x) => x.trim().toLowerCase()).filter(Boolean))];
}

/** Create a work item: internal engineering work or an item on behalf of a customer. */
export function NewItemDialog({ onClose, parent, projectId }: { onClose: () => void; parent?: StaffTicket | Brief; projectId?: string }) {
  const me = useMe();
  const nav = useNavigate();
  const projects = useAsync(() => api<Project[]>("/api/v1/projects"), []);
  const orgs = useAsync(() => api<Org[]>("/api/v1/organizations?limit=100"), []);
  const [f, setF] = useState({
    project_id: projectId ?? (parent && "project_id" in parent ? parent.project_id : ""),
    org: parent ? "" : "", type: parent ? CHILD_TYPES[parent.type] ?? "task" : "story",
    title: "", description: "", story_points: "", priority: "", labels: "",
  });
  const [assignee, setAssignee] = useState<string | null>(null);
  const [cf, setCf] = useState<Record<string, unknown>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const forCustomer = !!f.org;
  const types = forCustomer ? CUSTOMER_TYPES : INTERNAL_TYPES;
  const pid = f.project_id || projects.data?.[0]?.id || "";
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    try {
      const body: Record<string, unknown> = { project_id: pid, type: f.type, title: f.title.trim(), description: f.description };
      if (forCustomer) body.organization_id = f.org;
      if (parent && !forCustomer) body.parent_id = parent.id;
      if (f.story_points) body.story_points = Number(f.story_points);
      if (f.priority) body.priority = f.priority;
      if (f.labels.trim()) body.labels = parseLabels(f.labels);
      if (assignee) body.assignee_id = assignee;
      if (Object.keys(cf).length) body.custom_fields = cf;
      const t = await api<StaffTicket>("/api/v1/tickets", { json: body });
      onClose();
      nav(`/tickets/${t.key}`);
    } catch (err) { setError(err); setBusy(false); }
  }
  const canInternal = can(me, "ticket.create_internal");
  return (
    <Dialog open title={parent ? `New ${humanize(f.type)} under ${parent.key}` : "New work item"} onClose={onClose}
            footer={<><button type="button" className="btn" onClick={onClose}>Cancel</button>
              <button type="submit" form="new-item" className="btn btn-primary" disabled={busy || !f.title.trim() || !pid}>{busy ? "Creating…" : "Create"}</button></>}>
      <form id="new-item" className="stack" onSubmit={submit}>
        <ErrorBanner error={error} />
        <div className="form-grid">
          <label className="field"><span>Project</span>
            <select value={pid} onChange={set("project_id")} disabled={!!parent}>
              {projects.data?.map((p) => <option key={p.id} value={p.id}>{p.key} — {p.name}</option>)}</select></label>
          {!parent && (
            <label className="field"><span>For</span>
              <select value={f.org} onChange={(e) => setF({ ...f, org: e.target.value, type: e.target.value ? "defect" : canInternal ? "story" : "task" })}>
                <option value="">Internal engineering work</option>
                {orgs.data?.filter((o) => o.kind === "customer").map((o) => <option key={o.id} value={o.id}>Customer: {o.name}</option>)}
              </select></label>
          )}
          <label className="field"><span>Type</span>
            <select value={f.type} onChange={set("type")}>
              {types.filter((t) => !parent || (PARENT_OF[t] ?? []).includes(parent.type)).map((t) => <option key={t} value={t}>{humanize(t)}</option>)}
            </select></label>
          <label className="field"><span>Priority <span className="hint">(optional)</span></span>
            <select value={f.priority} onChange={set("priority")}>
              <option value="">Not set</option>{["p1", "p2", "p3", "p4"].map((p) => <option key={p} value={p}>{p.toUpperCase()}</option>)}</select></label>
          <label className="field full"><span>Title</span><input value={f.title} onChange={set("title")} required maxLength={255} autoFocus /></label>
          <div className="full"><MarkdownField label="Description" value={f.description} onChange={(v) => setF({ ...f, description: v })} /></div>
          <StaffPicker value={assignee} onChange={(id) => setAssignee(id)} />
          <label className="field"><span>Story points</span><input type="number" min={0} step={0.5} value={f.story_points} onChange={set("story_points")} /></label>
          <label className="field full"><span>Labels <span className="hint">— comma separated, e.g. backend, security</span></span>
            <input value={f.labels} onChange={set("labels")} /></label>
          <CreateFields projectId={pid} itemType={f.type} values={cf} onChange={setCf} staffOrgId={me.organization_id} />
        </div>
        {forCustomer && <p className="small muted">The item is created in the customer's organization and starts in <strong>New</strong> for triage; the customer sees it in their portal.</p>}
      </form>
    </Dialog>
  );
}

export function WatchButton({ ticketKey }: { ticketKey: string }) {
  const w = useAsync(() => api<{ watching: boolean; watchers: { id: string; display_name: string }[] }>(`/api/v1/tickets/${ticketKey}/watchers`), [ticketKey]);
  const watching = !!w.data?.watching;
  const n = w.data?.watchers.length ?? 0;
  return (
    <button className="btn btn-sm" aria-pressed={watching} disabled={!w.data}
            title={w.data?.watchers.map((x) => x.display_name).join(", ") || "No watchers"}
            onClick={() => api(`/api/v1/tickets/${ticketKey}/watch`, { method: watching ? "DELETE" : "PUT" }).then(w.reload, () => undefined)}>
      {watching ? "★ Watching" : "☆ Watch"} <span className="muted">· {n}</span>
    </button>
  );
}

export function LabelChips({ labels, onRemove }: { labels: string[]; onRemove?: (l: string) => void }) {
  return (
    <span className="chips">
      {labels.map((l) => (
        <span key={l} className="label-chip">{l}{onRemove && <button type="button" aria-label={`Remove label ${l}`} onClick={() => onRemove(l)}>×</button>}</span>
      ))}
    </span>
  );
}

/** Labels, assignee, story points and sprint, saved with the optimistic-lock version. */
export function PlanningPanel({ ticket, onChanged }: { ticket: StaffTicket; onChanged: () => void }) {
  const me = useMe();
  const sprints = useAsync(() => api<Sprint[]>(`/api/v1/projects/${ticket.project_id}/sprints`), [ticket.project_id]);
  const [add, setAdd] = useState("");
  const [error, setError] = useState<unknown>(null);
  const patch = async (json: Record<string, unknown>) => {
    setError(null);
    try { await api(`/api/v1/tickets/${ticket.key}`, { method: "PATCH", json: { version: ticket.version, ...json } }); onChanged(); }
    catch (e) { setError(e); }
  };
  const labels = ticket.labels ?? [];
  const canAssign = can(me, "ticket.assign");
  return (
    <section className="card stack" aria-labelledby="plan-h">
      <h2 id="plan-h">Planning</h2>
      <ErrorBanner error={error} />
      {canAssign ? <StaffPicker value={ticket.assignee_id} onChange={(id) => patch({ assignee_id: id })} />
                 : <p className="small">Assignee: <AssigneeName id={ticket.assignee_id} /></p>}
      <div className="form-grid">
        <label className="field"><span>Story points</span>
          <input type="number" min={0} step={0.5} defaultValue={ticket.story_points ? Number(ticket.story_points) : ""}
                 onBlur={(e) => { const v = e.target.value === "" ? null : Number(e.target.value);
                                  if (v !== (ticket.story_points ? Number(ticket.story_points) : null)) patch({ story_points: v }); }} /></label>
        <label className="field"><span>Sprint</span>
          <select value={ticket.sprint_id ?? ""} onChange={(e) => patch({ sprint_id: e.target.value || null })}>
            <option value="">Backlog</option>
            {sprints.data?.filter((s) => s.state !== "completed" || s.id === ticket.sprint_id).map((s) => (
              <option key={s.id} value={s.id}>{s.name}{s.state === "active" ? " (active)" : ""}</option>))}
          </select></label>
      </div>
      <div className="stack">
        <span className="small"><strong>Labels</strong></span>
        <LabelChips labels={labels} onRemove={(l) => patch({ labels: labels.filter((x) => x !== l) })} />
        <form className="row" onSubmit={(e) => { e.preventDefault(); if (add.trim()) patch({ labels: [...labels, ...parseLabels(add)] }).then(() => setAdd("")); }}>
          <input aria-label="Add label" placeholder="add label" value={add} onChange={(e) => setAdd(e.target.value)} style={{ maxWidth: 180 }} />
          <button className="btn btn-sm" disabled={!add.trim()}>Add</button>
        </form>
      </div>
    </section>
  );
}

function AssigneeName({ id }: { id: string | null }) {
  const name = useStaffNames();
  return <>{name(id)}</>;
}

export function ParentLink({ parentId }: { parentId: string | null }) {
  const p = useAsync(() => (parentId ? api<StaffTicket>(`/api/v1/tickets/${parentId}`) : Promise.resolve(null)), [parentId]);
  if (!parentId || !p.data) return null;
  return <p className="small">Part of {humanize(p.data.type)} <Link className="mono" to={`/tickets/${p.data.key}`}>{p.data.key}</Link> {p.data.title}</p>;
}

export function ChildrenPanel({ ticket }: { ticket: StaffTicket }) {
  const kids = useAsync(() => api<Brief[]>(`/api/v1/tickets/${ticket.key}/children`), [ticket.key]);
  const prog = useAsync(() => api<{ items: number; done_items: number; points: string; done_points: string; percent: number }>(
    `/api/v1/tickets/${ticket.key}/progress`), [ticket.key]);
  const [adding, setAdding] = useState(false);
  const name = useStaffNames();
  const child = CHILD_TYPES[ticket.type];
  if (!child && !kids.data?.length) return null;
  const pct = prog.data?.percent ?? 0;
  return (
    <section className="card stack" aria-labelledby="kids-h">
      <div className="row"><h2 id="kids-h" style={{ margin: 0 }}>Child items</h2><span className="spacer" />
        {child && <button className="btn btn-sm" onClick={() => setAdding(true)}>+ Add {humanize(child)}</button>}</div>
      {prog.data && prog.data.items > 0 && (
        <div className="stack" style={{ gap: 4 }}>
          <div className="progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="Completion">
            <span style={{ width: `${pct}%` }} /></div>
          <span className="small muted">{pct}% done · {prog.data.done_items} of {prog.data.items} items
            {Number(prog.data.points) > 0 && ` · ${Number(prog.data.done_points)} of ${Number(prog.data.points)} points`} (all levels)</span>
        </div>
      )}
      <table className="list small">
        <tbody>{kids.data?.map((k) => (
          <tr key={k.id}><td className="mono"><Link to={`/tickets/${k.key}`}>{k.key}</Link></td><td>{k.title}</td>
            <td><span className="badge">{humanize(k.status)}</span></td><td className="muted">{name(k.assignee_id)}</td>
            <td>{k.story_points ? `${Number(k.story_points)} pt` : ""}</td></tr>
        ))}</tbody>
      </table>
      {kids.data?.length === 0 && <p className="small muted">No child items yet.</p>}
      {adding && <NewItemDialog parent={ticket} onClose={() => { setAdding(false); kids.reload(); prog.reload(); }} />}
    </section>
  );
}

interface WorkLog { id: string; user_id: string; user_name: string; work_date: string; minutes: number; note: string }
export const hhmm = (m: number) => `${Math.floor(m / 60)}h${m % 60 ? ` ${m % 60}m` : ""}`;

/** "1h 30m", "1.5h", "90m" or "90" (minutes) → minutes. */
export function parseDuration(s: string): number | null {
  const t = s.trim().toLowerCase();
  if (/^\d+$/.test(t)) return Number(t);
  const m = /^(?:(\d+(?:\.\d+)?)\s*h)?\s*(?:(\d+)\s*m)?$/.exec(t);
  if (!m || (!m[1] && !m[2])) return null;
  return Math.round(Number(m[1] ?? 0) * 60 + Number(m[2] ?? 0));
}

export function TimePanel({ ticketKey }: { ticketKey: string }) {
  const me = useMe();
  const logs = useAsync(() => api<{ total_minutes: number; entries: WorkLog[] }>(`/api/v1/tickets/${ticketKey}/worklogs`), [ticketKey]);
  const [f, setF] = useState({ spent: "", date: new Date().toISOString().slice(0, 10), note: "" });
  const [error, setError] = useState<unknown>(null);
  const minutes = parseDuration(f.spent);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      await api(`/api/v1/tickets/${ticketKey}/worklogs`, { json: { work_date: f.date, minutes, note: f.note } });
      setF({ ...f, spent: "", note: "" });
      logs.reload();
    } catch (err) { setError(err); }
  }
  return (
    <section className="card stack" aria-labelledby="time-h">
      <div className="row"><h2 id="time-h" style={{ margin: 0 }}>Time</h2><span className="spacer" />
        <strong>{hhmm(logs.data?.total_minutes ?? 0)}</strong></div>
      <ErrorBanner error={error} />
      {can(me, "ticket.update") && (
        <form className="stack" onSubmit={submit}>
          <div className="row">
            <input aria-label="Time spent" placeholder="e.g. 1h 30m" value={f.spent} onChange={(e) => setF({ ...f, spent: e.target.value })} style={{ width: 110 }} />
            <input aria-label="Date" type="date" value={f.date} max={new Date().toISOString().slice(0, 10)} onChange={(e) => setF({ ...f, date: e.target.value })} style={{ width: "auto" }} />
            <button className="btn btn-sm" disabled={!minutes}>Log</button>
          </div>
          <input aria-label="What did you do?" placeholder="What did you do? (optional)" value={f.note} maxLength={2000} onChange={(e) => setF({ ...f, note: e.target.value })} />
        </form>
      )}
      <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {logs.data?.entries.slice(0, 8).map((w) => (
          <li key={w.id}>{w.work_date} · <strong>{hhmm(w.minutes)}</strong> · {w.user_name}{w.note && <span className="muted"> — {w.note}</span>}
            {w.user_id === me.id && <> <button className="btn btn-sm" aria-label="Delete entry" onClick={() => api(`/api/v1/worklogs/${w.id}`, { method: "DELETE" }).then(logs.reload, setError)}>×</button></>}</li>
        ))}
      </ul>
    </section>
  );
}
