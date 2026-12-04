import { api } from "../../shared/api/api";
import { dateTime } from "../../shared/utils/format";
import { ErrorBanner, Spinner, useAsync } from "../../shared/components/ui";

interface Notes { product: string; version: string; name: string; released_at: string | null; general: string;
  enhancements: { key: string; summary: string }[]; fixes: { key: string; summary: string }[]; security: string | null }

/** REL-03: product release notes; the server includes only this organization's own items. */
export function ReleaseNotesPage() {
  const n = useAsync(() => api<Notes[]>("/api/v1/portal/release-notes"), []);
  return (
    <main className="page">
      <h1>What's new</h1>
      <ErrorBanner error={n.error} />
      {n.loading && <Spinner />}
      {n.data?.length === 0 && <div className="card empty">No releases yet.</div>}
      {n.data?.map((r) => (
        <article key={`${r.product}-${r.version}`} className="card stack">
          <div className="row"><h2 style={{ margin: 0 }}>{r.product} {r.version}</h2>
            {r.name && <span className="muted">{r.name}</span>}<span className="spacer" />
            <span className="small muted">{dateTime(r.released_at)}</span></div>
          {r.general && <div className="prewrap">{r.general}</div>}
          {r.enhancements.length > 0 && (<><h3>Your enhancements</h3>
            <ul>{r.enhancements.map((e) => <li key={e.key}><span className="mono">{e.key}</span> {e.summary}</li>)}</ul></>)}
          {r.fixes.length > 0 && (<><h3>Your fixes</h3>
            <ul>{r.fixes.map((e) => <li key={e.key}><span className="mono">{e.key}</span> {e.summary}</li>)}</ul></>)}
          {r.security && <p className="small">{r.security}</p>}
        </article>
      ))}
    </main>
  );
}
