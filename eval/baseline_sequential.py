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

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|create|alter|copy|attach|detach|pragma|install|load|"
    r"call|export|import|replace|truncate|grant|revoke|merge|execute|prepare)\b",
    re.I,
)


def check_sql(sql: str) -> str | None:
    s = (sql or "").strip()
    if not s:
        return "empty sql"
    body = s.rstrip(";").strip()
    if ";" in body:
        return "multiple statements"
    if not re.match(r"^(select|with)\b", body, re.I):
        return "not a SELECT"
    if _FORBIDDEN.search(body):
        return "forbidden keyword"
    if re.search(r"\bfrom\s+(?!\s*\()([a-z_][a-z0-9_\.\"]*)", body, re.I):
        for m in re.finditer(r"\b(?:from|join)\s+([a-z_][a-z0-9_\.\"]*)", body, re.I):
            tbl = m.group(1).strip('"').split(".")[-1].lower()
            if tbl not in {"sales"}:
                return f"table not allowed: {tbl}"
    return None


def run_sql(con: Any, sql: str, timeout: float = 5.0, limit: int = 200) -> dict[str, Any]:
    err = check_sql(sql)
    if err:
        return {"sql": sql, "rows": [], "error": err}
    q = sql.rstrip().strip(";")
    if not re.search(r"\blimit\b", q, re.I):
        q = f"SELECT * FROM ({q}) AS _rf_sub LIMIT {limit}"
    cur = con.cursor()

    def _exec() -> list[list[Any]]:
        return [list(r) for r in cur.execute(q).fetchall()]

    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout

    pool = ThreadPoolExecutor(max_workers=1)
    fut = pool.submit(_exec)
    try:
        rows = fut.result(timeout=timeout)
    except FutTimeout:
        try:
            cur.interrupt()
        except Exception:
            pass
        return {"sql": q, "rows": [], "error": f"timeout after {timeout}s"}
    except Exception as exc:
        return {"sql": q, "rows": [], "error": f"{type(exc).__name__}: {exc}"}
    finally:
        pool.shutdown(wait=False)
    return {"sql": q, "rows": rows[:limit], "error": None}


def _scalar(rows: list[list[Any]]) -> float | None:
    if not rows:
        return None
    for cell in rows[0]:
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
                         on_step: Any = None) -> dict[str, Any]:
    client = AsyncOpenAI(base_url=FIREWORKS_BASE_URL, api_key=os.environ["NEXUS_KEY"])
    anomaly = incident_to_anomaly(incident)
    history: list[dict[str, Any]] = []
    tested: list[dict[str, Any]] = []
    started = time.perf_counter()
    stopped_reason = "budget_exhausted"
    with LLMUsageMeter() as meter:
        for i in range(n):
            context = (
                f"Anomaly: {json.dumps(anomaly, default=str)}\n"
                f"Hypotheses already tested (do not repeat them):\n"
                + (json.dumps(history, default=str) if history else "none")
            )
            try:
                resp = await client.chat.completions.create(
                    model=MODEL,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": context},
                    ],
                    temperature=0.7,
                    max_tokens=1200,
                )
                content = resp.choices[0].message.content or ""
                hyp = _parse_json(content)
            except Exception as exc:
                history.append({"step": i + 1, "error": f"{type(exc).__name__}: {exc}"})
                continue
            if not hyp or not hyp.get("statement"):
                history.append({"step": i + 1, "error": "unparseable model output", "raw": content[:300]})
                continue
            verdict = evaluate_hypothesis(con, hyp)
            item = {
                "step": i + 1,
                "category": hyp.get("category"),
                "statement": str(hyp.get("statement")),
                "sql": hyp.get("sql"),
                "predicate": hyp.get("predicate"),
                "expect": hyp.get("expect"),
                "verdict": verdict["verdict"],
                "evidence": verdict["evidence"],
                "model": getattr(resp, "model", None),
                "is_true_cause": is_true_cause(incident, str(hyp.get("statement"))),
                "match_score": round(match_score(incident, str(hyp.get("statement"))), 3),
            }
            tested.append(item)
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
    return {
        "incident_id": incident.get("id"),
        "incident_kind": incident.get("kind"),
        "ground_truth_hypothesis": incident.get("ground_truth_hypothesis"),
        "conclusion": conclusion,
        "conclusion_is_true_cause": bool(surviving and surviving[0]["is_true_cause"]),
        "true_cause_survived": bool(surviving and surviving[0]["is_true_cause"]),
        "stopped_reason": stopped_reason,
        "hypotheses_tested": len(tested),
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
    args = ap.parse_args(argv)

    incidents = load_incidents(args.incidents)
    if args.only:
        ids = set(args.only.split(","))
        incidents = [i for i in incidents if str(i.get("id")) in ids]
    con = connect_db(args.db)
    incidents = enrich_incidents(con, incidents)
    results = []
    try:
        for inc in incidents:
            print(f"[sequential] incident {inc.get('id')} ({inc.get('kind')}) ...", flush=True)
            r = asyncio.run(run_sequential(con, inc, n=args.n))
            print(
                f"  -> true_survived={r['true_cause_survived']} tested={r['hypotheses_tested']} "
                f"wall={r['wall_clock_s']}s tokens={r['total_tokens']} cost={r['cost_usd']}",
                flush=True,
            )
            results.append(r)
    finally:
        con.close()
    out = {
        "method": "sequential_one_hypothesis_at_a_time",
        "model": MODEL,
        "n_max_hypotheses": args.n,
        "db": str(args.db or ""),
        "incidents": results,
        "summary": {
            "incidents": len(results),
            "true_cause_survived": sum(1 for r in results if r["true_cause_survived"]),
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
