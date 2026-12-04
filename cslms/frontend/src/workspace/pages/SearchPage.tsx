import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, downloadExport } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { humanize, statusName } from "../../shared/utils/format";
import type { Page, StaffTicket } from "../../shared/api/types";
import { ErrorBanner, Spinner, TimeAgo, useAsync } from "../../shared/components/ui";
import { LabelChips, StaffPicker, parseLabels, useStaffNames } from "../components/WorkItemWidgets";
import { SlaCell } from "./QueuePage";

interface Filters { q: string; status: string | null; type: string; priority: string; labels: string; mine: boolean; cf: string }
interface Saved { id: string; name: string; query: Record<string, unknown>; is_shared: boolean; mine: boolean; owner: string }
interface BulkResult { succeeded: number; failed: number; results: { key: string; ok: boolean; error?: string }[] }

const EMPTY: Filters = { q: "", status: null, type: "", priority: "", labels: "", mine: false, cf: "" };

/** "po_number=PO-77; regions=EU" -> {po_number: "PO-77", regions: "EU"} (custom fields, Phase 7.1). */
export function parseFieldFilter(s: string): Record<string, string> | null {
  const out: Record<string, string> = {};
  for (const part of s.split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(i + 1).trim()) out[part.slice(0, i).trim().toLowerCase()] = part.slice(i + 1).trim();
  }
  return Object.keys(out).length ? out : null;
}
const TYPES = ["request", "defect", "enhancement", "incident", "epic", "story", "task", "subtask"];
const STATUSES = ["triaged", "in_analysis", "assigned", "in_progress", "blocked", "resolved", "in_verification",
                  "verified", "closed", "rejected"];

function toQuery(f: Filters, me: string) {
  return {
    q: f.q || null, status: f.status ? [f.status] : null, type: f.type ? [f.type] : null,
    priority: f.priority ? [f.priority] : null, labels: f.labels ? parseLabels(f.labels) : null,
    assignee_id: f.mine ? me : null, fields: parseFieldFilter(f.cf),
  };
}
function fromQuery(q: Record<string, unknown>, me: string): Filters {
  const first = (k: string) => (Array.isArray(q[k]) ? String((q[k] as string[])[0] ?? "") : "");
  return { q: String(q.q ?? ""), status: first("status") || null, type: first("type"), priority: first("priority"),
           labels: Array.isArray(q.labels) ? (q.labels as string[]).join(", ") : "", mine: q.assignee_id === me,
           cf: q.fields && typeof q.fields === "object" ? Object.entries(q.fields as Record<string, string>).map(([k, v]) => `${k}=${v}`).join("; ") : "" };
}

export function SearchPage() {
  const me = useMe();
  const name = useStaffNames();
  const [draft, setDraft] = useState<Filters>(EMPTY);
  const [f, setF] = useState<Filters>(EMPTY);
  const [page, setPage] = useState<Page<StaffTicket> | null>(null);
  const [items, setItems] = useState<StaffTicket[]>([]);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [bulkResult, setBulkResult] = useState<BulkResult | null>(null);
  const saved = useAsync(() => api<Saved[]>("/api/v1/saved-searches"), []);

  async function load(cursor: string | null) {
    setLoading(true);
    setError(null);
    try {
      const p = await api<Page<StaffTicket>>("/api/v1/tickets/search", { json: { ...toQuery(f, me.id), cursor, limit: 50 } });
      setItems((prev) => (cursor ? [...prev, ...p.items] : p.items));
      if (!cursor) { setPage(p); setSelected(new Set()); }
      else setPage((old) => ({ ...p, facets: old?.facets }));
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    load(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [f]);

  const apply = (next: Filters) => { setDraft(next); setF(next); };
  const allChecked = items.length > 0 && items.every((t) => selected.has(t.key));
  const toggle = (k: string, on: boolean) => { const s = new Set(selected); if (on) s.add(k); else s.delete(k); setSelected(s); };

  return (
    <main className="page">
      <div className="page-head">
        <h1>Search work items</h1><span className="spacer" />
        <SavedMenu saved={saved.data ?? []} current={toQuery(f, me.id)} onPick={(q) => apply(fromQuery(q, me.id))} onChanged={saved.reload} />
        {can(me, "report.export") && (["csv", "xlsx"] as const).map((fmt) => (
          <button key={fmt} className="btn btn-sm" onClick={() => downloadExport({ q: f.q || null, status: f.status }, fmt).catch(setError)}>
            Export {fmt.toUpperCase()}</button>
        ))}
      </div>
      <form className="row filters" role="search" onSubmit={(e) => { e.preventDefault(); apply({ ...draft, q: draft.q.trim() }); }}>
        <label className="sr-only" htmlFor="sq">Search</label>
        <input id="sq" placeholder="Keywords or key" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} style={{ maxWidth: 300 }} />
        <select aria-label="Type" value={draft.type} onChange={(e) => apply({ ...draft, type: e.target.value })} style={{ width: "auto" }}>
          <option value="">Any type</option>{TYPES.map((t) => <option key={t} value={t}>{humanize(t)}</option>)}</select>
        <select aria-label="Priority" value={draft.priority} onChange={(e) => apply({ ...draft, priority: e.target.value })} style={{ width: "auto" }}>
          <option value="">Any priority</option>{["p1", "p2", "p3", "p4"].map((p) => <option key={p} value={p}>{p.toUpperCase()}</option>)}</select>
        <input aria-label="Labels" placeholder="labels" value={draft.labels} onChange={(e) => setDraft({ ...draft, labels: e.target.value })} style={{ width: 140 }} />
        <input aria-label="Custom field filter" title="Custom fields: key=value; separate several with ;" placeholder="field=value"
               value={draft.cf} onChange={(e) => setDraft({ ...draft, cf: e.target.value })} style={{ width: 160 }} />
        <label className="row small"><input type="checkbox" checked={draft.mine} onChange={(e) => apply({ ...draft, mine: e.target.checked })} /> Assigned to me</label>
        <button className="btn" type="submit">Search</button>
        {JSON.stringify(f) !== JSON.stringify(EMPTY) && <button type="button" className="btn btn-sm" onClick={() => apply(EMPTY)}>Clear</button>}
      </form>
      <div className="chips" role="group" aria-label="Filter by status" style={{ margin: "0.8rem 0" }}>
        <button className="chip" aria-pressed={f.status === null} onClick={() => apply({ ...draft, status: null })}>All</button>
        {Object.entries(page?.facets?.status ?? {}).map(([s, n]) => (
          <button key={s} className="chip" aria-pressed={f.status === s} onClick={() => apply({ ...draft, status: s })}>
            {humanize(s)} <span className="muted">({n})</span>
          </button>
        ))}
      </div>
      <ErrorBanner error={error} />
      {selected.size > 0 && <BulkBar keys={[...selected]} onDone={(r) => { setBulkResult(r); load(null); }} />}
      {bulkResult && <BulkSummary result={bulkResult} onClose={() => setBulkResult(null)} />}
      {!loading && items.length === 0 && <div className="card empty">No matching items.</div>}
      {items.length > 0 && (
        <div className="table-wrap">
          <table className="list">
            <thead><tr>
              <th><input type="checkbox" aria-label="Select all shown" checked={allChecked}
                         onChange={(e) => setSelected(e.target.checked ? new Set(items.map((t) => t.key)) : new Set())} /></th>
              <th>Key</th><th>Title</th><th>Type</th><th>Status</th><th>Priority</th><th>Assignee</th><th>SLA</th><th>Updated</th></tr></thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.id} className={selected.has(t.key) ? "selected" : ""}>
                  <td><input type="checkbox" aria-label={`Select ${t.key}`} checked={selected.has(t.key)} onChange={(e) => toggle(t.key, e.target.checked)} /></td>
                  <td className="mono"><Link to={`/tickets/${t.key}`}>{t.key}</Link></td>
                  <td>{t.title} <LabelChips labels={t.labels ?? []} /></td>
                  <td>{humanize(t.type)}</td>
                  <td>{statusName(t, t.status)}</td>
                  <td>{t.priority?.toUpperCase() ?? "—"}</td>
                  <td className="small">{name(t.assignee_id)}</td>
                  <td><SlaCell due={t.sla_due_at} /></td>
                  <td className="small muted"><TimeAgo iso={t.updated_at} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="row" style={{ marginTop: "1rem" }}>
        {loading && <Spinner />}
        {!loading && page?.next_cursor && <button className="btn" onClick={() => load(page.next_cursor)}>Load more</button>}
      </div>
    </main>
  );
}

function SavedMenu({ saved, current, onPick, onChanged }: {
  saved: Saved[]; current: Record<string, unknown>; onPick: (q: Record<string, unknown>) => void; onChanged: () => void;
}) {
  const [naming, setNaming] = useState(false);
  const [n, setN] = useState("");
  const [shared, setShared] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const clean = Object.fromEntries(Object.entries(current).filter(([, v]) => v !== null));
  return (
    <div className="row">
      <select aria-label="Saved filters" value="" style={{ width: "auto" }} onChange={(e) => {
        const s = saved.find((x) => x.id === e.target.value); if (s) onPick(s.query); }}>
        <option value="">Saved filters…</option>
        {saved.map((s) => <option key={s.id} value={s.id}>{s.name}{s.is_shared ? ` (shared${s.mine ? "" : ` by ${s.owner}`})` : ""}</option>)}
      </select>
      {naming ? (
        <form className="row" onSubmit={(e) => { e.preventDefault();
          api("/api/v1/saved-searches", { json: { name: n.trim(), query: clean, is_shared: shared } })
            .then(() => { setNaming(false); setN(""); onChanged(); }, setError); }}>
          <input aria-label="Filter name" placeholder="Name" value={n} onChange={(e) => setN(e.target.value)} style={{ width: 140 }} autoFocus />
          <label className="row small"><input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} /> Share with team</label>
          <button className="btn btn-sm" disabled={!n.trim()}>Save</button>
          <button type="button" className="btn btn-sm" onClick={() => setNaming(false)}>Cancel</button>
        </form>
      ) : <button className="btn btn-sm" onClick={() => setNaming(true)}>Save filter</button>}
      <ErrorBanner error={error} />
    </div>
  );
}

function BulkSummary({ result, onClose }: { result: BulkResult; onClose: () => void }) {
  return (
    <div className={`alert ${result.failed ? "alert-warn" : "alert-info"} small`} role="status">
      <div className="row"><span>{result.succeeded} updated{result.failed ? `, ${result.failed} not changed:` : "."}</span>
        <span className="spacer" /><button className="btn btn-sm" onClick={onClose} aria-label="Dismiss">×</button></div>
      {result.failed > 0 && <ul style={{ margin: "0.3rem 0 0", paddingLeft: "1.1rem" }}>
        {result.results.filter((r) => !r.ok).map((r) => <li key={r.key}><span className="mono">{r.key}</span>: {r.error}</li>)}</ul>}
    </div>
  );
}

function BulkBar({ keys, onDone }: { keys: string[]; onDone: (r: BulkResult) => void }) {
  const me = useMe();
  const [action, setAction] = useState("assign");
  const [assignee, setAssignee] = useState<string | null>(null);
  const [priority, setPriority] = useState("p3");
  const [label, setLabel] = useState("");
  const [status, setStatus] = useState("assigned");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function run() {
    setBusy(true); setError(null);
    const body = action === "transition"
      ? { keys, transition: { to_status: status, reason: reason || null } }
      : { keys, set: action === "assign" ? (assignee ? { assignee_id: assignee } : { clear_assignee: true })
                   : action === "priority" ? { priority }
                   : action === "label-add" ? { labels_add: parseLabels(label) } : { labels_remove: parseLabels(label) } };
    try { onDone(await api<BulkResult>("/api/v1/tickets/bulk", { json: body })); }
    catch (e) { setError(e); } finally { setBusy(false); }
  }
  return (
    <section className="card stack bulk-bar" aria-label="Bulk actions">
      <div className="row">
        <strong>{keys.length} selected</strong>
        <select aria-label="Bulk action" value={action} onChange={(e) => setAction(e.target.value)} style={{ width: "auto" }}>
          {can(me, "ticket.assign") && <option value="assign">Assign to…</option>}
          <option value="priority">Set priority</option>
          <option value="label-add">Add label</option>
          <option value="label-remove">Remove label</option>
          <option value="transition">Change status</option>
        </select>
        {action === "assign" && <div style={{ minWidth: 240 }}><StaffPicker label="Assignee" value={assignee} onChange={(id) => setAssignee(id)} /></div>}
        {action === "priority" && <select aria-label="Priority" value={priority} onChange={(e) => setPriority(e.target.value)} style={{ width: "auto" }}>
          {["p1", "p2", "p3", "p4"].map((p) => <option key={p} value={p}>{p.toUpperCase()}</option>)}</select>}
        {action.startsWith("label") && <input aria-label="Label" placeholder="label" value={label} onChange={(e) => setLabel(e.target.value)} style={{ width: 140 }} />}
        {action === "transition" && <>
          <select aria-label="New status" value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: "auto" }}>
            {STATUSES.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}</select>
          <input aria-label="Reason" placeholder="Reason (if required)" value={reason} onChange={(e) => setReason(e.target.value)} />
        </>}
        <button className="btn btn-primary btn-sm" disabled={busy || (action.startsWith("label") && !label.trim())} onClick={run}>
          {busy ? "Applying…" : "Apply"}</button>
      </div>
      <p className="small muted">Each item is checked separately against your permissions and the workflow rules, and audited on its own.</p>
      <ErrorBanner error={error} />
    </section>
  );
}
