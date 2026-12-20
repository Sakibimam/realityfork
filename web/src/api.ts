import type { Anomaly, DonePayload, Evidence, Hypothesis, QuerySpec, Verdict } from "./types";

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

export async function fetchAnomalies(datasetId?: string | null): Promise<Anomaly[]> {
  const q = datasetId ? `?dataset_id=${encodeURIComponent(datasetId)}` : "";
  return json(await fetch(`${BASE}/api/anomalies${q}`));
}

export type DatasetMapping = {
  date: string;
  revenue?: string;
  quantity?: string;
  price?: string;
  dimensions: Record<string, string>;
};

export type DatasetInfo = {
  dataset_id: string;
  rows: number;
  date_range: [string, string] | null;
  dimensions: string[];
};

export async function uploadDataset(file: File, mapping: DatasetMapping): Promise<DatasetInfo> {
  const form = new FormData();
  form.append("file", file);
  form.append("mapping", JSON.stringify(mapping));
  return json(await fetch(`${BASE}/api/datasets`, { method: "POST", body: form }));
}

export async function createTournament(
  anomaly_id: string,
  n: number,
  datasetId?: string | null
): Promise<{ id: string }> {
  const res = await fetch(`${BASE}/api/tournaments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(datasetId ? { anomaly_id, n, dataset_id: datasetId } : { anomaly_id, n }),
  });
  return json(res);
}

export async function fetchTournament(id: string): Promise<Record<string, unknown>> {
  return json(await fetch(`${BASE}/api/tournaments/${id}`));
}

export type StreamHandlers = {
  onHypothesis: (h: Hypothesis) => void;
  onQuery: (hypothesisId: string | null, ev: Partial<Evidence>) => void;
  onVerdict: (hypothesisId: string | null, verdict: Verdict, full?: Hypothesis) => void;
  onRound: (round: number) => void;
  onDone: (payload: DonePayload) => void;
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

function parseEvent(raw: string): unknown {
  try {
    return JSON.parse(raw);
  } catch {
    return raw;
  }
}

export function streamTournament(id: string, handlers: StreamHandlers): () => void {
  const es = new EventSource(`${BASE}/api/tournaments/${id}/stream`);
  let finished = false;

  const listen = (kind: string, fn: (data: unknown) => void) => {
    es.addEventListener(kind, (e) => {
      const msg = e as MessageEvent;
      fn(parseEvent(msg.data));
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
    handlers.onQuery(idFrom(o), {
      sql: o.sql != null ? String(o.sql) : undefined,
      rows: Array.isArray(o.rows) ? (o.rows as Record<string, unknown>[]) : [],
      passed: typeof o.passed === "boolean" ? o.passed : undefined,
      predicate: o.predicate != null ? String(o.predicate) : undefined,
      expect: o.expect,
      error: typeof o.error === "string" ? o.error : o.error === null ? null : undefined,
      round: typeof o.round === "number" ? o.round : undefined,
      latency_ms: typeof o.latency_ms === "number" ? o.latency_ms : undefined,
    });
  });

  listen("verdict", (data) => {
    const o = (data ?? {}) as Record<string, unknown>;
    const full = normalizeHypothesis(o.hypothesis ?? data);
    if (full && full.verdict) {
      handlers.onVerdict(full.id, full.verdict, full);
      return;
    }
    const v = String(o.verdict ?? "");
    if (v !== "survived" && v !== "rejected" && v !== "unknown") return;
    handlers.onVerdict(idFrom(o), v);
  });

  listen("round", (data) => {
    const o = (data ?? {}) as Record<string, unknown>;
    handlers.onRound(typeof o.round === "number" ? o.round : 2);
  });

  listen("done", (data) => {
    finished = true;
    handlers.onDone((data ?? {}) as DonePayload);
  });

  // EventSource fires a plain "error" event on disconnect too (including the normal
  // close after "done"). Only a named server event carries data and counts as a failure.
  es.addEventListener("error", (e) => {
    if (finished) return;
    const msg = e as MessageEvent;
    if (typeof msg.data !== "string") return;
    finished = true;
    const o = (parseEvent(msg.data) ?? {}) as Record<string, unknown>;
    handlers.onError({ error: typeof o.error === "string" ? o.error : "The tournament stream reported an error." });
  });

  es.onerror = () => {
    if (finished) {
      es.close();
      return;
    }
    es.close();
    handlers.onError({ error: "Lost the tournament stream. The API may be down." });
  };

  return () => es.close();
}
