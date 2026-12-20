# realityfork: why we are building it, and why a user picks it

## The one sentence

RealityFork turns one revenue anomaly into 40 competing explanations, compiles each into a falsifying SQL query over the real warehouse, and shows the explanations that survive and the exact rows that killed the rest.

## Who it is for

The on-call data analyst, or the founder with no analyst, who gets "why did revenue drop?" with hours of dashboards and dozens of plausible causes: duplicate ingestion, a currency or unit change, a missing country feed, a SKU remap, a genuine promo spike.

## What they do today, and what breaks

They open dashboards, hand-write freshness, contribution and volume-versus-rate SQL, and guess which slice explains the drop. AI analysts translate the question into one query, or run one sequential investigation and write a narrative. A narrative can put real numbers under the wrong label, and one query cannot arbitrate between three answers. The hunt takes hours and the data-quality causes are checked last.

## Why realityfork and not the others

- Against single-plan analyst platforms (Tellius, QueryVeil, metric-detective): they investigate one path and narrate it. RealityFork races many paths at once and shows the evidence for each death.
- Against sequential falsification research (Popper): same principle, one hypothesis at a time. At equal spend the parallel tournament cut median wall clock 7.4x on 10 planted incidents.
- Against decomposition-tree tools (e6data): no metric tree to model first, and data-quality causes race alongside business causes.
- Against hand-run SQL playbooks: forty checks run in seconds and every card opens to its SQL, predicate and returned rows.

## What makes it ours

- Verdicts from rows: a deterministic predicate check decides survived, rejected or unknown, never a model's opinion.
- Abstention: when the data needed to decide does not exist, the tournament returns unknown with the reason in 0.008 s and zero model calls.
- Read-only on the real data: SELECT only, a table allowlist, a row cap and a timeout.
- Measured on planted incidents in real data: the true cause survived on 8 of 10 incidents, decoys were rejected 81.3% of the time against 50.0% sequentially (eval/results/tournament.json).

## The bar for "it works"

On a labeled incident, the true cause survives with passing SQL evidence, decoys are rejected with their returned rows, the missing-data incident returns unknown, and the board shows all of it as the lanes fill.
