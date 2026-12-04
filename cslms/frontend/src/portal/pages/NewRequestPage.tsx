import { useEffect, useState, type FormEvent } from "react";
import { KbSuggestions } from "../../shared/pages/KnowledgeBase";
import { Link, useNavigate } from "react-router-dom";
import { CreateFields } from "../../shared/components/CustomFields";
import { api } from "../../shared/api/api";
import type { CustomerTicket, Project, Similar } from "../../shared/api/types";
import { ErrorBanner, Spinner, StageBadge, useAsync } from "../../shared/components/ui";

const TYPES = [
  { v: "request", l: "Service request" },
  { v: "defect", l: "Defect / bug" },
  { v: "incident", l: "Incident (service down or degraded)" },
  { v: "enhancement", l: "Enhancement idea" },
];

export function NewRequestPage() {
  const nav = useNavigate();
  const projects = useAsync(() => api<Project[]>("/api/v1/projects"), []);
  const [projectId, setProjectId] = useState("");
  const components = useAsync(
    () => (projectId ? api<{ id: string; name: string }[]>(`/api/v1/projects/${projectId}/components`) : Promise.resolve([])),
    [projectId],
  );
  const [form, setForm] = useState({ type: "request", title: "", description: "", component_id: "",
                                     environment_details: "", business_impact: "" });
  const [files, setFiles] = useState<File[]>([]);
  const [cf, setCf] = useState<Record<string, unknown>>({});
  const [similar, setSimilar] = useState<Similar[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    if (!projectId && projects.data?.length) setProjectId(projects.data[0].id);
  }, [projects.data, projectId]);

  // Live "similar requests" (TRI-03) — debounced; only the customer's own scope is searched server-side.
  useEffect(() => {
    if (form.title.trim().length < 6) {
      setSimilar([]);
      return;
    }
    const ctl = new AbortController();
    const t = setTimeout(() => {
      api<Similar[]>("/api/v1/tickets/similar", { json: { title: form.title.trim(), limit: 5 }, signal: ctl.signal })
        .then(setSimilar)
        .catch(() => undefined);
    }, 450);
    return () => {
      clearTimeout(t);
      ctl.abort();
    };
  }, [form.title]);

  const set = (k: keyof typeof form) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const t = await api<CustomerTicket>("/api/v1/tickets", {
        json: { ...form, project_id: projectId, component_id: form.component_id || null, custom_fields: cf },
      });
      for (const f of files) {
        const fd = new FormData();
        fd.append("file", f);
        await api(`/api/v1/tickets/${t.key}/attachments`, { form: fd });
      }
      nav(`/tickets/${t.key}`, { state: { created: true } });
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  if (projects.loading) return <main className="page"><Spinner /></main>;
  if (!projects.data?.length) {
    return <main className="page"><div className="card empty">Your organization is not subscribed to any product yet. Please contact your account manager.</div></main>;
  }

  return (
    <main className="page">
      <h1>New request</h1>
      <form className="card stack" onSubmit={submit}>
        <ErrorBanner error={error} />
        <div className="form-grid">
          <label className="field">
            <span>Product</span>
            <select value={projectId} onChange={(e) => setProjectId(e.target.value)} required>
              {projects.data.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Type</span>
            <select value={form.type} onChange={set("type")}>
              {TYPES.map((t) => <option key={t.v} value={t.v}>{t.l}</option>)}
            </select>
          </label>
          <label className="field full">
            <span>Title</span>
            <input value={form.title} onChange={set("title")} required maxLength={255}
                   placeholder="Short summary, e.g. “Invoice export fails for large accounts”" />
          </label>
          <div className="full"><KbSuggestions title={form.title} projectId={projectId} /></div>
          {similar.length > 0 && (
            <div className="suggestions full" aria-live="polite">
              <strong className="small">Similar requests you already have</strong>
              <ul className="small">
                {similar.map((s) => (
                  <li key={s.id}>
                    <Link to={`/tickets/${s.key}`}>{s.key}</Link> {s.title} {s.stage && <StageBadge stage={s.stage} />}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <label className="field full">
            <span>Description <span className="hint">— steps to reproduce, what you expected, what happened</span></span>
            <textarea value={form.description} onChange={set("description")} maxLength={50000} />
          </label>
          {(components.data?.length ?? 0) > 0 && (
            <label className="field">
              <span>Component</span>
              <select value={form.component_id} onChange={set("component_id")}>
                <option value="">Not sure</option>
                {components.data!.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
          )}
          <label className="field">
            <span>Environment <span className="hint">— version, browser, OS</span></span>
            <input value={form.environment_details} onChange={set("environment_details")} maxLength={10000} />
          </label>
          <label className="field full">
            <span>Business impact <span className="hint">— who is affected and how badly</span></span>
            <textarea value={form.business_impact} onChange={set("business_impact")} maxLength={10000}
                      style={{ minHeight: "4rem" }} />
          </label>
          <CreateFields projectId={projectId} itemType={form.type} values={cf} onChange={setCf} customer />
          <label className="field full">
            <span>Attachments <span className="hint">— screenshots (PNG/JPG/GIF), PDF, logs (.txt/.log/.json), Office files</span></span>
            <input type="file" multiple onChange={(e) => setFiles(Array.from(e.target.files ?? []))} />
          </label>
        </div>
        <div className="row">
          <button className="btn btn-primary" type="submit" disabled={busy || !form.title.trim()}>
            {busy ? "Submitting…" : "Submit request"}
          </button>
          <Link className="btn" to="/">Cancel</Link>
        </div>
      </form>
    </main>
  );
}
