import { useEffect, useRef } from "react";
import type { Hypothesis } from "../types";

function fmtExpect(e: unknown): string {
  if (e == null) return "";
  if (typeof e === "string") return e;
  if (typeof e === "object") {
    const o = e as Record<string, unknown>;
    if (o.op != null && o.value != null) return `${o.op} ${o.value}${o.kind ? ` (${o.kind})` : ""}`;
  }
  return JSON.stringify(e);
}

type Props = {
  h: Hypothesis | null;
  onClose: () => void;
};

export function DetailDrawer({ h, onClose }: Props) {
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!h) return;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [h, onClose]);

  if (!h) return null;

  const evidenceBySql = new Map(h.evidence.map((e) => [e.sql, e]));
  const specs =
    h.queries.length > 0
      ? h.queries
      : h.evidence.map((e) => ({ sql: e.sql, predicate: e.predicate ?? "", expect: e.expect }));

  return (
    <div className="drawer-scrim" onClick={onClose}>
      <aside
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-label="Hypothesis evidence"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="drawer-head">
          <div>
            <span className={`cat-tag cat-${h.category.toLowerCase().replace(/[^a-z]+/g, "-")}`}>{h.category}</span>
            <h2>{h.statement}</h2>
          </div>
          <button ref={closeRef} type="button" className="btn ghost drawer-close" onClick={onClose}>
            Close
          </button>
        </header>

        <div className="drawer-facts">
          <div>
            <span className="fact-label">Verdict</span>
            <span className={`verdict-badge vb-${h.verdict ?? "unknown"}`}>
              {(h.verdict ?? "pending").toUpperCase()}
            </span>
          </div>
          <div>
            <span className="fact-label">Model</span>
            <span className="fact-val mono">{h.model ?? "not reported"}</span>
          </div>
          <div>
            <span className="fact-label">Latency</span>
            <span className="fact-val mono">{h.latency_ms != null ? `${Math.round(h.latency_ms)} ms` : "not reported"}</span>
          </div>
          <div>
            <span className="fact-label">ID</span>
            <span className="fact-val mono">{h.id}</span>
          </div>
        </div>

        {specs.length === 0 && <p className="drawer-note">No falsification queries attached yet.</p>}

        {specs.map((q, i) => {
          const ev = evidenceBySql.get(q.sql);
          const rows = ev?.rows ?? [];
          const passed = ev?.passed;
          const cols = rows.length ? Object.keys(rows[0]) : [];
          return (
            <section key={i} className="query-block">
              <div className="query-head">
                <span className="query-index">
                  Q{i + 1}
                  {ev?.round && ev.round > 1 ? ` r${ev.round}` : ""}
                </span>
                <span className="predicate">
                  <span className="predicate-label">If H is true:</span> {q.predicate}
                  {q.expect != null && <span className="expect"> returns {fmtExpect(q.expect)}</span>}
                </span>
                {passed === true && <span className="verdict-badge vb-survived">PASSED</span>}
                {passed === false && <span className="verdict-badge vb-rejected">FAILED</span>}
                {passed === undefined && <span className="verdict-badge vb-live">PENDING</span>}
              </div>
              <pre className="sql-block">
                <code>{q.sql}</code>
              </pre>
              {ev ? (
                rows.length ? (
                  <div className="rows-wrap">
                    <div className="rows-caption">
                      {rows.length} row{rows.length === 1 ? "" : "s"} returned
                    </div>
                    <div className="rows-scroll">
                      <table className="rows-table">
                        <thead>
                          <tr>
                            {cols.map((c) => (
                              <th key={c}>{c}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {rows.slice(0, 50).map((r, ri) => (
                            <tr key={ri}>
                              {cols.map((c) => (
                                <td key={c} className={typeof r[c] === "number" ? "num" : ""}>
                                  {r[c] == null ? "null" : String(r[c])}
                                </td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    {rows.length > 50 && <div className="rows-caption">showing first 50 of {rows.length}</div>}
                  </div>
                ) : (
                  <div className="rows-empty">Query returned zero rows.</div>
                )
              ) : (
                <div className="rows-empty">Query not executed yet.</div>
              )}
              {ev?.error && <div className="rows-empty rows-error">Query error: {ev.error}</div>}
            </section>
          );
        })}
      </aside>
    </div>
  );
}
