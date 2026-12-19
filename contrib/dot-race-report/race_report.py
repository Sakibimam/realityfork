"""Read-only RealityFork fixed-time race report; standard library only."""
import argparse
import json
import math
from pathlib import Path
import sys

ARMS = ("sequential", "tournament")

def count(value):
    return value if type(value) is int and value >= 0 else None

def number(value):
    return float(value) if type(value) in (int,float) and math.isfinite(value) and value >= 0 else None

def rows(arm):
    result = {}
    for r in arm["incidents"]:
        key = r["incident_id"]
        if not isinstance(key, str) or not key or key in result:
            raise ValueError(f"Invalid or duplicate incident ID: {key!r}")
        result[key] = r
    return result

def report(data):
    if data.get("method") != "fixed_time_race":
        raise ValueError("Use one eval.race output, not standalone sequential/tournament totals.")
    budget = number(data.get("budget_s"))
    if not budget:
        raise ValueError("Missing positive shared wall-clock budget.")
    arms = {k: rows(data[k]) for k in ARMS}
    if not arms[ARMS[0]] or arms[ARMS[0]].keys() != arms[ARMS[1]].keys():
        raise ValueError("Both arms must contain exactly the same nonempty incident set.")
    tests = []
    for case in sorted(arms[ARMS[0]]):
        pair = {k: arms[k][case] for k in ARMS}
        expected = pair[ARMS[0]].get("expected_outcome")
        if expected not in ("cause", "abstain") or pair[ARMS[1]].get("expected_outcome") != expected:
            raise ValueError(f"Missing or inconsistent expected outcome for {case}.")
        results = {}
        for name,r in pair.items():
            t = r.get("timing") or {}
            s = number(t.get("time_to_first_true_cause_survivor_s")) if expected == "cause" else None
            survivor = t.get("true_cause_survived")
            abstained = t.get("abstained", r.get("abstained"))
            if expected == "cause":
                outcome = ("in_budget_survival" if s <= budget else "late_survival") if survivor is True and s is not None else ("no_survival" if survivor is False and s is None else "unknown")
            else:
                outcome = "abstained" if abstained is True else "did_not_abstain" if abstained is False else "unknown"
            wall = number(r.get("wall_clock_s"))
            results[name] = dict(outcome=outcome, first_planted_survivor_s=s,
                run_wall_s=wall, over_budget=wall > budget if wall is not None else None,
                false_survivors=count(t.get("false_survivors")),
                tokens=count(r.get("total_tokens")), cost_usd=number(r.get("cost_usd")),
                effective_models=r.get("models"))
        tests.append(dict(incident=case, expected=expected, **results))
    totals = {}
    for name in ARMS:
        observed = [x[name] for x in tests]
        total = lambda field: round(sum(r[field] for r in observed), 9) if all(r[field] is not None for r in observed) else None
        totals[name] = dict(
            in_budget_survival=sum(r["outcome"] == "in_budget_survival" for r in observed),
            cause_cases=sum(x["expected"] == "cause" for x in tests),
            abstained=sum(r["outcome"] == "abstained" for r in observed),
            no_cause_controls=sum(x["expected"] == "abstain" for x in tests),
            overruns=sum(r["over_budget"] is True for r in observed),
            unknown_outcomes=sum(r["outcome"] == "unknown" for r in observed),
            false_survivors=total("false_survivors"), tokens=total("tokens"), cost_usd=total("cost_usd"))
    both = [x for x in tests if all(x[a]["outcome"] == "in_budget_survival" for a in ARMS)]
    paired_speed = {a:sum(x[a]["first_planted_survivor_s"] < x[ARMS[1-i]]["first_planted_survivor_s"] for x in both) for i,a in enumerate(ARMS)}
    return dict(
        shared_wall_budget_s=budget, configured_model_route=data.get("model"), totals=totals,
        both_found_in_budget=len(both), faster_among_both_found=paired_speed, pairs=tests,
        limits=["Survival is not a confirmed diagnosis or independently checked SQL.",
          "Budget is shared wall time, not matched tokens, dollars, candidate sets or effective models.",
          "Paired speed excludes misses; read alongside coverage, control outcomes, and cost.",
          "Null in usage is unknown, not free. Reported run wall times may exceed nominal budget."])

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("race_json", type=Path)
    args=ap.parse_args()
    try:
        result=report(json.loads(args.race_json.read_text(encoding="utf-8")))
    except (ValueError, KeyError, TypeError, OSError) as e:
        print(f"Cannot compare: {e}", file=sys.stderr); return 2
    print(json.dumps(result,indent=2,allow_nan=False))
    return 0

if __name__ == "__main__":
    sys.exit(main())
