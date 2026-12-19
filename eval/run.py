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
    load_incidents,
    result_hypotheses,
    score_hypotheses,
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


async def run_one(con: Any, incident: dict[str, Any], n: int = 40) -> dict[str, Any]:
    from realityfork.tournament.run import run_tournament

    anomaly = _build_anomaly(incident)
    events: list[dict[str, Any]] = []

    async def on_event(kind: str, payload: Any = None) -> None:
        events.append({"kind": kind, "payload": payload})

    started = time.perf_counter()
    with LLMUsageMeter() as meter:
        result = await run_tournament(con, anomaly, n=n, on_event=on_event)
    wall = round(time.perf_counter() - started, 3)

    hypotheses = result_hypotheses(result)
    score = score_hypotheses(incident, hypotheses)
    usage = meter.summary()

    # Tournament's own accounting (provider usage, same source as the meter).
    result_usage = {
        "tokens": result.get("tokens") if isinstance(result, dict) else getattr(result, "tokens", None),
        "cost_usd": result.get("cost_usd") if isinstance(result, dict) else getattr(result, "cost_usd", None),
        "wall_clock_ms": result.get("wall_clock_ms") if isinstance(result, dict) else getattr(result, "wall_clock_ms", None),
        "rounds": result.get("rounds") if isinstance(result, dict) else getattr(result, "rounds", None),
        "deduped": result.get("deduped") if isinstance(result, dict) else getattr(result, "deduped", None),
    }

    round_events = [e for e in events if e["kind"] == "round"]
    return {
        "incident_id": incident.get("id"),
        "incident_kind": incident.get("kind"),
        "ground_truth_hypothesis": incident.get("ground_truth_hypothesis"),
        "n_requested": n,
        "wall_clock_s": wall,
        "round2_triggered": bool(round_events),
        "events": len(events),
        **usage,
        "result_usage": result_usage,
        "score": score,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--incidents", default=None)
    ap.add_argument("--db", default=None)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--only", default=None, help="comma-separated incident ids")
    ap.add_argument("--out", default="eval/results/tournament.json")
    ap.add_argument("--mode", choices=["both", "tournament", "sequential"], default="both")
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
        rc = baseline_sequential.main(seq_args)
        if rc != 0:
            return rc
        if args.mode == "sequential":
            return 0

    incidents = load_incidents(args.incidents)
    if args.only:
        ids = set(args.only.split(","))
        incidents = [i for i in incidents if str(i.get("id")) in ids]
    con = connect_db(args.db)
    incidents = enrich_incidents(con, incidents)
    results = []
    try:
        for inc in incidents:
            print(f"[tournament] incident {inc.get('id')} ({inc.get('kind')}) ...", flush=True)
            r = asyncio.run(run_one(con, inc, n=args.n))
            s = r["score"]
            print(
                f"  -> true_survived={s['true_cause_survived']} "
                f"decoys_rejected={s['decoys_rejected_pct']}% unknown={s['unknown_pct']}% "
                f"wall={r['wall_clock_s']}s tokens={r['total_tokens']} cost={r['cost_usd']}",
                flush=True,
            )
            results.append(r)
    finally:
        con.close()
    out = {
        "method": "realityfork_tournament",
        "model": MODEL,
        "n_requested": args.n,
        "incidents": results,
        "summary": {
            "incidents": len(results),
            "true_cause_survived": sum(1 for r in results if r["score"]["true_cause_survived"]),
            "wall_clock_s_total": round(sum(r["wall_clock_s"] for r in results), 3),
            "total_tokens": sum(r["total_tokens"] for r in results),
            "cost_usd_total": round(sum(r["cost_usd"] or 0.0 for r in results), 6),
        },
    }
    write_json(args.out, out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
