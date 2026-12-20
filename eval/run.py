"""Tournament evaluation: run the swarm tournament on every injected incident.

Run: python -m eval.run [--incidents data/incidents.json] [--db <duckdb>] [--n 40]
Writes eval/results/tournament.json.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import inspect
import time
from typing import Any

from .common import (
    MODEL,
    connect_db,
    enrich_incidents,
    incident_to_anomaly,
    is_true_cause,
    load_incidents,
    result_hypotheses,
    score_hypotheses,
    summarize_results,
    verdict_timing,
    write_json,
)
from .meter import LLMUsageMeter


def _build_anomaly(incident: dict[str, Any]) -> Any:
    """Return an Anomaly instance when the data lane exposes one, else a dict."""
    payload = incident_to_anomaly(incident)
    try:
        from realityfork.data import detect

        cls = getattr(detect, "Anomaly", None)
        if cls is not None:
            if dataclasses.is_dataclass(cls):
                names = {f.name for f in dataclasses.fields(cls)}
                kwargs = {k: v for k, v in payload.items() if k in names}
                return cls(**kwargs)
            sig = inspect.signature(cls)
            kwargs = {k: v for k, v in payload.items() if k in sig.parameters}
            return cls(**kwargs)
    except Exception:
        pass
    return payload


async def run_one(
    con: Any,
    incident: dict[str, Any],
    n: int = 40,
    deadline_s: float | None = None,
    terse: bool = False,
    early_stop: bool = False,
    compile_concurrency: int = 8,
) -> dict[str, Any]:
    from realityfork.tournament.run import run_tournament

    anomaly = _build_anomaly(incident)
    events: list[dict[str, Any]] = []
    started = time.perf_counter()

    async def on_event(kind: str, payload: Any = None) -> None:
        events.append({"kind": kind, "t": round(time.perf_counter() - started, 3), "payload": payload})

    with LLMUsageMeter() as meter:
        result = await run_tournament(
            con, anomaly, n=n, on_event=on_event,
            deadline_s=deadline_s, terse=terse, early_stop=early_stop,
            compile_concurrency=compile_concurrency,
        )
    wall = round(time.perf_counter() - started, 3)

    hypotheses = result_hypotheses(result)
    score = score_hypotheses(incident, hypotheses)
    usage = meter.summary()
    verdict_items = [
        {
            "time_s": e["t"],
            "statement": (e["payload"].get("hypothesis") or {}).get("statement", ""),
            "verdict": (e["payload"].get("hypothesis") or {}).get("verdict", "unknown"),
        }
        for e in events
        if e["kind"] == "verdict"
    ]
    timing = verdict_timing(incident, verdict_items)

    # Tournament's own accounting (provider usage, same source as the meter).
    result_usage = {
        "tokens": result.get("tokens") if isinstance(result, dict) else getattr(result, "tokens", None),
        "cost_usd": result.get("cost_usd") if isinstance(result, dict) else getattr(result, "cost_usd", None),
        "wall_clock_ms": result.get("wall_clock_ms") if isinstance(result, dict) else getattr(result, "wall_clock_ms", None),
        "rounds": result.get("rounds") if isinstance(result, dict) else getattr(result, "rounds", None),
        "deduped": result.get("deduped") if isinstance(result, dict) else getattr(result, "deduped", None),
    }

    round_events = [e for e in events if e["kind"] == "round"]
    result_dict = result.to_dict() if hasattr(result, "to_dict") else dict(result)
    hyp_dump = []
    for h in hypotheses:
        hd = h if isinstance(h, dict) else (h.to_dict() if hasattr(h, "to_dict") else dict(h))
        hyp_dump.append({
            "id": hd.get("id"),
            "category": hd.get("category"),
            "statement": hd.get("statement"),
            "verdict": hd.get("verdict"),
            "is_true_cause": is_true_cause(incident, str(hd.get("statement", ""))),
            "queries": hd.get("queries", []),
            "evidence": hd.get("evidence", []),
            "model": hd.get("model"),
            "latency_ms": hd.get("latency_ms"),
            "tokens": hd.get("tokens"),
        })
    return {
        "incident_id": incident.get("id"),
        "incident_kind": incident.get("kind"),
        "db": incident.get("db"),
        "ground_truth_hypothesis": incident.get("ground_truth_hypothesis"),
        "expected_outcome": incident.get("expected_outcome", "cause"),
        "n_requested": n,
        "wall_clock_s": wall,
        "round2_triggered": bool(round_events),
        "events": len(events),
        "early_stopped": bool(result_dict.get("early_stopped")),
        "timed_out": bool(result_dict.get("timed_out")),
        "abstained": bool(result_dict.get("abstained")),
        "abstain_reason": result_dict.get("abstain_reason"),
        **usage,
        "result_usage": result_usage,
        "timing": timing,
        "score": score,
        "hypotheses": hyp_dump,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--incidents", default=None)
    ap.add_argument("--db", default=None)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--only", default=None, help="comma-separated incident ids")
    ap.add_argument("--out", default="eval/results/tournament.json")
    ap.add_argument("--mode", choices=["both", "tournament", "sequential"], default="both")
    ap.add_argument("--deadline", type=float, default=None, help="wall-clock budget per incident (s)")
    ap.add_argument("--terse", action="store_true", help="compact prompt + strict per-hypothesis token cap")
    ap.add_argument("--early-stop", action="store_true", help="stop once one survivor is discriminated")
    ap.add_argument("--compile-concurrency", type=int, default=8)
    args = ap.parse_args(argv)

    if args.mode in ("both", "sequential"):
        from . import baseline_sequential

        seq_args: list[str] = ["--n", str(args.n)]
        if args.incidents:
            seq_args += ["--incidents", args.incidents]
        if args.db:
            seq_args += ["--db", args.db]
        if args.only:
            seq_args += ["--only", args.only]
        if args.deadline:
            seq_args += ["--budget", str(args.deadline)]
        if args.terse:
            seq_args += ["--terse"]
        rc = baseline_sequential.main(seq_args)
        if rc != 0:
            return rc
        if args.mode == "sequential":
            return 0

    incidents = load_incidents(args.incidents)
    if args.only:
        ids = set(args.only.split(","))
        incidents = [i for i in incidents if str(i.get("id")) in ids]
    results = []
    for raw in incidents:
        inc = dict(raw)
        db = inc.get("db") or args.db
        con = connect_db(db)
        try:
            inc = enrich_incidents(con, [inc])[0]
            print(f"[tournament] incident {inc.get('id')} ({inc.get('kind')}) ...", flush=True)
            r = asyncio.run(run_one(
                con, inc, n=args.n, deadline_s=args.deadline, terse=args.terse,
                early_stop=args.early_stop, compile_concurrency=args.compile_concurrency,
            ))
        finally:
            con.close()
        r["db"] = str(db or "")
        s = r["score"]
        t = r["timing"]
        print(
            f"  -> true_survived={s['true_cause_survived']} "
            f"decoys_rejected={s['decoys_rejected_pct']}% unknown={s['unknown_pct']}% "
            f"first_verdict={t['time_to_first_verdict_s']}s first_useful={t['time_to_first_useful_verdict_s']}s "
            f"wall={r['wall_clock_s']}s tokens={r['total_tokens']} cost={r['cost_usd']}",
            flush=True,
        )
        results.append(r)
    out = {
        "method": "realityfork_tournament",
        "model": MODEL,
        "n_requested": args.n,
        "deadline_s": args.deadline,
        "terse": bool(args.terse),
        "early_stop": bool(args.early_stop),
        "incidents": results,
        "summary": summarize_results(results),
    }
    write_json(args.out, out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
