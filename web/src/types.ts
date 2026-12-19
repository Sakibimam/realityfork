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

export type Usage = {
  tokens: number;
  cost: number;
  reported: boolean;
};

export type TournamentSummary = {
  id: string;
  status: string;
  error?: string | null;
  started_at?: number;
  finished_at?: number | null;
  elapsed_s?: number;
};
