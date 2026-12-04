/** Phase 9.6 — AI assistant on the item page (staff). Suggestions only: nothing is changed or sent. */
import { useState } from "react";
import { api } from "../../shared/api/api";
import { humanize } from "../../shared/utils/format";
import { ErrorBanner, Spinner, useAsync } from "../../shared/components/ui";

interface AiResult { feature: string; model: string; result: Record<string, unknown> | null; problem?: string; notice?: string }

export function AiPanel({ ticketKey }: { ticketKey: string }) {
  const st = useAsync(() => api<{ available: boolean; reason?: string }>(`/api/v1/tickets/${ticketKey}/ai/status`), [ticketKey]);
  const [busy, setBusy] = useState<string | null>(null);
  const [out, setOut] = useState<AiResult | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [copied, setCopied] = useState(false);
  if (!st.data) return null;
  if (!st.data.available) {
    if ((st.data.reason ?? "").includes("switched off")) return null;          // not offered in this installation
    return <section className="card small muted" aria-label="AI assistant">AI assistant: {st.data.reason}</section>;
  }
  const run = async (feature: "summary" | "triage" | "reply-draft") => {
    setBusy(feature); setError(null); setOut(null); setCopied(false);
    try { setOut(await api<AiResult>(`/api/v1/tickets/${ticketKey}/ai/${feature}`, { method: "POST" })); }
    catch (e) { setError(e); } finally { setBusy(null); }
  };
  const r = out?.result as Record<string, unknown> | null | undefined;
  const list = (xs: unknown) => (Array.isArray(xs) && xs.length ? <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>{xs.map((x, i) => <li key={i}>{String(x)}</li>)}</ul> : <span className="muted">none</span>);
  return (
    <section className="card stack" aria-labelledby="ai-h">
      <h2 id="ai-h">AI assistant</h2>
      <div className="row">
        <button className="btn btn-sm" disabled={!!busy} onClick={() => run("summary")}>Summarise</button>
        <button className="btn btn-sm" disabled={!!busy} onClick={() => run("triage")}>Suggest triage</button>
        <button className="btn btn-sm" disabled={!!busy} onClick={() => run("reply-draft")}>Draft reply</button>
      </div>
      {busy && <Spinner label="Thinking" />}
      <ErrorBanner error={error} />
      {out?.problem && <div className="alert alert-warn small" role="status">{out.problem}</div>}
      {r && out?.feature === "summary" && (
        <div className="stack small"><p style={{ margin: 0 }}>{String(r.summary)}</p>
          <strong>Open questions</strong>{list(r.open_questions)}<strong>Next steps</strong>{list(r.next_steps)}</div>
      )}
      {r && out?.feature === "triage" && (
        <dl className="meta small">
          <dt>Type</dt><dd>{humanize(String(r.type))}</dd><dt>Severity</dt><dd>{humanize(String(r.severity))}</dd>
          <dt>Priority</dt><dd>{String(r.priority).toUpperCase()}</dd><dt>Component</dt><dd>{r.component ? String(r.component) : "—"}</dd>
          <dt>Why</dt><dd>{String(r.rationale)}</dd>
        </dl>
      )}
      {r && out?.feature === "reply" && (
        <div className="stack small">
          <div className="comment prewrap">{String(r.draft)}</div>
          {Array.isArray(r.needs_human_check) && r.needs_human_check.length > 0 && <><strong>Check before sending</strong>{list(r.needs_human_check)}</>}
          <div><button className="btn btn-sm" onClick={() => navigator.clipboard?.writeText(String(r.draft)).then(() => setCopied(true))}>
            {copied ? "Copied" : "Copy draft"}</button></div>
        </div>
      )}
      {out?.notice && <p className="small muted" style={{ margin: 0 }}>{out.notice} Model: {out.model}.</p>}
    </section>
  );
}
