import { useEffect, useRef } from "react";
import type { Hypothesis } from "../types";

type Props = {
  h: Hypothesis;
  onOpen: (id: string) => void;
  compact?: boolean;
};

function cell(v: unknown): string {
  if (v == null) return "null";
  if (typeof v === "number") return Number.isInteger(v) ? String(v) : v.toFixed(2);
  return String(v);
}

export function HypothesisCard({ h, onOpen, compact }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    ref.current?.style.setProperty("view-transition-name", `card-${h.id}`);
  }, [h.id]);

  const queries = h.queries.length;
  const ran = h.evidence.length;
  const passed = h.evidence.filter((e) => e.passed === true).length;
  const failed = h.evidence.filter((e) => e.passed === false).length;
  const firstQuery = h.queries[0];
  const firstEv = firstQuery ? h.evidence.find((e) => e.sql === firstQuery.sql) : h.evidence[0];
  const previewRows = firstEv?.rows?.slice(0, 2) ?? [];
  const previewCols = previewRows.length ? Object.keys(previewRows[0]).slice(0, 4) : [];

  const open = () => onOpen(h.id);

  return (
    <div
      ref={ref}
      role="button"
      tabIndex={0}
      className={`hyp-card${compact ? " compact" : ""}${h.verdict ? ` v-${h.verdict}` : " pending"}`}
      onClick={open}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          open();
        }
      }}
    >
      <div className="hyp-top">
        <span className={`cat-tag cat-${h.category.toLowerCase().replace(/[^a-z]+/g, "-")}`}>{h.category}</span>
        {h.verdict ? (
          <span className={`verdict-badge vb-${h.verdict}`}>
            {h.verdict === "survived" ? "SURVIVED" : h.verdict === "rejected" ? "REJECTED" : "UNKNOWN"}
          </span>
        ) : (
          <span className="verdict-badge vb-live">
            <span className="live-dot" />
            TESTING
          </span>
        )}
      </div>
      <p className="hyp-statement">{h.statement}</p>

      {!compact && firstQuery && (
        <div className="hyp-evidence">
          <div className="hyp-pred">
            <span className="hyp-pred-label">IF H</span>
            <span className="hyp-pred-text">{firstQuery.predicate}</span>
          </div>
          <code className="hyp-sql">{firstQuery.sql}</code>
          {firstEv ? (
            previewRows.length ? (
              <div className="hyp-rows">
                <table className="hyp-rows-table">
                  <thead>
                    <tr>
                      {previewCols.map((c) => (
                        <th key={c}>{c}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {previewRows.map((r, ri) => (
                      <tr key={ri}>
                        {previewCols.map((c) => (
                          <td key={c}>{cell(r[c])}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
                <span className="hyp-rows-count">
                  {firstEv.rows.length} row{firstEv.rows.length === 1 ? "" : "s"}
                  {firstEv.rows[0] && Object.keys(firstEv.rows[0]).length > 4 ? " (cols trimmed)" : ""}
                </span>
              </div>
            ) : (
              <div className="hyp-rows-empty">0 rows returned</div>
            )
          ) : (
            <div className="hyp-rows-empty">query queued</div>
          )}
          {queries > 1 && (
            <div className="hyp-more">
              +{queries - 1} more quer{queries - 1 === 1 ? "y" : "ies"}
            </div>
          )}
        </div>
      )}

      {!compact && (
        <div className="hyp-meta">
          <span>
            {ran}/{queries || "?"} queries
          </span>
          {passed > 0 && <span className="meta-pass">{passed} passed</span>}
          {failed > 0 && <span className="meta-fail">{failed} failed</span>}
          {h.latency_ms != null && <span>{Math.round(h.latency_ms)} ms</span>}
          <span className="meta-id">{h.id}</span>
        </div>
      )}
    </div>
  );
}
