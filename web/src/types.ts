export type Anomaly = {
  id: string;
  metric: string;
  dimension: string;
  value: string;
  date: string;
  observed: number;
  expected: number;
  z: number;
};

export type QuerySpec = {
  sql: string;
  predicate: string;
  expect?: unknown;
};

export type Evidence = {
  sql: string;
  rows: Record<string, unknown>[];
  passed?: boolean;
  predicate?: string;
  expect?: unknown;
  error?: string | null;
  round?: number;
  latency_ms?: number;
};

export type Verdict = "survived" | "rejected" | "unknown";

export type Hypothesis = {
  id: string;
  category: string;
  statement: string;
  queries: QuerySpec[];
  verdict: Verdict | null;
  evidence: Evidence[];
  model?: string;
  latency_ms?: number | null;
  tokens?: number | null;
};

export type DonePayload = {
  id?: string;
  counts?: Partial<Record<Verdict, number>>;
  wall_clock_ms?: number;
  tokens?: { prompt?: number; completion?: number; total?: number } | number;
  cost_usd?: number;
  rounds?: number;
  deduped?: number;
  models?: Record<string, number>;
  llm_calls?: number;
  early_stopped?: boolean;
  timed_out?: boolean;
  abstained?: boolean;
  abstain_reason?: string;
};

export type Usage = {
  tokens: number | null;
  cost: number | null;
};

export type ReplayAnomaly = {
  id: string;
  metric?: string;
  dimension?: string;
  value?: string | null;
  date?: string | null;
  start?: string | null;
  end?: string | null;
  observed?: number | null;
  expected?: number | null;
  z?: number | null;
  description?: string;
};

export type ReplayMeta = {
  name: string;
  recorded_at: string;
  source?: string;
  model?: string;
  models?: Record<string, number>;
  llm_calls?: number;
  tokens?: { prompt?: number; completion?: number; total?: number };
  cost_usd?: number;
  wall_clock_s?: number;
  anomaly?: ReplayAnomaly;
  description?: string;
  timeline?: string;
};

export type ReplayEvent = {
  kind: "hypothesis" | "query" | "verdict" | "round" | "done";
  t: number;
  payload: unknown;
};

export type ReplayFile = {
  meta: ReplayMeta;
  events: ReplayEvent[];
};
