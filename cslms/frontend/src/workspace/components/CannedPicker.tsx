/** Phase 9.2 — canned responses: pick a template in the reply box; managers maintain them. */
import { useState } from "react";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { Dialog, ErrorBanner, useAsync } from "../../shared/components/ui";

export interface Canned { id: string; project_id: string | null; project_key: string | null; title: string; body: string;
  audience: "public" | "internal"; is_active: boolean }

export function CannedPicker({ ticketKey, projectId, onInsert }: {
  ticketKey: string; projectId: string; onInsert: (body: string, audience: "public" | "internal") => void;
}) {
  const me = useMe();
  const list = useAsync(() => api<Canned[]>(`/api/v1/canned-responses?project_id=${projectId}`), [projectId]);
  const [managing, setManaging] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const manager = can(me, "ticket.triage") || can(me, "dev.manage");
  return (
    <div className="row small">
      <select aria-label="Insert template" value="" style={{ width: "auto" }} onChange={(e) => {
        const id = e.target.value;
        if (id) api<{ body: string; audience: "public" | "internal" }>(`/api/v1/canned-responses/${id}/render?ticket=${encodeURIComponent(ticketKey)}`,
          { method: "POST" }).then((r) => onInsert(r.body, r.audience), setError);
      }}>
        <option value="">Insert template…</option>
        {list.data?.map((c) => <option key={c.id} value={c.id}>{c.title}{c.audience === "internal" ? " (internal)" : ""}</option>)}
      </select>
      {manager && <button type="button" className="btn btn-sm" onClick={() => setManaging(true)}>Manage templates</button>}
      <ErrorBanner error={error} />
      {managing && <CannedManager projectId={projectId} onClose={() => { setManaging(false); list.reload(); }} />}
    </div>
  );
}

const EMPTY = { id: "", title: "", body: "", audience: "public" as "public" | "internal", scope: "project", is_active: true };

function CannedManager({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const list = useAsync(() => api<Canned[]>(`/api/v1/canned-responses?project_id=${projectId}&include_inactive=true`), [projectId]);
  const [f, setF] = useState(EMPTY);
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    setError(null);
    const body = { title: f.title, body: f.body, audience: f.audience, is_active: f.is_active,
                   project_id: f.scope === "project" ? projectId : null };
    try {
      if (f.id) await api(`/api/v1/canned-responses/${f.id}`, { method: "PUT", json: body });
      else await api("/api/v1/canned-responses", { json: body });
      setF(EMPTY); list.reload();
    } catch (e) { setError(e); }
  };
  return (
    <Dialog open title="Reply templates" onClose={onClose} footer={<button className="btn" onClick={onClose}>Close</button>}>
      <div className="stack">
        <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem", maxHeight: 180, overflow: "auto" }}>
          {list.data?.map((c) => (
            <li key={c.id}><button type="button" className="btn btn-sm" onClick={() => setF({ id: c.id, title: c.title, body: c.body,
              audience: c.audience, scope: c.project_id ? "project" : "all", is_active: c.is_active })}>{c.title}</button>
              {" "}<span className="muted">{c.project_key ?? "all projects"} · {c.audience}{c.is_active ? "" : " · retired"}</span></li>
          ))}
        </ul>
        <ErrorBanner error={error} />
        <label className="field"><span>Title</span><input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} /></label>
        <label className="field"><span>Text <span className="hint">— placeholders: {"{{customer_name}} {{ticket_key}} {{ticket_title}} {{agent_name}} {{portal_link}}"}</span></span>
          <textarea rows={6} value={f.body} onChange={(e) => setF({ ...f, body: e.target.value })} /></label>
        <div className="row">
          <select aria-label="Audience" value={f.audience} onChange={(e) => setF({ ...f, audience: e.target.value as "public" | "internal" })} style={{ width: "auto" }}>
            <option value="public">Reply to customer</option><option value="internal">Internal note</option></select>
          <select aria-label="Scope" value={f.scope} onChange={(e) => setF({ ...f, scope: e.target.value })} style={{ width: "auto" }}>
            <option value="project">This project</option><option value="all">All projects</option></select>
          <label className="row small"><input type="checkbox" checked={f.is_active} onChange={(e) => setF({ ...f, is_active: e.target.checked })} /> Active</label>
          <span className="spacer" />
          {f.id && <button type="button" className="btn btn-sm" onClick={() => setF(EMPTY)}>New</button>}
          <button type="button" className="btn btn-sm btn-primary" disabled={f.title.trim().length < 2 || !f.body.trim()} onClick={save}>
            {f.id ? "Save changes" : "Add template"}</button>
        </div>
      </div>
    </Dialog>
  );
}
