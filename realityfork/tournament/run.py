from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from typing import Any, Awaitable, Callable

import duckdb

from .compile import compile_all, normalize_queries
from .execute import QueryError, UnsafeSQL, execute_query, open_readonly, validate_sql
from .generate import anomaly_brief, anomaly_dict, dedupe_hypotheses, generate_hypotheses, schema_summary
from .llm import Usage, chat_json, get_client
from .models import Hypothesis, TournamentResult
from .verdict import decide_verdict, evaluate_expect

EventCb = Callable[[str, dict[str, Any]], Any] | None

_ROUND2_SYSTEM = (
    "You design discriminating follow-up queries between surviving hypotheses about a data anomaly. "
    "Each query reads ONLY the DuckDB table sales, is a single SELECT, and tests one hypothesis: if the hypothesis is true, "
    "the query returns the stated numeric outcome. Prefer queries whose outcome differs sharply between the surviving hypotheses. "
    "Reply with JSON only."
)


async def _emit(cb: EventCb, kind: str, payload: dict[str, Any]) -> None:
    if cb is None:
        return
    res = cb(kind, payload)
    if inspect.isawaitable(res):
        await res


async def _run_one_query(con: duckdb.DuckDBPyConnection, sql: str) -> tuple[list[dict[str, Any]], str | None]:
    try:
        rows = await asyncio.to_thread(execute_query, con, sql)
        return rows, None
    except (QueryError, UnsafeSQL) as e:
        return [], str(e)


async def _execute_evidence(
    ro_con: duckdb.DuckDBPyConnection,
    hypothesis: Hypothesis,
    round_no: int,
    on_event: EventCb,
) -> None:
    for q in hypothesis.queries:
        if q.get("_round", 1) != round_no:
            continue
        t0 = time.perf_counter()
        rows, error = await _run_one_query(ro_con, q["sql"])
        passed = None if error else evaluate_expect(q.get("expect"), rows)
        evidence = {
            "sql": q["sql"],
            "predicate": q.get("predicate", ""),
            "expect": q.get("expect"),
            "rows": rows,
            "passed": passed,
            "error": error,
            "round": round_no,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }
        hypothesis.evidence.append(evidence)
        await _emit(
            on_event,
            "query",
            {
                "hypothesis_id": hypothesis.id,
                "round": round_no,
                **evidence,
            },
        )


def _query_signature(h: Hypothesis) -> frozenset[str]:
    return frozenset(" ".join(q["sql"].lower().split()) for q in h.queries)


def _dedupe_compiled(hs: list[Hypothesis]) -> tuple[list[Hypothesis], int]:
    kept: list[Hypothesis] = []
    seen: list[frozenset[str]] = []
    dropped = 0
    for h in hs:
        sig = _query_signature(h)
        if sig and any(sig == s for s in seen):
            dropped += 1
            continue
        kept.append(h)
        if sig:
            seen.append(sig)
    return kept, dropped


async def _round2(
    survivors: list[Hypothesis],
    anomaly: Any,
    schema: str,
    ro_con: duckdb.DuckDBPyConnection,
    on_event: EventCb,
    usage: Usage,
    concurrency: int,
) -> int:
    """Generate and execute discriminating follow-up queries for the survivors. Returns number of queries run."""
    client = get_client()
    an = anomaly_brief(anomaly_dict(anomaly))
    lines = []
    for h in survivors:
        ev = "; ".join(
            f"{e.get('predicate', '')} -> {'passed' if e.get('passed') else ('failed' if e.get('passed') is False else 'error')}"
            for e in h.evidence
        )
        lines.append(f'- id={h.id} | {h.statement} | round-1 evidence: {ev}')
    prompt = (
        f"{an}\n\n{schema}\n\n"
        "These hypotheses survived round 1:\n" + "\n".join(lines) + "\n\n"
        "For each surviving hypothesis write 1 follow-up query (at most 2 per hypothesis, max 10 total) that best discriminates "
        "between them or further constrains the true cause. Use the exact hypothesis id.\n"
        '- "expect": {"kind": "scalar" | "rows", "op": ">=" | "<=" | ">" | "<" | "==" | "!=", "value": number}\n'
        '- "predicate": "If H is true, this query returns ..."\n'
        'Reply as JSON: {"queries": [{"hypothesis_id": "...", "sql": "...", "predicate": "...", "expect": {...}}]}'
    )
    try:
        data, u = await chat_json(client, _ROUND2_SYSTEM, prompt, temperature=0.2, max_tokens=6000)
    except Exception:  # noqa: BLE001
        return 0
    usage.add(u)
    raw = data.get("queries") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return 0
    by_id = {h.id: h for h in survivors}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        hid = str(item.get("hypothesis_id", "")).strip()
        h = by_id.get(hid)
        if h is None:
            continue
        normalized = normalize_queries([{k: item.get(k) for k in ("sql", "predicate", "expect")}])
        if not normalized:
            continue
        q = normalized[0]
        try:
            q["sql"] = validate_sql(q["sql"])
        except UnsafeSQL:
            continue
        existing = {" ".join(x["sql"].lower().split()) for x in h.queries}
        if " ".join(q["sql"].lower().split()) in existing:
            continue
        if len(grouped.get(hid, [])) >= 2 or sum(len(v) for v in grouped.values()) >= 10:
            continue
        q["_round"] = 2
        grouped.setdefault(hid, []).append(q)
    if not grouped:
        return 0
    for hid, qs in grouped.items():
        by_id[hid].queries.extend(qs)
    targets = [by_id[hid] for hid in grouped]
    sem = asyncio.Semaphore(concurrency)

    async def run_h(h: Hypothesis) -> None:
        async with sem:
            await _execute_evidence(ro_con, h, 2, on_event)
            h.verdict = decide_verdict(h.evidence)
            await _emit(on_event, "verdict", {"hypothesis": h.to_dict()})

    await asyncio.gather(*(run_h(h) for h in targets))
    return sum(len(v) for v in grouped.values())


async def run_tournament(
    con: duckdb.DuckDBPyConnection,
    anomaly: Any,
    n: int = 40,
    on_event: EventCb = None,
) -> TournamentResult:
    """Run the full hypothesis tournament against `con` (DuckDB connection with table `sales`)."""
    t_start = time.perf_counter()
    tid = uuid.uuid4().hex[:12]
    an = anomaly_dict(anomaly)
    schema = schema_summary(con)
    ro_con, should_close = open_readonly(con)
    usage = Usage()
    deduped = 0
    try:
        raw, u = await generate_hypotheses(anomaly, schema, n=n)
        usage.add(u)
        unique, deduped = dedupe_hypotheses(raw)

        hypotheses: list[Hypothesis] = []
        for i, item in enumerate(unique):
            h = Hypothesis(id=f"h{i + 1:02d}", category=item["category"], statement=item["statement"])
            hypotheses.append(h)

        t_compile = time.perf_counter()
        compiled, u = await compile_all(
            [{"category": h.category, "statement": h.statement} for h in hypotheses],
            anomaly,
            schema,
        )
        usage.add(u)

        for h, (queries, _) in zip(hypotheses, compiled):
            for q in queries:
                q["_round"] = 1
            h.queries = queries

        hypotheses, dropped = _dedupe_compiled(hypotheses)
        deduped += dropped
        for h in hypotheses:
            await _emit(on_event, "hypothesis", {"hypothesis": h.to_dict()})

        sem = asyncio.Semaphore(10)

        async def run_h(h: Hypothesis) -> None:
            async with sem:
                await _execute_evidence(ro_con, h, 1, on_event)
                h.verdict = decide_verdict(h.evidence)
                h.latency_ms = int((time.perf_counter() - t_compile) * 1000)
                await _emit(on_event, "verdict", {"hypothesis": h.to_dict()})

        await asyncio.gather(*(run_h(h) for h in hypotheses))

        rounds = 1
        survivors = [h for h in hypotheses if h.verdict == "survived"]
        if survivors and len(hypotheses) > 1:
            rounds = 2
            await _emit(
                on_event,
                "round",
                {"round": 2, "survivors": [h.id for h in survivors], "count": len(survivors)},
            )
            await _round2(survivors, anomaly, schema, ro_con, on_event, usage, 8)
            survivors = [h for h in hypotheses if h.verdict == "survived"]

        result = TournamentResult(
            id=tid,
            anomaly=an,
            hypotheses=hypotheses,
            tokens={"prompt": usage.prompt, "completion": usage.completion, "total": usage.total},
            cost_usd=round(usage.cost_usd, 6),
            wall_clock_ms=int((time.perf_counter() - t_start) * 1000),
            rounds=rounds,
            deduped=deduped,
        )
        await _emit(
            on_event,
            "done",
            {
                "id": tid,
                "counts": result.counts(),
                "wall_clock_ms": result.wall_clock_ms,
                "tokens": result.tokens,
                "cost_usd": result.cost_usd,
                "rounds": rounds,
                "deduped": deduped,
            },
        )
        return result
    finally:
        if should_close:
            try:
                ro_con.close()
            except Exception:  # noqa: BLE001
                pass
