import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../../shared/api/api";
import { can, useMe } from "../../shared/auth/auth";
import { humanize } from "../../shared/utils/format";
import { Dialog, ErrorBanner, useAsync } from "../../shared/components/ui";

interface Summary {
  rows: number; would_create?: number; created?: number; skipped_already_imported: number;
  errors: { row: number; error: string }[]; by_type: Record<string, number>; by_status: Record<string, number>;
  preview?: { display_key: string; title: string; type: string; status: string; priority: string | null; labels: string[] }[];
  created_keys?: { source_key: string; key: string }[]; linked_parents?: number;
}

const FIELDS: { key: string; label: string; hints: string[] }[] = [
  { key: "title", label: "Title (required)", hints: ["title", "summary", "name", "subject"] },
  { key: "description", label: "Description", hints: ["description", "details", "body"] },
  { key: "type", label: "Type", hints: ["type", "issue type", "kind"] },
  { key: "priority", label: "Priority", hints: ["priority", "severity"] },
  { key: "status", label: "Status", hints: ["status", "state"] },
  { key: "labels", label: "Labels", hints: ["labels", "tags"] },
  { key: "external_key", label: "Source ID (prevents duplicates)", hints: ["id", "key", "ref", "issue key"] },
  { key: "parent_key", label: "Parent's source ID", hints: ["parent", "parent id", "parent key"] },
  { key: "story_points", label: "Story points", hints: ["story points", "points", "estimate"] },
  { key: "comments", label: "Comments", hints: ["comment", "comments"] },
];

/** First CSV record only (handles quotes), to offer column names for mapping. */
export function csvHeader(text: string): string[] {
  const out: string[] = [];
  let cur = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) {
      if (c === '"' && text[i + 1] === '"') { cur += '"'; i++; } else if (c === '"') q = false; else cur += c;
    } else if (c === '"') q = true;
    else if (c === ",") { out.push(cur.trim()); cur = ""; }
    else if (c === "\n" || c === "\r") break;
    else cur += c;
  }
  out.push(cur.trim());
  return out.map((h) => h.replace(/^﻿/, "")).filter(Boolean);
}

export function suggestMapping(headers: string[]): Record<string, string> {
  const m: Record<string, string> = {};
  for (const f of FIELDS) {
    const hit = headers.find((h) => f.hints.includes(h.toLowerCase()));
    if (hit) m[f.key] = hit;
  }
  return m;
}

export function ImportDialog({ projectId, onClose }: { projectId: string; onClose: () => void }) {
  const me = useMe();
  const orgs = useAsync(() => (can(me, "project.manage") ? api<{ id: string; name: string; kind: string }[]>("/api/v1/organizations?limit=100")
                                                          : Promise.resolve([])), []);
  const [source, setSource] = useState<"jira" | "csv">("jira");
  const [file, setFile] = useState<File | null>(null);
  const [headers, setHeaders] = useState<string[]>([]);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [org, setOrg] = useState("");
  const [dry, setDry] = useState<Summary | null>(null);
  const [done, setDone] = useState<Summary | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function pick(f: File | null) {
    setFile(f); setDry(null); setDone(null); setError(null);
    if (!f) return;
    const h = csvHeader(await f.slice(0, 64 * 1024).text());
    setHeaders(h);
    setMapping(suggestMapping(h));
    if (h.includes("Issue key") && h.includes("Issue Type")) setSource("jira");
  }
  async function run(dryRun: boolean) {
    if (!file) return;
    setBusy(true); setError(null);
    const fd = new FormData();
    fd.append("file", file);
    fd.append("source", source);
    fd.append("dry_run", String(dryRun));
    if (source === "csv") fd.append("mapping", JSON.stringify(mapping));
    if (org) fd.append("organization_id", org);
    try {
      const r = await api<Summary>(`/api/v1/projects/${projectId}/import`, { method: "POST", form: fd });
      if (dryRun) setDry(r); else setDone(r);
    } catch (e) { setError(e); } finally { setBusy(false); }
  }
  const counts = (o: Record<string, number>) => Object.entries(o).map(([k, v]) => `${v} ${humanize(k).toLowerCase()}`).join(", ") || "none";

  return (
    <Dialog open title="Import work items" onClose={onClose}
            footer={done ? <button className="btn btn-primary" onClick={onClose}>Close</button> : <>
              <button className="btn" onClick={onClose}>Cancel</button>
              <button className="btn" disabled={!file || busy || (source === "csv" && !mapping.title)} onClick={() => run(true)}>
                {busy && !dry ? "Checking…" : "Check file"}</button>
              <button className="btn btn-primary" disabled={!dry || busy || !(dry.would_create ?? 0)} onClick={() => run(false)}>
                {busy && dry ? "Importing…" : `Import ${dry?.would_create ?? ""} items`}</button></>}>
      <div className="stack">
        <ErrorBanner error={error} />
        {done ? (
          <div className="stack">
            <div className="alert alert-info" role="status">Imported {done.created} items
              {done.linked_parents ? `, ${done.linked_parents} linked to their parent` : ""}.
              {done.skipped_already_imported ? ` ${done.skipped_already_imported} were already imported and skipped.` : ""}</div>
            <ul className="small" style={{ margin: 0, paddingLeft: "1.1rem", maxHeight: 220, overflow: "auto" }}>
              {done.created_keys?.map((c) => <li key={c.key}>{c.source_key} → <Link className="mono" to={`/tickets/${c.key}`} onClick={onClose}>{c.key}</Link></li>)}
            </ul>
          </div>
        ) : (
          <>
            <div className="form-grid">
              <label className="field"><span>Source</span>
                <select value={source} onChange={(e) => { setSource(e.target.value as "jira" | "csv"); setDry(null); }}>
                  <option value="jira">Jira (CSV export, all fields)</option><option value="csv">Other CSV file</option></select></label>
              {can(me, "project.manage") && (
                <label className="field"><span>Import into</span>
                  <select value={org} onChange={(e) => { setOrg(e.target.value); setDry(null); }}>
                    <option value="">Internal engineering work</option>
                    {orgs.data?.filter((o) => o.kind === "customer").map((o) => <option key={o.id} value={o.id}>Customer: {o.name}</option>)}
                  </select></label>
              )}
              <label className="field full"><span>File <span className="hint">— UTF-8 CSV, up to 5,000 rows</span></span>
                <input type="file" accept=".csv,text/csv" onChange={(e) => pick(e.target.files?.[0] ?? null)} /></label>
            </div>
            {source === "jira" && <p className="small muted" style={{ margin: 0 }}>In Jira: Filters → Export → <em>Export Excel CSV (all fields)</em>.
              Types, priorities, statuses, labels, parent links, story points and comments are mapped automatically.</p>}
            {source === "csv" && headers.length > 0 && (
              <div className="form-grid">
                {FIELDS.map((f) => (
                  <label key={f.key} className="field"><span>{f.label}</span>
                    <select value={mapping[f.key] ?? ""} onChange={(e) => { setMapping({ ...mapping, [f.key]: e.target.value }); setDry(null); }}>
                      <option value="">— not imported —</option>{headers.map((h) => <option key={h} value={h}>{h}</option>)}</select></label>
                ))}
              </div>
            )}
            {dry && (
              <div className="stack small">
                <div className="alert alert-info">{dry.rows} rows: <strong>{dry.would_create} to import</strong>
                  {dry.skipped_already_imported ? `, ${dry.skipped_already_imported} already imported` : ""}
                  {dry.errors.length ? `, ${dry.errors.length} with problems` : ""}. Types: {counts(dry.by_type)}. Statuses: {counts(dry.by_status)}.</div>
                {dry.errors.length > 0 && <ul style={{ margin: 0, paddingLeft: "1.1rem" }}>
                  {dry.errors.slice(0, 10).map((e) => <li key={e.row}>Row {e.row}: {e.error}</li>)}</ul>}
                <table className="list small">
                  <thead><tr><th>Source</th><th>Title</th><th>Type</th><th>Status</th><th>Priority</th></tr></thead>
                  <tbody>{dry.preview?.slice(0, 8).map((p) => (
                    <tr key={p.display_key}><td className="mono">{p.display_key}</td><td>{p.title}</td><td>{humanize(p.type)}</td>
                      <td>{humanize(p.status)}</td><td>{p.priority?.toUpperCase() ?? "—"}</td></tr>))}</tbody>
                </table>
                <p className="muted" style={{ margin: 0 }}>Imported items get new keys, keep their original key in the description and history,
                  and their comments become internal notes. Importing the same file again skips items already imported.</p>
              </div>
            )}
          </>
        )}
      </div>
    </Dialog>
  );
}
