import { useMemo, useState } from "react";
import type { Anomaly } from "../types";
import { fmtNumber } from "../format";

type Props = {
  anomalies: Anomaly[];
  selectedId: string | null;
  onSelect: (id: string) => void;
};

const W = 980;
const H = 230;
const PAD = { l: 46, r: 22, t: 22, b: 34 };

export function AnomalyChart({ anomalies, selectedId, onSelect }: Props) {
  const [hoverId, setHoverId] = useState<string | null>(null);
  const points = useMemo(() => {
    const sorted = [...anomalies].sort((a, b) => new Date(a.date).getTime() - new Date(b.date).getTime());
    if (!sorted.length) return [];
    const t0 = new Date(sorted[0].date).getTime();
    const t1 = new Date(sorted[sorted.length - 1].date).getTime();
    const zs = sorted.map((a) => a.z);
    const zMin = Math.min(0, ...zs);
    const zMax = Math.max(2, ...zs) * 1.12;
    const x = (a: Anomaly) =>
      t1 === t0
        ? PAD.l + (W - PAD.l - PAD.r) / 2
        : PAD.l + ((new Date(a.date).getTime() - t0) / (t1 - t0)) * (W - PAD.l - PAD.r);
    const y = (z: number) => PAD.t + (1 - (z - zMin) / (zMax - zMin)) * (H - PAD.t - PAD.b);
    return sorted.map((a) => ({ a, cx: x(a), cy: y(a.z) }));
  }, [anomalies]);

  const selected = anomalies.find((a) => a.id === selectedId) ?? null;
  const hovered = anomalies.find((a) => a.id === hoverId) ?? null;
  const callout = hovered ?? selected;

  if (!anomalies.length) {
    return (
      <div className="chart-empty">
        <span>No detected anomalies yet.</span>
      </div>
    );
  }

  const zTicks = [0, 2, 4, 6, 8].filter((t) => {
    const max = Math.max(...anomalies.map((a) => a.z)) * 1.12;
    return t <= max;
  });
  const zMin = Math.min(0, ...anomalies.map((a) => a.z));
  const zMax = Math.max(2, ...anomalies.map((a) => a.z)) * 1.12;
  const yOf = (z: number) => PAD.t + (1 - (z - zMin) / (zMax - zMin)) * (H - PAD.t - PAD.b);
  const line = points.map((p, i) => `${i === 0 ? "M" : "L"}${p.cx.toFixed(1)},${p.cy.toFixed(1)}`).join(" ");
  const area = `${line} L${points[points.length - 1].cx.toFixed(1)},${yOf(zMin).toFixed(1)} L${points[0].cx.toFixed(1)},${yOf(zMin).toFixed(1)} Z`;

  const firstDate = new Date(points[0].a.date);
  const lastDate = new Date(points[points.length - 1].a.date);
  const dateLabel = (d: Date) => d.toISOString().slice(0, 10);

  return (
    <div className="chart-wrap">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Detected anomalies by z-score over time" className="chart-svg">
        {zTicks.map((t) => (
          <g key={t}>
            <line x1={PAD.l} x2={W - PAD.r} y1={yOf(t)} y2={yOf(t)} className={t === 2 ? "grid-threshold" : "grid"} />
            <text x={PAD.l - 10} y={yOf(t) + 4} textAnchor="end" className="axis-label">
              {t === 2 ? "z 2" : `z ${t}`}
            </text>
          </g>
        ))}
        <line x1={PAD.l} x2={W - PAD.r} y1={H - PAD.b} y2={H - PAD.b} className="axis" />
        <text x={PAD.l} y={H - 10} className="axis-label">
          {dateLabel(firstDate)}
        </text>
        <text x={W - PAD.r} y={H - 10} textAnchor="end" className="axis-label">
          {dateLabel(lastDate)}
        </text>
        <path d={area} className="chart-area" />
        <path d={line} className="chart-line" />
        {points.map(({ a, cx, cy }) => {
          const isSel = a.id === selectedId;
          const isHov = a.id === hoverId;
          return (
            <g
              key={a.id}
              className="chart-point"
              onMouseEnter={() => setHoverId(a.id)}
              onMouseLeave={() => setHoverId(null)}
              onClick={() => onSelect(a.id)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") onSelect(a.id);
              }}
            >
              <circle cx={cx} cy={cy} r={18} fill="transparent" />
              {(isSel || isHov) && <circle cx={cx} cy={cy} r={11} className="point-ring" />}
              <circle cx={cx} cy={cy} r={isSel ? 6 : 4} className={isSel ? "point-core sel" : "point-core"} />
            </g>
          );
        })}
      </svg>

      <div className="chart-foot">
        <div className="chart-callout">
          {callout ? (
            <>
              <div className="callout-title">
                {callout.metric} <span className="callout-dim">{callout.dimension}</span>{" "}
                <strong>{callout.value}</strong>
              </div>
              <div className="callout-date">{callout.date}</div>
              <div className="callout-pair">
                <span>
                  observed <b>{fmtNumber(callout.observed)}</b>
                </span>
                <span>
                  expected <b>{fmtNumber(callout.expected)}</b>
                </span>
                <span className="callout-z">z {callout.z.toFixed(2)}</span>
              </div>
            </>
          ) : (
            <div className="callout-title">Pick a point to inspect</div>
          )}
        </div>
        <div className="anomaly-list" role="listbox" aria-label="Detected anomalies">
          {anomalies.map((a) => (
            <button
              key={a.id}
              role="option"
              aria-selected={a.id === selectedId}
              className={`anomaly-chip${a.id === selectedId ? " active" : ""}`}
              onClick={() => onSelect(a.id)}
              onMouseEnter={() => setHoverId(a.id)}
              onMouseLeave={() => setHoverId(null)}
            >
              <span className="chip-z">z {a.z.toFixed(1)}</span>
              <span className="chip-val">
                {a.dimension}: {a.value}
              </span>
              <span className="chip-date">{a.date}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
