import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, downloadExport } from "../../shared/api/api";
import { useMe } from "../../shared/auth/auth";
import { humanize } from "../../shared/utils/format";
import type { CustomerTicket, Page } from "../../shared/api/types";
import { ErrorBanner, Spinner, StageBadge, TimeAgo } from "../../shared/components/ui";

export function RequestsPage() {
  const me = useMe();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [stage, setStage] = useState<string | null>(null);
  const [items, setItems] = useState<CustomerTicket[]>([]);
  const [facets, setFacets] = useState<Record<string, number>>({});
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  async function load(next: string | null) {
    setLoading(true);
    setError(null);
    try {
      const page = await api<Page<CustomerTicket>>("/api/v1/tickets/search", {
        json: { q: query || null, stage: stage ? [stage] : null, cursor: next, limit: 25 },
      });
      setItems((prev) => (next ? [...prev, ...page.items] : page.items));
      setCursor(page.next_cursor);
      if (!next && !stage) setFacets(page.facets?.stage ?? {});
    } catch (e) {
      setError(e);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    load(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, stage]);

  const isManager = me.permissions.includes("ticket.read_org");

  return (
    <main className="page">
      <div className="page-head">
        <h1>{isManager ? "Your organization's requests" : "My requests"}</h1>
        <span className="spacer" />
        {me.permissions.includes("report.export") && (
          <button className="btn" onClick={() => downloadExport({ q: query || null, stage: stage ? [stage] : null }, "csv").catch(setError)}>
            Export CSV</button>
        )}
        <Link className="btn btn-primary" to="/new">+ New request</Link>
      </div>
      <form className="row" role="search" onSubmit={(e) => { e.preventDefault(); setQuery(q.trim()); }}>
        <label className="sr-only" htmlFor="q">Search requests</label>
        <input id="q" placeholder="Search by keyword or key (e.g. ACME-12)" value={q} onChange={(e) => setQ(e.target.value)}
               style={{ maxWidth: 420 }} />
        <button className="btn" type="submit">Search</button>
      </form>
      <div className="chips" role="group" aria-label="Filter by stage" style={{ margin: "0.8rem 0" }}>
        <button className="chip" aria-pressed={stage === null} onClick={() => setStage(null)}>All</button>
        {Object.entries(facets).map(([s, n]) => (
          <button key={s} className="chip" aria-pressed={stage === s} onClick={() => setStage(s)}>
            {s} <span className="muted">({n})</span>
          </button>
        ))}
      </div>
      <ErrorBanner error={error} />
      {!loading && items.length === 0 && !error && (
        <div className="card empty">
          <p>No requests found.</p>
          <Link to="/new">Submit your first request</Link>
        </div>
      )}
      {items.length > 0 && (
        <div className="table-wrap">
          <table className="list">
            <thead>
              <tr><th>Key</th><th>Title</th><th>Type</th><th>Stage</th><th>Updated</th></tr>
            </thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.id}>
                  <td className="mono"><Link to={`/tickets/${t.key}`}>{t.key}</Link></td>
                  <td>{t.title}</td>
                  <td>{humanize(t.type)}</td>
                  <td><StageBadge stage={t.stage} /></td>
                  <td className="small muted"><TimeAgo iso={t.updated_at} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="row" style={{ marginTop: "1rem" }}>
        {loading && <Spinner />}
        {!loading && cursor && <button className="btn" onClick={() => load(cursor)}>Load more</button>}
      </div>
    </main>
  );
}
