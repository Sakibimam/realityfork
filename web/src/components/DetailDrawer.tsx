import { useEffect, useRef, useState } from "react";
import type { Evidence, Hypothesis, QuerySpec } from "../types";
import { fmtCell, fmtExpect } from "../format";
import { evidenceCounts, unknownReason } from "./HypothesisCard";

type Props = {
  h: Hypothesis | null;
  onClose: () => void;
};

type Pair = { spec: QuerySpec | null; ev: Evidence | null };

function pairsFor(h: Hypothesis): Pair[] {
  const out: Pair[] = [];
  const used = new Set<Evidence>();
  for (const q of h.queries) {
    const ev = h.evidence.find((e) => !used.has(e) && e.sql === q.sql) ?? null;
    if (ev) used.add(ev);
    out.push({ spec: q, ev });
  }
  for (const e of h.evidence) {
    if (!used.has(e)) out.push({ spec: null, ev: e });
  }
  return out;
}

function passLabel(ev: Evidence): { text: string; cls: string } {
  if (ev.error) return { text: "ERROR", cls: "p-error" };
  if (ev.passed === true) return { text: "PREDICATE HELD", cls: "p-held" };
  if (ev.passed === false) return { text: "PREDICATE FALSIFIED", cls: "p-falsified" };
  return { text: "NO DECISION", cls: "p-none" };
}

export function DetailDrawer({ h, onClose }: Props) {
  const [shown, setShown] = useState<Hypothesis | null>(h);
  const [open, setOpen] = useState(false);
  const closeRef = useRef<HTMLButtonElement>(null);
  const restoreRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (h) {
      if (!shown) restoreRef.current = document.activeElement as HTMLElement | null;
      setShown(h);
      setOpen(true);
    } else if (shown) {
      setOpen(false);
      const t = window.setTimeout(() => {
        setShown(null);
        restoreRef.current?.focus?.();
      }, 210);
      return () => window.clearTimeout(t);
    }
  }, [h, shown]);

  useEffect(() => {
    if (!open) return;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "Tab") {
        const root = closeRef.current?.closest("[role=dialog]");
        if (!root) return;
        const items = Array.from(
          root.querySelectorAll<HTMLElement>('button, [href], input, [tabindex]:not([tabindex="-1"])'),
        ).filter((el) => !el.hasAttribute("disabled"));
        if (!items.length) return;
        const first = items[0];
        const last = items[items.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!shown) return null;

  const c = evidenceCounts(shown);
  const pairs = pairsFor(shown);
  const verdict = shown.verdict;

  return (
    <div className={open ? "drawer open" : "drawer"} data-open={open}>
      <div className="scrim" onClick={onClose} aria-hidden="true" />
      <aside
        className="drawer-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="drawer-title"
        data-open={open}
      >
        <header className="drawer-head">
          <div className="drawer-kicker">
            <span className={`cat cat-${shown.category.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`}>
              {shown.category}
            </span>
            {verdict ? (
              <span className={`stamp s-${verdict}`}>{verdict.toUpperCase()}</span>
            ) : (
              <span className="stamp s-flight">
                <span className="pulse" aria-hidden="true" />
                IN FLIGHT
              </span>
            )}
          </div>
          <button ref={closeRef} type="button" className="icon-btn" onClick={onClose} aria-label="Close evidence">
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
              <path d="M2 2l10 10M12 2 2 12" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            </svg>
          </button>
        </header>

        <div className="drawer-body">
          <h2 id="drawer-title" className="drawer-statement">
            {shown.statement}
          </h2>

          {verdict === "unknown" && (
            <div className="callout callout-unknown">
              <strong>Undecided on the evidence.</strong> {unknownReason(shown)}
            </div>
          )}
          {verdict === "survived" && (
            <div className="callout callout-survived">
              <strong>Survived {c.passed} of {c.planned} falsification tests.</strong> Every predicate held on the rows
              the query returned.
            </div>
          )}
          {verdict === "rejected" && (
            <div className="callout callout-rejected">
              <strong>Rejected by query evidence.</strong> {c.failed} of {c.planned} predicates failed on the data.
            </div>
          )}
          {!verdict && (
            <div className="callout">
              <strong>Still under test.</strong> {c.ran} of {c.planned || "?"} queries have run.
            </div>
          )}

          <dl className="facts">
            <div>
              <dt>ID</dt>
              <dd>{shown.id}</dd>
            </div>
            <div>
              <dt>Model</dt>
              <dd title={shown.model ?? undefined}>{shown.model ?? "pending"}</dd>
            </div>
            <div>
              <dt>Latency</dt>
              <dd>{shown.latency_ms != null && shown.latency_ms > 0 ? `${Math.round(shown.latency_ms).toLocaleString("en")} ms` : "pending"}</dd>
            </div>
            <div>
              <dt>Tokens</dt>
              <dd>{shown.tokens != null && shown.tokens > 0 ? shown.tokens.toLocaleString("en") : "pending"}</dd>
            </div>
            <div>
              <dt>Queries</dt>
              <dd>
                {c.ran}/{c.planned || "?"}
              </dd>
            </div>
          </dl>

          <div className="evidence-list">
            {pairs.length === 0 && (
              <div className="evidence-empty">No falsification query has been compiled for this hypothesis yet.</div>
            )}
            {pairs.map((p, i) => {
              const sql = p.ev?.sql ?? p.spec?.sql ?? "";
              const predicate = p.ev?.predicate ?? p.spec?.predicate ?? "";
              const expect = p.ev?.expect ?? p.spec?.expect;
              const rows = p.ev?.rows ?? [];
              const cols = rows.length ? Object.keys(rows[0]) : [];
              const pl = p.ev ? passLabel(p.ev) : null;
              return (
                <section key={i} className="ev-card">
                  <header className="ev-head">
                    <span className="ev-title">
                      Query {i + 1}
                      {p.ev?.round && p.ev.round > 1 ? <span className="round-chip">round {p.ev.round}</span> : null}
                    </span>
                    {pl ? (
                      <span className={`pred-chip ${pl.cls}`}>{pl.text}</span>
                    ) : (
                      <span className="pred-chip p-none">QUEUED</span>
                    )}
                  </header>

                  {predicate && (
                    <div className="ev-predicate">
                      <span className="ev-label">Predicate</span>
                      <p>{predicate}</p>
                    </div>
                  )}

                  <div className="ev-expect">
                    <span className="ev-label">If the hypothesis is true, this returns</span>
                    <code>{fmtExpect(expect)}</code>
                  </div>

                  {sql && (
                    <div className="ev-sql">
                      <span className="ev-label">SQL</span>
                      <pre>
                        <code>{sql}</code>
                      </pre>
                    </div>
                  )}

                  {p.ev?.error && (
                    <div className="ev-error">
                      <span className="ev-label">Query error</span>
                      <code>{p.ev.error}</code>
                    </div>
                  )}

                  {p.ev && !p.ev.error && (
                    <div className="ev-rows">
                      <span className="ev-label">
                        Returned rows · {rows.length}
                        {rows.length > 50 ? " (first 50 shown)" : ""}
                      </span>
                      {rows.length === 0 ? (
                        <div className="ev-rows-empty">0 rows</div>
                      ) : (
                        <div className="ev-table-wrap">
                          <table className="ev-table">
                            <thead>
                              <tr>
                                {cols.map((col) => (
                                  <th key={col}>{col}</th>
                                ))}
                              </tr>
                            </thead>
                            <tbody>
                              {rows.slice(0, 50).map((r, ri) => (
                                <tr key={ri}>
                                  {cols.map((col) => (
                                    <td key={col}>{fmtCell(r[col])}</td>
                                  ))}
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </div>
                  )}
                </section>
              );
            })}
          </div>
        </div>
      </aside>
    </div>
  );
}
