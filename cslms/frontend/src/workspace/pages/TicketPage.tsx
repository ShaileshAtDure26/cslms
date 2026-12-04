import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { api, downloadAttachment } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { dateTime, humanize, statusName } from "../../shared/utils/format";
import type { Attachment, Similar, SlaClockStaff, StaffComment, StaffTicket, Status, UserRow } from "../../shared/api/types";
import { Attachments, AudienceBadge, Dialog, ErrorBanner, Spinner, TimeAgo, useAsync } from "../../shared/components/ui";
import { useComments } from "../../shared/hooks/useComments";
import { RatingBadge } from "../../shared/components/Csat";
import { Markdown } from "../../shared/components/Markdown";
import { AnalysisPanel, CodePanel, DependencyPanel } from "../components/AnalysisPanel";
import { AiPanel } from "../components/AiPanel";
import { ItemFieldsCard } from "../../shared/components/CustomFields";
import { CannedPicker } from "../components/CannedPicker";
import { KbItemPanel } from "./KnowledgePage";
import { ChildrenPanel, MentionTextarea, ParentLink, PlanningPanel, TimePanel, WatchButton } from "../components/WorkItemWidgets";
import { Outcome } from "./QaPage";

type Audience = "public" | "internal";

/** Transitions whose reason is published to the customer as a comment (server rule). */
const PUBLIC_REASON: Status[] = ["rejected", "waiting_for_reporter"];
const REASON_REQUIRED: Status[] = ["rejected", "waiting_for_reporter", "reopened", "blocked"];
const BLOCK_CODES = ["third_party", "dependency", "environment", "awaiting_decision", "other"];
const RESOLUTION_CODES = ["fixed", "configuration_change", "workaround", "documentation", "cannot_reproduce", "wont_fix"];

export function TicketPage() {
  const { key = "" } = useParams();
  const me = useMe();
  const enc = encodeURIComponent(key);
  const t = useAsync(() => api<StaffTicket>(`/api/v1/tickets/${enc}`), [key]);
  const comments = useComments<StaffComment>(key);
  const files = useAsync(() => api<Attachment[]>(`/api/v1/tickets/${enc}/attachments`), [key]);
  const sla = useAsync(() => api<SlaClockStaff[]>(`/api/v1/tickets/${enc}/sla`), [key]);
  const history = useAsync(
    () => api<{ id: string; from_status: Status | null; to_status: Status; reason: string | null; created_at: string }[]>(
      `/api/v1/tickets/${enc}/transitions`),
    [key],
  );
  const [target, setTarget] = useState<Status | null>(null);
  const [error, setError] = useState<unknown>(null);

  if (t.loading && !t.data) return <main className="page"><Spinner /></main>;
  if (!t.data) return <main className="page"><ErrorBanner error={t.error} /><Link to="/">Back</Link></main>;
  const tk = t.data;
  const reloadAll = () => { t.reload(); comments.reload(); files.reload(); sla.reload(); history.reload(); };

  return (
    <main className="page">
      <p className="small">{can(me, "ticket.triage") ? <Link to="/">← Queue</Link> : <Link to="/search">← Search</Link>}</p>
      <ParentLink parentId={tk.parent_id} />
      <div className="page-head">
        <h1><span className="mono muted">{tk.key}</span> {tk.title}</h1>
        <WatchButton ticketKey={tk.key} />
      </div>
      <ErrorBanner error={error} />
      <div className="grid-2">
        <div className="stack">
          <section className="card stack">
            <div className="row">
              <span className="badge badge-info">{statusName(tk, tk.status)}</span>
              <span className="small muted">Customer sees: <strong>{tk.customer_stage}</strong></span>
            </div>
            {tk.description ? <Markdown text={tk.description} linkKeys /> : <span className="muted">No description.</span>}
            {tk.business_impact && (<><h3>Business impact</h3><div className="prewrap">{tk.business_impact}</div></>)}
            {tk.environment_details && (<><h3>Environment</h3><div className="prewrap">{tk.environment_details}</div></>)}
            {tk.status_reason && <p className="small muted">Last transition reason: {tk.status_reason}</p>}
          </section>
          <ChildrenPanel ticket={tk} />

          {(["triaged", "in_analysis", "pending_ccb"].includes(tk.status) || tk.arch_risk_score > 0 ||
            can(me, "requirement.manage")) && !["subtask", "task"].includes(tk.type) && (
            <AnalysisPanel ticket={tk} onChanged={reloadAll} />
          )}
          <section className="card stack" aria-labelledby="thread-h">
            <h2 id="thread-h">Conversation &amp; internal notes</h2>
            {comments.data.length === 0 && !comments.loading && <p className="muted small">No comments yet.</p>}
            {comments.hasMore && <button className="btn btn-sm" onClick={comments.loadEarlier}>Load earlier comments</button>}
            {comments.data.map((c) => (
              <article key={c.id} className={`comment ${c.audience === "internal" ? "internal" : ""}`}>
                <header>
                  <strong>{c.author_name}</strong>
                  <AudienceBadge audience={c.audience} />
                  <span className="muted"><TimeAgo iso={c.created_at} /></span>
                </header>
                <Markdown text={c.content} linkKeys />
              </article>
            ))}
            <Composer ticketKey={tk.key} projectId={tk.project_id} onPosted={() => { comments.reload(); sla.reload(); t.reload(); }} />
          </section>

          <section className="card stack" aria-labelledby="hist-h">
            <h2 id="hist-h">History</h2>
            <ol className="small stack" style={{ paddingLeft: "1.2rem", margin: 0 }}>
              {history.data?.map((h) => (
                <li key={h.id}>
                  {h.from_status ? `${statusName(tk, h.from_status)} → ` : ""}<strong>{statusName(tk, h.to_status)}</strong>
                  {h.reason && <span className="muted"> — {h.reason}</span>}
                  <span className="muted"> · {dateTime(h.created_at)}</span>
                </li>
              ))}
            </ol>
          </section>
        </div>

        <aside className="stack">
          <section className="card stack" aria-labelledby="act-h">
            <h2 id="act-h">Actions</h2>
            {tk.allowed_transitions.length === 0 && <p className="small muted">No transitions available for your role.</p>}
            <div className="row">
              {tk.allowed_transitions.map((s) => (
                <button key={s} className={`btn btn-sm ${s === "rejected" ? "btn-danger" : ""}`} onClick={() => setTarget(s)}>
                  → {statusName(tk, s)}
                </button>
              ))}
            </div>
          </section>
          <ItemFieldsCard ticketKey={tk.key} canEdit={can(me, "ticket.update")} staffOrgId={me.organization_id} />
          <AiPanel ticketKey={tk.key} />
          <PlanningPanel ticket={tk} onChanged={t.reload} />
          <section className="card">
            <dl className="meta">
              <dt>Type</dt><dd>{humanize(tk.type)}</dd>
              <dt>Severity</dt><dd>{tk.severity ? humanize(tk.severity) : "unset"}</dd>
              <dt>Priority</dt><dd>{tk.priority?.toUpperCase() ?? "unset"}</dd>
              <dt>Risk score</dt><dd>{tk.arch_risk_score}{tk.is_breaking_change && <span className="badge badge-warn"> breaking</span>}</dd>
              <dt>Fix version</dt><dd>{tk.fix_version ?? "—"}</dd>
              <dt>Story points</dt><dd>{tk.story_points ? Number(tk.story_points) : "—"}</dd>
              <dt>Created</dt><dd>{dateTime(tk.created_at)}</dd>
            </dl>
          </section>
          <SlaPanel clocks={sla.data ?? []} />
          <RatingBadge ticketKey={tk.key} />
          <TimePanel ticketKey={tk.key} />
          <DependencyPanel ticket={tk} />
          <CodePanel ticket={tk} />
          <KbItemPanel ticketKey={tk.key} projectId={tk.project_id} />
          <TestsPanel ticketKey={tk.key} version={tk.version} />
          {can(me, "ticket.triage") && ["new", "triaged", "reopened"].includes(tk.status) && (
            <Duplicates ticketKey={tk.key} onPick={() => setTarget("duplicate")} />
          )}
          <section className="card stack" aria-labelledby="att-h">
            <h2 id="att-h">Attachments</h2>
            <Attachments items={files.data ?? []} onDownload={(id, n) => downloadAttachment(id, n).catch(setError)} />
            <StaffUpload ticketKey={tk.key} onDone={files.reload} onError={setError} />
          </section>
        </aside>
      </div>
      {target && (
        <TransitionDialog ticket={tk} target={target} orgId={me.organization_id}
                          onClose={() => setTarget(null)} onDone={() => { setTarget(null); reloadAll(); }} />
      )}
    </main>
  );
}

function SlaPanel({ clocks }: { clocks: SlaClockStaff[] }) {
  if (!clocks.length) return null;
  return (
    <section className="card stack" aria-labelledby="sla-h">
      <h2 id="sla-h">SLA</h2>
      {clocks.map((c) => {
        const pct = Math.min(100, c.percent);
        const tone = c.breached_at ? "danger" : pct >= 75 ? "warn" : "";
        return (
          <div key={c.kind} className="stack">
            <div className="row small">
              <strong>{humanize(c.kind)}</strong>
              <span className="badge">{humanize(c.status)}</span>
              {c.paused && <span className="badge badge-warn">paused</span>}
            </div>
            <div className={`sla-bar ${tone}`} role="progressbar" aria-valuenow={Math.round(pct)} aria-valuemin={0}
                 aria-valuemax={100} aria-label={`${humanize(c.kind)} elapsed`}>
              <div style={{ width: `${pct}%` }} />
            </div>
            <div className="small muted">
              {Math.round(c.percent)}% of {Math.round(c.target_seconds / 60)} min
              {c.due_at && <> · due {dateTime(c.due_at)}</>}
            </div>
          </div>
        );
      })}
    </section>
  );
}

function Duplicates({ ticketKey, onPick }: { ticketKey: string; onPick: () => void }) {
  const d = useAsync(() => api<Similar[]>(`/api/v1/tickets/${ticketKey}/duplicates?limit=5`), [ticketKey]);
  if (!d.data?.length) return null;
  return (
    <section className="card stack" aria-labelledby="dup-h">
      <h2 id="dup-h">Possible duplicates</h2>
      <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {d.data.map((s) => (
          <li key={s.id}><Link to={`/tickets/${s.key}`}>{s.key}</Link> {s.title} <span className="muted">({Math.round(s.score * 100)}%)</span></li>
        ))}
      </ul>
      <button className="btn btn-sm" onClick={onPick}>Mark as duplicate…</button>
    </section>
  );
}

function Composer({ ticketKey, projectId, onPosted }: { ticketKey: string; projectId: string; onPosted: () => void }) {
  const [text, setText] = useState("");
  const [mentions, setMentions] = useState<string[]>([]);
  const [audience, setAudience] = useState<Audience | null>(null);   // no default (COM-02)
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function post() {
    setBusy(true);
    setError(null);
    try {
      await api(`/api/v1/tickets/${ticketKey}/comments`, { json: { content: text, audience, mentions } });
      setText("");
      setAudience(null);
      onPosted();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
      setConfirm(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (audience === "public") setConfirm(true);
    else post();
  }

  return (
    <form className="stack" onSubmit={submit}>
      <ErrorBanner error={error} />
      <div className="row">
        <span className="small"><strong>Audience:</strong></span>
        <div className="audience-toggle" role="group" aria-label="Comment audience">
          <button type="button" className="int" aria-pressed={audience === "internal"} onClick={() => setAudience("internal")}>
            🔒 Internal note
          </button>
          <button type="button" className="pub" aria-pressed={audience === "public"} onClick={() => setAudience("public")}>
            Reply to customer
          </button>
        </div>
      </div>
      <CannedPicker ticketKey={ticketKey} projectId={projectId}
                    onInsert={(body, aud) => { setText((t) => (t.trim() ? `${t}\n\n${body}` : body)); setAudience(aud); }} />
      <MentionTextarea label="Message" value={text} onChange={setText} onMentions={setMentions}
                       placeholder={audience === "public" ? "Visible to the customer…" : "Choose an audience, then write…"} />
      <div><button className="btn btn-primary" disabled={busy || !text.trim() || !audience}>
        {audience === "public" ? "Send to customer…" : "Add internal note"}
      </button></div>
      <Dialog open={confirm} title="Send to the customer?" onClose={() => setConfirm(false)}
              footer={<>
                <button type="button" className="btn" onClick={() => setConfirm(false)}>Cancel</button>
                <button type="button" className="btn btn-primary" disabled={busy} onClick={post}>Send</button>
              </>}>
        <div className="alert alert-warn">This message will be visible to the customer and e-mailed to them.</div>
        <div className="comment"><Markdown text={text} /></div>
      </Dialog>
    </form>
  );
}

function StaffUpload({ ticketKey, onDone, onError }: { ticketKey: string; onDone: () => void; onError: (e: unknown) => void }) {
  const [audience, setAudience] = useState<Audience>("internal");
  return (
    <div className="stack">
      <div className="row small">
        <label className="row"><input type="radio" checked={audience === "internal"} onChange={() => setAudience("internal")} /> Internal</label>
        <label className="row"><input type="radio" checked={audience === "public"} onChange={() => setAudience("public")} /> Customer-visible</label>
      </div>
      <input type="file" aria-label="Upload attachment" onChange={async (e) => {
        const f = e.target.files?.[0];
        if (!f) return;
        const fd = new FormData();
        fd.append("file", f);
        fd.append("audience", audience);
        try { await api(`/api/v1/tickets/${ticketKey}/attachments`, { form: fd }); onDone(); }
        catch (err) { onError(err); }
        e.target.value = "";
      }} />
    </div>
  );
}

export function TransitionDialog({ ticket, target, orgId, onClose, onDone }: {
  ticket: StaffTicket; target: Status; orgId: string; onClose: () => void; onDone: () => void;
}) {
  const needsUsers = target === "assigned";
  const users = useAsync(
    () => (needsUsers ? api<UserRow[]>(`/api/v1/users?organization_id=${orgId}&limit=100`) : Promise.resolve([])),
    [needsUsers, orgId],
  );
  const envs = useAsync(
    () => (target === "in_verification"
      ? api<{ id: string; name: string; kind: string }[]>(`/api/v1/projects/${ticket.project_id}/environments`)
      : Promise.resolve([])),
    [target, ticket.project_id],
  );
  const dups = useAsync(
    () => (target === "duplicate" ? api<Similar[]>(`/api/v1/tickets/${ticket.key}/duplicates`) : Promise.resolve([])),
    [target, ticket.key],
  );
  const [f, setF] = useState<Record<string, string>>({
    severity: ticket.severity ?? "", priority: ticket.priority ?? "", assignee_id: ticket.assignee_id ?? "",
    fix_version: ticket.fix_version ?? "", resolution_code: ticket.resolution_code ?? "",
    customer_resolution_summary: ticket.customer_resolution_summary ?? "",
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const set = (k: string) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  async function submit() {
    setBusy(true);
    setError(null);
    const body: Record<string, unknown> = { to_status: target, reason: f.reason?.trim() || null };
    const pick = (k: string) => { if (f[k]) body[k] = f[k]; };
    if (target === "triaged") { pick("severity"); pick("priority"); }
    if (target === "assigned") pick("assignee_id");
    if (target === "duplicate") pick("canonical_ticket_id");
    if (target === "blocked") pick("blocked_reason_code");
    if (target === "resolved") { pick("fix_version"); pick("resolution_code"); pick("customer_resolution_summary"); }
    if (target === "in_verification") pick("target_environment_id");
    try {
      await api(`/api/v1/tickets/${ticket.key}/transitions`, { json: body });
      onDone();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const reasonRequired = REASON_REQUIRED.includes(target);
  return (
    <Dialog open title={`${statusName(ticket, ticket.status)} → ${statusName(ticket, target)}`} onClose={onClose}
            footer={<>
              <button className="btn" onClick={onClose}>Cancel</button>
              <button className="btn btn-primary" disabled={busy || (reasonRequired && !f.reason?.trim())} onClick={submit}>
                {busy ? "Applying…" : "Apply"}
              </button>
            </>}>
      <ErrorBanner error={error} />
      {target === "triaged" && (
        <div className="form-grid">
          <label className="field"><span>Severity <span className="hint">(impact)</span></span>
            <select value={f.severity} onChange={set("severity")}>
              <option value="">Select…</option>
              {["critical", "high", "medium", "low"].map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
            </select></label>
          <label className="field"><span>Priority <span className="hint">(urgency)</span></span>
            <select value={f.priority} onChange={set("priority")}>
              <option value="">Select…</option>
              {["p1", "p2", "p3", "p4"].map((p) => <option key={p} value={p}>{p.toUpperCase()}</option>)}
            </select></label>
        </div>
      )}
      {target === "assigned" && (
        <label className="field"><span>Assignee</span>
          <select value={f.assignee_id} onChange={set("assignee_id")}>
            <option value="">Select…</option>
            {(users.data ?? []).filter((u) => u.kind === "staff" && u.status === "active").map((u) => (
              <option key={u.id} value={u.id}>{u.display_name} ({u.email})</option>))}
          </select></label>
      )}
      {target === "duplicate" && (
        <label className="field"><span>Duplicate of</span>
          <select value={f.canonical_ticket_id ?? ""} onChange={set("canonical_ticket_id")}>
            <option value="">Select the canonical item…</option>
            {(dups.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.key} — {d.title}</option>)}
          </select></label>
      )}
      {target === "blocked" && (
        <label className="field"><span>Blocked reason</span>
          <select value={f.blocked_reason_code ?? ""} onChange={set("blocked_reason_code")}>
            <option value="">Select…</option>
            {BLOCK_CODES.map((c) => <option key={c} value={c}>{humanize(c)}</option>)}
          </select></label>
      )}
      {target === "resolved" && (
        <div className="form-grid">
          <label className="field"><span>Fix version</span><input value={f.fix_version} onChange={set("fix_version")} /></label>
          <label className="field"><span>Resolution</span>
            <select value={f.resolution_code} onChange={set("resolution_code")}>
              <option value="">Select…</option>
              {RESOLUTION_CODES.map((c) => <option key={c} value={c}>{humanize(c)}</option>)}
            </select></label>
          <label className="field full"><span>Customer-visible summary</span>
            <textarea value={f.customer_resolution_summary} onChange={set("customer_resolution_summary")} /></label>
          <p className="small muted full">Requires a linked, merged pull request (DEV-05).</p>
        </div>
      )}
      {target === "in_verification" && (
        <label className="field"><span>Target QA environment</span>
          <select value={f.target_environment_id ?? ""} onChange={set("target_environment_id")}>
            <option value="">Select…</option>
            {(envs.data ?? []).map((e) => <option key={e.id} value={e.id}>{e.name} ({e.kind})</option>)}
          </select></label>
      )}
      <label className="field">
        <span>Reason {reasonRequired ? "" : <span className="hint">(optional)</span>}</span>
        <textarea value={f.reason ?? ""} onChange={set("reason")} maxLength={10000} style={{ minHeight: "4rem" }} />
      </label>
      {PUBLIC_REASON.includes(target) && (
        <div className="alert alert-warn small">The reason will be sent to the customer as a reply.</div>
      )}
    </Dialog>
  );
}

function TestsPanel({ ticketKey, version }: { ticketKey: string; version: number }) {
  const t = useAsync(() => api<{ id: string; key: string; title: string; last_outcome: string | null }[]>(
    `/api/v1/tickets/${ticketKey}/tests`), [ticketKey, version]);
  if (!t.data?.length) return null;
  return (
    <section className="card stack" aria-labelledby="tests-h">
      <h2 id="tests-h">Tests</h2>
      <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
        {t.data.map((c) => <li key={c.id}><span className="mono">{c.key}</span> {c.title} <Outcome o={c.last_outcome} /></li>)}
      </ul>
    </section>
  );
}
