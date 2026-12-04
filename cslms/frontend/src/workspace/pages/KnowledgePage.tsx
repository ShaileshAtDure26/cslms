/** Phase 9.4 — knowledge base, staff side: authoring, history, and linking articles to items. */
import { useEffect, useState } from "react";
import { Link, Route, Routes, useNavigate, useParams } from "react-router-dom";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { dateTime, humanize } from "../../shared/utils/format";
import { ArticlePage, type Article, type ArticleSummary } from "../../shared/pages/KnowledgeBase";
import { ErrorBanner, Spinner, useAsync } from "../../shared/components/ui";
import { MarkdownField, parseLabels } from "../components/WorkItemWidgets";

export function canEditKb(me: ReturnType<typeof useMe>) {
  return can(me, "ticket.triage") || can(me, "dev.manage") || can(me, "admin.config") || can(me, "requirement.manage");
}

export function KnowledgePage() {
  return (
    <Routes>
      <Route index element={<KbList />} />
      <Route path="new" element={<KbEditor />} />
      <Route path=":id/edit" element={<KbEditor />} />
      <Route path=":id" element={<ArticlePage backTo="/knowledge" backLabel="Knowledge base" />} />
    </Routes>
  );
}

const STATUS_TONE: Record<string, string> = { published: "badge-ok", draft: "badge-info", archived: "" };

function KbList() {
  const me = useMe();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const list = useAsync(() => api<ArticleSummary[]>(`/api/v1/kb/articles?q=${encodeURIComponent(query)}${status ? `&status=${status}` : ""}`),
                        [query, status]);
  return (
    <main className="page stack">
      <div className="page-head"><h1>Knowledge base</h1><span className="spacer" />
        {canEditKb(me) && <Link className="btn btn-primary" to="/knowledge/new">+ New article</Link>}</div>
      <form className="row filters" role="search" onSubmit={(e) => { e.preventDefault(); setQuery(q.trim()); }}>
        <input aria-label="Search articles" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} style={{ maxWidth: 320 }} />
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} style={{ width: "auto" }}>
          <option value="">Any status</option><option value="draft">Draft</option><option value="published">Published</option>
          <option value="archived">Archived</option></select>
        <button className="btn">Search</button>
      </form>
      {list.loading && <Spinner />}
      <div className="table-wrap">
        <table className="list">
          <thead><tr><th>Title</th><th>Status</th><th>Audience</th><th>Product</th><th>Views</th><th>Helpful</th><th>Updated</th><th /></tr></thead>
          <tbody>{list.data?.map((a) => (
            <tr key={a.id}>
              <td><Link to={`/knowledge/${a.id}`}>{a.title}</Link></td>
              <td><span className={`badge ${STATUS_TONE[a.status ?? ""] ?? ""}`}>{a.status}</span></td>
              <td>{a.audience === "internal" ? "Internal" : "Customers"}</td>
              <td>{a.project_key ?? "All"}</td><td>{a.views}</td>
              <td className="small">{(a.helpful_yes ?? 0) + (a.helpful_no ?? 0) ? `${a.helpful_yes} 👍 / ${a.helpful_no} 👎` : "—"}</td>
              <td className="small muted">{dateTime(a.updated_at)}</td>
              <td>{canEditKb(me) && <Link className="btn btn-sm" to={`/knowledge/${a.id}/edit`}>Edit</Link>}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      {list.data?.length === 0 && <div className="card empty">No articles yet.</div>}
    </main>
  );
}

function KbEditor() {
  const { id } = useParams();
  const nav = useNavigate();
  const projects = useAsync(() => api<{ id: string; key: string; name: string }[]>("/api/v1/projects"), []);
  const existing = useAsync(() => (id ? api<Article>(`/api/v1/kb/articles/${id}`) : Promise.resolve(null)), [id]);
  const revs = useAsync(() => (id ? api<{ version: number; title: string; status: string; edited_at: string; edited_by: string }[]>(
    `/api/v1/kb/articles/${id}/revisions`) : Promise.resolve([])), [id]);
  const [f, setF] = useState({ title: "", body: "", audience: "public", status: "draft", project_id: "", tags: "" });
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    const a = existing.data;
    if (a) setF({ title: a.title, body: a.body, audience: a.audience ?? "public", status: a.status ?? "draft",
                  project_id: a.project_id ?? "", tags: a.tags.join(", ") });
  }, [existing.data]);
  const save = async (status: string) => {
    setError(null);
    const body = { title: f.title, body: f.body, audience: f.audience, status, project_id: f.project_id || null, tags: parseLabels(f.tags) };
    try {
      const r = id ? await api<{ id: string }>(`/api/v1/kb/articles/${id}`, { method: "PUT", json: body })
                   : await api<{ id: string }>("/api/v1/kb/articles", { json: body });
      nav(`/knowledge/${r.id}`);
    } catch (e) { setError(e); }
  };
  if (id && existing.loading) return <main className="page"><Spinner /></main>;
  return (
    <main className="page stack" style={{ maxWidth: 900 }}>
      <p className="small"><Link to="/knowledge">← Knowledge base</Link></p>
      <h1>{id ? "Edit article" : "New article"}</h1>
      <ErrorBanner error={error} />
      <div className="form-grid">
        <label className="field full"><span>Title</span><input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} maxLength={200} /></label>
        <label className="field"><span>Visible to</span>
          <select value={f.audience} onChange={(e) => setF({ ...f, audience: e.target.value })}>
            <option value="public">Customers and staff</option><option value="internal">Staff only</option></select></label>
        <label className="field"><span>Product</span>
          <select value={f.project_id} onChange={(e) => setF({ ...f, project_id: e.target.value })}>
            <option value="">All products</option>{projects.data?.map((p) => <option key={p.id} value={p.id}>{p.key} — {p.name}</option>)}</select></label>
        <div className="full"><MarkdownField label="Article" rows={14} value={f.body} onChange={(v) => setF({ ...f, body: v })} /></div>
        <label className="field full"><span>Tags <span className="hint">— comma separated; help search</span></span>
          <input value={f.tags} onChange={(e) => setF({ ...f, tags: e.target.value })} /></label>
      </div>
      <div className="row">
        <button className="btn" disabled={f.title.trim().length < 3} onClick={() => save("draft")}>Save as draft</button>
        <button className="btn btn-primary" disabled={f.title.trim().length < 3} onClick={() => save("published")}>
          {f.status === "published" ? "Update published article" : "Publish"}</button>
        {id && f.status !== "archived" && <button className="btn btn-danger" onClick={() => save("archived")}>Archive</button>}
      </div>
      {!!revs.data?.length && (
        <section className="card stack small" aria-label="Version history">
          <strong>Version history</strong>
          <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>
            {revs.data.map((r) => <li key={r.version}>v{r.version} · {humanize(r.status)} · {r.edited_by} · {dateTime(r.edited_at)}</li>)}
          </ul>
        </section>
      )}
    </main>
  );
}

/** Item page panel: linked articles + search to link more. */
export function KbItemPanel({ ticketKey, projectId }: { ticketKey: string; projectId: string }) {
  const links = useAsync(() => api<{ id: string; title: string; audience: string }[]>(`/api/v1/tickets/${ticketKey}/kb-links`), [ticketKey]);
  const [q, setQ] = useState("");
  const [found, setFound] = useState<ArticleSummary[]>([]);
  const [error, setError] = useState<unknown>(null);
  const search = () => api<ArticleSummary[]>(`/api/v1/kb/articles?q=${encodeURIComponent(q)}&project_id=${projectId}&status=published&limit=6`)
    .then(setFound, setError);
  const link = (id: string) => api(`/api/v1/tickets/${ticketKey}/kb-links`, { json: { article_id: id } })
    .then(() => { setFound([]); setQ(""); links.reload(); }, setError);
  return (
    <section className="card stack" aria-labelledby="kb-h">
      <h2 id="kb-h">Knowledge</h2>
      <ErrorBanner error={error} />
      <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {links.data?.map((a) => (
          <li key={a.id}><Link to={`/knowledge/${a.id}`}>{a.title}</Link>{a.audience === "internal" && <span className="muted"> (internal)</span>}{" "}
            <button className="btn btn-sm" aria-label={`Unlink ${a.title}`} onClick={() =>
              api(`/api/v1/tickets/${ticketKey}/kb-links/${a.id}`, { method: "DELETE" }).then(links.reload, setError)}>×</button></li>
        ))}
        {links.data?.length === 0 && <li className="muted">No linked articles. Customers see linked customer-visible articles.</li>}
      </ul>
      <form className="row" onSubmit={(e) => { e.preventDefault(); if (q.trim()) search(); }}>
        <input aria-label="Find article" placeholder="Find an article to link" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn btn-sm">Find</button>
      </form>
      {found.length > 0 && <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {found.map((a) => <li key={a.id}>{a.title} <button className="btn btn-sm" onClick={() => link(a.id)}>Link</button></li>)}</ul>}
    </section>
  );
}
