import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../shared/api/api";
import { humanize, relativeTime, slaTone } from "../../shared/utils/format";
import type { QueueItem } from "../../shared/api/types";
import { ErrorBanner, Spinner, TimeAgo, useAsync } from "../../shared/components/ui";

export function SlaCell({ due }: { due: string | null }) {
  const tone = slaTone(due);
  if (tone === "none") return <span className="muted small">—</span>;
  const cls = tone === "danger" ? "badge-danger" : tone === "warn" ? "badge-warn" : "badge-ok";
  return (
    <span className={`badge ${cls}`} title={new Date(due!).toLocaleString()}>
      {tone === "danger" ? "Breached " : "Due "}{relativeTime(due!)}
    </span>
  );
}

export function QueuePage() {
  const [unassigned, setUnassigned] = useState(false);
  const [, setNow] = useState(0);
  const q = useAsync(
    () => api<QueueItem[]>(`/api/v1/triage/queue?limit=100${unassigned ? "&unassigned_only=true" : ""}`),
    [unassigned],
  );
  useEffect(() => {
    const t = setInterval(() => setNow((n) => n + 1), 30_000);   // re-render countdowns
    const r = setInterval(q.reload, 120_000);
    return () => { clearInterval(t); clearInterval(r); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <main className="page">
      <div className="page-head">
        <h1>Triage queue</h1>
        <span className="muted small">Ordered by SLA proximity, client tier, severity, age</span>
        <span className="spacer" />
        <label className="row small">
          <input type="checkbox" checked={unassigned} onChange={(e) => setUnassigned(e.target.checked)} />
          Unassigned only
        </label>
        <button className="btn btn-sm" onClick={q.reload}>Refresh</button>
      </div>
      <ErrorBanner error={q.error} />
      {q.loading && !q.data && <Spinner />}
      {q.data?.length === 0 && <div className="card empty">The queue is empty. 🎉</div>}
      {!!q.data?.length && (
        <div className="table-wrap">
          <table className="list">
            <thead>
              <tr>
                <th>SLA</th><th>Key</th><th>Customer</th><th>Title</th><th>Status</th>
                <th>Severity</th><th>Priority</th><th>Age</th>
              </tr>
            </thead>
            <tbody>
              {q.data.map((t) => (
                <tr key={t.id}>
                  <td><SlaCell due={t.sla_due_at} /></td>
                  <td className="mono"><Link to={`/tickets/${t.key}`}>{t.key}</Link></td>
                  <td>{t.organization_name} <span className="badge">{t.tenant_tier}</span></td>
                  <td>{t.title}</td>
                  <td>{humanize(t.status)}</td>
                  <td>{t.severity ? humanize(t.severity) : <span className="muted">unset</span>}</td>
                  <td>
                    {t.priority?.toUpperCase() ?? <span className="muted">unset</span>}
                    {!t.priority && t.suggested_priority && (
                      <span className="small muted" title="Suggested from severity × tier"> (suggest {t.suggested_priority.toUpperCase()})</span>
                    )}
                  </td>
                  <td className="small muted"><TimeAgo iso={t.created_at} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
