"""Sequential single-hypothesis baseline on the same incidents and model.

One hypothesis at a time: the model proposes ONE hypothesis plus a falsifying
SQL query given the anomaly and the history of prior hypotheses and verdicts,
the query runs read-only against DuckDB, the verdict is computed
deterministically, and the loop stops at the first surviving hypothesis or
after `n` hypotheses (same n as the tournament).

Run: python -m eval.baseline_sequential [--incidents data/incidents.json] [--n 40]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import time
from typing import Any

from openai import AsyncOpenAI

from .common import (
    FIREWORKS_BASE_URL,
    MODEL,
    connect_db,
    enrich_incidents,
    incident_to_anomaly,
    is_true_cause,
    load_incidents,
    match_score,
    score_hypotheses,
    summarize_results,
    verdict_timing,
    write_json,
)
from .meter import LLMUsageMeter

SYSTEM_PROMPT = """You are a data analyst investigating a sales anomaly in a DuckDB table.

Table sales:
  invoice VARCHAR, stock_code VARCHAR, description VARCHAR, quantity BIGINT,
  invoice_date TIMESTAMP, price DOUBLE, customer_id DOUBLE, country VARCHAR, revenue DOUBLE
revenue = quantity * price. One row per invoice line.

Propose exactly ONE new hypothesis that could explain the anomaly, and ONE falsifying SQL query.
The query must be a single read-only SELECT over `sales` only (no DDL/DML, no other tables).
Return ONLY JSON:
{"category": "data_quality|pipeline|definitional|business|seasonality",
 "statement": "<one-sentence hypothesis>",
 "sql": "<SELECT returning one scalar value>",
 "predicate": "<if this hypothesis is true, the query returns ...>",
 "expect": {"op": "==|!=|>|>=|<|<=", "value": <number>}}
`expect` is the value the query returns when the hypothesis is TRUE."""

from realityfork.tournament.execute import QueryError, UnsafeSQL, execute_query, validate_sql


TERSE_SYSTEM_PROMPT = """You are a data analyst investigating a sales anomaly in a DuckDB table.

Table sales: invoice, stock_code, description, quantity, invoice_date (TIMESTAMP), price, customer_id, country, revenue = quantity * price. One row per invoice line.

Propose exactly ONE new hypothesis that could explain the anomaly, and ONE falsifying SQL query.
The query must test the hypothesis's distinctive mechanism against a control group/window and must FAIL its expectation when the hypothesis is false.
Do NOT merely restate the anomaly (e.g. SUM(revenue) on the anomaly day >= observed is not a test).
The query is a single read-only SELECT/WITH over sales only.
Return ONLY compact JSON:
{"category":"data quality|pipeline|definitional|business|seasonality","statement":"<one sentence>","sql":"<SELECT>","predicate":"<if H is true, this query returns ...>","expect":{"op":"==|!=|>|>=|<|<=","value":<number>}}"""


def check_sql(sql: str) -> str | None:
    """Same SELECT-only, table-allowlist guard the tournament uses. Returns error or None."""
    try:
        validate_sql(sql)
    except UnsafeSQL as e:
        return str(e)
    return None


def run_sql(con: Any, sql: str, timeout: float = 5.0, limit: int = 200) -> dict[str, Any]:
    """Validate and run one read-only query, returning rows as dicts."""
    try:
        rows = execute_query(con, sql, row_cap=limit, timeout_s=timeout)
    except (UnsafeSQL, QueryError) as e:
        return {"sql": sql, "rows": [], "error": str(e)}
    return {"sql": sql, "rows": rows, "error": None}


def _scalar(rows: list[Any]) -> float | None:
    if not rows:
        return None
    first = rows[0]
    cells = first.values() if isinstance(first, dict) else first
    for cell in cells:
        if isinstance(cell, bool):
            return float(cell)
        if isinstance(cell, (int, float)):
            return float(cell)
        try:
            return float(str(cell))
        except (TypeError, ValueError):
            continue
    return None


def _compare(actual: float | None, op: str, value: float | None) -> bool:
    if actual is None or value is None:
        return False
    return {
        "==": actual == value,
        "!=": actual != value,
        ">": actual > value,
        ">=": actual >= value,
        "<": actual < value,
        "<=": actual <= value,
    }.get(op, False)


def evaluate_hypothesis(con: Any, hyp: dict[str, Any]) -> dict[str, Any]:
    """Deterministic verdict for one hypothesis from its query result."""
    sql = str(hyp.get("sql", ""))
    expect = hyp.get("expect") or {}
    if isinstance(expect, dict):
        op = str(expect.get("op", "==")).strip()
        value = expect.get("value")
        try:
            value = float(value) if value is not None else None
        except (TypeError, ValueError):
            value = None
    else:
        op, value = "==", None
    ev = run_sql(con, sql)
    actual = _scalar(ev["rows"]) if ev["error"] is None else None
    passed = ev["error"] is None and _compare(actual, op, value)
    if ev["error"] is not None:
        verdict = "unknown"
    elif passed:
        verdict = "survived"
    else:
        verdict = "rejected"
    return {
        "verdict": verdict,
        "evidence": {
            "sql": ev["sql"],
            "rows": ev["rows"][:5],
            "error": ev["error"],
            "actual": actual,
            "expect": {"op": op, "value": value},
            "passed": passed,
        },
    }


def _parse_json(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None
    return None


async def run_sequential(con: Any, incident: dict[str, Any], n: int = 40,
                         on_step: Any = None, budget_s: float | None = None,
                         terse: bool = False) -> dict[str, Any]:
    """One hypothesis at a time until the first survivor, n hypotheses, or the time budget."""
    client = AsyncOpenAI(base_url=FIREWORKS_BASE_URL, api_key=os.environ["NEXUS_KEY"], max_retries=2, timeout=60.0)
    anomaly = incident_to_anomaly(incident)
    history: list[dict[str, Any]] = []
    tested: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    started = time.perf_counter()
    stopped_reason = "budget_exhausted"
    first_falsification_s: float | None = None
    first_survivor_s: float | None = None
    first_true_cause_survivor_s: float | None = None
    with LLMUsageMeter() as meter:
        for i in range(n):
            remaining = None if budget_s is None else budget_s - (time.perf_counter() - started)
            if remaining is not None and remaining <= 0.5:
                stopped_reason = "time_budget"
                break
            context = (
                f"Anomaly: {json.dumps(anomaly, default=str)}\n"
                f"Hypotheses already tested (do not repeat them):\n"
                + (json.dumps(history, default=str) if history else "none")
            )
            resp = None
            hyp = None
            content = ""
            err_msg: str | None = None
            for attempt in range(2):
                rem = None if budget_s is None else budget_s - (time.perf_counter() - started)
                if rem is not None and rem <= 0.5:
                    stopped_reason = "time_budget"
                    break
                try:
                    kwargs: dict[str, Any] = {}
                    if rem is not None:
                        kwargs["timeout"] = max(1.0, rem)
                    resp = await client.chat.completions.create(
                        model=MODEL,
                        messages=[
                            {"role": "system", "content": TERSE_SYSTEM_PROMPT if terse else SYSTEM_PROMPT},
                            {"role": "user", "content": context},
                        ],
                        temperature=0.7,
                        max_tokens=3000 if terse else 2400,
                        **kwargs,
                    )
                    content = resp.choices[0].message.content or ""
                    hyp = _parse_json(content)
                    if hyp and hyp.get("statement"):
                        break
                    err_msg = "unparseable model output"
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"{type(exc).__name__}: {exc}"
                    if "timeout" in err_msg.lower() or "timed out" in err_msg.lower():
                        stopped_reason = "time_budget"
                        break
            if stopped_reason == "time_budget" and (hyp is None or not hyp.get("statement")):
                if err_msg:
                    errors.append({"step": i + 1, "error": err_msg, "time_s": round(time.perf_counter() - started, 3)})
                break
            if not hyp or not hyp.get("statement"):
                errors.append({
                    "step": i + 1,
                    "error": err_msg or "unparseable model output",
                    "raw": content[:200],
                    "time_s": round(time.perf_counter() - started, 3),
                })
                continue
            verdict = evaluate_hypothesis(con, hyp)
            elapsed = round(time.perf_counter() - started, 3)
            is_true = is_true_cause(incident, str(hyp.get("statement")))
            item = {
                "step": i + 1,
                "category": hyp.get("category"),
                "statement": str(hyp.get("statement")),
                "sql": hyp.get("sql"),
                "predicate": hyp.get("predicate"),
                "expect": hyp.get("expect"),
                "verdict": verdict["verdict"],
                "evidence": verdict["evidence"],
                "model": getattr(resp, "model", None) if resp is not None else None,
                "is_true_cause": is_true,
                "match_score": round(match_score(incident, str(hyp.get("statement"))), 3),
                "time_s": elapsed,
            }
            tested.append(item)
            if item["verdict"] == "rejected" and first_falsification_s is None:
                first_falsification_s = elapsed
            if item["verdict"] == "survived" and first_survivor_s is None:
                first_survivor_s = elapsed
            if item["verdict"] == "survived" and is_true and first_true_cause_survivor_s is None:
                first_true_cause_survivor_s = elapsed
            history.append({
                "statement": item["statement"],
                "category": item["category"],
                "verdict": item["verdict"],
                "result": verdict["evidence"].get("actual"),
            })
            if on_step:
                on_step(item)
            if item["verdict"] == "survived":
                stopped_reason = "survivor_found"
                break
    wall = round(time.perf_counter() - started, 3)
    usage = meter.summary()
    score = score_hypotheses(incident, tested)
    surviving = [t for t in tested if t["verdict"] == "survived"]
    conclusion = surviving[0]["statement"] if surviving else None
    true_surviving = [t for t in tested if t["verdict"] == "survived" and t["is_true_cause"]]
    timing = verdict_timing(
        incident,
        [{"time_s": t["time_s"], "statement": t["statement"], "verdict": t["verdict"]} for t in tested],
    )
    try:
        await client.close()
    except Exception:  # noqa: BLE001
        pass
    return {
        "incident_id": incident.get("id"),
        "incident_kind": incident.get("kind"),
        "ground_truth_hypothesis": incident.get("ground_truth_hypothesis"),
        "conclusion": conclusion,
        "conclusion_is_true_cause": bool(surviving and surviving[0]["is_true_cause"]),
        "true_cause_survived": bool(true_surviving),
        "stopped_reason": stopped_reason,
        "budget_s": budget_s,
        "hypotheses_tested": len(tested),
        "errors": errors,
        "time_to_first_survivor_s": first_survivor_s,
        "timing": timing,
        **timing,
        "max_hypotheses": n,
        "wall_clock_s": wall,
        **usage,
        "score": score,
        "steps": tested,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--incidents", default=None)
    ap.add_argument("--db", default=None)
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--only", default=None, help="comma-separated incident ids")
    ap.add_argument("--out", default="eval/results/sequential.json")
    ap.add_argument("--budget", type=float, default=None, help="wall-clock budget per incident in seconds")
    ap.add_argument("--terse", action="store_true", help="compact prompt, reasoning model, strict token cap")
    args = ap.parse_args(argv)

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
            print(f"[sequential] incident {inc.get('id')} ({inc.get('kind')}) ...", flush=True)
            r = asyncio.run(run_sequential(con, inc, n=args.n, budget_s=args.budget, terse=args.terse))
        finally:
            con.close()
        r["db"] = str(db or "")
        print(
            f"  -> true_survived={r['true_cause_survived']} tested={r['hypotheses_tested']} "
            f"wall={r['wall_clock_s']}s tokens={r['total_tokens']} cost={r['cost_usd']}",
            flush=True,
        )
        results.append(r)
    out = {
        "method": "sequential_one_hypothesis_at_a_time",
        "model": MODEL,
        "n_max_hypotheses": args.n,
        "budget_s": args.budget,
        "terse": bool(args.terse),
        "db": str(args.db or ""),
        "incidents": results,
        "summary": summarize_results(results),
    }
    write_json(args.out, out)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
