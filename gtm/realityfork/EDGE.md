# realityfork: tools that put us ahead

swept: 2026-12-20

What shipped recently (SDKs, protocol features, precompiles, papers, APIs, models) that teams on the
default stack are not using. Each entry ends adopted, spiked, rejected with a reason, or candidate.

### DuckDB 2.0.1: embedded columnar engine behind every falsification query
https://github.com/duckdb/duckdb/releases/tag/v2.0.1
released: 2026-11-20
edge: a read-only in-process engine runs each falsification query in about 0.05 s against a 1,044,848-row table, so 40 checks cost less than one model call. A hosted-warehouse stack pays network and queue time per query.
competitors: QueryVeil (HN 47141207) runs DuckDB WASM inside one sequential agent loop; none found racing 40 falsifiers.
status: adopted realityfork/tournament/execute.py

### BASIL-W: scope-aware evidence for text-to-SQL selection
https://arxiv.org/abs/2611.36264
released: 2026-11-26
edge: an absence claim needs a completed check that covers the claimed predicate and domain. RealityFork applies the same rule through its abstain guard and its unknown verdict, so empty output is never read as proof.
competitors: paper only; gh search repos "hypothesis falsification text-to-SQL" returned 0 hits.
status: adopted realityfork/tournament/verdict.py

### Contract-guided big-data agent at ByteDance: evidence, plans and verified outcomes
https://arxiv.org/abs/2612.10222
released: 2026-12-07
edge: compiles model plans through a typed domain language to SQL under trusted metric and dimension declarations, which would make each falsifier's SQL deterministic given a hypothesis.
competitors: the paper's own production agent; no public repository found.
status: candidate

### LuthorSQL: one-pass 7B text-to-SQL as a fast first gate
https://arxiv.org/abs/2611.17780
released: 2026-11-13
edge: about 0.84 s per question on one GPU against roughly 7 s per hypothesis of model wait in the current profile, so it could compile the easy falsifiers locally and keep hosted inference for hard ones.
competitors: paper only; no analyst product found using it.
status: candidate

### Fireworks Spot at 50% of Standard price on eight more models
https://docs.fireworks.ai/updates/changelog
released: 2026-12-09
edge: a 40-hypothesis race is bursty, latency-tolerant batch work, so running compile jobs on Spot halves the dollar cost of each tournament.
competitors: none found; no repository query surfaced a data-analysis agent using Spot.
status: candidate

### Popper: agentic sequential falsification of free-form hypotheses
https://arxiv.org/abs/2502.09858
released: 2025-02-14
edge: closest research relative, falsification experiments with error control, run one hypothesis at a time. The repo keeps a sequential baseline so the parallel tournament is measured against that shape: 7.4x median wall-clock reduction at equal spend.
competitors: paper and its open framework; sequential by design.
status: adopted eval/baseline_sequential.py

### DSGym: standardized evaluation of data science agents
https://arxiv.org/abs/2601.16344
released: 2026-01-22
edge: shows many benchmark tasks are solvable without the data, which supports planting labeled incidents in a real dataset as RealityFork's evaluation does.
competitors: paper and benchmark framework; none targeting revenue-drop diagnosis.
status: rejected as a harness: general data-science tasks, and RealityFork needs ground-truth incident labels with abstention cases

### Tellius Deep Insights and Agent Mode
https://www.tellius.com/resources/blog/tellius-agent-mode-agentic-analytics
released: 2025-10-22
edge: one planned investigation per question over SQL and Python, a hosted platform. RealityFork races many explanations at once and returns the rows that kill each.
competitors: itself, the closest commercial alternative.
status: rejected as a base: proprietary platform with a single plan per question

### e6data causal attribution engine
https://e6data.com/blog/ai-powered-root-cause-analysis-causal-attribution-engine
released: 2026-05-22
edge: narrows the search with a metric composition tree before any SQL. RealityFork has no tree requirement and also covers data-quality causes the tree cannot name.
competitors: itself.
status: rejected as a base: needs a modelled metric tree per customer

### metric-detective: upload a sales export, ask why revenue dropped
https://github.com/reshmineogystats-ops/metric-detective
released: 2026-11-10
edge: file-upload answer for a single export. RealityFork queries the live warehouse and keeps the failed explanations visible with their rows.
competitors: itself, 0 stars at search time.
status: rejected as a base: upload-a-file workflow aimed at one export, not a live warehouse

## Sweep log

- arxiv "hypothesis AND text-to-SQL AND agent" -> 4 hits, surfaced APEX-SQL and LEAF-SQL
- arxiv "metric AND root cause AND LLM AND business" -> 3 hits, none on revenue-drop diagnosis
- arxiv "falsification AND LLM AND hypotheses AND data" -> 2 hits, surfaced Popper
- arxiv "data science agents AND insight AND benchmark" -> 5 hits, surfaced DSGym and DSAEval
- arxiv "DuckDB AND LLM AND agent" -> 7 hits, surfaced LuthorSQL and ACES
- arxiv "text-to-SQL AND execution AND feedback AND 2026" -> 7 hits, surfaced BASIL-W and the ByteDance agent
- hn "root cause metric drop analytics" -> 2 hits, surfaced BillSpike
- hn "why did revenue drop" -> 12 hits, surfaced QueryVeil and AskGAAI
- hn "anomaly root cause analysis" -> 12 hits, surfaced Relvy and LogClaw
- social "why did revenue drop" -> 20 hits, almost all stock-price noise, no analyst demand
- social "metric dropped root cause analysis data analyst" -> 2 hits, surfaced the RCA walkthrough thread
- gh "why did revenue drop" -> 1 hit, metric-detective
- gh "hypothesis falsification text-to-SQL" -> 0 hits, no parallel falsifier found
- reddit "revenue" in r/analytics -> 10 hits, surfaced the revenue-drop workflow question and the AI-never-writes-a-number post
- exa "blog root cause analysis KPI drop automated AI analyst warehouse SQL hypotheses" -> 2 hits, surfaced e6data and arcodash
