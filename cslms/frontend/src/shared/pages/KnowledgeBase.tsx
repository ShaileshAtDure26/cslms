/** Phase 9.4 — knowledge base, customer side (help center, suggestions, linked articles). */
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/api";
import { dateTime } from "../utils/format";
import { Markdown } from "../components/Markdown";
import { ErrorBanner, Spinner, useAsync } from "../components/ui";

export interface ArticleSummary { id: string; title: string; project_key: string | null; tags: string[]; updated_at: string;
  audience?: string; status?: string; version?: number; views?: number; helpful_yes?: number; helpful_no?: number }
export interface Article extends ArticleSummary { body: string; project_id: string | null; published_at: string | null }

export function HelpCenterPage() {
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const list = useAsync(() => api<ArticleSummary[]>(`/api/v1/kb/articles?q=${encodeURIComponent(query)}`), [query]);
  return (
    <main className="page stack" style={{ maxWidth: 860 }}>
      <h1>Help center</h1>
      <form className="row" role="search" onSubmit={(e) => { e.preventDefault(); setQuery(q.trim()); }}>
        <input aria-label="Search help articles" placeholder="Search for an answer, e.g. reset API key" value={q}
               onChange={(e) => setQ(e.target.value)} style={{ maxWidth: 480 }} />
        <button className="btn">Search</button>
      </form>
      {list.loading && <Spinner />}
      <ErrorBanner error={list.error} />
      <ul className="kb-list">
        {list.data?.map((a) => (
          <li key={a.id}><Link to={`/help/${a.id}`}>{a.title}</Link>
            <span className="small muted"> · {a.project_key ?? "all products"} · updated {dateTime(a.updated_at)}</span></li>
        ))}
      </ul>
      {list.data?.length === 0 && <div className="card empty">No articles found. <Link to="/new">Raise a request</Link> and we'll help.</div>}
    </main>
  );
}

export function ArticlePage({ backTo = "/help", backLabel = "Help center" }: { backTo?: string; backLabel?: string }) {
  const { id = "" } = useParams();
  const a = useAsync(() => api<Article>(`/api/v1/kb/articles/${id}`), [id]);
  const [voted, setVoted] = useState(false);
  if (a.loading) return <main className="page"><Spinner /></main>;
  if (!a.data) return <main className="page"><ErrorBanner error={a.error} /></main>;
  const vote = (helpful: boolean) => api(`/api/v1/kb/articles/${id}/feedback`, { json: { helpful } }).then(() => setVoted(true), () => undefined);
  return (
    <main className="page stack" style={{ maxWidth: 860 }}>
      <p className="small"><Link to={backTo}>← {backLabel}</Link></p>
      <h1>{a.data.title}</h1>
      <p className="small muted" style={{ margin: 0 }}>{a.data.project_key ?? "All products"} · updated {dateTime(a.data.updated_at)}</p>
      <article className="card"><Markdown text={a.data.body} /></article>
      <div className="row small">
        {voted ? <span role="status">Thanks for the feedback.</span> : <>
          <span>Was this helpful?</span>
          <button className="btn btn-sm" onClick={() => vote(true)}>Yes</button>
          <button className="btn btn-sm" onClick={() => vote(false)}>No</button>
          <Link to="/new" className="small">Still need help? Raise a request</Link></>}
      </div>
    </main>
  );
}

/** While a customer types a request title: articles that may already answer it. */
export function KbSuggestions({ title, projectId }: { title: string; projectId: string }) {
  const [items, setItems] = useState<{ id: string; title: string }[]>([]);
  useEffect(() => {
    const q = title.trim();
    if (q.length < 4) { setItems([]); return; }
    const t = setTimeout(() => {
      api<{ id: string; title: string }[]>(`/api/v1/kb/suggest?q=${encodeURIComponent(q)}${projectId ? `&project_id=${projectId}` : ""}`)
        .then(setItems, () => setItems([]));
    }, 350);
    return () => clearTimeout(t);
  }, [title, projectId]);
  if (!items.length) return null;
  return (
    <div className="card stack small kb-suggest" role="region" aria-label="Help articles that may answer this">
      <strong>These articles may answer your question</strong>
      <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {items.map((a) => <li key={a.id}><Link to={`/help/${a.id}`} target="_blank" rel="noopener">{a.title}</Link></li>)}
      </ul>
    </div>
  );
}

export function LinkedArticles({ ticketKey, base = "/help" }: { ticketKey: string; base?: string }) {
  const l = useAsync(() => api<{ id: string; title: string }[]>(`/api/v1/tickets/${ticketKey}/kb-links`), [ticketKey]);
  if (!l.data?.length) return null;
  return (
    <section className="card stack small" aria-label="Related help articles">
      <strong>Related help articles</strong>
      <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {l.data.map((a) => <li key={a.id}><Link to={`${base}/${a.id}`}>{a.title}</Link></li>)}
      </ul>
    </section>
  );
}
