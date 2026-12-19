"""Fixed-time race: sequential single-agent vs streaming tournament, same budget.

Each method gets the same wall-clock budget (default 30s) per incident and the
same model route. Both run in terse mode (compact JSON, strict per-call token cap).

Run: python -m eval.race [--budget 30] [--incidents data/incidents_all.json]
Writes eval/results/race.json.
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import time
from typing import Any

from . import baseline_sequential
from .common import (
    MODEL,
    connect_db,
    enrich_incidents,
    load_incidents,
    summarize_results,
    write_json,
)
from .run import run_one


def _pct(values: list[float | None], q: float) -> float | None:
    vals = sorted(float(v) for v in values if v is not None)
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 3)
    idx = min(len(vals) - 1, max(0, int(round(q * (len(vals) - 1)))))
    return round(vals[idx], 3)


def _summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    causes = [r for r in rows if r.get("expected_outcome", "cause") == "cause"]
    abstain = [r for r in rows if r.get("expected_outcome") == "abstain"]
    useful = [r["timing"]["time_to_first_useful_verdict_s"] for r in rows]
    first_false = [r["timing"]["time_to_first_falsification_s"] for r in rows]
    first_any = [r["timing"]["time_to_first_verdict_s"] for r in rows]
    first_true = [r["timing"]["time_to_first_true_cause_survivor_s"] for r in causes]
    return {
        "incidents": len(rows),
        "cause_incidents": len(causes),
        "true_cause_survived": sum(1 for r in causes if r["timing"]["true_cause_survived"]),
        "true_cause_survived_pct": round(100.0 * sum(1 for r in causes if r["timing"]["true_cause_survived"]) / len(causes), 1) if causes else None,
        "hypotheses_tested_total": sum(r["timing"]["hypotheses_tested"] for r in rows),
        "hypotheses_tested_mean": round(statistics.mean(r["timing"]["hypotheses_tested"] for r in rows), 2) if rows else 0.0,
        "falsified_total": sum(r["timing"]["falsified"] for r in rows),
        "survived_total": sum(r["timing"]["survived"] for r in rows),
        "false_survivors_total": sum(r["timing"]["false_survivors"] for r in rows),
        "false_survivors_mean": round(statistics.mean(r["timing"]["false_survivors"] for r in rows), 2) if rows else 0.0,
        "unknown_pct_mean": round(statistics.mean(r["timing"]["unknown_pct"] for r in rows if r["timing"]["unknown_pct"] is not None), 1) if rows else None,
        "time_to_first_verdict_p50_s": _pct(first_any, 0.50),
        "time_to_first_verdict_p95_s": _pct(first_any, 0.95),
        "time_to_first_falsification_p50_s": _pct(first_false, 0.50),
        "time_to_first_falsification_p95_s": _pct(first_false, 0.95),
        "time_to_first_useful_verdict_p50_s": _pct(useful, 0.50),
        "time_to_first_useful_verdict_p95_s": _pct(useful, 0.95),
        "time_to_first_true_cause_survivor_p50_s": _pct(first_true, 0.50),
        "time_to_first_true_cause_survivor_p95_s": _pct(first_true, 0.95),
        "correct_cause_rank_mean": round(statistics.mean(r["timing"]["correct_cause_rank"] for r in causes if r["timing"]["correct_cause_rank"] is not None), 2) if any(r["timing"]["correct_cause_rank"] is not None for r in causes) else None,
        "correct_cause_rank_max": max((r["timing"]["correct_cause_rank"] for r in causes if r["timing"]["correct_cause_rank"] is not None), default=None),
        "abstain_incidents": len(abstain),
        "abstained": sum(1 for r in abstain if r["timing"]["abstained"]),
        "wall_clock_s_total": round(sum(r["wall_clock_s"] for r in rows), 3),
        "wall_clock_s_mean": round(statistics.mean(r["wall_clock_s"] for r in rows), 3) if rows else 0.0,
        "total_tokens": sum(int(r.get("total_tokens") or 0) for r in rows),
        "cost_usd_total": round(sum(float(r.get("cost_usd") or 0) for r in rows), 6),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--incidents", default="data/incidents_all.json")
    ap.add_argument("--budget", type=float, default=30.0)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--only", default=None)
    ap.add_argument("--compile-concurrency", type=int, default=8)
    ap.add_argument("--out", default="eval/results/race.json")
    args = ap.parse_args(argv)

    incidents = load_incidents(args.incidents)
    if args.only:
        ids = set(args.only.split(","))
        incidents = [i for i in incidents if str(i.get("id")) in ids]

    seq_rows: list[dict[str, Any]] = []
    tour_rows: list[dict[str, Any]] = []
    for raw in incidents:
        inc = dict(raw)
        db = inc.get("db")
        con = connect_db(db)
        try:
            inc = enrich_incidents(con, [inc])[0]
            print(f"[race] {inc['id']} ({inc['kind']}) budget={args.budget}s", flush=True)
            seq = asyncio.run(baseline_sequential.run_sequential(
                con, inc, n=args.n, budget_s=args.budget, terse=True
            ))
            tour = asyncio.run(run_one(
                con, inc, n=args.n, deadline_s=args.budget, terse=True,
                early_stop=True, compile_concurrency=args.compile_concurrency,
            ))
        finally:
            con.close()
        seq["expected_outcome"] = inc.get("expected_outcome", "cause")
        seq["timing"] = {
            **seq["timing"],
            "time_to_first_survivor_s": seq.get("time_to_first_survivor_s"),
        }
        tour["expected_outcome"] = inc.get("expected_outcome", "cause")
        seq["score"] = {k: v for k, v in seq["score"].items() if k != "verdicts"}
        tour["score"] = {k: v for k, v in tour["score"].items() if k != "verdicts"}
        seq_rows.append(seq)
        tour_rows.append(tour)
        for name, r in (("sequential", seq), ("tournament", tour)):
            t = r["timing"]
            print(
                f"  {name:10s} tested={t['hypotheses_tested']:2d} falsified={t['falsified']:2d} "
                f"survived={t['survived']:2d} false_surv={t['false_survivors']:2d} "
                f"first_verdict={t['time_to_first_verdict_s']}s useful={t['time_to_first_useful_verdict_s']}s "
                f"true_survived={t['true_cause_survived']} rank={t['correct_cause_rank']} "
                f"tokens={r['total_tokens']} cost={r['cost_usd']}",
                flush=True,
            )

    out = {
        "method": "fixed_time_race",
        "model": MODEL,
        "budget_s": args.budget,
        "n_requested": args.n,
        "mode": "terse",
        "sequential": {"incidents": seq_rows, "summary": _summarize(seq_rows)},
        "tournament": {"incidents": tour_rows, "summary": _summarize(tour_rows)},
    }
    write_json(args.out, out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
