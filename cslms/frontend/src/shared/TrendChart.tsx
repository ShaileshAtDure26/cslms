import { useId, useState } from "react";

export interface TrendSeries {
  key: string;
  label: string;
  slot: 1 | 2;                 // categorical palette slot (validated pair: slot 1 blue, slot 2 orange)
  values: number[];
}

const W = 640;
const H = 220;
const M = { top: 18, right: 84, bottom: 28, left: 36 };

/** Two-series trend (e.g. created vs resolved per week): 2px lines, 8px markers, legend + direct end labels,
 * crosshair tooltip, integer "nice" ticks, and a table view. Identity never relies on colour alone. */
export function TrendChart({ title, labels, series }: { title: string; labels: string[]; series: TrendSeries[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const id = useId();
  if (!labels.length) return null;
  const iw = W - M.left - M.right;
  const ih = H - M.top - M.bottom;
  const peak = Math.max(1, ...series.flatMap((s) => s.values));
  const raw = peak / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max(1, [1, 2, 5, 10].map((m) => m * mag).find((v) => v >= raw)!);
  const max = Math.ceil(peak / step) * step;
  const ticks = Array.from({ length: Math.round(max / step) + 1 }, (_, k) => k * step);
  const x = (i: number) => M.left + (labels.length === 1 ? iw / 2 : (i * iw) / (labels.length - 1));
  const y = (v: number) => M.top + ih - (v / max) * ih;
  const every = Math.ceil(labels.length / 8);
  const last = labels.length - 1;
  // Direct end labels: nudge apart when the two end values collide.
  const ends = series.map((s) => ({ s, yy: y(s.values[last] ?? 0) }));
  if (ends.length === 2 && Math.abs(ends[0].yy - ends[1].yy) < 14) {
    const [hi, lo] = ends[0].yy <= ends[1].yy ? [ends[0], ends[1]] : [ends[1], ends[0]];
    hi.yy -= 7;
    lo.yy += 7;
  }

  return (
    <figure className="viz-root" aria-labelledby={id}>
      <figcaption id={id} className="row small">
        <strong>{title}</strong>
        {series.map((s) => (
          <span key={s.key} className="legend-item">
            <span className={`swatch swatch-series${s.slot}`} aria-hidden="true" /> {s.label}
          </span>
        ))}
      </figcaption>
      <div className="viz-wrap">
        <svg viewBox={`0 0 ${W} ${H}`} role="img" onMouseLeave={() => setHover(null)}
             aria-label={`${title}: ${series.map((s) => `${s.label} ${s.values[last]}`).join(", ")} in the latest period`}>
          {ticks.map((t) => (
            <g key={t}>
              <line className="viz-grid" x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} />
              <text className="viz-axis" x={M.left - 6} y={y(t)} dy="0.32em" textAnchor="end">{t}</text>
            </g>
          ))}
          {labels.map((l, i) => (i % every === 0 || i === last) && (
            <text key={l} className="viz-axis" x={x(i)} y={H - 8} textAnchor="middle">{l}</text>
          ))}
          {series.map((s) => (
            <g key={s.key}>
              <path className={`viz-line viz-line-${s.slot}`}
                    d={s.values.map((v, i) => `${i ? "L" : "M"}${x(i)},${y(v)}`).join(" ")} />
              {s.values.map((v, i) => (
                <circle key={i} className={`viz-dot viz-dot-${s.slot}`} cx={x(i)} cy={y(v)} r={hover === i ? 5 : 4} />
              ))}
            </g>
          ))}
          {ends.map(({ s, yy }) => (
            <text key={s.key} className="viz-label" x={x(last) + 9} y={yy} dy="0.32em">{s.label} {s.values[last]}</text>
          ))}
          {hover !== null && <line className="viz-crosshair" x1={x(hover)} x2={x(hover)} y1={M.top} y2={M.top + ih} />}
          {labels.map((l, i) => (
            <rect key={l} x={x(i) - Math.max(iw / labels.length, 14) / 2} y={M.top} width={Math.max(iw / labels.length, 14)}
                  height={ih} fill="transparent" onMouseEnter={() => setHover(i)} />
          ))}
        </svg>
        {hover !== null && (
          <div className="viz-tooltip" role="status" style={{ left: `${(x(hover) / W) * 100}%`, top: 0 }}>
            <strong>{labels[hover]}</strong>
            {series.map((s) => <div key={s.key}>{s.label}: {s.values[hover]}</div>)}
          </div>
        )}
      </div>
      <details className="small">
        <summary>Show as table</summary>
        <table className="list">
          <thead><tr><th>Period</th>{series.map((s) => <th key={s.key}>{s.label}</th>)}</tr></thead>
          <tbody>{labels.map((l, i) => (
            <tr key={l}><td>{l}</td>{series.map((s) => <td key={s.key}>{s.values[i]}</td>)}</tr>
          ))}</tbody>
        </table>
      </details>
    </figure>
  );
}

/** Single-hue horizontal bars for a magnitude by fixed category order, value labelled directly. */
export function Bars({ title, rows }: { title: string; rows: { label: string; value: number }[] }) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return (
    <figure className="viz-root" aria-label={title}>
      <figcaption className="small"><strong>{title}</strong></figcaption>
      <div className="bars">
        {rows.map((r) => (
          <div key={r.label} className="bar-row" title={`${r.label}: ${r.value}`}>
            <span className="bar-label small">{r.label}</span>
            <span className="bar-track"><span className="bar-fill" style={{ width: `${(r.value / max) * 100}%` }} /></span>
            <span className="bar-value small">{r.value}</span>
          </div>
        ))}
      </div>
    </figure>
  );
}
