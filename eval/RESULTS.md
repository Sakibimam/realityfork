# RealityFork eval results

All figures below come from JSON files in `eval/results/`; each table names its source.
Every run used the Fireworks Nexus route (`model: auto`) with the key from `.env`.

## Frozen-candidate protocol

- Candidates: one saved hypothesis set per incident in `eval/results/frozen/candidates.json`
  (396 statements across 10 cause incidents; generated once, 418.5 s, 193,199 tokens, $0.2057;
  the two no-answer controls have no candidates because the preflight abstains before generation).
- Arms: pipeline concurrency 1 (sequential), 4, 8, 16. All four arms replay the SAME frozen
  candidates, same model, same per-incident token cap (320,000) and dollar cap ($0.40), and the
  same `data_preflight` before any model call (`realityfork/tournament/run.py:data_preflight`).
- Work cap: an arm stops launching work when its cumulative tokens or dollars reach the cap and
  is reported `incomplete` with `incomplete_reason: work_cap`. No arm hit a cap in this run
  (max tokens 306,570, max cost $0.34445). The stop/incomplete path is exercised by a stub test in
  `python -m eval.selfcheck`.
- Scoring: ground-truth matching and verdicts are deterministic (`eval/common.py`,
  `realityfork/tournament/verdict.py`). Full results: `eval/results/frozen/race_frozen.json`.
  Rendered table: `eval/results/frozen/report.md`.

### Per incident (false survivors and false clearances first, then miss, recall, abstention, latency, cost)

Source: `eval/results/frozen/report.md`, generated from `eval/results/frozen/race_frozen.json`.

| Incident | Arm | Incomplete | False survivors | False clearances | Miss | Recall | Abstain correct | First SQL-supported correct conclusion (s) | Total wall (s) | Tokens | Cost (USD) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| duplicate_ingestion | c1 | no | 7 | 1 | no | 1 | yes | 3.8743 | 255.2987 | 260586 | 0.291028 |
| duplicate_ingestion | c4 | no | 7 | 0 | no | 1 | yes | 2.6775 | 68.2502 | 270951 | 0.299905 |
| duplicate_ingestion | c8 | no | 7 | 1 | no | 1 | yes | 2.8538 | 41.8725 | 268099 | 0.300316 |
| duplicate_ingestion | c16 | no | 5 | 0 | no | 1 | yes | 2.7774 | 24.399 | 272355 | 0.303399 |
| currency_unit_change | c1 | no | 3 | 4 | yes | 0 | yes | n/a | 226.9232 | 242680 | 0.273167 |
| currency_unit_change | c4 | no | 3 | 4 | yes | 0 | yes | n/a | 69.7009 | 248980 | 0.270957 |
| currency_unit_change | c8 | no | 4 | 4 | yes | 0 | yes | n/a | 50.1405 | 278051 | 0.3061 |
| currency_unit_change | c16 | no | 3 | 4 | yes | 0 | yes | n/a | 23.4707 | 295485 | 0.32697 |
| missing_country_feed | c1 | no | 8 | 2 | no | 1 | yes | 56.8944 | 271.0189 | 258809 | 0.292973 |
| missing_country_feed | c4 | no | 6 | 0 | no | 1 | yes | 11.1897 | 63.3314 | 264424 | 0.291709 |
| missing_country_feed | c8 | no | 6 | 2 | no | 1 | yes | 6.3851 | 43.2981 | 267851 | 0.29487 |
| missing_country_feed | c16 | no | 6 | 2 | no | 1 | yes | 2.9181 | 36.747 | 247259 | 0.265387 |
| sku_remap | c1 | no | 6 | 2 | no | 1 | yes | 7.5855 | 272.1902 | 245169 | 0.276538 |
| sku_remap | c4 | no | 6 | 3 | no | 1 | yes | 3.5291 | 69.0081 | 275990 | 0.304682 |
| sku_remap | c8 | no | 6 | 3 | no | 1 | yes | 6.5113 | 51.0321 | 265561 | 0.287345 |
| sku_remap | c16 | no | 6 | 3 | no | 1 | yes | 3.5543 | 36.8007 | 265407 | 0.287752 |
| promo_spike | c1 | no | 8 | 1 | no | 1 | yes | 180.8446 | 304.1683 | 306570 | 0.34445 |
| promo_spike | c4 | no | 6 | 1 | no | 1 | yes | 42.6193 | 91.2054 | 236640 | 0.254656 |
| promo_spike | c8 | no | 7 | 1 | no | 1 | yes | 48.4914 | 63.3426 | 275498 | 0.303325 |
| promo_spike | c16 | no | 5 | 2 | yes | 0 | yes | n/a | 32.6242 | 271194 | 0.301503 |
| s7_duplicate_ingestion | c1 | no | 10 | 1 | no | 1 | yes | 6.0245 | 276.8834 | 292209 | 0.327129 |
| s7_duplicate_ingestion | c4 | no | 9 | 1 | no | 1 | yes | 3.9518 | 66.9435 | 290024 | 0.323422 |
| s7_duplicate_ingestion | c8 | no | 7 | 2 | no | 1 | yes | 3.4284 | 57.6488 | 297054 | 0.329669 |
| s7_duplicate_ingestion | c16 | no | 9 | 1 | no | 1 | yes | 3.4413 | 39.3485 | 251684 | 0.275237 |
| s7_currency_unit_change | c1 | no | 8 | 4 | no | 1 | yes | 70.9145 | 232.8986 | 258705 | 0.293254 |
| s7_currency_unit_change | c4 | no | 10 | 5 | yes | 0 | yes | n/a | 61.3144 | 252143 | 0.27688 |
| s7_currency_unit_change | c8 | no | 8 | 4 | no | 1 | yes | 15.53 | 39.0523 | 301083 | 0.333075 |
| s7_currency_unit_change | c16 | no | 10 | 4 | no | 1 | yes | 9.7096 | 36.3671 | 249642 | 0.267979 |
| s7_missing_country_feed | c1 | no | 8 | 0 | no | 1 | yes | 18.735 | 243.8127 | 275586 | 0.304243 |
| s7_missing_country_feed | c4 | no | 11 | 0 | no | 1 | yes | 5.4427 | 91.8233 | 235986 | 0.254761 |
| s7_missing_country_feed | c8 | no | 9 | 0 | no | 1 | yes | 3.0443 | 29.3688 | 224580 | 0.236613 |
| s7_missing_country_feed | c16 | no | 7 | 2 | no | 1 | yes | 2.9736 | 42.5659 | 258718 | 0.278347 |
| s7_sku_remap | c1 | no | 7 | 3 | no | 1 | yes | 135.4692 | 257.1098 | 245466 | 0.269759 |
| s7_sku_remap | c4 | no | 4 | 3 | no | 1 | yes | 36.1024 | 74.472 | 300593 | 0.332435 |
| s7_sku_remap | c8 | no | 5 | 2 | no | 1 | yes | 14.8591 | 53.3845 | 266868 | 0.293997 |
| s7_sku_remap | c16 | no | 5 | 5 | no | 1 | yes | 11.6932 | 36.9378 | 249707 | 0.269863 |
| s7_promo_spike | c1 | no | 10 | 2 | yes | 0 | yes | n/a | 243.4483 | 278725 | 0.308961 |
| s7_promo_spike | c4 | no | 7 | 2 | yes | 0 | yes | n/a | 65.6714 | 253854 | 0.280233 |
| s7_promo_spike | c8 | no | 8 | 1 | no | 1 | yes | 24.4324 | 33.5446 | 277649 | 0.305371 |
| s7_promo_spike | c16 | no | 9 | 2 | yes | 0 | yes | n/a | 24.4943 | 281923 | 0.309753 |
| abstain_absent_country | c1 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0012 | 0 | 0.0 |
| abstain_absent_country | c4 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0005 | 0 | 0.0 |
| abstain_absent_country | c8 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0004 | 0 | 0.0 |
| abstain_absent_country | c16 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0003 | 0 | 0.0 |
| abstain_stale_snapshot | c1 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0022 | 0 | 0.0 |
| abstain_stale_snapshot | c4 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0015 | 0 | 0.0 |
| abstain_stale_snapshot | c8 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0011 | 0 | 0.0 |
| abstain_stale_snapshot | c16 | no | 0 | 0 | no | n/a | yes | 0.0 | 0.0012 | 0 | 0.0 |

### Per arm summary

Source: `eval/results/frozen/race_frozen.json` `summary`.

| Arm | Incidents | Incomplete | False survivors | False clearances | Misses | Cause recall % | Abstain correct | First SQL-supported correct conclusion mean (s) | Max (s) | Wall total (s) | Tokens | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| c1 | 12 | 0 | 75 | 20 | 2 | 80.0 | 2/2 | 48.034 | 180.845 | 2583.755 | 2664505 | 2.981502 |
| c4 | 12 | 0 | 69 | 19 | 3 | 70.0 | 2/2 | 11.724 | 42.619 | 721.723 | 2629585 | 2.88964 |
| c8 | 12 | 0 | 67 | 20 | 1 | 90.0 | 2/2 | 11.412 | 48.491 | 462.686 | 2722294 | 2.990681 |
| c16 | 12 | 0 | 65 | 25 | 3 | 70.0 | 2/2 | 4.119 | 11.693 | 333.757 | 2643374 | 2.88619 |

### Time decomposition

- Time to first hypothesis: 0.0 s in every arm because candidates are frozen before the race.
  Candidate generation is a separate one-time cost: 418.5 s, 193,199 tokens, $0.2057 for 10 cause
  incidents (`eval/results/frozen/candidates.json`, `generation` fields).
- Time to first SQL verdict (any hypothesis decided by SQL), mean over 10 cause incidents:
  c1 4.964 s, c4 3.665 s, c8 4.979 s, c16 3.046 s (`race_frozen.json` records).
- Time to first SQL-supported correct conclusion (a true-cause hypothesis survived with passed SQL
  evidence; preflight abstain counts as 0.0 s for the two no-answer controls): c1 48.034 s mean,
  c4 11.724 s, c8 11.412 s, c16 4.119 s.
- Total wall per incident: c1 226.9 to 304.2 s, c16 23.5 to 42.6 s.

### Speed claim rule

No speed claim unless concurrency improves the SQL-supported conclusion time at equal work
without more false clearances.

- c4: mean 11.724 s vs 48.034 s, tokens 2,629,585 vs 2,664,505, false clearances 19 vs 20.
  Qualifies: faster at equal work with no more false clearances (recall 70% vs 80%, misses 3 vs 2).
- c8: mean 11.412 s vs 48.034 s, tokens 2,722,294 vs 2,664,505, false clearances 20 vs 20.
  Qualifies on false clearances (equal); recall 90% vs 80%, misses 1 vs 2.
- c16: mean 4.119 s, tokens 2,643,374, false clearances 25 vs 20. Does NOT qualify for a speed
  claim because false clearances rose (25 vs 20; recall 70%, misses 3).

### Profiling (LLM compile vs queue vs SQL)

Source: `eval/results/frozen/profile.json` (`stage_attribution`, `slowest_queries`,
`explain_analyze`).

| Arm | Hypotheses | Mean compile s | Mean SQL s | Mean wait before worker start s | Wall total s |
|---|---:|---:|---:|---:|---:|
| c1 | 396 | 6.48 | 0.042 | 116.63 | 2583.8 |
| c4 | 396 | 6.65 | 0.111 | 27.35 | 721.7 |
| c8 | 396 | 7.24 | 0.048 | 12.70 | 462.7 |
| c16 | 396 | 7.02 | 0.054 | 4.03 | 333.8 |

Wall time is dominated by LLM compile wait (6.5 to 7.2 s per hypothesis). SQL execution averages
42 to 111 ms. The slowest recorded SQL latency was 9,509 ms (`promo_spike`, c4, c30); standalone
`EXPLAIN ANALYZE` of the same query reports 0.0068 s total time (`profile.json`), so that outlier is
shared read-only connection contention under concurrency, not query plan cost. The other two
EXPLAIN ANALYZE plans report 0.0176 s and 0.0227 s.

## Survival rule tightening

- Trivial expectations (e.g. `rows >= 1`, `scalar >= 0`) are rejected at compile validation
  (`realityfork/tournament/compile.py`) and cannot support survival (`is_trivial_expect` and
  `decide_verdict` in `realityfork/tournament/verdict.py`).
- Compile prompts now require scale-invariant mechanism signatures (rate, fraction, share,
  same-entity before/after, structural counts near zero) and a control group or prior period for
  business and seasonality hypotheses, instead of anomaly-vs-control sum ratios.
- Before: terse smoke on `duplicate_ingestion` had 15 false survivors across 38 hypotheses
  (`eval/results/_race_smoke.json`, tournament arm).
- After: same incident with frozen candidates and the tightened prompt, c1 has 7 false survivors
  across 39 hypotheses and c4 has 7 (`eval/results/frozen/race_frozen.json`). The pre-freeze smoke
  with the new prompt had 8 (c1) and 7 (c4) (`eval/results/frozen/_smoke.json`).
- Remaining false survivors are computed by the frozen lexical ground-truth matcher
  (`eval/common.py`). Statements in `race_frozen.json` show some are duplication paraphrases the
  matcher classifies as decoys (for example "A single large UK invoice ... was duplicated at the
  invoice level"). The reported false-survivor counts are the matcher's output, unedited.

## Misses and false clearances

- `currency_unit_change` recall is 0 in all arms; all 4 true-cause candidates were rejected by
  their compiled queries (for example `n_anom_lines_ge_80x_baseline = 0`, `score = -1.0`), see
  `race_frozen.json` records.
- `promo_spike` missed in c16 and `s7_promo_spike` missed in c1, c4, c16 (compiled queries returned
  `promo_signature = 0`, `broad_spike_flag = 0`).
- Compile calls are sampled from the same model at temperature 0.15, so each arm compiles the
  frozen statements independently; arms have near-equal token totals (2.63M to 2.72M) but not
  identical SQL or verdicts. Recall differences across arms (70% to 90%) come from that compile
  variance, not from the concurrency setting alone.

## Abstention controls

Two no-answer incidents, both handled by the shared preflight with zero model calls and zero tokens
in every arm:

- `abstain_absent_country`: all United Kingdom rows removed; preflight reason "dimension value
  country='United Kingdom' has zero rows in sales".
- `abstain_stale_snapshot`: snapshot ends 2011-05-15, anomaly window 2011-05-18 has no rows for any
  country; preflight reason "sales has zero rows between 2011-05-18 and 2011-05-18; the snapshot is
  stale or the window is missing".

Both were abstained in all 4 arms (2/2), and none of the 10 cause incidents was abstained
(`race_frozen.json` summary: `cause_incidents_not_abstained: 10` per arm). Two controls do not
establish abstention calibration across unseen no-answer shapes.

## Earlier full runs (pre-frozen protocol)

- `eval/results/tournament.json`: 11 incidents, 40 hypotheses, true cause survived 8/10 cause
  incidents (80.0%), decoys rejected 81.3% mean, 2,116,124 tokens, $2.545194, wall 536.7 s.
- `eval/results/sequential.json`: 11 incidents, true cause survived 7/10 (70.0%), decoys rejected
  50.0% mean, 103,177 tokens, $0.119061, wall 112.2 s.
- `eval/results/_race_smoke.json`: 2 incidents, tournament false survivors 15, sequential 1.
