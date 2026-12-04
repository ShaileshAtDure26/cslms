import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { dateTime } from "../../shared/utils/format";
import { Dialog, ErrorBanner, Spinner, TimeAgo, useAsync } from "../../shared/components/ui";

interface QueueRow {
  review_id: string; ticket_id: string; key: string; title: string; organization_name: string;
  arch_risk_score: number; is_breaking_change: boolean; threshold: string; required_voters: number;
  votes: number; my_vote: string | null; scheduled_deploy_at: string | null; rollback_plan: string | null;
  affected_services: string[] | null; freeze_conflict: string | null; opened_at: string;
}
interface Vote { id: string; voter_name: string; voter_role: string; decision: string; comment: string; conditions: string;
  created_at: string; emergency: boolean }
interface Review { id: string; status: string; threshold: string; required_voters: number; conditions: string;
  is_emergency: boolean; scheduled_deploy_at: string | null; freeze_conflict: string | null; votes: Vote[];
  ticket: { key: string; title: string; risk: number; breaking: boolean } }
interface Freeze { id: string; name: string; reason: string; starts_at: string; ends_at: string }

function riskBadge(score: number, breaking: boolean) {
  const cls = score > 75 ? "badge-danger" : score > 50 || breaking ? "badge-warn" : "badge-ok";
  return <span className={`badge ${cls}`}>Risk {score}{breaking ? " · breaking" : ""}</span>;
}

export function CcbPage() {
  const me = useMe();
  const queue = useAsync(() => api<QueueRow[]>("/api/v1/ccb/queue"), []);
  const freezes = useAsync(() => api<Freeze[]>("/api/v1/ccb/freeze-windows"), []);
  const [open, setOpen] = useState<string | null>(null);

  return (
    <main className="page">
      <div className="page-head"><h1>Change Control Board</h1></div>
      <ErrorBanner error={queue.error} />
      {queue.loading && <Spinner />}
      {queue.data?.length === 0 && <div className="card empty">No changes are waiting for a decision.</div>}
      {!!queue.data?.length && (
        <div className="table-wrap">
          <table className="list">
            <thead><tr><th>Item</th><th>Customer</th><th>Risk</th><th>Deploy</th><th>Votes</th><th>Waiting</th><th /></tr></thead>
            <tbody>
              {queue.data.map((r) => (
                <tr key={r.review_id}>
                  <td><Link className="mono" to={`/tickets/${r.key}`}>{r.key}</Link> {r.title}</td>
                  <td>{r.organization_name}</td>
                  <td>{riskBadge(r.arch_risk_score, r.is_breaking_change)}</td>
                  <td className="small">
                    {r.scheduled_deploy_at ? dateTime(r.scheduled_deploy_at) : <span className="muted">unscheduled</span>}
                    {r.freeze_conflict && <div><span className="badge badge-danger" title={r.freeze_conflict}>⛔ freeze</span></div>}
                  </td>
                  <td>{r.votes}/{r.required_voters} <span className="small muted">({r.threshold.replace("_", " ")})</span>
                    {r.my_vote && <div className="small muted">you: {r.my_vote}</div>}</td>
                  <td className="small muted"><TimeAgo iso={r.opened_at} /></td>
                  <td><button className="btn btn-sm btn-primary" onClick={() => setOpen(r.review_id)}>Review</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Freezes items={freezes.data ?? []} canManage={can(me, "ccb.manage")} reload={freezes.reload} />
      {open && <ReviewDialog id={open} onClose={() => { setOpen(null); queue.reload(); }}
                             canEmergency={can(me, "ccb.emergency_signoff")} />}
    </main>
  );
}

function ReviewDialog({ id, onClose, canEmergency }: { id: string; onClose: () => void; canEmergency: boolean }) {
  const r = useAsync(() => api<Review>(`/api/v1/ccb/reviews/${id}`), [id]);
  const [decision, setDecision] = useState<"approve" | "reject" | "conditional">("approve");
  const [comment, setComment] = useState("");
  const [conditions, setConditions] = useState("");
  const [justification, setJustification] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [note, setNote] = useState<string | null>(null);

  async function run(path: string, body: unknown, done: (x: { review_status: string }) => string) {
    setBusy(true); setError(null);
    try {
      const res = await api<{ review_status: string }>(path, { json: body });
      setNote(done(res));
      r.reload();
    } catch (e) { setError(e); } finally { setBusy(false); }
  }

  const rv = r.data;
  const decided = rv && rv.status !== "open";
  return (
    <Dialog open title={rv ? `CCB review — ${rv.ticket.key}` : "CCB review"} onClose={onClose}
            footer={<button className="btn" onClick={onClose}>Close</button>}>
      {!rv && <Spinner />}
      {rv && (
        <div className="stack">
          <div><strong>{rv.ticket.title}</strong></div>
          <div className="row">{riskBadge(rv.ticket.risk, rv.ticket.breaking)}<span className="badge">{rv.status.replace("_", " ")}</span>
            {rv.is_emergency && <span className="badge badge-danger">emergency</span>}</div>
          {rv.freeze_conflict && <div className="alert alert-warn small">{rv.freeze_conflict}</div>}
          {rv.conditions && <div className="small"><strong>Conditions:</strong> <span className="prewrap">{rv.conditions}</span></div>}
          <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
            {rv.votes.map((v) => (
              <li key={v.id}><strong>{v.voter_name}</strong> ({v.voter_role.replace("emergency:", "emergency · ")}) — {v.decision}
                {v.comment && <>: <span className="muted">{v.comment}</span></>}</li>
            ))}
            {rv.votes.length === 0 && <li className="muted">No votes yet.</li>}
          </ul>
          <ErrorBanner error={error} />
          {note && <div className="alert alert-info small" role="status">{note}</div>}
          {!decided && (
            <fieldset className="stack" style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className="small"><strong>Your vote</strong></legend>
              <div className="row">
                {(["approve", "conditional", "reject"] as const).map((d) => (
                  <label key={d} className="row small"><input type="radio" name="decision" checked={decision === d}
                                                              onChange={() => setDecision(d)} /> {d}</label>
                ))}
              </div>
              <label className="field"><span>Comment {decision === "approve" ? <span className="hint">(optional)</span> : "(required)"}</span>
                <textarea value={comment} onChange={(e) => setComment(e.target.value)} style={{ minHeight: "4rem" }} /></label>
              {decision === "conditional" && (
                <label className="field"><span>Conditions</span>
                  <textarea value={conditions} onChange={(e) => setConditions(e.target.value)} style={{ minHeight: "3rem" }} /></label>
              )}
              <div><button className="btn btn-primary" disabled={busy || (decision !== "approve" && !comment.trim())}
                           onClick={() => run(`/api/v1/ccb/reviews/${id}/votes`, { decision, comment, conditions },
                                              (x) => `Vote recorded. Review is now: ${x.review_status.replace("_", " ")}.`)}>
                Cast vote</button></div>
            </fieldset>
          )}
          {!decided && canEmergency && (
            <details>
              <summary className="small">Emergency fast-track (dual sign-off)</summary>
              <div className="stack" style={{ marginTop: "0.5rem" }}>
                <p className="small muted">Requires a System Administrator and an Engineering Director. Bypasses quorum and freeze windows; audited.</p>
                <textarea aria-label="Emergency justification" value={justification} onChange={(e) => setJustification(e.target.value)} />
                <div><button className="btn btn-danger" disabled={busy || justification.trim().length < 10}
                             onClick={() => run(`/api/v1/ccb/reviews/${id}/emergency`, { justification },
                                                (x) => x.review_status === "approved" ? "Emergency change approved." : "Sign-off recorded; awaiting the second signer.")}>
                  Sign emergency change</button></div>
              </div>
            </details>
          )}
        </div>
      )}
    </Dialog>
  );
}

function Freezes({ items, canManage, reload }: { items: Freeze[]; canManage: boolean; reload: () => void }) {
  const [f, setF] = useState({ name: "", starts_at: "", ends_at: "", reason: "" });
  const [error, setError] = useState<unknown>(null);
  async function add() {
    try {
      await api("/api/v1/ccb/freeze-windows", { json: { ...f, starts_at: new Date(f.starts_at).toISOString(),
                                                         ends_at: new Date(f.ends_at).toISOString() } });
      setF({ name: "", starts_at: "", ends_at: "", reason: "" });
      reload();
    } catch (e) { setError(e); }
  }
  return (
    <section className="card stack" style={{ marginTop: "1.25rem" }} aria-labelledby="fz-h">
      <h2 id="fz-h">Deployment freeze windows</h2>
      {items.length === 0 && <p className="small muted">No upcoming freezes.</p>}
      <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {items.map((x) => (
          <li key={x.id}><strong>{x.name}</strong> {dateTime(x.starts_at)} → {dateTime(x.ends_at)} {x.reason && <span className="muted">— {x.reason}</span>}
            {canManage && <button className="btn btn-sm" style={{ marginLeft: "0.5rem" }}
                                  onClick={() => api(`/api/v1/ccb/freeze-windows/${x.id}`, { method: "DELETE" }).then(reload, setError)}>Remove</button>}</li>
        ))}
      </ul>
      {canManage && (
        <div className="form-grid">
          <ErrorBanner error={error} />
          <label className="field"><span>Name</span><input value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
          <label className="field"><span>Reason</span><input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></label>
          <label className="field"><span>Starts</span><input type="datetime-local" value={f.starts_at} onChange={(e) => setF({ ...f, starts_at: e.target.value })} /></label>
          <label className="field"><span>Ends</span><input type="datetime-local" value={f.ends_at} onChange={(e) => setF({ ...f, ends_at: e.target.value })} /></label>
          <div><button className="btn" disabled={!f.name || !f.starts_at || !f.ends_at} onClick={add}>Add freeze window</button></div>
        </div>
      )}
    </section>
  );
}
