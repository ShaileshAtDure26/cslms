import { useState, type FormEvent } from "react";
import { Markdown } from "../../shared/components/Markdown";
import { RateRequest } from "../../shared/components/Csat";
import { LinkedArticles } from "../../shared/pages/KnowledgeBase";
import { ItemFieldsCard } from "../../shared/components/CustomFields";
import { Link, useLocation, useParams } from "react-router-dom";
import { api, downloadAttachment } from "../../shared/api/api";
import { useMe } from "../../shared/auth/auth";
import { dateTime, humanize } from "../../shared/utils/format";
import type { Attachment, CustomerComment, CustomerTicket, SlaClockCustomer } from "../../shared/api/types";
import { Attachments, Dialog, ErrorBanner, Spinner, StageBadge, TimeAgo, useAsync } from "../../shared/components/ui";
import { useComments } from "../../shared/hooks/useComments";

export function RequestDetailPage() {
  const { key = "" } = useParams();
  const me = useMe();
  const loc = useLocation();
  const ticket = useAsync(() => api<CustomerTicket>(`/api/v1/tickets/${encodeURIComponent(key)}`), [key]);
  const comments = useComments<CustomerComment>(key);
  const files = useAsync(() => api<Attachment[]>(`/api/v1/tickets/${encodeURIComponent(key)}/attachments`), [key]);
  const isManager = me.permissions.includes("report.read");
  const sla = useAsync(
    () => (isManager ? api<SlaClockCustomer[]>(`/api/v1/tickets/${encodeURIComponent(key)}/sla`) : Promise.resolve([])),
    [key, isManager],
  );

  const [reply, setReply] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [reopenOpen, setReopenOpen] = useState(false);
  const [reopenReason, setReopenReason] = useState("");

  if (ticket.loading) return <main className="page"><Spinner /></main>;
  if (ticket.error || !ticket.data) {
    return <main className="page"><ErrorBanner error={ticket.error} /><Link to="/">Back to requests</Link></main>;
  }
  const t = ticket.data;

  async function run(fn: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      ticket.reload();
      comments.reload();
      files.reload();
      sla.reload();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  async function sendReply(e: FormEvent) {
    e.preventDefault();
    await run(async () => {
      await api(`/api/v1/tickets/${t.key}/comments`, { json: { content: reply } });
      setReply("");
    });
  }

  async function upload(fileList: FileList | null) {
    if (!fileList?.length) return;
    await run(async () => {
      for (const f of Array.from(fileList)) {
        const fd = new FormData();
        fd.append("file", f);
        await api(`/api/v1/tickets/${t.key}/attachments`, { form: fd });
      }
    });
  }

  const transition = (to_status: string, reason?: string) =>
    run(() => api(`/api/v1/tickets/${t.key}/transitions`, { json: { to_status, reason } }));

  const waiting = t.stage === "Awaiting Your Response";

  return (
    <main className="page">
      <p className="small"><Link to="/">← All requests</Link></p>
      {(loc.state as { created?: boolean } | null)?.created && (
        <div className="alert alert-info" role="status">Thanks — your request {t.key} was submitted.</div>
      )}
      <div className="page-head">
        <h1><span className="mono muted">{t.key}</span> {t.title}</h1>
      </div>
      <ErrorBanner error={error} />
      <div className="grid-2">
        <div className="stack">
          {waiting && (
            <div className="alert alert-warn" role="status">
              Our team needs more information from you. Reply below to continue — the clock resumes when you respond.
            </div>
          )}
          <section className="card stack" aria-labelledby="desc-h">
            <h2 id="desc-h">Description</h2>
            {t.description ? <Markdown text={t.description} /> : <span className="muted">No description.</span>}
            {t.business_impact && (<><h3>Business impact</h3><div className="prewrap">{t.business_impact}</div></>)}
            {t.environment_details && (<><h3>Environment</h3><div className="prewrap">{t.environment_details}</div></>)}
          </section>
          {t.resolution_summary && (
            <section className="card" aria-labelledby="res-h">
              <h2 id="res-h">Resolution</h2>
              <Markdown text={t.resolution_summary} />
            </section>
          )}
          <section className="card stack" aria-labelledby="conv-h">
            <h2 id="conv-h">Conversation</h2>
            {comments.loading && <Spinner />}
            {comments.data.length === 0 && !comments.loading && <p className="muted small">No messages yet.</p>}
            {comments.hasMore && <button className="btn btn-sm" onClick={comments.loadEarlier}>Load earlier messages</button>}
            {comments.data.map((c) => (
              <article key={c.id} className="comment">
                <header><strong>{c.author_name}</strong><span className="muted"><TimeAgo iso={c.created_at} /></span></header>
                <Markdown text={c.content} />
              </article>
            ))}
            {!["Closed", "Duplicate"].includes(t.stage) && (
              <form className="stack" onSubmit={sendReply}>
                <label className="field">
                  <span>{waiting ? "Your answer" : "Add a reply"}</span>
                  <textarea value={reply} onChange={(e) => setReply(e.target.value)} maxLength={50000} />
                </label>
                <div><button className="btn btn-primary" disabled={busy || !reply.trim()}>Send reply</button></div>
              </form>
            )}
          </section>
        </div>

        <aside className="stack">
          <section className="card">
            <dl className="meta">
              <dt>Stage</dt><dd><StageBadge stage={t.stage} /></dd>
              <dt>Type</dt><dd>{humanize(t.type)}</dd>
              <dt>Priority</dt><dd>{t.priority ? t.priority.toUpperCase() : "Not yet set"}</dd>
              <dt>Submitted</dt><dd>{dateTime(t.created_at)}</dd>
              <dt>Updated</dt><dd><TimeAgo iso={t.updated_at} /></dd>
              {t.duplicate_of_key && (<><dt>Duplicate of</dt><dd><Link to={`/tickets/${t.duplicate_of_key}`}>{t.duplicate_of_key}</Link></dd></>)}
            </dl>
          </section>
          {isManager && (sla.data?.length ?? 0) > 0 && (
            <section className="card stack" aria-labelledby="sla-h">
              <h2 id="sla-h">Service level</h2>
              {sla.data!.map((c) => (
                <div key={c.kind} className="row small">
                  <strong>{humanize(c.kind)}</strong>
                  {c.met && <span className="badge badge-ok">Met</span>}
                  {c.breached && <span className="badge badge-danger">Missed</span>}
                  {c.paused && <span className="badge">Paused</span>}
                  {c.due_at && <span className="muted">due {dateTime(c.due_at)}</span>}
                </div>
              ))}
            </section>
          )}
          {isManager && (t.stage === "Released" || t.can_reopen) && (
            <section className="card stack">
              <h2>Your confirmation</h2>
              {t.stage === "Released" && (
                <button className="btn btn-primary" disabled={busy} onClick={() => transition("closed")}>
                  ✓ Confirm the fix works
                </button>
              )}
              {t.can_reopen && (
                <button className="btn" disabled={busy} onClick={() => setReopenOpen(true)}>Reopen request</button>
              )}
            </section>
          )}
          <ItemFieldsCard ticketKey={t.key} customer canEdit={["Submitted", "Awaiting Your Response"].includes(t.stage)} />
          <RateRequest ticketKey={t.key} />
          <LinkedArticles ticketKey={t.key} />
          <section className="card stack" aria-labelledby="att-h">
            <h2 id="att-h">Attachments</h2>
            <Attachments items={files.data ?? []} onDownload={(id, n) => downloadAttachment(id, n).catch(setError)} />
            <label className="field">
              <span className="small">Add files</span>
              <input type="file" multiple disabled={busy} onChange={(e) => upload(e.target.files)} />
            </label>
          </section>
        </aside>
      </div>

      <Dialog open={reopenOpen} title={`Reopen ${t.key}`} onClose={() => setReopenOpen(false)}
              footer={<>
                <button className="btn" onClick={() => setReopenOpen(false)}>Cancel</button>
                <button className="btn btn-primary" disabled={!reopenReason.trim() || busy}
                        onClick={async () => { await transition("reopened", reopenReason.trim()); setReopenOpen(false); setReopenReason(""); }}>
                  Reopen
                </button>
              </>}>
        <p className="small muted">Requests can be reopened within 14 days of closure. Tell us what is still wrong.</p>
        <label className="field">
          <span>Reason</span>
          <textarea value={reopenReason} onChange={(e) => setReopenReason(e.target.value)} maxLength={10000} />
        </label>
      </Dialog>
    </main>
  );
}
