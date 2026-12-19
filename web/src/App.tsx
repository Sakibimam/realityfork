import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  createTournament,
  fetchAnomalies,
  fetchTournament,
  normalizeHypothesis,
  streamTournament,
} from "./api";
import type { Anomaly, Hypothesis, Verdict } from "./types";
import { AnomalyChart } from "./components/AnomalyChart";
import { DetailDrawer } from "./components/DetailDrawer";
import { HypothesisCard } from "./components/HypothesisCard";
import { fmtClock, fmtCost } from "./format";

type Phase = "idle" | "running" | "done" | "error";

function extractUsage(p: unknown): { tokens?: number; cost?: number } {
  if (!p || typeof p !== "object") return {};
  const o = p as Record<string, unknown>;
  const u = (o.usage && typeof o.usage === "object" ? o.usage : o) as Record<string, unknown>;
  let tokens: number | undefined;
  const direct = u.total_tokens ?? u.tokens;
  if (typeof direct === "number") tokens = direct;
  else if (direct && typeof direct === "object") {
    const d = direct as Record<string, unknown>;
    if (typeof d.total === "number") tokens = d.total;
    else tokens = (Number(d.prompt) || 0) + (Number(d.completion) || 0);
  }
  else if (typeof u.prompt_tokens === "number" || typeof u.completion_tokens === "number") {
    tokens = (Number(u.prompt_tokens) || 0) + (Number(u.completion_tokens) || 0);
  } else if (typeof u.input_tokens === "number" || typeof u.output_tokens === "number") {
    tokens = (Number(u.input_tokens) || 0) + (Number(u.output_tokens) || 0);
  }
  const costRaw = u.cost_usd ?? u.cost ?? u.total_cost ?? u.usd;
  const cost = typeof costRaw === "number" ? costRaw : undefined;
  return { tokens, cost };
}

function withViewTransition(fn: () => void) {
  const doc = document as Document & {
    startViewTransition?: (cb: () => void) => { ready?: Promise<unknown>; finished?: Promise<unknown> } | undefined;
  };
  if (typeof doc.startViewTransition === "function" && document.visibilityState === "visible") {
    try {
      const t = doc.startViewTransition(fn);
      t?.ready?.catch(() => {});
      t?.finished?.catch(() => {});
      return;
    } catch {
      /* fall through */
    }
  }
  fn();
}

function LiveClock({ startedAt, endedAt }: { startedAt: number | null; endedAt: number | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (startedAt == null || endedAt != null) return;
    const t = window.setInterval(() => setNow(Date.now()), 100);
    return () => window.clearInterval(t);
  }, [startedAt, endedAt]);
  if (startedAt == null) return <span className="clock-value">00:00.0</span>;
  const endSec = endedAt ?? now / 1000;
  return <span className="clock-value">{fmtClock(endSec - startedAt)}</span>;
}

export default function App() {
  const [anomalies, setAnomalies] = useState<Anomaly[]>([]);
  const [anomaliesError, setAnomaliesError] = useState<string | null>(null);
  const [loadingAnomalies, setLoadingAnomalies] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [n, setN] = useState(40);
  const [tid, setTid] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [hyps, setHyps] = useState<Record<string, Hypothesis>>({});
  const [order, setOrder] = useState<string[]>([]);
  const [round, setRound] = useState(0);
  const [tokens, setTokens] = useState(0);
  const [cost, setCost] = useState(0);
  const [usageReported, setUsageReported] = useState(false);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [endedAt, setEndedAt] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [queryEvents, setQueryEvents] = useState(0);

  const usageRef = useRef({ tokens: 0, cost: 0 });
  const tidRef = useRef<string | null>(null);
  const seenQueries = useRef(new Set<string>());

  const loadAnomalies = useCallback(async () => {
    setLoadingAnomalies(true);
    setAnomaliesError(null);
    try {
      const list = await fetchAnomalies();
      setAnomalies(list);
      setSelectedId((cur) => cur ?? (list.length ? list[0].id : null));
    } catch (e) {
      setAnomaliesError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingAnomalies(false);
    }
  }, []);

  useEffect(() => {
    void loadAnomalies();
  }, [loadAnomalies]);

  const addUsage = useCallback((p: unknown) => {
    const { tokens: t, cost: c } = extractUsage(p);
    if (t == null && c == null) return;
    setUsageReported(true);
    if (t != null) {
      usageRef.current.tokens = Math.max(usageRef.current.tokens, t);
      setTokens(usageRef.current.tokens);
    }
    if (c != null) {
      usageRef.current.cost = Math.max(usageRef.current.cost, c);
      setCost(usageRef.current.cost);
    }
  }, []);

  const upsertHypothesis = useCallback((h: Hypothesis) => {
    setHyps((prev) => {
      const existing = prev[h.id];
      if (!existing) {
        setOrder((o) => (o.includes(h.id) ? o : [...o, h.id]));
        return { ...prev, [h.id]: h };
      }
      const merged: Hypothesis = {
        ...existing,
        ...h,
        queries: h.queries.length ? h.queries : existing.queries,
        evidence: h.evidence.length ? h.evidence : existing.evidence,
        verdict: h.verdict ?? existing.verdict,
        latency_ms: h.latency_ms ?? existing.latency_ms,
        model: h.model ?? existing.model,
      };
      return { ...prev, [h.id]: merged };
    });
  }, []);

  // Subscribe to the tournament SSE stream whenever tid changes.
  useEffect(() => {
    if (!tid) return;
    let cancelled = false;
    const close = streamTournament(tid, {
      onHypothesis: (h) => {
        if (!cancelled) upsertHypothesis(h);
      },
      onQuery: (hid, ev) => {
        if (cancelled) return;
        const qkey = `${hid}|${ev.sql ?? ""}|${ev.round ?? 1}`;
        if (!seenQueries.current.has(qkey)) {
          seenQueries.current.add(qkey);
          setQueryEvents((q) => q + 1);
        }
        addUsage(ev);
        if (!hid) return;
        setHyps((prev) => {
          const cur = prev[hid];
          if (!cur) return prev;
          const evidence = [...cur.evidence];
          const idx = evidence.findIndex((e) => e.sql === ev.sql);
          if (idx >= 0) evidence[idx] = { ...evidence[idx], ...ev } as Hypothesis["evidence"][number];
          else if (ev.sql != null) evidence.push({ sql: ev.sql, rows: ev.rows ?? [], passed: ev.passed });
          return { ...prev, [hid]: { ...cur, evidence } };
        });
      },
      onVerdict: (hid, verdict: Verdict, ev, full) => {
        if (cancelled) return;
        addUsage(ev);
        if (full) {
          withViewTransition(() => upsertHypothesis({ ...full, verdict }));
          return;
        }
        withViewTransition(() => {
          setHyps((prev) => {
            if (!hid) {
              // no id in payload: can't attribute safely
              return prev;
            }
            const cur = prev[hid];
            if (!cur) {
              return {
                ...prev,
                [hid]: {
                  id: hid,
                  category: "uncategorised",
                  statement: "Hypothesis details arriving",
                  queries: [],
                  evidence: ev ? [{ sql: ev.sql ?? "", rows: ev.rows ?? [], passed: ev.passed }] : [],
                  verdict,
                },
              };
            }
            const evidence = [...cur.evidence];
            if (ev && ev.sql != null) {
              const idx = evidence.findIndex((e) => e.sql === ev.sql);
              if (idx >= 0) evidence[idx] = { ...evidence[idx], ...ev } as Hypothesis["evidence"][number];
              else evidence.push({ sql: ev.sql, rows: ev.rows ?? [], passed: ev.passed });
            }
            return { ...prev, [hid]: { ...cur, verdict, evidence } };
          });
        });
      },
      onRound: (r) => {
        if (cancelled) return;
        setRound(r);
      },
      onDone: (p) => {
        if (cancelled) return;
        addUsage(p);
        setEndedAt(Date.now() / 1000);
        setPhase("done");
        void fetchTournament(tid)
          .then((full) => {
            if (cancelled) return;
            const result = (full.result ?? full) as Record<string, unknown>;
            addUsage(result);
            const list = (result.hypotheses ?? full.hypotheses) as unknown[] | undefined;
            if (Array.isArray(list)) {
              withViewTransition(() => {
                for (const raw of list) {
                  const h = normalizeHypothesis(raw);
                  if (h) upsertHypothesis(h);
                }
              });
            }
            if (typeof full.finished_at === "number") setEndedAt(full.finished_at);
            if (typeof full.started_at === "number") setStartedAt(full.started_at);
          })
          .catch(() => {
            /* stream already carried the events; full fetch is a reconciliation pass */
          });
      },
      onError: (p) => {
        if (cancelled) return;
        const msg = (p as Record<string, unknown>)?.error;
        if (msg) {
          setError(String(msg));
          setPhase("error");
          setEndedAt(Date.now() / 1000);
        }
      },
    });
    return () => {
      cancelled = true;
      close();
    };
  }, [tid, addUsage, upsertHypothesis]);

  // When finished, any hypothesis still without a verdict counts as unknown.
  useEffect(() => {
    if (phase !== "done") return;
    setHyps((prev) => {
      let changed = false;
      const next: Record<string, Hypothesis> = {};
      for (const [id, h] of Object.entries(prev)) {
        if (!h.verdict) {
          next[id] = { ...h, verdict: "unknown" };
          changed = true;
        } else next[id] = h;
      }
      return changed ? next : prev;
    });
  }, [phase]);

  const run = async () => {
    if (!selectedId || phase === "running") return;
    setError(null);
    setHyps({});
    setOrder([]);
    setRound(0);
    setQueryEvents(0);
    seenQueries.current = new Set();
    setTokens(0);
    setCost(0);
    setUsageReported(false);
    usageRef.current = { tokens: 0, cost: 0 };
    setEndedAt(null);
    setOpenId(null);
    setStartedAt(Date.now() / 1000);
    setPhase("running");
    try {
      const { id } = await createTournament(selectedId, n);
      tidRef.current = id;
      setTid(id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPhase("error");
      setEndedAt(Date.now() / 1000);
    }
  };

  const ordered = useMemo(() => order.map((id) => hyps[id]).filter(Boolean), [order, hyps]);
  const inFlight = ordered.filter((h) => !h.verdict);
  const columns: { key: Verdict; label: string; sub: string }[] = [
    { key: "survived", label: "Survived", sub: "predicates held on the data" },
    { key: "rejected", label: "Rejected", sub: "killed by query evidence" },
    { key: "unknown", label: "Unknown", sub: "no decisive evidence" },
  ];
  const open = openId ? hyps[openId] ?? null : null;
  const selectedAnomaly = anomalies.find((a) => a.id === selectedId) ?? null;
  const total = ordered.length;
  const counts = {
    survived: ordered.filter((h) => h.verdict === "survived").length,
    rejected: ordered.filter((h) => h.verdict === "rejected").length,
    unknown: ordered.filter((h) => h.verdict === "unknown").length,
  };
  const statusLabel =
    phase === "running"
      ? round > 0
        ? `ROUND ${round}`
        : "RUNNING"
      : phase === "done"
        ? "VERDICT COMPLETE"
        : phase === "error"
          ? "ERROR"
          : "IDLE";

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true" className="brand-mark">
            <path d="M3 13h6l3-8 4 16 3-8h4" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinejoin="round" strokeLinecap="round" />
          </svg>
          <span className="wordmark">RealityFork</span>
          <span className="tagline">explanations die on evidence</span>
        </div>
        <div className="meters">
          <div className="meter">
            <span className="meter-label">Status</span>
            <span className={`status-chip st-${phase}`}>
              {phase === "running" && <span className="live-dot" />}
              {statusLabel}
            </span>
          </div>
          <div className="meter">
            <span className="meter-label">Clock</span>
            <LiveClock startedAt={startedAt} endedAt={endedAt} />
          </div>
          <div className="meter">
            <span className="meter-label">Tokens</span>
            <span className="clock-value">{usageReported ? tokens.toLocaleString("en") : "not reported"}</span>
          </div>
          <div className="meter">
            <span className="meter-label">Cost</span>
            <span className="clock-value">{usageReported ? fmtCost(cost) : "$0.00"}</span>
          </div>
        </div>
      </header>

      <main className="shell">
        <section className="panel anomaly-panel">
          <div className="panel-head">
            <div>
              <h1 className="panel-title">Anomaly field</h1>
              <p className="panel-sub">
                Same-weekday z-score across {anomalies.length ? new Set(anomalies.map((a) => a.dimension)).size : 0} dimensions.
                Choose the drop to put on trial.
              </p>
            </div>
            <div className="run-controls">
              <label className="n-field">
                <span>Hypotheses</span>
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={n}
                  onChange={(e) => setN(Math.max(1, Math.min(200, Number(e.target.value) || 1)))}
                  disabled={phase === "running"}
                />
              </label>
              <button type="button" className="btn primary" onClick={run} disabled={!selectedId || phase === "running"}>
                {phase === "running" ? "Running tournament" : "Run tournament"}
              </button>
            </div>
          </div>

          {loadingAnomalies && <div className="chart-empty">Detecting anomalies from DuckDB.</div>}
          {anomaliesError && (
            <div className="error-box">
              <div>
                <strong>API unreachable.</strong> {anomaliesError}
              </div>
              <button type="button" className="btn ghost" onClick={() => void loadAnomalies()}>
                Retry
              </button>
            </div>
          )}
          {!loadingAnomalies && !anomaliesError && (
            <AnomalyChart anomalies={anomalies} selectedId={selectedId} onSelect={setSelectedId} />
          )}

          {selectedAnomaly && (
            <div className="trial-strip">
              <span className="trial-label">On trial</span>
              <span className="trial-main">
                {selectedAnomaly.metric} drop for <strong>{selectedAnomaly.dimension} {selectedAnomaly.value}</strong> on{" "}
                <strong>{selectedAnomaly.date}</strong>
              </span>
              <span className="trial-z">z {selectedAnomaly.z.toFixed(2)}</span>
            </div>
          )}
          {error && (
            <div className="error-box">
              <div>
                <strong>Tournament error.</strong> {error}
              </div>
            </div>
          )}
        </section>

        <section className="board">
          <div className="board-summary">
            <div className="sum-item">
              <span className="sum-num">{total}</span>
              <span className="sum-label">hypotheses</span>
            </div>
            <div className="sum-item sum-survived">
              <span className="sum-num">{counts.survived}</span>
              <span className="sum-label">survived</span>
            </div>
            <div className="sum-item sum-rejected">
              <span className="sum-num">{counts.rejected}</span>
              <span className="sum-label">rejected</span>
            </div>
            <div className="sum-item sum-unknown">
              <span className="sum-num">{counts.unknown}</span>
              <span className="sum-label">unknown</span>
            </div>
            <div className="sum-item">
              <span className="sum-num">{inFlight.length}</span>
              <span className="sum-label">in flight</span>
            </div>
            <div className="sum-item">
              <span className="sum-num">{queryEvents}</span>
              <span className="sum-label">queries run</span>
            </div>
          </div>

          {phase === "idle" && total === 0 && (
            <div className="board-empty">
              <div className="board-empty-title">Nothing on the docket yet.</div>
              <div className="board-empty-sub">
                Pick an anomaly above and run the tournament. Forty explanations enter, each one gets falsification SQL, and the data decides.
              </div>
            </div>
          )}

          {(phase === "running" || total > 0) && (
            <>
              <div className="inflight">
                <div className="inflight-head">
                  <span className="inflight-title">In flight</span>
                  <span className="inflight-count">{inFlight.length} generating or under test</span>
                  {round > 1 && <span className="round-chip">Round {round}: follow-up queries</span>}
                </div>
                <div className="inflight-row">
                  {inFlight.length === 0 ? (
                    <div className="inflight-empty">
                      {phase === "running" ? "Waiting for the next hypothesis" : "All hypotheses have verdicts"}
                    </div>
                  ) : (
                    inFlight.map((h) => <HypothesisCard key={h.id} h={h} onOpen={setOpenId} compact />)
                  )}
                </div>
              </div>

              <div className="columns">
                {columns.map((col) => {
                  const items = ordered.filter((h) => h.verdict === col.key);
                  return (
                    <div key={col.key} className={`column col-${col.key}`}>
                      <div className="col-head">
                        <div>
                          <span className="col-title">{col.label}</span>
                          <span className="col-sub">{col.sub}</span>
                        </div>
                        <span className="col-count">{items.length}</span>
                      </div>
                      <div className="col-body">
                        {items.length === 0 ? (
                          <div className="col-empty">none yet</div>
                        ) : (
                          items.map((h) => <HypothesisCard key={h.id} h={h} onOpen={setOpenId} />)
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </>
          )}
        </section>
      </main>

      <DetailDrawer h={open} onClose={() => setOpenId(null)} />
    </div>
  );
}
