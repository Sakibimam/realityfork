import type { Hypothesis, ReplayFile, ReplayMeta } from "./types";

const MAX_ROWS = 3;
const MAX_COLS = 6;
const TOP_REJECTIONS = 3;

function fmtInt(v: number): string {
  return new Intl.NumberFormat("en").format(Math.round(v));
}

function fmtCost(v: number): string {
  return `$${v.toFixed(4)}`;
}

function fmtWall(seconds: number): string {
  return `${seconds.toFixed(1)} s`;
}

function cell(v: unknown): string {
  return String(v ?? "null").replace(/\|/g, "\\|").replace(/\n/g, " ");
}

function rowsTable(rows: Record<string, unknown>[] | undefined): string {
  if (!rows || rows.length === 0) return "No rows returned.";
  const cols = Object.keys(rows[0]).slice(0, MAX_COLS);
  const lines = [
    `| ${cols.join(" | ")} |`,
    `| ${cols.map(() => "---").join(" | ")} |`,
  ];
  for (const r of rows.slice(0, MAX_ROWS)) {
    lines.push(`| ${cols.map((c) => cell(r[c])).join(" | ")} |`);
  }
  return lines.join("\n");
}

function queryBlocks(h: Hypothesis): string[] {
  const out: string[] = [];
  h.evidence.forEach((ev, i) => {
    const status = ev.error
      ? `Query ${i + 1}: ERROR (${ev.error})`
      : ev.passed === true
        ? `Query ${i + 1}: PASSED`
        : ev.passed === false
          ? `Query ${i + 1}: FALSIFIED`
          : `Query ${i + 1}: NO DECISION`;
    const block = [`- ${status}`];
    if (ev.predicate) block.push(`  - Predicate: ${ev.predicate}`);
    if (ev.sql) {
      block.push("  - SQL:");
      block.push("  ```sql");
      for (const line of ev.sql.split("\n")) block.push(`  ${line}`);
      block.push("  ```");
    }
    block.push(`  - First rows (up to ${MAX_ROWS}):`);
    block.push("");
    block.push(rowsTable(ev.rows));
    out.push(block.join("\n"));
  });
  return out;
}

function servedLine(h: Hypothesis): string {
  const parts: string[] = [];
  if (h.model) parts.push(`served by ${h.model}`);
  if (h.latency_ms != null && h.latency_ms > 0) parts.push(`latency ${fmtInt(h.latency_ms)} ms`);
  if (h.tokens != null && h.tokens > 0) parts.push(`${fmtInt(h.tokens)} tokens`);
  return parts.join(" · ");
}

function hypothesisBlock(rank: number, h: Hypothesis): string {
  const lines = [`### ${rank}. ${h.id} · ${h.category}`, "", h.statement, ""];
  const served = servedLine(h);
  if (served) lines.push(`- ${served}`, "");
  lines.push(...queryBlocks(h), "");
  return lines.join("\n");
}

function unknownReason(h: Hypothesis): string {
  if (h.evidence.some((e) => e.error)) return "query error";
  if (h.evidence.length === 0) return "no falsification query compiled";
  if (h.evidence.some((e) => e.passed === true)) return "predicates held but none decisive";
  return "no predicate could be decided on the returned rows";
}

/**
 * Render the incident report markdown from a replay's recorded events, in the
 * same shape the API's /report.md endpoint produces for a live run.
 */
export function buildReplayReport(file: ReplayFile, hypotheses: Hypothesis[]): string {
  const meta: ReplayMeta = file.meta;
  const done = [...file.events].reverse().find((e) => e.kind === "done")?.payload as
    | { abstained?: boolean; abstain_reason?: string; counts?: Record<string, number> }
    | undefined;
  const ordered = hypotheses;
  const survivors = ordered.filter((h) => h.verdict === "survived");
  const rejected = ordered
    .filter((h) => h.verdict === "rejected")
    .sort((a, b) => b.evidence.filter((e) => e.passed === false).length - a.evidence.filter((e) => e.passed === false).length);
  const unknowns = ordered.filter((h) => h.verdict === "unknown");
  const anomaly = meta.anomaly;

  const out: string[] = ["# RealityFork incident report", ""];

  const aLines: string[] = [];
  if (anomaly) {
    aLines.push(
      `- Anomaly: ${anomaly.metric ?? "revenue"} anomaly in ${anomaly.dimension ?? "?"} = ${anomaly.value ?? "?"} on ${
        anomaly.date ?? anomaly.start ?? "?"
      }`,
    );
    if (anomaly.observed != null && anomaly.expected != null) {
      aLines.push(`  - observed ${anomaly.observed}, expected ${anomaly.expected}, z ${anomaly.z}`);
    }
    if (anomaly.description) aLines.push(`  - ${anomaly.description}`);
  }
  if (aLines.length) out.push(...aLines, "");

  if (done?.abstained) {
    out.push(
      "## Abstained",
      "",
      `The tournament abstained: ${done.abstain_reason ?? "the data needed to decide is absent"}`,
      "",
      `- Model calls: ${meta.llm_calls ?? 0}`,
      `- Wall clock: ${fmtWall(meta.wall_clock_s ?? 0)}`,
      "",
    );
  } else {
    const rounds = file.events.filter((e) => e.kind === "round").length + 1;
    const tLines = [`- Tournament: ${ordered.length} hypotheses, ${rounds} round(s)`];
    if (meta.wall_clock_s != null) tLines.push(`- Wall clock: ${fmtWall(meta.wall_clock_s)}`);
    if (meta.llm_calls != null) tLines.push(`- Model calls: ${meta.llm_calls}`);
    if (meta.tokens?.total != null) {
      const tokLine = `- Tokens: ${fmtInt(meta.tokens.total)}`;
      if (meta.tokens.prompt != null && meta.tokens.completion != null) {
        tLines.push(`${tokLine} (${fmtInt(meta.tokens.prompt)} prompt + ${fmtInt(meta.tokens.completion)} completion)`);
      } else tLines.push(tokLine);
    }
    if (meta.cost_usd != null) tLines.push(`- Cost: ${fmtCost(meta.cost_usd)}`);
    if (meta.models) {
      tLines.push(`- Models: ${Object.entries(meta.models).map(([m, c]) => `${m} (${c} calls)`).join(", ")}`);
    }
    out.push(...tLines, "");

    out.push(`## Survivors (${survivors.length})`, "");
    if (survivors.length) {
      survivors.forEach((h, i) => out.push(hypothesisBlock(i + 1, h)));
    } else {
      out.push("No hypothesis survived: every predicate was falsified by the data.", "");
    }

    out.push(`## Rejected (${rejected.length})`, "");
    if (rejected.length) {
      out.push(`Strongest rejections (top ${TOP_REJECTIONS} of ${rejected.length}, by failed predicates):`, "");
      rejected.slice(0, TOP_REJECTIONS).forEach((h, i) => out.push(hypothesisBlock(i + 1, h)));
    } else {
      out.push("No hypothesis was rejected.", "");
    }

    out.push(`## Unknown (${unknowns.length})`, "");
    if (unknowns.length) {
      for (const h of unknowns) {
        out.push(`- ${h.id} · ${h.category}: ${h.statement} (${unknownReason(h)})`);
      }
      out.push("");
    } else {
      out.push("Every hypothesis was decided on evidence.", "");
    }
  }

  if (meta.models) {
    out.push("## Model usage", "", "| Model | Calls |", "| --- | ---: |");
    for (const [m, c] of Object.entries(meta.models).sort((a, b) => b[1] - a[1])) {
      out.push(`| ${m} | ${c} |`);
    }
    out.push("");
  }

  return `${out.join("\n").trimEnd()}\n`;
}

export function downloadReport(filename: string, markdown: string): void {
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
