# RealityFork race report

From the RealityFork repo root:

    python3 contrib/dot-race-report/race_report.py eval/results/_race_smoke.json

This reads the existing fixed-time race JSON and never invokes Fireworks, DuckDB,
or writes results. For new runs supply a fresh eval.race output with matched incident
IDs. It pairs rows regardless of order, rejects unmatched/labeled cases, distinguishes
survival, late survival, no survival and unknown, and reports no-cause abstentions
separately. It also exposes run overruns, false survivors and unknown metering.

## Existing run, not a new Fireworks benchmark

The 2-case smoke trace gives each arm a shared nominal wall-clock budget (shown in the report). Both kept the sole planted cause (sequential 2.715 s, tournament
7.832 s). The tournament abstained on the sole no-cause control; sequential did not.
Reported totals: 8,039 vs 219,239 tokens, and $0.010471 vs $0.248758. Do not claim a
speed or cost win. A planted cause surviving is not the same as a correct diagnosis.

## Next scored run

Freeze ground truth and SQL evidence criteria before the run, cap total budget for
both arms, confirm the actual model used, repeat with randomized order, and report
coverage and no-cause errors alongside time/cost. Show one rejected explanation,
the SQL result, and the best remaining explanation, not a generic RCA claim.
