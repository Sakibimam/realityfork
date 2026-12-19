import { useEffect, useMemo, useRef, useState } from "react";
import type { Anomaly } from "../types";
import { fmtMoney } from "../format";

type Props = {
  anomalies: Anomaly[];
  selectedId: string | null;
  onSelect: (id: string) => void;
};

const DIMENSIONS: { key: string; label: string }[] = [
  { key: "stock_code", label: "Stock code" },
  { key: "country", label: "Country" },
];

function useWidth<T extends HTMLElement>() {
  const ref = useRef<T | null>(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

function ZLadder({
  anomalies,
  selectedId,
  onSelect,
}: {
  anomalies: Anomaly[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const H = 176;
  const padL = 26;
  const padR = 8;
  const padT = 10;
  const padB = 22;

  const model = useMemo(() => {
    if (!anomalies.length) return null;
    const times = anomalies.map((a) => Date.parse(a.date));
    const t0 = Math.min(...times);
    const t1 = Math.max(...times);
    const zMax = Math.max(...anomalies.map((a) => a.z), 1);
    const zMin = Math.min(0, ...anomalies.map((a) => a.z));
    return { t0, t1: t1 === t0 ? t1 + 1 : t1, zMin, zMax };
  }, [anomalies]);

  if (!model) return <div className="chart-empty">No anomalies in this dimension.</div>;
  const plotW = Math.max(10, width - padL - padR);
  const plotH = H - padT - padB;
  const xOf = (a: Anomaly) => padL + ((Date.parse(a.date) - model.t0) / (model.t1 - model.t0)) * plotW;
  const yOf = (z: number) => padT + plotH - ((z - model.zMin) / (model.zMax - model.zMin)) * plotH;

  const zTicks = [...new Set([model.zMin, (model.zMin + model.zMax) / 2, model.zMax].map((z) => Math.round(z)))];
  const iso = (t: number) => new Date(t).toISOString().slice(0, 7);
  const dateTicks: { x: number; label: string; anchor: "start" | "middle" | "end" }[] = [
    { x: padL, label: iso(model.t0), anchor: "start" },
    { x: width - padR, label: iso(model.t1), anchor: "end" },
  ];

  const pick = (clientX: number, target: SVGSVGElement) => {
    const rect = target.getBoundingClientRect();
    const x = clientX - rect.left;
    let best: Anomaly | null = null;
    let bestD = Infinity;
    for (const a of anomalies) {
      const d = Math.abs(xOf(a) - x);
      if (d < bestD) {
        bestD = d;
        best = a;
      }
    }
    if (best) onSelect(best.id);
  };

  const selected = anomalies.find((a) => a.id === selectedId) ?? null;

  return (
    <div className="zladder" ref={ref}>
      {width > 0 && (
        <svg
          width={width}
          height={H}
          role="img"
          aria-label={`z-score by date for ${anomalies.length} anomalies in this dimension. Use the ranked list to select one.`}
          onClick={(e) => pick(e.clientX, e.currentTarget)}
        >
          {zTicks.map((z) => (
            <g key={z}>
              <line x1={padL} x2={width - padR} y1={yOf(z)} y2={yOf(z)} className="zl-grid" />
              <text x={padL - 6} y={yOf(z) + 3} textAnchor="end" className="zl-axis">
                {z}
              </text>
            </g>
          ))}
          {anomalies.map((a) => {
            const x = xOf(a);
            const y = yOf(a.z);
            const on = a.id === selectedId;
            return (
              <g key={a.id} className={on ? "zl-mark on" : "zl-mark"}>
                <line x1={x} x2={x} y1={padT + plotH} y2={y} className="zl-line" />
                <circle cx={x} cy={y} r={on ? 4 : 1.7} className="zl-dot" />
                <title>{`${a.dimension} ${a.value} · ${a.date} · z ${a.z.toFixed(2)}`}</title>
              </g>
            );
          })}
          {selected && (
            <text
              x={Math.min(Math.max(xOf(selected), padL + 40), width - padR - 40)}
              y={Math.max(yOf(selected.z) - 9, 10)}
              textAnchor="middle"
              className="zl-tag"
            >
              {selected.value} · z {selected.z.toFixed(2)}
            </text>
          )}
          {dateTicks.map((t) => (
            <text key={t.label} x={t.x} y={H - 5} textAnchor={t.anchor} className="zl-axis">
              {t.label}
            </text>
          ))}
        </svg>
      )}
    </div>
  );
}

export function AnomalyQueue({ anomalies, selectedId, onSelect }: Props) {
  const selectedDim = anomalies.find((a) => a.id === selectedId)?.dimension ?? "stock_code";
  const [dim, setDim] = useState(selectedDim);
  const [q, setQ] = useState("");
  const lastSelectedDim = useRef(selectedDim);

  useEffect(() => {
    if (lastSelectedDim.current !== selectedDim) {
      lastSelectedDim.current = selectedDim;
      setDim(selectedDim);
    }
  }, [selectedDim]);

  const inDim = useMemo(() => anomalies.filter((a) => a.dimension === dim), [anomalies, dim]);
  const ranked = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return [...inDim]
      .filter((a) => !needle || a.value.toLowerCase().includes(needle) || a.date.includes(needle))
      .sort((a, b) => b.z - a.z);
  }, [inDim, q]);

  const switchDim = (key: string) => {
    setDim(key);
    setQ("");
    const top = anomalies.filter((a) => a.dimension === key).sort((a, b) => b.z - a.z)[0];
    if (top) {
      lastSelectedDim.current = key;
      onSelect(top.id);
    }
  };

  return (
    <div className="queue">
      <div className="queue-bar">
        <div className="tabs" role="tablist" aria-label="Anomaly dimension">
          {DIMENSIONS.map((d) => {
            const count = anomalies.filter((a) => a.dimension === d.key).length;
            return (
              <button
                key={d.key}
                type="button"
                role="tab"
                aria-selected={dim === d.key}
                className={dim === d.key ? "tab on" : "tab"}
                onClick={() => switchDim(d.key)}
              >
                {d.label}
                <span className="tab-count">{count}</span>
              </button>
            );
          })}
        </div>
        <label className="search">
          <span className="sr-only">Filter anomalies by value or date</span>
          <svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true">
            <circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" strokeWidth="1.5" />
            <path d="M10.6 10.6 14 14" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
          <input
            type="search"
            placeholder="Filter value or date"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            spellCheck={false}
            autoComplete="off"
          />
        </label>
      </div>

      <div className="queue-body">
        <ZLadder anomalies={inDim} selectedId={selectedId} onSelect={onSelect} />
        <div className="ranked" role="listbox" aria-label="Ranked anomalies by z-score">
          {ranked.length === 0 ? (
            <div className="ranked-empty">No anomaly matches “{q}”.</div>
          ) : (
            ranked.map((a, i) => (
              <button
                key={a.id}
                type="button"
                role="option"
                aria-selected={a.id === selectedId}
                className={a.id === selectedId ? "rank-row on" : "rank-row"}
                onClick={() => onSelect(a.id)}
              >
                <span className="rank-idx">{String(i + 1).padStart(2, "0")}</span>
                <span className="rank-main">
                  <span className="rank-value">{a.value}</span>
                  <span className="rank-date">{a.date}</span>
                </span>
                <span className="rank-nums">
                  <span className="rank-z">z {a.z.toFixed(1)}</span>
                  <span className="rank-obs">
                    {fmtMoney(a.observed)} / {fmtMoney(a.expected)}
                  </span>
                </span>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
