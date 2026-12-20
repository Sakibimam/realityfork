from __future__ import annotations

import asyncio
import inspect
import time
import uuid
from typing import Any, Callable

import duckdb

from .compile import compile_hypothesis, normalize_queries
from .execute import QueryError, UnsafeSQL, execute_query, open_readonly, validate_sql
from .generate import anomaly_brief, anomaly_dict, generate_hypotheses_stream, schema_summary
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


def data_preflight(con: duckdb.DuckDBPyConnection, anomaly: Any) -> str | None:
    """Return an abstain reason when the anomaly slice has no data to test, else None.

    Shared by every tournament arm so no arm can spend tokens or draw conclusions on
    a slice the table cannot support. Checks (1) the dimension value exists at all and
    (2) the anomaly date window holds rows (a stale or truncated snapshot fails here).
    """
    an = anomaly_dict(anomaly)
    dim = str(an.get("dimension") or "")
    val = an.get("value")
    if dim in {"country", "stock_code", "description", "customer_id", "invoice"} and val is not None:
        try:
            n_rows = con.execute(
                f"SELECT COUNT(*) FROM sales WHERE CAST({dim} AS VARCHAR) = ?", [str(val)]
            ).fetchone()[0]
        except Exception:  # noqa: BLE001
            n_rows = None
        if n_rows == 0:
            return f"dimension value {dim}={val!r} has zero rows in sales; the data needed to decide is absent"
    if isinstance(anomaly, dict):
        start = anomaly.get("start") or anomaly.get("date")
        end = anomaly.get("end") or anomaly.get("date") or start
    else:
        start = getattr(anomaly, "start", None) or an.get("date")
        end = getattr(anomaly, "end", None) or an.get("date") or start
    start = str(start)[:10] if start else None
    end = str(end)[:10] if end else start
    if start:
        try:
            n_window = con.execute(
                "SELECT COUNT(*) FROM sales WHERE CAST(invoice_date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)",
                [str(start)[:10], str(end)[:10]],
            ).fetchone()[0]
        except Exception:  # noqa: BLE001
            n_window = None
        if n_window == 0:
            return (
                f"sales has zero rows between {str(start)[:10]} and {str(end)[:10]}; "
                "the snapshot is stale or the window is missing, so no cause can be tested"
            )
    return None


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


async def _execute_queries(
    ro_con: duckdb.DuckDBPyConnection,
    hypothesis: Hypothesis,
    round_no: int,
    on_event: EventCb,
    query_sem: asyncio.Semaphore,
) -> None:
    """Run this round's queries for one hypothesis concurrently (bounded by query_sem)."""
    qs = [q for q in hypothesis.queries if q.get("_round", 1) == round_no]
    if not qs:
        return

    async def one(q: dict[str, Any]) -> dict[str, Any]:
        async with query_sem:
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
        await _emit(on_event, "query", {"hypothesis_id": hypothesis.id, "round": round_no, **evidence})
        return evidence

    evidence = await asyncio.gather(*(one(q) for q in qs))
    hypothesis.evidence.extend(evidence)


async def _round2(
    survivors: list[Hypothesis],
    anomaly: Any,
    schema: str,
    ro_con: duckdb.DuckDBPyConnection,
    on_event: EventCb,
    usage: Usage,
    concurrency: int,
    query_sem: asyncio.Semaphore,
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
        lines.append(f"- id={h.id} | {h.statement} | round-1 evidence: {ev}")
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
            await _execute_queries(ro_con, h, 2, on_event, query_sem)
            h.verdict = decide_verdict(h.evidence)
            await _emit(on_event, "verdict", {"hypothesis": h.to_dict()})

    await asyncio.gather(*(run_h(h) for h in targets))
    return sum(len(v) for v in grouped.values())


async def run_tournament(
    con: duckdb.DuckDBPyConnection,
    anomaly: Any,
    n: int = 40,
    on_event: EventCb = None,
    *,
    deadline_s: float | None = None,
    terse: bool = False,
    early_stop: bool = False,
    compile_concurrency: int = 8,
    query_concurrency: int = 16,
    batches_per_category: int = 2,
    min_decided_for_early_stop: int = 12,
) -> TournamentResult:
    """Run the hypothesis tournament against `con` (DuckDB connection with table `sales`).

    Streams: each generated batch starts compiling immediately; each compiled
    hypothesis runs its queries concurrently. Bounded by compile/query semaphores.
    Optional wall-clock deadline and early stop once a single survivor is
    discriminated (at least `min_decided_for_early_stop` hypotheses decided).
    """
    t_start = time.perf_counter()
    deadline = t_start + deadline_s if deadline_s else None
    tid = uuid.uuid4().hex[:12]
    an = anomaly_dict(anomaly)
    schema = schema_summary(con)
    ro_con, should_close = open_readonly(con)
    usage = Usage()
    # Data sufficiency guard: identical for every arm, runs before any model call.
    reason = data_preflight(con, an)
    if reason is not None:
        result = TournamentResult(
            id=tid,
            anomaly=an,
            hypotheses=[],
            tokens={"prompt": 0, "completion": 0, "total": 0},
            cost_usd=0.0,
            wall_clock_ms=int((time.perf_counter() - t_start) * 1000),
            rounds=0,
            deduped=0,
            abstained=True,
            abstain_reason=reason,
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
                "rounds": 0,
                "deduped": 0,
                "abstained": True,
                "abstain_reason": reason,
            },
        )
        if should_close:
            try:
                ro_con.close()
            except Exception:  # noqa: BLE001
                pass
        return result
    deduped = 0
    hypotheses: list[Hypothesis] = []
    seen_statements: list[str] = []
    compile_sem = asyncio.Semaphore(compile_concurrency)
    query_sem = asyncio.Semaphore(query_concurrency)
    stop = asyncio.Event()
    lock = asyncio.Lock()
    state = {"decided": 0, "survivors": 0, "untested": 0, "seq": 0}
    workers: set[asyncio.Task] = set()

    def expired() -> bool:
        return deadline is not None and time.perf_counter() >= deadline

    async def process_hypothesis(cat: str, statement: str, seq: int) -> None:
        h = Hypothesis(id=f"h{seq:02d}", category=cat, statement=statement)
        t_hyp = time.perf_counter()
        async with lock:
            hypotheses.append(h)
        await _emit(on_event, "hypothesis", {"hypothesis": h.to_dict()})
        if stop.is_set() or expired():
            async with lock:
                state["untested"] += 1
            return
        try:
            queries, u = await compile_hypothesis(
                client, {"category": cat, "statement": statement}, anomaly, schema, compile_sem, terse=terse
            )
            usage.add(u)
            # Per-card observability, straight from the real response usage.
            h.model = u.model
            h.tokens = u.total
            for q in queries:
                q["_round"] = 1
            h.queries = queries
            if not queries:
                h.verdict = "unknown"
                h.latency_ms = int((time.perf_counter() - t_hyp) * 1000)
                async with lock:
                    state["decided"] += 1
                await _emit(on_event, "verdict", {"hypothesis": h.to_dict()})
                return
            await _execute_queries(ro_con, h, 1, on_event, query_sem)
            h.verdict = decide_verdict(h.evidence)
            h.latency_ms = int((time.perf_counter() - t_hyp) * 1000)
            async with lock:
                state["decided"] += 1
                if h.verdict == "survived":
                    state["survivors"] += 1
                if (
                    early_stop
                    and state["survivors"] == 1
                    and state["decided"] >= min_decided_for_early_stop
                ):
                    stop.set()
            await _emit(on_event, "verdict", {"hypothesis": h.to_dict()})
        except asyncio.CancelledError:
            async with lock:
                state["untested"] += 1
            raise

    async def producer() -> None:
        from .generate import dedupe_hypotheses

        raw_all: list[dict[str, Any]] = []
        try:
            async for cat, stmts, u in generate_hypotheses_stream(
                anomaly, schema, n=n, terse=terse_flag, batches_per_category=batches_per_category
            ):
                usage.add(u)
                if stop.is_set() or expired():
                    break
                for s in stmts:
                    if stop.is_set() or expired():
                        break
                    item = {"category": cat, "statement": s}
                    kept, dropped = dedupe_hypotheses(raw_all + [item])
                    if dropped:
                        deduped += 1
                        continue
                    raw_all.append(item)
                    state["seq"] += 1
                    task = asyncio.create_task(process_hypothesis(cat, s, state["seq"]))
                    workers.add(task)
                    task.add_done_callback(workers.discard)
        except asyncio.CancelledError:
            raise
        finally:
            pass

    terse_flag = terse
    client = get_client()
    rounds = 1
    early_stopped = False
    timed_out = False
    try:
        prod = asyncio.create_task(producer())
        while True:
            pending = [t for t in workers if not t.done()]
            if prod.done() and not pending:
                break
            if stop.is_set():
                break
            if expired():
                timed_out = True
                break
            timeout = 0.05
            if deadline is not None:
                timeout = max(0.01, min(timeout, deadline - time.perf_counter()))
            await asyncio.wait([prod] + pending, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        early_stopped = stop.is_set()
        # Cancel whatever is still running (deadline or early stop).
        for t in list(workers) + [prod]:
            if not t.done():
                t.cancel()
        await asyncio.gather(prod, *list(workers), return_exceptions=True)
        survivors = [h for h in hypotheses if h.verdict == "survived"]
        if (
            not terse
            and not early_stopped
            and not timed_out
            and survivors
            and len(hypotheses) > 1
            and not expired()
        ):
            rounds = 2
            await _emit(
                on_event,
                "round",
                {"round": 2, "survivors": [h.id for h in survivors], "count": len(survivors)},
            )
            await _round2(survivors, anomaly, schema, ro_con, on_event, usage, 8, query_sem)

        result = TournamentResult(
            id=tid,
            anomaly=an,
            hypotheses=hypotheses,
            tokens={"prompt": usage.prompt, "completion": usage.completion, "total": usage.total},
            cost_usd=round(usage.cost_usd, 6),
            wall_clock_ms=int((time.perf_counter() - t_start) * 1000),
            rounds=rounds,
            models=dict(usage.models),
            llm_calls=usage.calls,
            deduped=deduped,
            early_stopped=early_stopped,
            timed_out=timed_out,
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
                "models": dict(usage.models),
                "llm_calls": usage.calls,
                "early_stopped": early_stopped,
                "timed_out": timed_out,
            },
        )
        return result
    finally:
        if should_close:
            try:
                ro_con.close()
            except Exception:  # noqa: BLE001
                pass
