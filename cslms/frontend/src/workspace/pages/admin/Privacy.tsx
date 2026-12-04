import { useEffect, useState } from "react";
import { api } from "../../../shared/api/api";
import { dateTime } from "../../../shared/utils/format";
import { Dialog, ErrorBanner, useAsync } from "../../../shared/components/ui";

interface PrivacyState { erased_at: string | null; user_hold: string | null; org_hold: string | null }

/** Legal hold and right-to-erasure controls for one person (platform administrators). */
export function UserPrivacy({ userId, email, onChanged }: { userId: string; email: string; onChanged: () => void }) {
  const st = useAsync(() => api<PrivacyState>(`/api/v1/users/${userId}/privacy`), [userId]);
  const [hold, setHold] = useState("");
  const [erasing, setErasing] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const s = st.data;
  if (!s) return null;
  if (s.erased_at) return <p className="small"><span className="badge">erased</span> Personal data erased on {dateTime(s.erased_at)}.</p>;
  const setUserHold = (reason: string | null) => api(`/api/v1/users/${userId}/legal-hold`, { method: "PUT", json: { reason } })
    .then(() => { setHold(""); st.reload(); }, setError);
  return (
    <div className="stack small" style={{ borderTop: "1px solid var(--border)", paddingTop: "0.6rem" }}>
      <strong>Privacy</strong>
      <ErrorBanner error={error} />
      {s.org_hold && <span><span className="badge badge-warn">legal hold</span> on the whole organization: {s.org_hold}</span>}
      {s.user_hold ? (
        <span><span className="badge badge-warn">legal hold</span> {s.user_hold}{" "}
          <button className="btn btn-sm" onClick={() => setUserHold(null)}>Lift hold</button></span>
      ) : (
        <div className="row">
          <input aria-label="Legal hold reason" placeholder="Legal hold reason (e.g. litigation reference)" value={hold}
                 onChange={(e) => setHold(e.target.value)} style={{ flex: 1 }} />
          <button className="btn btn-sm" disabled={hold.trim().length < 5} onClick={() => setUserHold(hold.trim())}>Place hold</button>
        </div>
      )}
      <div><button className="btn btn-sm btn-danger" disabled={!!(s.user_hold || s.org_hold)} onClick={() => setErasing(true)}>
        Erase personal data…</button>
        {(s.user_hold || s.org_hold) && <span className="muted"> Blocked while a legal hold applies.</span>}</div>
      {erasing && <EraseDialog userId={userId} email={email} onClose={() => setErasing(false)}
                               onDone={() => { setErasing(false); st.reload(); onChanged(); }} />}
    </div>
  );
}

function EraseDialog({ userId, email, onClose, onDone }: { userId: string; email: string; onClose: () => void; onDone: () => void }) {
  const [confirm, setConfirm] = useState("");
  const [reason, setReason] = useState("");
  const [redact, setRedact] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const ok = confirm.trim().toLowerCase() === email.toLowerCase() && reason.trim().length >= 5;
  const go = async () => {
    setBusy(true); setError(null);
    try { await api(`/api/v1/users/${userId}/erase`, { json: { confirm_email: confirm.trim(), reason: reason.trim(), redact_comments: redact } }); onDone(); }
    catch (e) { setError(e); setBusy(false); }
  };
  return (
    <Dialog open title="Erase personal data" onClose={onClose}
            footer={<><button className="btn" onClick={onClose}>Cancel</button>
              <button className="btn btn-danger" disabled={!ok || busy} onClick={go}>{busy ? "Erasing…" : "Erase permanently"}</button></>}>
      <div className="stack">
        <div className="alert alert-warn small">
          This cannot be undone. The account is anonymised: name, e-mail, password, two-factor and single sign-on links,
          sessions, notifications and saved filters are removed. Requests and time records are kept as business records
          under an anonymous author. The audit log is kept unchanged as required for legal obligations.
        </div>
        <ErrorBanner error={error} />
        <label className="field"><span>Type the person's e-mail to confirm: <strong>{email}</strong></span>
          <input value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" /></label>
        <label className="field"><span>Reason <span className="hint">— e.g. request reference</span></span>
          <input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={200} /></label>
        <label className="row small"><input type="checkbox" checked={redact} onChange={(e) => setRedact(e.target.checked)} />
          Also remove the text of comments this person wrote</label>
      </div>
    </Dialog>
  );
}

/** Legal hold for a whole organisation. */
export function OrgHold({ orgId, current, onChanged }: { orgId: string; current: string | null; onChanged: () => void }) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<unknown>(null);
  const put = (r: string | null) => api(`/api/v1/organizations/${orgId}/legal-hold`, { method: "PUT", json: { reason: r } })
    .then(() => { setReason(""); onChanged(); }, setError);
  return (
    <div className="stack small">
      <ErrorBanner error={error} />
      {current ? (
        <span><span className="badge badge-warn">legal hold</span> {current} <button className="btn btn-sm" onClick={() => put(null)}>Lift</button></span>
      ) : (
        <div className="row">
          <input aria-label="Organization legal hold reason" placeholder="Legal hold reason" value={reason} onChange={(e) => setReason(e.target.value)} style={{ flex: 1 }} />
          <button className="btn btn-sm" disabled={reason.trim().length < 5} onClick={() => put(reason.trim())}>Place legal hold</button>
        </div>
      )}
      <span className="muted">A legal hold blocks erasure and automatic retention for everyone in this organization.</span>
    </div>
  );
}

interface Retention { session_days: number; notification_days: number; token_days: number; deactivated_user_days: number }

export function RetentionCard() {
  const s = useAsync(() => api<{ retention: Retention }>("/api/v1/settings"), []);
  const [d, setD] = useState<Retention | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => { if (s.data) setD({ ...s.data.retention }); }, [s.data]);
  if (!d) return null;
  const num = (k: keyof Retention) => (e: { target: { value: string } }) => setD({ ...d, [k]: Number(e.target.value) });
  const save = () => { setError(null); setMsg(null);
    api("/api/v1/settings/retention", { method: "PUT", json: d }).then(() => setMsg("Retention policy saved."), setError); };
  return (
    <section className="card stack" aria-labelledby="ret-h">
      <h2 id="ret-h">Data retention</h2>
      <p className="small muted" style={{ margin: 0 }}>Applied hourly by the background worker. People or organizations under legal hold are never touched.
        Requests, releases and the audit log are business records and are not deleted automatically.</p>
      <ErrorBanner error={error} />
      {msg && <div className="alert alert-info small" role="status">{msg}</div>}
      <div className="form-grid">
        <label className="field"><span>Ended sign-in sessions (days)</span><input type="number" min={7} value={d.session_days} onChange={num("session_days")} /></label>
        <label className="field"><span>Sent notifications (days)</span><input type="number" min={30} value={d.notification_days} onChange={num("notification_days")} /></label>
        <label className="field"><span>Used or expired invitation and reset links (days)</span><input type="number" min={1} value={d.token_days} onChange={num("token_days")} /></label>
        <label className="field"><span>Anonymise people deactivated for (days) <span className="hint">— 0 = never</span></span>
          <input type="number" min={0} value={d.deactivated_user_days} onChange={num("deactivated_user_days")} /></label>
      </div>
      <div><button className="btn btn-primary" onClick={save}>Save retention policy</button></div>
    </section>
  );
}
