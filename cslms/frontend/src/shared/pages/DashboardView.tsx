import { useState } from "react";
import { api } from "../api/api";
import { humanize } from "../utils/format";
import { Bars, TrendChart } from "../components/TrendChart";
import { ErrorBanner, Spinner, useAsync } from "../components/ui";

interface Dash {
  days: number; items_in_scope: number; mttr_hours: number | null; created: number; resolved: number; reopened: number;
  csat?: { responses: number; average: number | null; satisfied_pct: number | null };
  sla: Record<string, { met: number; breached: number; breach_rate: number }>;
  weekly: { week: string; week_start: string; created: number; resolved: number }[];
  open_by_stage?: Record<string, number>; open_by_status?: Record<string, number>;
  open_by_priority?: Record<string, number>; workload?: { assignee: string; open_items: number; points: string }[];
}

function Kpi({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <div className="card kpi">
      <div className="label">{label}</div>
      <div className="stat">{value}</div>
      {hint && <div className="small muted">{hint}</div>}
    </div>
  );
}

export function DashboardView({ customer = false }: { customer?: boolean }) {
  const [days, setDays] = useState(30);
  const d = useAsync(() => api<Dash>(`/api/v1/reports/dashboard?days=${days}`), [days]);
  const x = d.data;
  const rate = (k: string) => (x?.sla[k] ? `${x.sla[k].breach_rate}%` : "—");
  const fmtWeek = (iso: string) => new Date(iso + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });

  return (
    <main className="page">
      <div className="page-head">
        <h1>{customer ? "Service overview" : "Operations dashboard"}</h1>
        <span className="spacer" />
        <label className="row small">Period
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} style={{ width: "auto" }}>
            {[7, 30, 90, 365].map((n) => <option key={n} value={n}>Last {n} days</option>)}
          </select>
        </label>
      </div>
      <ErrorBanner error={d.error} />
      {d.loading && !x && <Spinner />}
      {x && (
        <>
          <div className="kpis">
            <Kpi label="Mean time to resolve" hint="resolved in period"
                 value={x.mttr_hours === null ? "—" : x.mttr_hours < 1 ? `${Math.max(1, Math.round(x.mttr_hours * 60))} min`
                   : x.mttr_hours < 48 ? `${x.mttr_hours.toFixed(1)} h` : `${(x.mttr_hours / 24).toFixed(1)} d`} />
            <Kpi label="Created" value={x.created} />
            <Kpi label="Resolved" value={x.resolved} />
            <Kpi label="Reopened" value={x.reopened} />
            <Kpi label="Customer satisfaction" value={x.csat?.satisfied_pct == null ? "—" : `${x.csat.satisfied_pct}%`}
                 hint={x.csat?.responses ? `rated 4–5 · avg ${x.csat.average} of 5 · ${x.csat.responses} ratings` : "no ratings yet"} />
            <Kpi label="First-response SLA breached" value={rate("first_response")}
                 hint={x.sla.first_response ? `${x.sla.first_response.breached} of ${x.sla.first_response.met + x.sla.first_response.breached}` : undefined} />
            <Kpi label="Resolution SLA breached" value={rate("resolution")}
                 hint={x.sla.resolution ? `${x.sla.resolution.breached} of ${x.sla.resolution.met + x.sla.resolution.breached}` : undefined} />
          </div>
          <div className="grid-2">
            <section className="card">
              <TrendChart title="Created vs resolved per week" labels={x.weekly.map((w) => fmtWeek(w.week_start))}
                          series={[{ key: "c", label: "Created", slot: 1, values: x.weekly.map((w) => w.created) },
                                   { key: "r", label: "Resolved", slot: 2, values: x.weekly.map((w) => w.resolved) }]} />
            </section>
            <section className="card stack">
              {customer && x.open_by_stage && (
                <Bars title="Open requests by stage"
                      rows={Object.entries(x.open_by_stage).map(([label, value]) => ({ label, value }))} />
              )}
              {!customer && x.open_by_priority && (
                <Bars title="Open items by priority"
                      rows={["p1", "p2", "p3", "p4", "unset"].filter((k) => k in x.open_by_priority!)
                        .map((k) => ({ label: k.toUpperCase(), value: x.open_by_priority![k] }))} />
              )}
              {!customer && x.open_by_status && (
                <Bars title="Open items by status"
                      rows={Object.entries(x.open_by_status).map(([k, v]) => ({ label: humanize(k), value: v }))} />
              )}
            </section>
          </div>
          {!customer && !!x.workload?.length && (
            <section className="card" style={{ marginTop: "1rem" }}>
              <h2>Workload</h2>
              <table className="list small">
                <thead><tr><th>Assignee</th><th>Open items</th><th>Story points</th></tr></thead>
                <tbody>{x.workload.map((w) => (
                  <tr key={w.assignee}><td>{w.assignee}</td><td>{w.open_items}</td><td>{Number(w.points)}</td></tr>
                ))}</tbody>
              </table>
            </section>
          )}
          <p className="small muted">{x.items_in_scope} items in your scope.</p>
        </>
      )}
    </main>
  );
}
