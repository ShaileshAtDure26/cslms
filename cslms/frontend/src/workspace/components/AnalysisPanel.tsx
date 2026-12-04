import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { humanize } from "../../shared/utils/format";
import type { StaffTicket } from "../../shared/api/types";
import { ErrorBanner, useAsync } from "../../shared/components/ui";

interface Spec {
  technical_spec: string; affected_services: string[]; schema_change: boolean; api_breaking_change: boolean;
  security_impact: "none" | "low" | "medium" | "high"; new_third_party_deps: number; risk_score: number;
  rollback_plan: string; deployment_window_start: string | null; deployment_window_end: string | null;
  is_complete: boolean; version: number;
}
interface ReqResp { spec: Spec | null; estimates: { discipline: string; hours: string; points: string }[]; risk_threshold: number }

const SEC = { none: 0, low: 10, medium: 20, high: 35 } as const;
/** Mirrors the server formula (REQ-04) for a live preview; the server value is authoritative. */
export function previewRisk(s: Pick<Spec, "schema_change" | "api_breaking_change" | "security_impact" | "new_third_party_deps">) {
  return Math.min(100, (s.schema_change ? 25 : 0) + (s.api_breaking_change ? 35 : 0) + SEC[s.security_impact] +
    Math.min(Math.max(s.new_third_party_deps, 0) * 5, 20));
}
const toLocal = (iso: string | null) => (iso ? new Date(iso).toISOString().slice(0, 16) : "");
const DISCIPLINES = ["development", "qa", "devops", "documentation"];

export function AnalysisPanel({ ticket, onChanged }: { ticket: StaffTicket; onChanged: () => void }) {
  const me = useMe();
  const locked = ticket.status === "pending_ccb";
  const editable = can(me, "requirement.manage") && !locked &&
    !["closed", "released", "rejected", "duplicate"].includes(ticket.status);
  const req = useAsync(() => api<ReqResp>(`/api/v1/tickets/${ticket.key}/requirement`), [ticket.key]);
  const [s, setS] = useState<Spec | null>(null);
  const [est, setEst] = useState<Record<string, { hours: string; points: string }>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [msg, setMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!req.data) return;
    setS(req.data.spec ?? { technical_spec: "", affected_services: [], schema_change: false, api_breaking_change: false,
      security_impact: "none", new_third_party_deps: 0, risk_score: 0, rollback_plan: "", deployment_window_start: null,
      deployment_window_end: null, is_complete: false, version: 0 });
    setEst(Object.fromEntries(DISCIPLINES.map((d) => {
      const e = req.data!.estimates.find((x) => x.discipline === d);
      return [d, { hours: e ? String(Number(e.hours)) : "", points: e ? String(Number(e.points)) : "" }];
    })));
  }, [req.data]);

  if (!s) return null;
  const risk = previewRisk(s);
  const toCcb = s.api_breaking_change || risk > (req.data?.risk_threshold ?? 50);

  async function save(complete: boolean) {
    if (!s) return;
    setBusy(true); setError(null); setMsg(null);
    try {
      const items = DISCIPLINES.filter((d) => est[d]?.hours !== "").map((d) => ({
        discipline: d, hours: Number(est[d].hours || 0), points: Number(est[d].points || 0) }));
      if (items.length) await api(`/api/v1/tickets/${ticket.key}/estimates`, { method: "PUT", json: { items } });
      const res = await api<ReqResp & { routed_to_ccb: boolean }>(`/api/v1/tickets/${ticket.key}/requirement`, {
        method: "PUT",
        json: {
          version: req.data?.spec ? s.version : null, technical_spec: s.technical_spec, affected_services: s.affected_services,
          schema_change: s.schema_change, api_breaking_change: s.api_breaking_change, security_impact: s.security_impact,
          new_third_party_deps: s.new_third_party_deps, rollback_plan: s.rollback_plan,
          deployment_window_start: s.deployment_window_start, deployment_window_end: s.deployment_window_end,
          is_complete: complete,
        },
      });
      setMsg(res.routed_to_ccb ? "Saved — routed to the CCB queue automatically (REQ-05)." : "Saved.");
      req.reload(); onChanged();
    } catch (e) { setError(e); } finally { setBusy(false); }
  }

  const set = <K extends keyof Spec>(k: K, v: Spec[K]) => setS({ ...s, [k]: v });
  return (
    <section className="card stack" aria-labelledby="an-h">
      <div className="row"><h2 id="an-h" style={{ margin: 0 }}>Impact analysis</h2>
        <span className={`badge ${risk > 75 ? "badge-danger" : toCcb ? "badge-warn" : "badge-ok"} risk-meter`}>Risk {risk}/100</span>
        {toCcb && <span className="badge badge-warn">CCB required</span>}
        {s.is_complete && <span className="badge badge-ok">complete</span>}</div>
      {locked && <div className="alert alert-info small">Locked while the CCB reviews it. Send the item back to In Analysis to change it.</div>}
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      <fieldset disabled={!editable || busy} className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
        <label className="field"><span>Technical specification</span>
          <textarea value={s.technical_spec} onChange={(e) => set("technical_spec", e.target.value)} /></label>
        <label className="field"><span>Affected services <span className="hint">(comma separated)</span></span>
          <input value={s.affected_services.join(", ")}
                 onChange={(e) => set("affected_services", e.target.value.split(",").map((x) => x.trim()).filter(Boolean))} /></label>
        <div className="row">
          <label className="row small"><input type="checkbox" checked={s.schema_change} onChange={(e) => set("schema_change", e.target.checked)} /> Schema change (+25)</label>
          <label className="row small"><input type="checkbox" checked={s.api_breaking_change} onChange={(e) => set("api_breaking_change", e.target.checked)} /> Breaking API change (+35)</label>
        </div>
        <div className="form-grid">
          <label className="field"><span>Security impact</span>
            <select value={s.security_impact} onChange={(e) => set("security_impact", e.target.value as Spec["security_impact"])}>
              {Object.keys(SEC).map((k) => <option key={k} value={k}>{humanize(k)}</option>)}</select></label>
          <label className="field"><span>New third-party dependencies</span>
            <input type="number" min={0} max={100} value={s.new_third_party_deps}
                   onChange={(e) => set("new_third_party_deps", Number(e.target.value))} /></label>
          <label className="field"><span>Deployment window start</span>
            <input type="datetime-local" value={toLocal(s.deployment_window_start)}
                   onChange={(e) => set("deployment_window_start", e.target.value ? new Date(e.target.value).toISOString() : null)} /></label>
          <label className="field"><span>Deployment window end</span>
            <input type="datetime-local" value={toLocal(s.deployment_window_end)}
                   onChange={(e) => set("deployment_window_end", e.target.value ? new Date(e.target.value).toISOString() : null)} /></label>
        </div>
        <label className="field"><span>Rollback plan</span>
          <textarea value={s.rollback_plan} onChange={(e) => set("rollback_plan", e.target.value)} style={{ minHeight: "4rem" }} /></label>
        <table className="list small">
          <caption className="sr-only">Effort estimates</caption>
          <thead><tr><th>Discipline</th><th>Hours</th><th>Points</th></tr></thead>
          <tbody>{DISCIPLINES.map((d) => (
            <tr key={d}><td>{humanize(d)}</td>
              <td><input aria-label={`${d} hours`} type="number" min={0} value={est[d]?.hours ?? ""}
                         onChange={(e) => setEst({ ...est, [d]: { ...est[d], hours: e.target.value } })} /></td>
              <td><input aria-label={`${d} points`} type="number" min={0} value={est[d]?.points ?? ""}
                         onChange={(e) => setEst({ ...est, [d]: { ...est[d], points: e.target.value } })} /></td></tr>
          ))}</tbody>
        </table>
        {editable && (
          <div className="row">
            <button type="button" className="btn" onClick={() => save(false)}>Save draft</button>
            <button type="button" className="btn btn-primary" disabled={!s.technical_spec.trim() || !s.rollback_plan.trim()}
                    onClick={() => save(true)}>Mark analysis complete</button>
          </div>
        )}
      </fieldset>
    </section>
  );
}

interface Graph { nodes: { id: string; key: string; title: string; type: string; status: string }[];
  edges: { source: string; target: string; type: string }[] }

export function DependencyPanel({ ticket }: { ticket: StaffTicket }) {
  const me = useMe();
  const g = useAsync(() => api<Graph>(`/api/v1/tickets/${ticket.key}/graph?depth=2`), [ticket.key]);
  const [target, setTarget] = useState("");
  const [type, setType] = useState("implements");
  const [error, setError] = useState<unknown>(null);
  const byId = Object.fromEntries((g.data?.nodes ?? []).map((n) => [n.id, n]));
  const edges = (g.data?.edges ?? []).filter((e) => byId[e.source] && byId[e.target]);
  async function add() {
    try {
      await api(`/api/v1/tickets/${ticket.key}/links`, { json: { target: target.trim().toUpperCase(), link_type: type } });
      setTarget(""); g.reload();
    } catch (e) { setError(e); }
  }
  return (
    <section className="card stack" aria-labelledby="dep-h">
      <h2 id="dep-h">Dependencies</h2>
      {edges.length === 0 && <p className="small muted">No links yet.</p>}
      <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {edges.map((e, i) => (
          <li key={i}>
            <Link to={`/tickets/${byId[e.source].key}`}>{byId[e.source].key}</Link> <span className="muted">{e.type.replace("_", " ")}</span>{" "}
            <Link to={`/tickets/${byId[e.target].key}`}>{byId[e.target].key}</Link>{" "}
            <span className="muted">{byId[e.target].title}</span>
          </li>
        ))}
      </ul>
      {can(me, "ticket.update") && (
        <div className="row">
          <ErrorBanner error={error} />
          <select aria-label="Link type" value={type} onChange={(e) => setType(e.target.value)} style={{ width: "auto" }}>
            {["implements", "blocks", "relates_to", "derived_from", "parent_of"].map((t) => <option key={t} value={t}>{t.replace("_", " ")}</option>)}
          </select>
          <input aria-label="Target key" placeholder="e.g. CORE-12" value={target} onChange={(e) => setTarget(e.target.value)} style={{ width: 140 }} />
          <button className="btn btn-sm" disabled={!target.trim()} onClick={add}>Link</button>
        </div>
      )}
    </section>
  );
}

interface ScmLink { id: string; kind: string; external_id: string; url: string; title: string; state: string | null;
  ci_status: string | null; repository: string | null }

export function CodePanel({ ticket }: { ticket: StaffTicket }) {
  const links = useAsync(() => api<ScmLink[]>(`/api/v1/tickets/${ticket.key}/scm-links`), [ticket.key, ticket.version]);
  if (!links.data?.length) return null;
  return (
    <section className="card stack" aria-labelledby="code-h">
      <h2 id="code-h">Code</h2>
      <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {links.data.map((l) => (
          <li key={l.id}>
            <span className="badge">{l.kind.replace("_", " ")}</span>{" "}
            {l.url ? <a href={l.url} target="_blank" rel="noopener noreferrer">{l.kind === "pull_request" ? `#${l.external_id}` : l.external_id.slice(0, 12)}</a>
                   : <span className="mono">{l.external_id.slice(0, 12)}</span>}{" "}
            {l.title && <span className="muted">{l.title}</span>}{" "}
            {l.state && <span className="badge">{l.state}</span>}{" "}
            {l.ci_status && <span className={`badge ${l.ci_status === "success" ? "badge-ok" : l.ci_status === "failure" ? "badge-danger" : ""}`}>CI {l.ci_status}</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}
