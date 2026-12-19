# RealityFork

Revenue just dropped and you are the on-call data analyst. You have three hours of dashboards and forty plausible explanations. RealityFork turns one anomaly into 40 competing explanations at once. Each one is compiled into a falsifying SQL query and run against the real data. Explanations do not die on a model's opinion. They die on rows.

The board shows what survives, what is ruled out with the exact rows that disprove it, and when the honest answer is that the data cannot tell.

![RealityFork tournament board after a run](docs/img/ui-done-desktop.png)

## Results on planted incidents

All figures below come from `eval/results/tournament.json` and `eval/results/sequential.json`. The benchmark plants 11 labeled incidents on the real UCI Online Retail II dataset (1,044,848 invoice lines, 2009-12-01 to 2011-12-09, 43 countries; see `data/README.md`). Ten incidents are causes of five kinds, run twice with seeds 42 and 7 (`data/incidents_all.json`): duplicate ingestion, currency/unit scaling, a missing country feed, a SKU remap, and a genuine promo spike. The eleventh removes every United Kingdom row from the table, so the right answer is unknown.

| Measure | RealityFork tournament | Sequential baseline |
| --- | --- | --- |
| Decoys rejected by query evidence (mean) | 81.3% | 50.0% |
| True cause survived (of 10 cause incidents) | 8 (80.0%) | 7 (70.0%) |
| Correct abstention on the missing-data incident | 1 of 1 | 0 of 1 |
| Hypotheses tested across all 11 incidents | 344 | 31 |
| Wall clock, mean per incident | 48.8 s | 10.2 s |
| Tokens, total | 2,116,124 | 103,177 |
| Cost, total | $2.55 | $0.12 |

The tournament rejects decoys by running the query and checking the predicate, not by asking a model to agree. Decoy rejection ranged from 69.7% to 100.0% across the ten cause incidents, and the true cause survived on 8 of 10, at a median rank of 2 among survivors (mean 2.67). Time to first verdict had a median of 7.3 s (mean 8.0 s) and time to first falsification a median of 8.5 s.

On the missing-data incident, the tournament made zero model calls and zero hypotheses. It abstained in 0.008 s with the reason `dimension value country='United Kingdom' has zero rows in sales; the data needed to decide is absent`. The sequential baseline tested 5 hypotheses, did not abstain, and reported a cause it could not support. The full tournament results have 0.8% unknown on average across the cause incidents; `unknown` is a first-class verdict on the board, not a fallback.

## Quickstart

Requirements: Python 3.12, `uv`, Node.js and npm. A Fireworks Nexus key goes in the repo `.env` as `NEXUS_KEY` (gitignored).

```bash
printf 'NEXUS_KEY=%s\n' "$YOUR_KEY" > .env
make setup
make demo-all
```

`make setup` builds the virtualenv, installs the package and the web app. `make demo-all` downloads UCI Online Retail II if needed, loads `data/retail.duckdb`, injects the incidents into `data/injected.duckdb`, starts the API on `http://127.0.0.1:8789` (override with `PORT`), and starts the board on `http://127.0.0.1:5173`. Pick an anomaly, press Run tournament, and watch hypotheses stream in, compile to SQL and land in a lane.

Run the evaluation yourself:

```bash
make eval                 # python -m eval.run, writes eval/results/tournament.json
make test                 # API test suite
```

The sequential baseline is `python -m eval.baseline_sequential`. The incident set used for the numbers above is rebuilt with `python -m eval.make_incidents`, which writes `data/incidents_all.json`.

## How it works

```
            UCI Online Retail II (real invoice lines)
                          |
                    data/loader.py -> DuckDB table sales
                          |
              data/inject.py  plants 11 labeled incidents
                          |
              data/detect.py  same-weekday z-score finds anomalies
                          |
        +-----------------+------------------+
        |                                    |
  anomaly picked                        abstain guard
  on the board                    dimension value has zero rows?
        |                                    |
        v                                    v
  Fireworks Nexus (model auto)        verdict: unknown
  generates 40 hypotheses             with the reason, 0 model calls
  across data quality, pipeline,
  definitional, business, seasonality
        |
        v
  compile.py: 1 to 3 falsification queries per hypothesis,
  each with a predicate and an expected result
        |
        v
  execute.py: read-only DuckDB, SELECT only, table allowlist {sales},
  LIMIT 200, 5 s timeout
        |
        v
  verdict.py: deterministic predicate check -> survived / rejected / unknown
        |
        v
  round 2: discriminating follow-up queries for survivors
        |
        v
  SSE stream -> board: In flight, Survived, Rejected, Unknown
  every card opens to its SQL, predicate and returned rows
```

Example from a live run: a hypothesis claimed a timezone or date-boundary conversion shifted late-arriving `DOT` transactions from 2011-08-12 into 2011-08-11. Its predicate said the adjacent-day `DOT` revenue would be at most 500.0. The query returned 422.38, the predicate held, and the hypothesis survived. A decoy claiming an ETL retry duplicated that day's rows had its duplicate-count predicate fail, and it was rejected with the returned rows attached.

![Evidence drawer with SQL, predicate and returned rows](docs/img/ui-drawer-desktop.png)

![Tournament board on a phone](docs/img/ui-board-phone.png)

## Architecture

| Path | Role |
| --- | --- |
| `realityfork/data/loader.py` | Loads both sheets of Online Retail II into DuckDB table `sales`; keeps one copy of the overlapping date range |
| `realityfork/data/inject.py` | Plants seeded, labeled incidents and writes ground truth to `incidents.json` |
| `realityfork/data/detect.py` | Deterministic anomaly detector: same-weekday z-score over a trailing 8-week baseline, at least 25% relative deviation and `\|z\| >= 3`, metric and dimension validated against allowlists |
| `realityfork/tournament/generate.py` | Parallel hypothesis generation through Fireworks Nexus, dedupe of near-identical statements, round 2 follow-ups |
| `realityfork/tournament/compile.py` | Compiles each hypothesis into falsification queries with explicit predicates and expected results |
| `realityfork/tournament/execute.py` | Read-only SQL execution with SELECT-only guard, table allowlist, row cap and timeout |
| `realityfork/tournament/verdict.py` | Deterministic verdicts from predicate results |
| `realityfork/tournament/run.py` | Orchestrates the race, streams events (`hypothesis`, `query`, `verdict`, `round`, `done`) and the abstain guard |
| `realityfork/api/app.py` | FastAPI: `GET /api/health`, `GET /api/anomalies`, `POST /api/tournaments`, `GET /api/tournaments/{id}`, `GET /api/tournaments/{id}/stream` (SSE) |
| `web/` | Vite + React + TypeScript incident console: anomaly queue with dimension tabs and z-ladder, four-lane race board, evidence drawer, live clock and token/cost meters |
| `eval/` | Tournament and sequential evaluation, incident builder, usage meter, self-check |

The board is a dark incident console: a queue of detected anomalies with a same-weekday z-ladder, one anomaly on trial, and a race board with In flight, Survived, Rejected and Unknown lanes. Cards move as each predicate resolves. Every card opens a drawer with the hypothesis, model latency, each query's predicate, SQL and returned rows. The header runs a live clock, token counter and cost meter. Design notes and reference research live in `docs/ui-research.md`.

## How Nexus built it and models served

RealityFork was built end to end through Fireworks Nexus. The coding agent ran on Nexus `model: auto`, and the product calls the same Nexus OpenAI-compatible endpoint (`https://api.fireworks.ai/inference/v1`) with `model: auto` and `NEXUS_KEY` from `.env`.

Nexus routed the 507 model calls recorded in `eval/results/tournament.json` across two served models: `deepseek-v4p1-flash-1214-ultrafast` for the bulk of generation and compilation, and `glm-5p3` for a handful of calls. Per-incident model counts and token usage are recorded in each incident entry of `eval/results/tournament.json`, and the full request trace is in `eval/results/full_tournament.log`.

## Evidence and reproduction

- `eval/results/tournament.json`: per-incident hypotheses, queries, verdicts, evidence rows, timing, tokens, cost, model counts and summary.
- `eval/results/sequential.json`: the sequential single-agent baseline on the same 11 incidents.
- `data/incidents_all.json`: labels for all 11 planted incidents.
- `data/README.md`: dataset schema, loader dedupe and incident definitions.
- `docs/img/ui-*.png`: screenshots of the board, evidence drawer and phone layout.

## License

MIT License.
