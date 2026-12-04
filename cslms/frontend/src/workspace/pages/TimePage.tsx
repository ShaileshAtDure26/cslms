import { useState } from "react";
import { api, downloadFile } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { ErrorBanner, Spinner, useAsync } from "../../shared/components/ui";

interface Report { from: string; to: string; group_by: string; total_hours: number; rows: { name: string; hours: number; entries: number }[] }
const GROUPS = { user: "Person", ticket: "Work item", organization: "Customer", project: "Project" } as const;

const iso = (d: Date) => d.toISOString().slice(0, 10);
function monthStart() { const d = new Date(); return iso(new Date(Date.UTC(d.getFullYear(), d.getMonth(), 1))); }

/** Logged time. Everyone sees their own; managers and auditors (report.time) see the team's. */
export function TimePage() {
  const me = useMe();
  const team = can(me, "report.time");
  const [f, setF] = useState({ from: monthStart(), to: iso(new Date()), group_by: team ? "user" : "ticket", mine: !team });
  const [error, setError] = useState<unknown>(null);
  const qs = new URLSearchParams({ from: f.from, to: f.to, group_by: f.group_by, ...(f.mine ? { mine: "true" } : {}) });
  const r = useAsync(() => api<Report>(`/api/v1/reports/time?${qs}`), [qs.toString()]);
  const max = Math.max(1, ...(r.data?.rows.map((x) => x.hours) ?? [1]));
  return (
    <main className="page">
      <div className="page-head"><h1>{f.mine ? "My time" : "Team time"}</h1><span className="spacer" />
        <button className="btn btn-sm" onClick={() => downloadFile(`/api/v1/reports/time?${qs}&format=csv`, "time.csv").catch(setError)}>Export CSV</button></div>
      <div className="row filters">
        <label className="row small">From <input type="date" value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} style={{ width: "auto" }} /></label>
        <label className="row small">To <input type="date" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} style={{ width: "auto" }} /></label>
        <select aria-label="Group by" value={f.group_by} onChange={(e) => setF({ ...f, group_by: e.target.value })} style={{ width: "auto" }}>
          {Object.entries(GROUPS).filter(([k]) => !(f.mine && k === "user")).map(([k, v]) => <option key={k} value={k}>By {v.toLowerCase()}</option>)}
        </select>
        {team && <label className="row small"><input type="checkbox" checked={f.mine}
          onChange={(e) => setF({ ...f, mine: e.target.checked, group_by: e.target.checked && f.group_by === "user" ? "ticket" : f.group_by })} /> Only my time</label>}
      </div>
      <ErrorBanner error={error ?? r.error} />
      {r.loading && <Spinner />}
      {r.data && (
        <section className="card stack">
          <p style={{ margin: 0 }}><strong>{r.data.total_hours} hours</strong> logged between {r.data.from} and {r.data.to}.</p>
          <table className="list">
            <thead><tr><th>{GROUPS[f.group_by as keyof typeof GROUPS]}</th><th style={{ width: "40%" }}>Hours</th><th>Entries</th></tr></thead>
            <tbody>{r.data.rows.map((x) => (
              <tr key={x.name}><td>{x.name}</td>
                <td><div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                  <div style={{ flex: 1 }}><div className="hbar" style={{ width: `${(x.hours / max) * 100}%` }} aria-hidden="true" /></div>
                  <span style={{ minWidth: 40, textAlign: "right" }}>{x.hours}</span></div></td>
                <td>{x.entries}</td></tr>
            ))}</tbody>
          </table>
          {r.data.rows.length === 0 && <p className="muted small">No time logged in this period.</p>}
        </section>
      )}
    </main>
  );
}
