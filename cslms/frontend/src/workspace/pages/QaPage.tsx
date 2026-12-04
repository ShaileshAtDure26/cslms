import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import type { Project } from "../../shared/api/types";
import { Dialog, ErrorBanner, Spinner, TimeAgo, useAsync } from "../../shared/components/ui";

interface CaseRow { id: string; key: string; title: string; automation_ref: string | null; last_outcome: string | null; linked_items: number }
interface RunRow { id: string; name: string; status: string; source: string; started_at: string; passed: number; failed: number; executed: number; planned: number }
interface RunDetail { id: string; name: string; status: string; environment: string | null; build_version: string | null;
  results: { id: string; case_key: string; case_title: string; outcome: string; ticket_key: string | null; defect_key: string | null; executed_at: string }[];
  pending_cases: { id: string; key: string; title: string }[] }

const OUTCOME_TONE: Record<string, string> = { passed: "badge-ok", failed: "badge-danger", blocked: "badge-warn", skipped: "" };
export const Outcome = ({ o }: { o: string | null }) =>
  o ? <span className={`badge ${OUTCOME_TONE[o] ?? ""}`}>{o}</span> : <span className="muted small">not run</span>;

export function QaPage() {
  const me = useMe();
  const projects = useAsync(() => api<Project[]>("/api/v1/projects"), []);
  const [pid, setPid] = useState("");
  useEffect(() => { if (!pid && projects.data?.length) setPid(projects.data[0].id); }, [projects.data, pid]);
  const cases = useAsync(() => (pid ? api<CaseRow[]>(`/api/v1/projects/${pid}/test-cases`) : Promise.resolve([])), [pid]);
  const runs = useAsync(() => (pid ? api<RunRow[]>(`/api/v1/projects/${pid}/test-runs`) : Promise.resolve([])), [pid]);
  const [openRun, setOpenRun] = useState<string | null>(null);
  const [newCase, setNewCase] = useState({ title: "", steps: "", expected: "", ref: "" });
  const [runName, setRunName] = useState("");
  const [error, setError] = useState<unknown>(null);

  async function createCase() {
    try {
      const steps = newCase.steps.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
        const [action, expected = ""] = l.split("=>").map((x) => x.trim());
        return { action, expected };
      });
      await api(`/api/v1/projects/${pid}/test-cases`, { json: { title: newCase.title, steps, expected_result: newCase.expected,
                                                             automation_ref: newCase.ref || null } });
      setNewCase({ title: "", steps: "", expected: "", ref: "" });
      cases.reload();
    } catch (e) { setError(e); }
  }
  async function createRun() {
    try {
      const r = await api<{ id: string }>(`/api/v1/projects/${pid}/test-runs`, { json: { name: runName } });
      setRunName(""); runs.reload(); setOpenRun(r.id);
    } catch (e) { setError(e); }
  }

  if (projects.loading) return <main className="page"><Spinner /></main>;
  return (
    <main className="page">
      <div className="page-head">
        <h1>Quality assurance</h1><span className="spacer" />
        <select aria-label="Product" value={pid} onChange={(e) => setPid(e.target.value)} style={{ width: "auto" }}>
          {projects.data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </div>
      <ErrorBanner error={error} />
      <div className="grid-2">
        <section className="card stack" aria-labelledby="tc-h">
          <h2 id="tc-h">Test cases</h2>
          <table className="list small">
            <thead><tr><th>Key</th><th>Title</th><th>Automation</th><th>Linked</th><th>Last</th></tr></thead>
            <tbody>{cases.data?.map((c) => (
              <tr key={c.id}><td className="mono">{c.key}</td><td>{c.title}</td>
                <td className="mono small">{c.automation_ref ?? "manual"}</td><td>{c.linked_items}</td><td><Outcome o={c.last_outcome} /></td></tr>
            ))}</tbody>
          </table>
          {cases.data?.length === 0 && <p className="small muted">No test cases yet.</p>}
          {can(me, "qa.manage") && (
            <details>
              <summary className="small">New test case</summary>
              <div className="stack" style={{ marginTop: "0.5rem" }}>
                <label className="field"><span>Title</span><input value={newCase.title} onChange={(e) => setNewCase({ ...newCase, title: e.target.value })} /></label>
                <label className="field"><span>Steps <span className="hint">one per line: action =&gt; expected</span></span>
                  <textarea value={newCase.steps} onChange={(e) => setNewCase({ ...newCase, steps: e.target.value })} /></label>
                <label className="field"><span>Expected result</span><input value={newCase.expected} onChange={(e) => setNewCase({ ...newCase, expected: e.target.value })} /></label>
                <label className="field"><span>Automation reference <span className="hint">(JUnit classname.name or Cucumber id)</span></span>
                  <input value={newCase.ref} onChange={(e) => setNewCase({ ...newCase, ref: e.target.value })} /></label>
                <div><button className="btn btn-primary" disabled={!newCase.title.trim()} onClick={createCase}>Create</button></div>
              </div>
            </details>
          )}
        </section>
        <section className="card stack" aria-labelledby="runs-h">
          <h2 id="runs-h">Test runs</h2>
          {runs.data?.map((r) => (
            <button key={r.id} className="btn run-btn" onClick={() => setOpenRun(r.id)}>
              <span>{r.name} <span className="small muted">({r.source}, {r.status})</span></span>
              <span className="small"><span className="check-pass">{r.passed}✓</span> <span className="check-fail">{r.failed}✗</span>
                {r.planned > 0 && <span className="muted"> /{r.planned}</span>}</span>
            </button>
          ))}
          {runs.data?.length === 0 && <p className="small muted">No runs yet.</p>}
          {can(me, "qa.execute") && (
            <div className="row">
              <input aria-label="Run name" placeholder="New run name" value={runName} onChange={(e) => setRunName(e.target.value)} style={{ flex: 1 }} />
              <button className="btn btn-primary" disabled={!runName.trim()} onClick={createRun}>Start run</button>
            </div>
          )}
        </section>
      </div>
      {openRun && <RunDialog id={openRun} cases={cases.data ?? []} onClose={() => { setOpenRun(null); runs.reload(); cases.reload(); }} />}
    </main>
  );
}

function RunDialog({ id, cases, onClose }: { id: string; cases: CaseRow[]; onClose: () => void }) {
  const me = useMe();
  const run = useAsync(() => api<RunDetail>(`/api/v1/test-runs/${id}`), [id]);
  const [f, setF] = useState({ case: "", outcome: "passed", ticket: "", evidence: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const r = run.data;
  const open = r && r.status !== "completed" && can(me, "qa.execute");

  async function record() {
    setError(null); setMsg(null);
    try {
      const res = await api<{ defect_key: string | null }>(`/api/v1/test-runs/${id}/results`, { json: {
        test_case_id: f.case, outcome: f.outcome, ticket: f.ticket.trim() || null, evidence: f.evidence } });
      setMsg(res.defect_key ? `Recorded. Defect ${res.defect_key} was created automatically (QA-05).` : "Recorded.");
      setF({ ...f, evidence: "" }); run.reload();
    } catch (e) { setError(e); }
  }
  async function upload(file: File | undefined, format: "junit" | "cucumber") {
    if (!file) return;
    setError(null); setMsg(null);
    const fd = new FormData(); fd.append("file", file);
    try {
      const s = await api<{ total: number; passed: number; failed: number; created: number }>(
        `/api/v1/test-runs/${id}/import?format=${format}`, { form: fd });
      setMsg(`Imported ${s.total} results: ${s.passed} passed, ${s.failed} failed, ${s.created} new cases.`); run.reload();
    } catch (e) { setError(e); }
  }

  return (
    <Dialog open title={r ? `Run: ${r.name}` : "Test run"} onClose={onClose}
            footer={<>
              {open && <button className="btn" onClick={() => api(`/api/v1/test-runs/${id}/complete`, { method: "POST" }).then(run.reload, setError)}>Complete run</button>}
              <button className="btn" onClick={onClose}>Close</button>
            </>}>
      {!r && <Spinner />}
      {r && (
        <div className="stack">
          <div className="small muted">{r.environment ?? "no environment"} · {r.build_version ?? "no build"} · {r.status}</div>
          <ErrorBanner error={error} />
          {msg && <div className="alert alert-info small" role="status">{msg}</div>}
          <table className="list small">
            <thead><tr><th>Case</th><th>Outcome</th><th>Item</th><th>Defect</th><th /></tr></thead>
            <tbody>
              {r.results.map((x) => (
                <tr key={x.id}><td><span className="mono">{x.case_key}</span> {x.case_title}</td><td><Outcome o={x.outcome} /></td>
                  <td>{x.ticket_key && <Link to={`/tickets/${x.ticket_key}`}>{x.ticket_key}</Link>}</td>
                  <td>{x.defect_key && <Link to={`/tickets/${x.defect_key}`}>{x.defect_key}</Link>}</td>
                  <td className="muted"><TimeAgo iso={x.executed_at} /></td></tr>
              ))}
              {r.pending_cases.map((c) => (
                <tr key={c.id}><td><span className="mono">{c.key}</span> {c.title}</td><td><Outcome o={null} /></td><td /><td /><td /></tr>
              ))}
            </tbody>
          </table>
          {open && (
            <>
              <fieldset className="form-grid" style={{ border: 0, padding: 0, margin: 0 }}>
                <legend className="small"><strong>Record a result</strong></legend>
                <label className="field"><span>Test case</span>
                  <select value={f.case} onChange={(e) => setF({ ...f, case: e.target.value })}>
                    <option value="">Select…</option>
                    {[...r.pending_cases.map((c) => ({ id: c.id, key: c.key, title: c.title })), ...cases]
                      .filter((c, i, a) => a.findIndex((y) => y.id === c.id) === i)
                      .map((c) => <option key={c.id} value={c.id}>{c.key} — {c.title}</option>)}
                  </select></label>
                <label className="field"><span>Outcome</span>
                  <select value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value })}>
                    {["passed", "failed", "blocked", "skipped"].map((o) => <option key={o}>{o}</option>)}</select></label>
                <label className="field"><span>Verifies item <span className="hint">(key, optional)</span></span>
                  <input value={f.ticket} onChange={(e) => setF({ ...f, ticket: e.target.value })} placeholder="ACME-12" /></label>
                <label className="field"><span>Evidence</span>
                  <input value={f.evidence} onChange={(e) => setF({ ...f, evidence: e.target.value })} /></label>
                <div className="full"><button className="btn btn-primary" disabled={!f.case} onClick={record}>Record result</button>
                  {f.outcome === "failed" && <span className="small muted"> A linked defect will be created.</span>}</div>
              </fieldset>
              <div className="row small">
                <label className="row">JUnit XML <input type="file" accept=".xml" onChange={(e) => upload(e.target.files?.[0], "junit")} /></label>
                <label className="row">Cucumber JSON <input type="file" accept=".json" onChange={(e) => upload(e.target.files?.[0], "cucumber")} /></label>
              </div>
            </>
          )}
        </div>
      )}
    </Dialog>
  );
}
