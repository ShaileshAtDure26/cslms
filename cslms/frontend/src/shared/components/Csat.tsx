/** Phase 9.3 — customer satisfaction: the requester rates (portal); staff see the rating (workspace). */
import { useEffect, useRef, useState } from "react";
import { api } from "../api/api";
import { dateTime } from "../utils/format";
import { ErrorBanner, useAsync } from "./ui";

interface Rating { rating: { rating: number; comment: string; created_at: string; updated_at: string } | null; can_rate: boolean }
const LABELS = ["", "Very poor", "Poor", "Okay", "Good", "Excellent"];

function Stars({ value }: { value: number }) {
  return <span aria-label={`${value} out of 5`} className="stars">{"★".repeat(value)}<span className="muted">{"★".repeat(5 - value)}</span></span>;
}

export function RateRequest({ ticketKey }: { ticketKey: string }) {
  const r = useAsync(() => api<Rating>(`/api/v1/tickets/${ticketKey}/satisfaction`), [ticketKey]);
  const [pick, setPick] = useState(0);
  const [comment, setComment] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [thanks, setThanks] = useState(false);
  const ref = useRef<HTMLElement>(null);
  useEffect(() => { if (r.data && window.location.hash === "#rate") ref.current?.scrollIntoView({ behavior: "smooth" }); }, [r.data]);
  if (!r.data || (!r.data.can_rate && !r.data.rating)) return null;
  const current = r.data.rating;
  const submit = (rating: number) => api(`/api/v1/tickets/${ticketKey}/satisfaction`, { method: "PUT", json: { rating, comment } })
    .then(() => { setThanks(true); r.reload(); }, setError);
  return (
    <section ref={ref} id="rate" className="card stack" aria-labelledby="csat-h">
      <h2 id="csat-h">How did we do?</h2>
      <ErrorBanner error={error} />
      {current && !r.data.can_rate ? (
        <p className="small" style={{ margin: 0 }}>You rated this request <Stars value={current.rating} /> {LABELS[current.rating]}. Thank you.</p>
      ) : (
        <>
          {thanks && <div className="alert alert-info small" role="status">Thank you for your feedback.</div>}
          <div className="row" role="radiogroup" aria-label="Rating">
            {[1, 2, 3, 4, 5].map((n) => (
              <button key={n} type="button" role="radio" aria-checked={(pick || current?.rating) === n} aria-label={`${n}: ${LABELS[n]}`}
                      className={`star-btn ${(pick || current?.rating || 0) >= n ? "on" : ""}`} onClick={() => setPick(n)}>★</button>
            ))}
            <span className="small muted">{LABELS[pick || current?.rating || 0]}</span>
          </div>
          <label className="field"><span className="small">Anything we could do better? <span className="hint">(optional)</span></span>
            <textarea rows={2} maxLength={2000} value={comment} onChange={(e) => setComment(e.target.value)} /></label>
          <div><button className="btn btn-primary btn-sm" disabled={!pick} onClick={() => submit(pick)}>
            {current ? "Update rating" : "Send rating"}</button></div>
        </>
      )}
    </section>
  );
}

export function RatingBadge({ ticketKey }: { ticketKey: string }) {
  const r = useAsync(() => api<Rating>(`/api/v1/tickets/${ticketKey}/satisfaction`), [ticketKey]);
  const c = r.data?.rating;
  if (!c) return null;
  return (
    <section className="card stack small" aria-label="Customer satisfaction">
      <strong>Customer satisfaction</strong>
      <span><Stars value={c.rating} /> {LABELS[c.rating]} · {dateTime(c.updated_at)}</span>
      {c.comment && <q>{c.comment}</q>}
    </section>
  );
}
