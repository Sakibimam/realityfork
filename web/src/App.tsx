import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createTournament, fetchAnomalies, fetchTournament, normalizeHypothesis, streamTournament } from "./api";
import type { Anomaly, DonePayload, Evidence, Hypothesis, Verdict } from "./types";
import { AnomalyQueue } from "./components/AnomalyQueue";
import { DetailDrawer } from "./components/DetailDrawer";
import { HypothesisCard } from "./components/HypothesisCard";
import { UploadDataset } from "./components/UploadDataset";
import { fmtClock, fmtCost, fmtMoney, fmtTokens } from "./format";

type Phase = "idle" | "running" | "done" | "error";

function withViewTransition(fn: () => void) {
  const doc = document as Document & {
    startViewTransition?: (cb: () => void) => { ready?: Promise<unknown>; finished?: Promise<unknown> } | undefined;
  };
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!reduce && typeof doc.startViewTransition === "function" && document.visibilityState === "visible") {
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

function usageFrom(p: unknown): { tokens: number | null; cost: number | null } {
  if (!p || typeof p !== "object") return { tokens: null, cost: null };
  const o = p as Record<string, unknown>;
  let tokens: number | null = null;
  const t = o.tokens;
  if (typeof t === "number") tokens = t;
  else if (t && typeof t === "object") {
    const d = t as Record<string, unknown>;
    if (typeof d.total === "number") tokens = d.total;
    else if (typeof d.prompt === "number" || typeof d.completion === "number") {
      tokens = (Number(d.prompt) || 0) + (Number(d.completion) || 0);
    }
  } else if (typeof o.total_tokens === "number") {
    tokens = o.total_tokens;
  }
  const c = o.cost_usd ?? o.cost;
  const cost = typeof c === "number" ? c : null;
  return { tokens, cost };
}

function LiveClock({ startedAt, endedAt }: { startedAt: number | null; endedAt: number | null }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (startedAt == null || endedAt != null) return;
    const t = window.setInterval(() => setNow(Date.now()), 100);
    return () => window.clearInterval(t);
  }, [startedAt, endedAt]);
  if (startedAt == null) return <span className="meter-value">00:00.0</span>;
  const endSec = endedAt ?? now / 1000;
  return <span className="meter-value">{fmtClock(endSec - startedAt)}</span>;
}

function mergeEvidence(cur: Evidence[], incoming: Evidence): Evidence[] {
  const key = (e: Evidence) => `${e.round ?? 1}|${e.sql}`;
  const k = key(incoming);
  const idx = cur.findIndex((e) => key(e) === k);
  if (idx >= 0) {
    const next = [...cur];
    next[idx] = { ...next[idx], ...incoming };
    return next;
  }
  return [...cur, incoming];
}

export default function App() {
  const [anomalies, setAnomalies] = useState<Anomaly[]>([]);
  const [anomaliesError, setAnomaliesError] = useState<string | null>(null);
  const [loadingAnomalies, setLoadingAnomalies] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [datasetId, setDatasetId] = useState<string | null>(null);

  const [n, setN] = useState(40);
  const [tid, setTid] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [hyps, setHyps] = useState<Record<string, Hypothesis>>({});
  const [order, setOrder] = useState<string[]>([]);
  const [round, setRound] = useState(0);
  const [tokens, setTokens] = useState<number | null>(null);
  const [cost, setCost] = useState<number | null>(null);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [endedAt, setEndedAt] = useState<number | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [queryEvents, setQueryEvents] = useState(0);
  const [deduped, setDeduped] = useState(0);
  const [earlyStopped, setEarlyStopped] = useState(false);

  const seenQueries = useRef(new Set<string>());
  const doneRef = useRef<string | null>(null);

  const loadAnomalies = useCallback(async () => {
    setLoadingAnomalies(true);
    setAnomaliesError(null);
    try {
      const list = await fetchAnomalies(datasetId);
      setAnomalies(list);
      setSelectedId((cur) => {
        if (cur && list.some((a) => a.id === cur)) return cur;
        return list.length ? [...list].sort((a, b) => b.z - a.z)[0].id : null;
      });
    } catch (e) {
      setAnomaliesError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoadingAnomalies(false);
    }
  }, [datasetId]);

  useEffect(() => {
    void loadAnomalies();
  }, [loadAnomalies]);

  // A tournament id in the URL restores the run: the API stream replays its events from the start.
  useEffect(() => {
    const saved = new URLSearchParams(window.location.search).get("tournament");
    if (!saved) return;
    setPhase("running");
    setStartedAt(Date.now() / 1000);
    setTid(saved);
    void fetchTournament(saved)
      .then((full) => {
        if (typeof full.started_at === "number") setStartedAt(full.started_at);
        if (typeof full.finished_at === "number" && full.status !== "running") setEndedAt(full.finished_at);
      })
      .catch((e) => {
        setRunError(e instanceof Error ? e.message : String(e));
        setPhase("error");
      });
  }, []);

  const upsertHypothesis = useCallback((h: Hypothesis) => {
    setHyps((prev) => {
      const existing = prev[h.id];
      if (!existing) {
        setOrder((o) => (o.includes(h.id) ? o : [...o, h.id]));
        return { ...prev, [h.id]: h };
      }
      let evidence = existing.evidence;
      for (const ev of h.evidence) evidence = mergeEvidence(evidence, ev);
      const merged: Hypothesis = {
        ...existing,
        ...h,
        queries: h.queries.length ? h.queries : existing.queries,
        evidence,
        verdict: h.verdict ?? existing.verdict,
        latency_ms: h.latency_ms ?? existing.latency_ms,
        model: h.model ?? existing.model,
      };
      return { ...prev, [h.id]: merged };
    });
  }, []);

  useEffect(() => {
    if (!tid) return;
    let cancelled = false;
    const close = streamTournament(tid, {
      onHypothesis: (h) => {
        if (!cancelled) upsertHypothesis({ ...h, verdict: null });
      },
      onQuery: (hid, ev) => {
        if (cancelled) return;
        const qkey = `${hid}|${ev.round ?? 1}|${ev.sql ?? ""}`;
        if (!seenQueries.current.has(qkey)) {
          seenQueries.current.add(qkey);
          setQueryEvents((q) => q + 1);
        }
        if (!hid || ev.sql == null) return;
        const sql = ev.sql;
        setHyps((prev) => {
          const cur = prev[hid];
          if (!cur) return prev;
          const full: Evidence = {
            sql,
            rows: ev.rows ?? [],
            passed: ev.passed,
            predicate: ev.predicate,
            expect: ev.expect,
            error: ev.error,
            round: ev.round,
            latency_ms: ev.latency_ms,
          };
          const queries =
            ev.predicate == null || cur.queries.some((q) => q.sql === sql)
              ? cur.queries
              : [...cur.queries, { sql, predicate: ev.predicate, expect: ev.expect }];
          return { ...prev, [hid]: { ...cur, queries, evidence: mergeEvidence(cur.evidence, full) } };
        });
      },
      onVerdict: (hid, verdict: Verdict, full) => {
        if (cancelled) return;
        withViewTransition(() => {
          if (full) {
            upsertHypothesis({ ...full, verdict });
            return;
          }
          if (!hid) return;
          setHyps((prev) => {
            const cur = prev[hid];
            if (!cur) return prev;
            return { ...prev, [hid]: { ...cur, verdict } };
          });
        });
      },
      onRound: (r) => {
        if (!cancelled) setRound(r);
      },
      onDone: (p: DonePayload) => {
        if (cancelled || doneRef.current === tid) return;
        doneRef.current = tid;
        const u = usageFrom(p);
        if (u.tokens != null) setTokens(u.tokens);
        if (u.cost != null) setCost(u.cost);
        if (typeof p.deduped === "number") setDeduped(p.deduped);
        if (p.early_stopped) setEarlyStopped(true);
        if (typeof p.wall_clock_ms === "number" && startedAt == null) {
          setEndedAt(Date.now() / 1000);
        } else {
          setEndedAt(Date.now() / 1000);
        }
        setPhase("done");
        void fetchTournament(tid)
          .then((full) => {
            if (cancelled) return;
            const result = (full.result ?? full) as Record<string, unknown>;
            const ru = usageFrom(result);
            if (ru.tokens != null) setTokens(ru.tokens);
            if (ru.cost != null) setCost(ru.cost);
            if (typeof full.started_at === "number") setStartedAt(full.started_at);
            if (typeof full.finished_at === "number") setEndedAt(full.finished_at);
            const list = (result.hypotheses ?? full.hypotheses) as unknown[] | undefined;
            if (Array.isArray(list)) {
              withViewTransition(() => {
                for (const raw of list) {
                  const h = normalizeHypothesis(raw);
                  if (h) upsertHypothesis(h);
                }
              });
            }
          })
          .catch(() => {
            /* the stream already carried the events */
          });
      },
      onError: (p) => {
        if (cancelled) return;
        const msg = (p as Record<string, unknown>)?.error;
        setRunError(msg ? String(msg) : "The tournament stream failed.");
        setPhase("error");
        setEndedAt((cur) => cur ?? Date.now() / 1000);
      },
    });
    return () => {
      cancelled = true;
      close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tid, upsertHypothesis]);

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
    setRunError(null);
    setHyps({});
    setOrder([]);
    setRound(0);
    setQueryEvents(0);
    setDeduped(0);
    setEarlyStopped(false);
    seenQueries.current = new Set();
    doneRef.current = null;
    setTokens(null);
    setCost(null);
    setEndedAt(null);
    setOpenId(null);
    setStartedAt(Date.now() / 1000);
    setPhase("running");
    setTid(null);
    window.history.replaceState(null, "", window.location.pathname);
    try {
      const { id } = await createTournament(selectedId, n, datasetId);
      window.history.replaceState(null, "", `${window.location.pathname}?tournament=${encodeURIComponent(id)}`);
      setTid(id);
    } catch (e) {
      setRunError(e instanceof Error ? e.message : String(e));
      setPhase("error");
      setEndedAt(Date.now() / 1000);
    }
  };

  const ordered = useMemo(() => order.map((id) => hyps[id]).filter(Boolean), [order, hyps]);
  const inFlight = ordered.filter((h) => !h.verdict);
  const counts = useMemo(
    () => ({
      survived: ordered.filter((h) => h.verdict === "survived").length,
      rejected: ordered.filter((h) => h.verdict === "rejected").length,
      unknown: ordered.filter((h) => h.verdict === "unknown").length,
    }),
    [ordered],
  );
  const open = openId ? hyps[openId] ?? null : null;
  const selectedAnomaly = anomalies.find((a) => a.id === selectedId) ?? null;
  const total = ordered.length;
  const running = phase === "running";

  const statusLabel =
    phase === "running"
      ? round > 1
        ? `ROUND ${round}`
        : "RUNNING"
      : phase === "done"
        ? "COMPLETE"
        : phase === "error"
          ? "ERROR"
          : "IDLE";

  const lanes: {
    key: "flight" | Verdict;
    title: string;
    sub: string;
    items: Hypothesis[];
    empty: string;
  }[] = [
    {
      key: "flight",
      title: "In flight",
      sub: "generating and under test",
      items: inFlight,
      empty: running ? "Waiting for the next hypothesis" : "Nothing in flight",
    },
    {
      key: "survived",
      title: "Survived",
      sub: "predicates held on the data",
      items: ordered.filter((h) => h.verdict === "survived"),
      empty:
        phase === "done"
          ? "No hypothesis survived: every predicate was falsified by the data."
          : "None yet",
    },
    {
      key: "rejected",
      title: "Rejected",
      sub: "killed by query evidence",
      items: ordered.filter((h) => h.verdict === "rejected"),
      empty: phase === "done" ? "No hypothesis was rejected." : "None yet",
    },
    {
      key: "unknown",
      title: "Unknown",
      sub: "no decisive evidence",
      items: ordered.filter((h) => h.verdict === "unknown"),
      empty:
        phase === "done"
          ? "Every hypothesis was decided on evidence."
          : "Undecided hypotheses land here with their reason",
    },
  ];

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" className="brand-mark">
            <path
              d="M1.5 10h4l2.2-6 4 12 2.3-6h4.5"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.9"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          <span className="wordmark">RealityFork</span>
          <span className="tagline">explanations die on evidence</span>
        </div>
        <div className="meters" role="status" aria-live="off">
          <div className="meter">
            <span className="meter-label">Status</span>
            <span className={`status st-${phase}`}>
              {running && <span className="pulse" aria-hidden="true" />}
              {statusLabel}
            </span>
          </div>
          <div className="meter">
            <span className="meter-label">Clock</span>
            <LiveClock startedAt={startedAt} endedAt={endedAt} />
          </div>
          <div className="meter">
            <span className="meter-label">Tokens</span>
            <span className="meter-value">{tokens == null ? "pending" : fmtTokens(tokens)}</span>
          </div>
          <div className="meter">
            <span className="meter-label">Cost</span>
            <span className="meter-value">{cost == null ? "pending" : fmtCost(cost)}</span>
          </div>
        </div>
      </header>

      <main className="shell">
        <section className="panel anomaly-panel" aria-labelledby="queue-title">
          <div className="panel-head">
            <div>
              <h1 id="queue-title" className="panel-title">
                Anomaly queue
              </h1>
              <p className="panel-sub">
                Same-weekday z-score over {anomalies.length ? new Set(anomalies.map((a) => a.dimension)).size : 0}{" "}
                dimensions. Pick the anomaly to put on trial.
              </p>
            </div>
            <div className="run-controls">
              <label className="n-field">
                <span className="meter-label">Hypotheses</span>
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={n}
                  onChange={(e) => setN(Math.max(1, Math.min(200, Math.round(Number(e.target.value)) || 1)))}
                  disabled={running}
                  aria-label="Number of hypotheses"
                />
              </label>
              <button
                type="button"
                className="btn primary"
                onClick={() => void run()}
                disabled={!selectedId || running || !!anomaliesError}
              >
                {running ? "Running tournament" : "Run tournament"}
              </button>
            </div>
          </div>

          <UploadDataset onSelectDataset={setDatasetId} />

          {runError && (
            <div className="alert" role="alert">
              <div>
                <strong>Tournament failed.</strong> {runError}
              </div>
              {!running && selectedId && (
                <button type="button" className="btn ghost" onClick={() => void run()}>
                  Retry
                </button>
              )}
            </div>
          )}

          {loadingAnomalies && (
            <div className="queue-skeleton" aria-hidden="true">
              <div className="sk sk-bar" />
              <div className="sk sk-chart" />
              <div className="sk sk-trial" />
            </div>
          )}

          {!loadingAnomalies && anomaliesError && (
            <div className="alert" role="alert">
              <div>
                <strong>API unreachable.</strong> {anomaliesError}
              </div>
              <button type="button" className="btn ghost" onClick={() => void loadAnomalies()}>
                Retry
              </button>
            </div>
          )}

          {!loadingAnomalies && !anomaliesError && anomalies.length === 0 && (
            <div className="alert">
              <div>
                <strong>No anomalies detected.</strong> The detector returned nothing for this dataset. Check the data
                lane output and retry.
              </div>
              <button type="button" className="btn ghost" onClick={() => void loadAnomalies()}>
                Retry
              </button>
            </div>
          )}

          {!loadingAnomalies && !anomaliesError && anomalies.length > 0 && (
            <AnomalyQueue anomalies={anomalies} selectedId={selectedId} onSelect={setSelectedId} />
          )}

          {selectedAnomaly && (
            <div className="trial">
              <span className="trial-k">On trial</span>
              <span className="trial-main">
                {selectedAnomaly.metric} anomaly · <strong>{selectedAnomaly.dimension}</strong>{" "}
                <strong>{selectedAnomaly.value}</strong> on <strong>{selectedAnomaly.date}</strong>
              </span>
              <span className="trial-nums">
                <span>
                  observed <b>{fmtMoney(selectedAnomaly.observed)}</b>
                </span>
                <span>
                  expected <b>{fmtMoney(selectedAnomaly.expected)}</b>
                </span>
                <span className="trial-z">z {selectedAnomaly.z.toFixed(2)}</span>
              </span>
            </div>
          )}
        </section>

        <section className="board" aria-labelledby="board-title">
          <div className="board-head">
            <div className="board-title-row">
              <h2 id="board-title" className="panel-title">
                Tournament
              </h2>
              {round > 1 && <span className="round-chip">Round {round}: follow-up queries</span>}
              {deduped > 0 && <span className="meta-chip">{deduped} near-duplicates dropped</span>}
              {earlyStopped && <span className="meta-chip">early stop: survivor discriminated</span>}
            </div>
            <div className="summary">
              <div className="sum">
                <span className="sum-n">{total}</span>
                <span className="sum-l">hypotheses</span>
              </div>
              <div className="sum s-survived">
                <span className="sum-n">{counts.survived}</span>
                <span className="sum-l">survived</span>
              </div>
              <div className="sum s-rejected">
                <span className="sum-n">{counts.rejected}</span>
                <span className="sum-l">rejected</span>
              </div>
              <div className="sum s-unknown">
                <span className="sum-n">{counts.unknown}</span>
                <span className="sum-l">unknown</span>
              </div>
              <div className="sum s-flight">
                <span className="sum-n">{inFlight.length}</span>
                <span className="sum-l">in flight</span>
              </div>
              <div className="sum">
                <span className="sum-n">{queryEvents}</span>
                <span className="sum-l">queries run</span>
              </div>
            </div>
          </div>

          {phase === "idle" && total === 0 && (
            <div className="board-empty">
              <h3>Nothing on trial yet.</h3>
              <p>
                Pick an anomaly above and run the tournament. {n} explanations enter at once, each gets falsification
                SQL, and the data decides what survives.
              </p>
              <button
                type="button"
                className="btn primary"
                onClick={() => void run()}
                disabled={!selectedId || !!anomaliesError}
              >
                Run tournament
              </button>
            </div>
          )}

          {phase === "error" && total === 0 && (
            <div className="board-empty">
              <h3>The tournament did not finish.</h3>
              <p>{runError ?? "The API returned an error before any hypothesis arrived."}</p>
              <button
                type="button"
                className="btn primary"
                onClick={() => void run()}
                disabled={!selectedId || running}
              >
                Retry tournament
              </button>
            </div>
          )}

          {(phase !== "idle" || total > 0) && !(phase === "error" && total === 0) && (
            <div className="lanes">
              {lanes.map((lane) => (
                <div key={lane.key} className={`lane lane-${lane.key}`}>
                  <div className="lane-head">
                    <div>
                      <div className="lane-title">
                        {lane.key === "flight" && running && <span className="pulse" aria-hidden="true" />}
                        {lane.title}
                      </div>
                      <div className="lane-sub">{lane.sub}</div>
                    </div>
                    <span className="lane-count">{lane.items.length}</span>
                  </div>
                  <div className="lane-body">
                    {lane.items.length === 0 ? (
                      <div className={`lane-empty${lane.key === "survived" && phase === "done" ? " lane-empty-strong" : ""}`}>
                        {lane.empty}
                      </div>
                    ) : (
                      lane.items.map((h) => <HypothesisCard key={h.id} h={h} onOpen={setOpenId} />)
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </main>

      <DetailDrawer h={open} onClose={() => setOpenId(null)} />
    </div>
  );
}
