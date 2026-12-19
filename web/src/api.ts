import type { Anomaly, Evidence, Hypothesis, QuerySpec, Verdict } from "./types";

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = "";
    try {
      detail = (await res.json()).detail ?? "";
    } catch {
      detail = await res.text();
    }
    throw new Error(`${res.status} ${res.statusText}${detail ? `: ${detail}` : ""}`);
  }
  return res.json() as Promise<T>;
}

export async function fetchAnomalies(): Promise<Anomaly[]> {
  return json(await fetch(`${BASE}/api/anomalies`));
}

export async function createTournament(anomaly_id: string, n: number): Promise<{ id: string }> {
  const res = await fetch(`${BASE}/api/tournaments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ anomaly_id, n }),
  });
  return json(res);
}

export async function fetchTournament(id: string): Promise<Record<string, unknown>> {
  return json(await fetch(`${BASE}/api/tournaments/${id}`));
}

export type StreamHandlers = {
  onHypothesis: (h: Hypothesis) => void;
  onQuery: (hypothesisId: string | null, ev: Partial<Evidence>) => void;
  onVerdict: (hypothesisId: string | null, verdict: Verdict, ev?: Partial<Evidence>, full?: Hypothesis) => void;
  onRound: (round: number) => void;
  onDone: (payload: unknown) => void;
  onError: (payload: unknown) => void;
};

function asQuerySpec(q: unknown): QuerySpec {
  const o = (q ?? {}) as Record<string, unknown>;
  return {
    sql: String(o.sql ?? ""),
    predicate: String(o.predicate ?? ""),
    expect: o.expect,
  };
}

export function normalizeHypothesis(raw: unknown): Hypothesis | null {
  const o = (raw ?? {}) as Record<string, unknown>;
  const src = (o.hypothesis ?? o) as Record<string, unknown>;
  if (!src || typeof src !== "object") return null;
  const id = String(src.id ?? "");
  if (!id) return null;
  const queries = Array.isArray(src.queries) ? src.queries.map(asQuerySpec) : [];
  const evidence = Array.isArray(src.evidence) ? (src.evidence as Evidence[]) : [];
  const verdictRaw = src.verdict;
  const verdict =
    verdictRaw === "survived" || verdictRaw === "rejected" || verdictRaw === "unknown"
      ? (verdictRaw as Verdict)
      : null;
  return {
    id,
    category: String(src.category ?? "uncategorised"),
    statement: String(src.statement ?? ""),
    queries,
    verdict,
    evidence,
    model: src.model != null ? String(src.model) : undefined,
    latency_ms: typeof src.latency_ms === "number" ? src.latency_ms : undefined,
  };
}

function idFrom(o: Record<string, unknown>): string | null {
  const v = o.hypothesis_id ?? o.hypothesisId ?? o.id;
  return v != null ? String(v) : null;
}

export function streamTournament(id: string, handlers: StreamHandlers): () => void {
  const es = new EventSource(`${BASE}/api/tournaments/${id}/stream`);

  const listen = (kind: string, fn: (data: unknown) => void) => {
    es.addEventListener(kind, (e) => {
      const msg = e as MessageEvent;
      let data: unknown = null;
      try {
        data = JSON.parse(msg.data);
      } catch {
        data = msg.data;
      }
      fn(data);
    });
  };

  listen("hypothesis", (data) => {
    const o = (data ?? {}) as Record<string, unknown>;
    const list = Array.isArray(o.hypotheses) ? o.hypotheses : [data];
    for (const item of list) {
      const h = normalizeHypothesis(item);
      if (h) handlers.onHypothesis({ ...h, verdict: null });
    }
  });

  listen("query", (data) => {
    const o = (data ?? {}) as Record<string, unknown>;
    const ev = (o.evidence ?? o) as Record<string, unknown>;
    handlers.onQuery(idFrom(o), {
      sql: ev.sql != null ? String(ev.sql) : undefined,
      rows: Array.isArray(ev.rows) ? (ev.rows as Record<string, unknown>[]) : undefined,
      passed: typeof ev.passed === "boolean" ? ev.passed : undefined,
      predicate: ev.predicate != null ? String(ev.predicate) : undefined,
      expect: ev.expect,
      error: typeof ev.error === "string" ? ev.error : undefined,
      round: typeof ev.round === "number" ? ev.round : undefined,
    });
  });

  listen("verdict", (data) => {
    const o = (data ?? {}) as Record<string, unknown>;
    const full = normalizeHypothesis(o.hypothesis ?? data);
    if (full && full.verdict) {
      handlers.onVerdict(full.id, full.verdict, undefined, full);
      return;
    }
    const v = String(o.verdict ?? "");
    if (v !== "survived" && v !== "rejected" && v !== "unknown") return;
    const ev = o.evidence as Record<string, unknown> | undefined;
    handlers.onVerdict(
      idFrom(o),
      v,
      ev
        ? {
            sql: ev.sql != null ? String(ev.sql) : undefined,
            rows: Array.isArray(ev.rows) ? (ev.rows as Record<string, unknown>[]) : undefined,
            passed: typeof ev.passed === "boolean" ? ev.passed : undefined,
          }
        : undefined,
    );
  });

  listen("round", (data) => {
    const o = (data ?? {}) as Record<string, unknown>;
    handlers.onRound(typeof o.round === "number" ? o.round : 2);
  });
  listen("done", handlers.onDone);
  listen("error", (data) => {
    if (data && typeof data === "object" && "error" in (data as Record<string, unknown>)) {
      handlers.onError(data);
    }
  });

  es.onerror = () => {
    if (es.readyState === EventSource.CLOSED) {
      handlers.onError({ error: "stream closed" });
    }
  };

  return () => es.close();
}
