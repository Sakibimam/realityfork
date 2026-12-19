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
  latency_ms?: number;
};

export type DonePayload = {
  id?: string;
  counts?: Partial<Record<Verdict, number>>;
  wall_clock_ms?: number;
  tokens?: { prompt?: number; completion?: number; total?: number } | number;
  cost_usd?: number;
  rounds?: number;
  deduped?: number;
  early_stopped?: boolean;
  timed_out?: boolean;
};

export type Usage = {
  tokens: number | null;
  cost: number | null;
};
