import { useId, useState } from "react";

export interface BurnPoint {
  date: string;
  remaining: number;
  ideal: number;
  future: boolean;
}

const W = 640;
const H = 240;
const M = { top: 16, right: 72, bottom: 28, left: 40 };

/**
 * Sprint burn-down: one data series (Remaining, palette slot 1, solid 2px line + 8px markers)
 * against a reference line (Ideal, neutral ink, dashed) — identity is carried by colour AND
 * dash pattern AND direct end labels, so it never relies on colour alone.
 * Hover: per-day hit columns wider than the marks show a tooltip. A table view is always available.
 */
export function Burndown({ series, committed }: { series: BurnPoint[]; committed: number }) {
  const [hover, setHover] = useState<number | null>(null);
  const titleId = useId();
  if (!series.length) return null;
  const iw = W - M.left - M.right;
  const ih = H - M.top - M.bottom;
  // Integer "nice" ticks: step = 1, 2, 5 × 10^n so labels never show fractions of a point.
  const raw = Math.max(committed, 1) / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * mag).find((v) => v >= raw)!;
  const max = Math.ceil(Math.max(committed, 1) / step) * step;
  const x = (i: number) => M.left + (series.length === 1 ? iw / 2 : (i * iw) / (series.length - 1));
  const y = (v: number) => M.top + ih - (v / max) * ih;
  const actual = series.map((p, i) => ({ ...p, i })).filter((p) => !p.future);
  const path = (pts: { i: number; v: number }[]) => pts.map((p, k) => `${k ? "L" : "M"}${x(p.i)},${y(p.v)}`).join(" ");
  const ticks = Array.from({ length: Math.round(max / step) + 1 }, (_, k) => +(k * step).toFixed(2));
  const labelEvery = Math.ceil(series.length / 7);
  const last = actual[actual.length - 1];
  const fmtDate = (d: string) => new Date(d + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric" });

  return (
    <figure className="viz-root" aria-labelledby={titleId}>
      <figcaption id={titleId} className="row small">
        <strong>Burn-down</strong>
        <span className="legend-item"><span className="swatch swatch-series1" aria-hidden="true" /> Remaining points</span>
        <span className="legend-item"><span className="swatch swatch-ideal" aria-hidden="true" /> Ideal</span>
      </figcaption>
      <div className="viz-wrap">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Burn-down: ${last?.remaining ?? committed} of ${committed} points remaining`}
             onMouseLeave={() => setHover(null)}>
          {ticks.map((t) => (
            <g key={t}>
              <line className="viz-grid" x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} />
              <text className="viz-axis" x={M.left - 6} y={y(t)} dy="0.32em" textAnchor="end">{t}</text>
            </g>
          ))}
          {series.map((p, i) => (i % labelEvery === 0 || i === series.length - 1) && (
            <text key={p.date} className="viz-axis" x={x(i)} y={H - 8} textAnchor="middle">{fmtDate(p.date)}</text>
          ))}
          <path className="viz-ideal" d={path(series.map((p, i) => ({ i, v: p.ideal })))} />
          {actual.length > 0 && <path className="viz-line" d={path(actual.map((p) => ({ i: p.i, v: p.remaining })))} />}
          {actual.map((p) => (
            <circle key={p.date} className="viz-dot" cx={x(p.i)} cy={y(p.remaining)} r={hover === p.i ? 5 : 4} />
          ))}
          {/* direct end labels (text ink, not series colour) */}
          <text className="viz-label viz-label-muted" x={x(series.length - 1) - 4} y={y(series[series.length - 1].ideal) - 10}
                textAnchor="end">Ideal</text>
          {last && <text className="viz-label" x={x(last.i) + 8} y={y(last.remaining) - 10}>{last.remaining} left</text>}
          {hover !== null && <line className="viz-crosshair" x1={x(hover)} x2={x(hover)} y1={M.top} y2={M.top + ih} />}
          {series.map((p, i) => (
            <rect key={p.date} x={x(i) - iw / series.length / 2} y={M.top} width={Math.max(iw / series.length, 12)} height={ih}
                  fill="transparent" onMouseEnter={() => setHover(i)} onFocus={() => setHover(i)} tabIndex={-1} />
          ))}
        </svg>
        {hover !== null && (
          <div className="viz-tooltip" role="status"
               style={{ left: `${(x(hover) / W) * 100}%`, top: 0 }}>
            <strong>{fmtDate(series[hover].date)}</strong>
            <div>Remaining: {series[hover].future ? "—" : series[hover].remaining}</div>
            <div className="muted">Ideal: {series[hover].ideal}</div>
          </div>
        )}
      </div>
      <details className="small">
        <summary>Show as table</summary>
        <table className="list">
          <thead><tr><th>Date</th><th>Remaining</th><th>Ideal</th></tr></thead>
          <tbody>
            {series.map((p) => (
              <tr key={p.date}><td>{fmtDate(p.date)}</td><td>{p.future ? "—" : p.remaining}</td><td>{p.ideal}</td></tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
