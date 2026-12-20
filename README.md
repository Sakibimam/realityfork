# RealityFork

Revenue just dropped and you are the on-call data analyst. You have three hours of dashboards and forty plausible explanations. RealityFork turns one anomaly into 40 competing explanations at once. Each one is compiled into a falsifying SQL query and run against the real data. Explanations do not die on a model's opinion. They die on rows.

The board shows what survives, what is ruled out with the exact rows that disprove it, and when the honest answer is that the data cannot tell.

![RealityFork tournament board after a run](docs/img/ui-done-desktop.png)

## Parallel falsification: minutes become seconds

Forty explanations are independent, so RealityFork falsifies them at the same time. Each one is compiled to SQL by a Fireworks Nexus ultra-fast model and decided from the returned rows, and the tournament runs those compile-and-check jobs 16 at a time. To measure the effect of concurrency alone, the same frozen candidate set (396 statements across 10 planted incidents, `eval/results/frozen/candidates.json`) was replayed with the same model, token cap and dollar cap at concurrency 1 and concurrency 16. Same candidates, same work, one variable.

| Incident | First correct conclusion c1 (s) | c16 (s) | Total wall c1 (s) | c16 (s) |
| --- | ---: | ---: | ---: | ---: |
| duplicate_ingestion | 3.9 | 2.8 | 255.3 | 24.4 |
| currency_unit_change | n/a | n/a | 226.9 | 23.5 |
| missing_country_feed | 56.9 | 2.9 | 271.0 | 36.7 |
| sku_remap | 7.6 | 3.6 | 272.2 | 36.8 |
| promo_spike | 180.8 | n/a | 304.2 | 32.6 |
| s7_duplicate_ingestion | 6.0 | 3.4 | 276.9 | 39.3 |
| s7_currency_unit_change | 70.9 | 9.7 | 232.9 | 36.4 |
| s7_missing_country_feed | 18.7 | 3.0 | 243.8 | 42.6 |
| s7_sku_remap | 135.5 | 11.7 | 257.1 | 36.9 |
| s7_promo_spike | n/a | n/a | 243.4 | 24.5 |
| Median (7 incidents where both arms reached a conclusion; wall over all 10) | 18.7 | 3.4 | 256.2 | 36.6 |

Source: `eval/results/frozen/race_frozen.json`, tabulated by `python scripts/frozen_headline.py` (the full per-arm table is `eval/results/frozen/report.md`). "First correct conclusion" is the time until a true-cause hypothesis survives with passing SQL evidence. The first-conclusion median covers the 7 incidents where both arms reached one; the wall median covers all 10.

Across the 10 incidents the two arms spend the same budget: concurrency 1 used 2,664,505 tokens and $2.98, concurrency 16 used 2,643,374 tokens and $2.89. The wall clock fell from 2,583.8 s to 333.8 s in total, a median of 7.4x per incident, and the first correct conclusion arrived a median of 6.3x sooner. On `missing_country_feed` the answer lands at 2.9 s instead of 56.9 s; on `duplicate_ingestion` the whole 39-hypothesis run finishes in 24.4 s instead of 255.3 s. Each hypothesis spends about 7 s waiting on the model and about 0.05 s in DuckDB (`eval/results/frozen/profile.json`), which is why fast Nexus inference plus parallel fan-out is the lever: the forty checks overlap instead of queueing.

## Accuracy on planted incidents

Figures come from `eval/results/tournament.json` and `eval/results/sequential.json`. The benchmark plants 11 labeled incidents on the real UCI Online Retail II dataset (1,044,848 invoice lines, 2009-12-01 to 2011-12-09, 43 countries; see `data/README.md`). Ten incidents are causes of five kinds, run twice with seeds 42 and 7 (`data/incidents_all.json`): duplicate ingestion, currency/unit scaling, a missing country feed, a SKU remap, and a genuine promo spike. The eleventh removes every United Kingdom row from the table, so the right answer is unknown.

| Measure | RealityFork tournament | Sequential baseline |
| --- | --- | --- |
| Decoys rejected by query evidence (mean) | 81.3% | 50.0% |
| True cause survived (of 10 cause incidents) | 8 (80.0%) | 7 (70.0%) |
| Correct abstention on the missing-data incident | 1 of 1 | 0 of 1 |
| Hypotheses tested across all 11 incidents | 344 | 31 |

The tournament rejects decoys by running the query and checking the predicate, not by asking a model to agree. Decoy rejection ranged from 69.7% to 100.0% across the ten cause incidents, and the true cause survived on 8 of 10, at a median rank of 2 among survivors (mean 2.67). Time to first verdict had a median of 7.3 s (mean 8.0 s) and time to first falsification a median of 8.5 s.

On the missing-data incident, the tournament made zero model calls and zero hypotheses. It abstained in 0.008 s with the reason `dimension value country='United Kingdom' has zero rows in sales; the data needed to decide is absent`. The sequential baseline tested 5 hypotheses, did not abstain, and reported a cause it could not support. A second control, a stale snapshot with no rows in the anomaly window, is abstained in all four concurrency arms with zero model calls (`eval/results/frozen/race_frozen.json`). `unknown` is a first-class verdict on the board, with 0.8% unknown on average across the cause incidents.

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

## Replay mode and incident report

The board can replay a recorded tournament with no API key and no backend. `python scripts/export_replay.py` converts the `missing_country_feed` and `duplicate_ingestion` incidents of `eval/results/tournament.json` into ordered event lists with the same payload shapes the SSE stream emits (`hypothesis`, `query`, `verdict`, `round`, `done`) and recorded relative timestamps, written to `web/public/replays/<incident>.json`. Open `http://127.0.0.1:5173/?replay=missing_country_feed` (or `?replay=duplicate_ingestion`) and the board fetches the replay file and plays the events on the recorded timeline, with a 1x/4x speed toggle. A chip marks the run as a replay of a recorded run with its date.

Each hypothesis card shows the served model, its latency and its tokens, and the header shows aggregate tokens per second while a run is in progress. `GET /api/tournaments/{id}/report.md` returns a markdown incident report: the anomaly, survivors ranked with their SQL and first evidence rows, the rejected count with the strongest rejections, unknowns, model calls, tokens, cost and wall clock. After a run finishes, the board's Download report button fetches that endpoint, or in replay mode renders the same report client-side from the replay events.

The static build deploys to GitHub Pages under `/realityfork/`: `VITE_BASE=/realityfork/ npm run build` (or `make pages`) sets the Vite base path, and `.github/workflows/pages.yml` builds and publishes `web/dist` on push to `main`.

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
| `realityfork/report.py` | Renders the markdown incident report from a tournament's event stream |
| `realityfork/api/app.py` | FastAPI: `GET /api/health`, `GET /api/anomalies`, `POST /api/tournaments`, `GET /api/tournaments/{id}`, `GET /api/tournaments/{id}/stream` (SSE), `GET /api/tournaments/{id}/report.md` |
| `scripts/export_replay.py` | Exports recorded tournaments to `web/public/replays/<incident>.json` for the offline replay board |
| `web/` | Vite + React + TypeScript incident console: anomaly queue with dimension tabs and z-ladder, four-lane race board, evidence drawer, live clock and token/cost meters, replay mode and report download |
| `eval/` | Tournament and sequential evaluation, incident builder, usage meter, self-check |

The board is a dark incident console: a queue of detected anomalies with a same-weekday z-ladder, one anomaly on trial, and a race board with In flight, Survived, Rejected and Unknown lanes. Cards move as each predicate resolves. Every card opens a drawer with the hypothesis, model latency, each query's predicate, SQL and returned rows. The header runs a live clock, token counter and cost meter. Design notes and reference research live in `docs/ui-research.md`.

## How Nexus built it and models served

RealityFork was built end to end through Fireworks Nexus. The coding agent ran on Nexus `model: auto`, and the product calls the same Nexus OpenAI-compatible endpoint (`https://api.fireworks.ai/inference/v1`) with `model: auto` and `NEXUS_KEY` from `.env`.

Nexus routed the 507 model calls recorded in `eval/results/tournament.json` across two served models: `deepseek-v4p1-flash-1214-ultrafast` for the bulk of generation and compilation, and `glm-5p3` for a handful of calls. Per-incident model counts and token usage are recorded in each incident entry of `eval/results/tournament.json`.

## Evidence and reproduction

- `eval/results/tournament.json`: per-incident hypotheses, queries, verdicts, evidence rows, timing, tokens, cost, model counts and summary.
- `eval/results/sequential.json`: the sequential single-agent baseline on the same 11 incidents.
- `data/incidents_all.json`: labels for all 11 planted incidents.
- `data/README.md`: dataset schema, loader dedupe and incident definitions.
- `docs/img/ui-*.png`: screenshots of the board, evidence drawer and phone layout.

## License

MIT License.
