"""Frozen-candidate race: one saved hypothesis set per incident, replayed across arms.

Arms differ only in pipeline concurrency (1 = sequential, 4, 8, 16). Every arm runs
over the exact same frozen candidate statements, the same model route, the same token
and dollar caps per incident, and the same no-data preflight. An arm that reaches a cap
stops and is reported incomplete.

Commands:
  python -m eval.frozen_race freeze [--incidents data/incidents_all.json] [--n 40]
  python -m eval.frozen_race run    [--candidates eval/results/frozen/candidates.json]
  python -m eval.frozen_race report [--results eval/results/frozen/race_frozen.json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path
from typing import Any

from .common import (
    MODEL,
    connect_db,
    enrich_incidents,
    incident_to_anomaly,
    is_true_cause,
    load_incidents,
    write_json,
)
from realityfork.tournament.compile import compile_hypothesis
from realityfork.tournament.execute import QueryError, UnsafeSQL, execute_query, open_readonly
from realityfork.tournament.generate import (
    dedupe_hypotheses,
    generate_hypotheses_stream,
    schema_summary,
)
from realityfork.tournament.llm import Usage, get_client
from realityfork.tournament.models import Hypothesis
from realityfork.tournament.run import data_preflight
from realityfork.tournament.verdict import decide_verdict, evaluate_expect


def _anomaly_with_window(incident: dict[str, Any]) -> dict[str, Any]:
    an = incident_to_anomaly(incident)
    an["start"] = incident.get("start")
    an["end"] = incident.get("end")
    return an


async def freeze(args: argparse.Namespace) -> int:
    incidents = load_incidents(args.incidents)
    if args.only:
        ids = set(args.only.split(","))
        incidents = [i for i in incidents if str(i.get("id")) in ids]
    out_incidents = []
    for raw in incidents:
        inc = dict(raw)
        con = connect_db(inc.get("db"))
        try:
            inc = enrich_incidents(con, [inc])[0]
            an = _anomaly_with_window(inc)
            pre = data_preflight(con, an)
            if pre is not None:
                out_incidents.append({
                    "incident_id": inc.get("id"),
                    "kind": inc.get("kind"),
                    "db": inc.get("db"),
                    "expected_outcome": inc.get("expected_outcome", "cause"),
                    "preflight_abstain": True,
                    "preflight_reason": pre,
                    "anomaly": an,
                    "candidates": [],
                })
                print(f"[freeze] {inc.get('id')}: preflight abstain ({pre[:60]})", flush=True)
                continue
            schema = schema_summary(con)
            started = time.perf_counter()
            usage = Usage()
            raw_all: list[dict[str, Any]] = []
            async for cat, stmts, u in generate_hypotheses_stream(
                an, schema, n=args.n, terse=False, batches_per_category=2
            ):
                usage.add(u)
                for s in stmts:
                    item = {"category": cat, "statement": s}
                    kept, dropped = dedupe_hypotheses(raw_all + [item])
                    if dropped:
                        continue
                    raw_all.append(item)
            candidates = [
                {"id": f"c{i + 1:02d}", "category": item["category"], "statement": item["statement"]}
                for i, item in enumerate(raw_all)
            ]
            out_incidents.append({
                "incident_id": inc.get("id"),
                "kind": inc.get("kind"),
                "db": inc.get("db"),
                "expected_outcome": inc.get("expected_outcome", "cause"),
                "preflight_abstain": False,
                "preflight_reason": None,
                "anomaly": an,
                "metric": inc.get("metric"),
                "dimension": inc.get("dimension"),
                "value": inc.get("value"),
                "start": inc.get("start"),
                "end": inc.get("end"),
                "params": inc.get("params"),
                "description": inc.get("description"),
                "ground_truth_hypothesis": inc.get("ground_truth_hypothesis"),
                "candidates": candidates,
                "generation": {
                    "wall_clock_s": round(time.perf_counter() - started, 3),
                    **usage.to_dict(),
                },
            })
            print(f"[freeze] {inc.get('id')}: {len(candidates)} candidates in {time.perf_counter() - started:.1f}s", flush=True)
        finally:
            con.close()
    payload = {
        "method": "frozen_candidates",
        "model": MODEL,
        "n_requested": args.n,
        "incidents": out_incidents,
    }
    write_json(args.candidates, payload)
    print(f"wrote {args.candidates}")
    return 0


async def _run_one_hypothesis(
    client: Any,
    ro_con: Any,
    anomaly: dict[str, Any],
    schema: str,
    cand: dict[str, Any],
    compile_sem: asyncio.Semaphore,
    query_sem: asyncio.Semaphore,
    t0: float,
) -> dict[str, Any]:
    h = Hypothesis(id=cand["id"], category=cand["category"], statement=cand["statement"])
    started = time.perf_counter()
    queries, u = await compile_hypothesis(
        client,
        {"category": cand["category"], "statement": cand["statement"]},
        anomaly,
        schema,
        compile_sem,
        terse=True,
    )
    compile_s = time.perf_counter() - started
    h.queries = queries
    sql_started = time.perf_counter()
    if queries:
        async def one(q: dict[str, Any]) -> dict[str, Any]:
            async with query_sem:
                qs = time.perf_counter()
                try:
                    rows = await asyncio.to_thread(execute_query, ro_con, q["sql"])
                    error = None
                except (QueryError, UnsafeSQL) as e:
                    rows, error = [], str(e)
                passed = None if error else evaluate_expect(q.get("expect"), rows)
                return {
                    "sql": q["sql"],
                    "predicate": q.get("predicate", ""),
                    "expect": q.get("expect"),
                    "rows": rows[:5],
                    "passed": passed,
                    "error": error,
                    "latency_ms": int((time.perf_counter() - qs) * 1000),
                }

        evidence = await asyncio.gather(*(one(q) for q in queries))
        h.evidence = list(evidence)
    sql_s = time.perf_counter() - sql_started
    h.verdict = decide_verdict(h.evidence) if queries else "unknown"
    finished = time.perf_counter() - t0
    return {
        "id": cand["id"],
        "category": cand["category"],
        "statement": cand["statement"],
        "verdict": h.verdict,
        "queries": h.queries,
        "evidence": h.evidence,
        "usage": u.to_dict(),
        "time_to_hypothesis_s": 0.0,
        "compile_s": round(compile_s, 4),
        "sql_s": round(sql_s, 4),
        "time_to_verdict_s": round(finished, 4),
    }


def _cap_reached(usage: Usage, token_cap: int, dollar_cap: float) -> bool:
    return usage.total >= token_cap or usage.cost_usd >= dollar_cap


async def run_arm(
    con: Any,
    incident: dict[str, Any],
    anomaly: dict[str, Any],
    candidates: list[dict[str, Any]],
    concurrency: int,
    token_cap: int,
    dollar_cap: float,
) -> dict[str, Any]:
    started = time.perf_counter()
    pre = data_preflight(con, anomaly)
    if pre is not None:
        return {
            "arm": f"c{concurrency}",
            "concurrency": concurrency,
            "abstained": True,
            "abstain_reason": pre,
            "incomplete": False,
            "incomplete_reason": None,
            "cap_exceeded": False,
            "processed": 0,
            "total_candidates": 0,
            "records": [],
            "usage": Usage().to_dict(),
            "wall_clock_s": round(time.perf_counter() - started, 4),
        }
    ro_con, should_close = open_readonly(con)
    schema = schema_summary(con)
    client = get_client()
    usage = Usage()
    records: list[dict[str, Any] | None] = [None] * len(candidates)
    lock = asyncio.Lock()
    state = {"next": 0, "calls": 0}
    compile_sem = asyncio.Semaphore(concurrency)
    query_sem = asyncio.Semaphore(concurrency)
    cap_hit = False

    async def worker() -> None:
        nonlocal cap_hit
        while True:
            async with lock:
                if _cap_reached(usage, token_cap, dollar_cap):
                    cap_hit = True
                    return
                if state["next"] >= len(candidates):
                    return
                idx = state["next"]
                state["next"] += 1
                cand = candidates[idx]
            rec = await _run_one_hypothesis(
                client, ro_con, anomaly, schema, cand, compile_sem, query_sem, started
            )
            async with lock:
                usage.prompt += int(rec["usage"]["prompt"])
                usage.completion += int(rec["usage"]["completion"])
                usage.total += int(rec["usage"]["total"])
                usage.cost_usd += float(rec["usage"]["cost_usd"])
                state["calls"] += 1
                records[idx] = rec

    workers = [asyncio.create_task(worker()) for _ in range(max(1, concurrency))]
    try:
        await asyncio.gather(*workers)
    finally:
        try:
            await client.close()
        except Exception:  # noqa: BLE001
            pass
        if should_close:
            try:
                ro_con.close()
            except Exception:  # noqa: BLE001
                pass
    done = [r for r in records if r is not None]
    unprocessed = len(candidates) - len(done)
    return {
        "arm": f"c{concurrency}",
        "concurrency": concurrency,
        "abstained": False,
        "abstain_reason": None,
        "incomplete": unprocessed > 0,
        "incomplete_reason": "work_cap" if unprocessed > 0 else None,
        "cap_exceeded": bool(cap_hit or _cap_reached(usage, token_cap, dollar_cap)),
        "processed": len(done),
        "total_candidates": len(candidates),
        "records": done,
        "usage": usage.to_dict(),
        "llm_calls": state["calls"],
        "wall_clock_s": round(time.perf_counter() - started, 4),
    }


def summarize_arm(incident: dict[str, Any], arm: dict[str, Any]) -> dict[str, Any]:
    """Per-incident metrics for one arm. All counts come from the arm's records."""
    expected = incident.get("expected_outcome", "cause")
    records = arm["records"]
    for r in records:
        r["is_true_cause"] = is_true_cause(incident, r["statement"])
    tested = [r for r in records if r["verdict"] != "unknown" or r.get("evidence")]
    survivors = [r for r in records if r["verdict"] == "survived"]
    rejected = [r for r in records if r["verdict"] == "rejected"]
    unknown = [r for r in records if r["verdict"] == "unknown"]
    true_cause_recs = [r for r in records if r["is_true_cause"]]
    true_survivors = [
        r for r in true_cause_recs
        if r["verdict"] == "survived" and any(e.get("passed") is True for e in r.get("evidence") or [])
    ]
    false_survivors = [r for r in survivors if not r["is_true_cause"]]
    false_clearances = [r for r in true_cause_recs if r["verdict"] == "rejected"]
    if expected == "abstain":
        false_clearances = survivors
    first_sql_verdict = min((r["time_to_verdict_s"] for r in tested), default=None)
    first_sql_supported = min((r["time_to_verdict_s"] for r in true_survivors), default=None)
    if arm["abstained"]:
        first_sql_supported = 0.0
    cause = expected != "abstain"
    true_survived = bool(true_survivors) if cause else False
    abstain_correct = bool(arm["abstained"]) if not cause else not arm["abstained"]
    miss = (not true_survived) if cause else (not arm["abstained"])
    return {
        "arm": arm["arm"],
        "concurrency": arm["concurrency"],
        "expected_outcome": expected,
        "incomplete": arm["incomplete"],
        "incomplete_reason": arm["incomplete_reason"],
        "cap_exceeded": arm["cap_exceeded"],
        "processed": arm["processed"],
        "total_candidates": arm["total_candidates"],
        "survived": len(survivors),
        "rejected": len(rejected),
        "unknown": len(unknown),
        "false_survivors": len(false_survivors),
        "false_survivors_statements": [r["statement"] for r in false_survivors],
        "false_clearances": len(false_clearances),
        "false_clearance_statements": [r["statement"] for r in false_clearances],
        "true_cause_generated": bool(true_cause_recs),
        "true_cause_survived": true_survived,
        "recall": (1 if true_survived else 0) if cause else None,
        "miss": miss,
        "abstained": bool(arm["abstained"]),
        "abstain_reason": arm["abstain_reason"],
        "abstain_correct": abstain_correct,
        "time_to_first_hypothesis_s": 0.0,
        "time_to_first_sql_verdict_s": first_sql_verdict,
        "time_to_first_sql_supported_correct_conclusion_s": first_sql_supported,
        "wall_clock_s": arm["wall_clock_s"],
        "compile_s_sum": round(sum(r["compile_s"] for r in records), 4),
        "sql_s_sum": round(sum(r["sql_s"] for r in records), 4),
        "queue_s_mean": round(
            statistics.mean(max(0.0, r["time_to_verdict_s"] - r["compile_s"] - r["sql_s"]) for r in records), 4
        ) if records else None,
        "tokens": arm["usage"]["total"],
        "prompt_tokens": arm["usage"]["prompt"],
        "completion_tokens": arm["usage"]["completion"],
        "cost_usd": round(float(arm["usage"]["cost_usd"]), 6),
        "llm_calls": arm.get("llm_calls"),
    }


async def run(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.candidates).read_text())
    incidents = data["incidents"]
    if args.only:
        ids = set(args.only.split(","))
        incidents = [i for i in incidents if str(i["incident_id"]) in ids]
    arms = [int(x) for x in args.arms.split(",")]
    results: list[dict[str, Any]] = []
    for inc in incidents:
        con = connect_db(inc.get("db"))
        try:
            for c in arms:
                arm = await run_arm(
                    con, inc, inc["anomaly"], inc["candidates"], c, args.token_cap, args.dollar_cap
                )
                summary = summarize_arm(inc, arm)
                summary["incident_id"] = inc["incident_id"]
                summary["incident_kind"] = inc.get("kind")
                summary["db"] = inc.get("db")
                summary["records"] = arm["records"]
                results.append(summary)
                print(
                    f"[run] {inc['incident_id']:26s} {arm['arm']:>3s} "
                    f"processed={summary['processed']}/{summary['total_candidates']} "
                    f"incomplete={summary['incomplete']} false_surv={summary['false_survivors']} "
                    f"false_clear={summary['false_clearances']} recall={summary['recall']} "
                    f"first_sql={summary['time_to_first_sql_supported_correct_conclusion_s']}s "
                    f"wall={summary['wall_clock_s']}s tok={summary['tokens']} cost={summary['cost_usd']}",
                    flush=True,
                )
        finally:
            con.close()
    out = {
        "method": "frozen_candidate_race",
        "model": data.get("model", MODEL),
        "arms": arms,
        "token_cap": args.token_cap,
        "dollar_cap": args.dollar_cap,
        "candidates_file": args.candidates,
        "incidents": results,
        "summary": summarize_results(results, arms),
    }
    write_json(args.out, out)
    print(f"wrote {args.out}")
    return 0


def summarize_results(rows: list[dict[str, Any]], arms: list[int]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for c in arms:
        arm_rows = [r for r in rows if r["concurrency"] == c]
        causes = [r for r in arm_rows if r["expected_outcome"] == "cause"]
        abstains = [r for r in arm_rows if r["expected_outcome"] == "abstain"]
        first_times = [
            r["time_to_first_sql_supported_correct_conclusion_s"]
            for r in arm_rows
            if r["time_to_first_sql_supported_correct_conclusion_s"] is not None
        ]
        out[f"c{c}"] = {
            "incidents": len(arm_rows),
            "cause_incidents": len(causes),
            "abstain_incidents": len(abstains),
            "incomplete_incidents": sum(1 for r in arm_rows if r["incomplete"]),
            "false_survivors_total": sum(r["false_survivors"] for r in arm_rows),
            "false_clearances_total": sum(r["false_clearances"] for r in arm_rows),
            "misses": sum(1 for r in arm_rows if r["miss"]),
            "cause_recall_pct": round(100.0 * sum(r["recall"] or 0 for r in causes) / len(causes), 1) if causes else None,
            "abstain_correct": sum(1 for r in abstains if r["abstain_correct"]),
            "abstain_total": len(abstains),
            "cause_incidents_not_abstained": sum(1 for r in causes if r["abstain_correct"]),
            "time_to_first_sql_supported_conclusion_mean_s": round(statistics.mean(first_times), 3) if first_times else None,
            "time_to_first_sql_supported_conclusion_max_s": round(max(first_times), 3) if first_times else None,
            "wall_clock_s_total": round(sum(r["wall_clock_s"] for r in arm_rows), 3),
            "tokens_total": sum(r["tokens"] for r in arm_rows),
            "cost_usd_total": round(sum(r["cost_usd"] for r in arm_rows), 6),
        }
    return out


def render_report(data: dict[str, Any]) -> str:
    rows = data["incidents"]
    arms = data["arms"]
    lines = [
        "# Frozen-candidate race report",
        "",
        f"Source: `{data.get('candidates_file')}` (frozen candidates), results model `{data.get('model')}`, "
        f"token cap {data.get('token_cap')}, dollar cap {data.get('dollar_cap')} per incident per arm.",
        "",
        "## Per incident (false survivors and false clearances first)",
        "",
        "| Incident | Arm | Incomplete | False survivors | False clearances | Miss | Recall | Abstain correct | First SQL-supported correct conclusion (s) | Total wall (s) | Tokens | Cost (USD) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    def fmt(v: Any) -> str:
        if v is None:
            return "n/a"
        if isinstance(v, bool):
            return "yes" if v else "no"
        return str(v)
    for r in rows:
        lines.append(
            "| {inc} | {arm} | {inc_ok} | {fs} | {fc} | {miss} | {recall} | {abstain} | {first} | {wall} | {tok} | {cost} |".format(
                inc=r["incident_id"],
                arm=r["arm"],
                inc_ok=fmt(r["incomplete"]),
                fs=r["false_survivors"],
                fc=r["false_clearances"],
                miss=fmt(r["miss"]),
                recall=fmt(r["recall"]),
                abstain=fmt(r["abstain_correct"]),
                first=fmt(r["time_to_first_sql_supported_correct_conclusion_s"]),
                wall=fmt(r["wall_clock_s"]),
                tok=r["tokens"],
                cost=r["cost_usd"],
            )
        )
    lines += [
        "",
        "## Per arm summary",
        "",
        "| Arm | Incidents | Incomplete | False survivors | False clearances | Misses | Cause recall % | Abstain correct | First SQL-supported correct conclusion mean (s) | Max (s) | Wall total (s) | Tokens | Cost (USD) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for c in arms:
        s = data["summary"][f"c{c}"]
        lines.append(
            f"| c{c} | {s['incidents']} | {s['incomplete_incidents']} | {s['false_survivors_total']} | "
            f"{s['false_clearances_total']} | {s['misses']} | {fmt(s['cause_recall_pct'])} | "
            f"{s['abstain_correct']}/{s['abstain_total']} | {fmt(s['time_to_first_sql_supported_conclusion_mean_s'])} | "
            f"{fmt(s['time_to_first_sql_supported_conclusion_max_s'])} | {s['wall_clock_s_total']} | "
            f"{s['tokens_total']} | {s['cost_usd_total']} |"
        )
    return "\n".join(lines) + "\n"


def report(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.results).read_text())
    text = render_report(data)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text)
    print(f"wrote {args.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    fz = sub.add_parser("freeze")
    fz.add_argument("--incidents", default="data/incidents_all.json")
    fz.add_argument("--n", type=int, default=40)
    fz.add_argument("--only", default=None)
    fz.add_argument("--candidates", default="eval/results/frozen/candidates.json")
    rn = sub.add_parser("run")
    rn.add_argument("--candidates", default="eval/results/frozen/candidates.json")
    rn.add_argument("--arms", default="1,4,8,16")
    rn.add_argument("--token-cap", type=int, default=80000)
    rn.add_argument("--dollar-cap", type=float, default=0.10)
    rn.add_argument("--only", default=None)
    rn.add_argument("--out", default="eval/results/frozen/race_frozen.json")
    rp = sub.add_parser("report")
    rp.add_argument("--results", default="eval/results/frozen/race_frozen.json")
    rp.add_argument("--out", default="eval/results/frozen/report.md")
    args = ap.parse_args(argv)
    if args.cmd == "freeze":
        return asyncio.run(freeze(args))
    if args.cmd == "report":
        return report(args)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
