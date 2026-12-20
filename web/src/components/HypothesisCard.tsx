import { useEffect, useRef } from "react";
import type { Hypothesis, Verdict } from "../types";

type Props = {
  h: Hypothesis;
  onOpen: (id: string) => void;
};

const VERDICT_LABEL: Record<Verdict, string> = {
  survived: "SURVIVED",
  rejected: "REJECTED",
  unknown: "UNKNOWN",
};

export function evidenceCounts(h: Hypothesis) {
  const bySql = new Map<string, number>();
  for (const e of h.evidence) {
    const key = `${e.round ?? 1}|${e.sql}`;
    bySql.set(key, (bySql.get(key) ?? 0) + 1);
  }
  const ran = bySql.size;
  const passed = h.evidence.filter((e) => e.passed === true).length;
  const failed = h.evidence.filter((e) => e.passed === false).length;
  const rows = h.evidence.reduce((n, e) => n + (Array.isArray(e.rows) ? e.rows.length : 0), 0);
  const error = h.evidence.find((e) => e.error)?.error ?? null;
  const planned = Math.max(h.queries.length, ran);
  return { ran, planned, passed, failed, rows, error };
}

export function unknownReason(h: Hypothesis): string {
  const c = evidenceCounts(h);
  if (c.error) return `query error: ${c.error}`;
  if (c.planned === 0) return "no falsification query compiled";
  if (c.passed > 0) return `${c.passed} of ${c.planned} predicates held, none decisive`;
  if (c.ran === 0) return "queries never ran before the run ended";
  return "no predicate could be decided on the rows returned";
}

function inFlightLabel(h: Hypothesis): string {
  const c = evidenceCounts(h);
  if (c.planned === 0) return "COMPILING";
  if (c.ran < c.planned) return `QUERYING ${c.ran}/${c.planned}`;
  return "DECIDING";
}

export function HypothesisCard({ h, onOpen }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.viewTransitionName = `card-${h.id.replace(/[^a-zA-Z0-9_-]/g, "_")}`;
    return () => {
      el.style.viewTransitionName = "";
    };
  }, [h.id]);

  const c = evidenceCounts(h);
  const open = () => onOpen(h.id);
  const state = h.verdict ?? "flight";
  const cat = h.category.toLowerCase().replace(/[^a-z0-9]+/g, "-");
  const obs: { label: string; title?: string }[] = [];
  if (h.model) obs.push({ label: h.model, title: `compiled by ${h.model}` });
  if (h.latency_ms != null && h.latency_ms > 0) {
    obs.push({ label: `${Math.round(h.latency_ms).toLocaleString("en")} ms`, title: "time from generation to verdict" });
  }
  if (h.tokens != null && h.tokens > 0) obs.push({ label: `${h.tokens.toLocaleString("en")} tok`, title: "tokens for this hypothesis" });

  return (
    <div
      ref={ref}
      role="button"
      tabIndex={0}
      className={`hcard v-${state}`}
      onClick={open}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          open();
        }
      }}
      aria-label={`${h.verdict ? VERDICT_LABEL[h.verdict] : "In flight"}: ${h.statement}. Open evidence.`}
    >
      <div className="hcard-top">
        <span className={`cat cat-${cat}`}>{h.category}</span>
        {h.verdict ? (
          <span className={`stamp s-${h.verdict}`}>{VERDICT_LABEL[h.verdict]}</span>
        ) : (
          <span className="stamp s-flight">
            <span className="pulse" aria-hidden="true" />
            {inFlightLabel(h)}
          </span>
        )}
      </div>

      <p className="hcard-statement">{h.statement}</p>

      {obs.length > 0 && (
        <div className="hcard-obs">
          {obs.map((o) => (
            <span key={o.label} className="obs-chip" title={o.title}>
              {o.label}
            </span>
          ))}
        </div>
      )}

      <div className="hcard-ev">
        {h.verdict === "survived" && (
          <span>
            {c.passed}/{c.planned} held · {c.rows.toLocaleString("en")} row{c.rows === 1 ? "" : "s"}
          </span>
        )}
        {h.verdict === "rejected" && (
          <span>
            {c.passed}/{c.planned} held · falsified
          </span>
        )}
        {h.verdict === "unknown" && <span className="ev-unknown">{unknownReason(h)}</span>}
        {!h.verdict && (
          <span>
            {c.planned === 0
              ? "compiling falsification queries"
              : c.ran < c.planned
                ? `${c.ran}/${c.planned} queries run${c.rows > 0 ? ` · ${c.rows} row${c.rows === 1 ? "" : "s"}` : ""}`
                : `${c.ran} quer${c.ran === 1 ? "y" : "ies"} run · awaiting verdict`}
          </span>
        )}
        <span className="hcard-id">{h.id}</span>
      </div>
    </div>
  );
}
