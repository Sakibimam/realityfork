from __future__ import annotations

import asyncio
import re
from typing import Any

from .execute import UnsafeSQL, validate_sql
from .generate import anomaly_brief, anomaly_dict
from .llm import Usage, chat_json, get_client
from .verdict import is_trivial_expect

_ALLOWED_KINDS = {"scalar", "rows"}
_ALLOWED_OPS = {">", ">=", "<", "<=", "==", "!=", "=", "<>"}

_SYSTEM = (
    "You compile a hypothesis about a data anomaly into falsification queries for DuckDB. "
    "A falsification query is a SELECT whose result must satisfy an explicit numeric expectation IF the hypothesis is true. "
    "If the real data does not satisfy the expectation, the hypothesis is falsified. "
    "Queries must read ONLY the table sales (no other tables, no file functions, no DDL/DML, no semicolons). "
    "Write dialect-correct DuckDB SQL: invoice_date is TIMESTAMP, compare dates with DATE 'YYYY-MM-DD' or invoice_date::DATE, "
    "revenue = quantity * price, negative quantity means returns. "
    "Sales data naturally contains some repeated identical line items inside an invoice and negative-quantity returns, "
    "so prefer ratio or inequality thresholds with margin over exact equality or universal claims about every row. "
    "A query is evidence only if it fails when the hypothesis is false. The anomaly slice is already elevated versus "
    "its baseline (see observed/expected), so a ratio of sums or counts between the anomaly slice and a control window "
    "is elevated even when the hypothesis is false and is not a valid test. Test a scale-invariant mechanism signature: "
    "a rate, fraction, share, median price per unit, same-entity before/after change, or a structural count that is "
    "near zero when the mechanism is absent (such as duplicate-row groups), with a threshold far from its null value. "
    "For business or seasonality hypotheses, require the same pattern in a control group (other countries/SKUs) or in "
    "prior periods, so the query fails when the pattern is specific to the anomaly slice. "
    "Reply with JSON only."
)


def _normalize_expect(exp: Any) -> dict[str, Any] | None:
    if not isinstance(exp, dict):
        return None
    kind = str(exp.get("kind", "scalar")).strip().lower()
    if kind not in _ALLOWED_KINDS:
        kind = "scalar"
    op = str(exp.get("op", "")).strip()
    if op not in _ALLOWED_OPS:
        return None
    try:
        value = float(exp.get("value"))
    except (TypeError, ValueError):
        return None
    return {"kind": kind, "op": op, "value": value}


def _clean_sql(sql: str) -> str:
    s = str(sql or "").strip()
    s = re.sub(r"^```(?:sql)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    return s.strip().rstrip(";").strip()


def compile_prompt(hypothesis: dict[str, Any], anomaly: Any, schema: str, error: str | None = None,
                   terse: bool = False) -> str:
    brief = anomaly_brief(anomaly_dict(anomaly))
    fix = f"\nPrevious attempt failed validation: {error}. Fix it.\n" if error else ""
    if terse:
        return (
            f"{brief}\n\n{schema}\n\n"
            f"Hypothesis ({hypothesis.get('category')}): {hypothesis.get('statement')}\n\n"
            "Write exactly ONE falsification query: a single SELECT/WITH reading only sales.\n"
            "Rules: (1) Test the mechanism's distinctive signature, not the anomaly's magnitude. The anomaly slice is "
            "already elevated by observed/expected; a ratio of sums or counts anomaly-vs-control is elevated even if H is false. "
            "BAD: SUM(revenue) on the anomaly day >= 40000, or discounted line COUNT ratio >= 2, or aggregate price ratio >= 1.2. "
            "GOOD: a rate/fraction/share (e.g. fraction of lines discounted, duplicate-row share), a same-SKU/same-entity before-after "
            "ratio, or a structural count near zero when H is absent (duplicate groups, rows with negative price). "
            "(2) For seasonality/business/promo/price hypotheses, require the pattern in a control group (other countries or SKUs) "
            "or in prior periods; the query must FAIL when the pattern is specific to the anomaly slice. "
            "(3) If H is false, the query must FAIL its expectation. (4) Prefer one scalar number from one row.\n"
            '- "sql": the query.\n'
            '- "predicate": "If H is true, this query returns ...".\n'
            '- "expect": {"kind": "scalar", "op": ">=" | "<=" | ">" | "<" | "==" | "!=", "value": number}.\n'
            'Compact JSON only: {"queries":[{"sql":"...","predicate":"...","expect":{...}}]}'
            f"{fix}"
        )
    return (
        f"{brief}\n\n{schema}\n\n"
        f"Hypothesis (category: {hypothesis.get('category')}): {hypothesis.get('statement')}\n\n"
        "Write 1 to 3 falsification queries for this hypothesis. For each query give:\n"
        '- "sql": a single SELECT (or WITH ... SELECT) reading only sales, returning few rows.\n'
        '- "predicate": one sentence of the form "If H is true, this query returns ..." stating the expected numeric outcome.\n'
        '- "expect": {"kind": "scalar" | "rows", "op": ">=" | "<=" | ">" | "<" | "==" | "!=", "value": number}.\n'
        '  kind="scalar" compares the first column of the first returned row to value; '
        'kind="rows" compares the number of returned rows to value.\n'
        "Make the predicate threshold precise and meaningful (not trivially true), and make the query directly test the hypothesis. "
        "A scalar query must return exactly one row and one numeric column. "
        "Test a scale-invariant mechanism signature (rate, fraction, share, same-entity before/after ratio, or a structural "
        "count near zero when the mechanism is absent); a ratio of sums or counts anomaly-vs-control is elevated by the anomaly "
        "itself and is not evidence. For business/seasonality hypotheses, require the same pattern in a control group or prior period.\n"
        f"{fix}\n"
        'Reply as JSON: {"queries": [{"sql": "...", "predicate": "...", "expect": {...}}]}'
    )


def normalize_queries(raw: Any, max_queries: int = 3) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        raw = raw.get("queries")
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for q in raw:
        if not isinstance(q, dict):
            continue
        sql = _clean_sql(q.get("sql", ""))
        pred = str(q.get("predicate", "")).strip()
        expect = _normalize_expect(q.get("expect"))
        if not sql or not pred or expect is None:
            continue
        if sql.lower() in seen:
            continue
        seen.add(sql.lower())
        out.append({"sql": sql, "predicate": pred, "expect": expect})
        if len(out) == max_queries:
            break
    return out


async def compile_hypothesis(
    client: Any,
    hypothesis: dict[str, Any],
    anomaly: Any,
    schema: str,
    sem: asyncio.Semaphore,
    terse: bool = False,
) -> tuple[list[dict[str, Any]], Usage]:
    usage = Usage()
    error: str | None = None
    max_queries = 1 if terse else 3
    max_tokens = 3000 if terse else 5000
    for attempt in range(2):
        prompt = compile_prompt(hypothesis, anomaly, schema, error, terse=terse)
        async with sem:
            try:
                data, u = await chat_json(client, _SYSTEM, prompt, temperature=0.15, max_tokens=max_tokens)
            except Exception as e:  # noqa: BLE001
                if attempt == 0:
                    error = f"model call failed: {e}"
                    continue
                return [], usage
        usage.add(u)
        queries = normalize_queries(data, max_queries=max_queries)
        if not queries:
            error = "reply had no valid query with sql, predicate and expect"
            continue
        valid: list[dict[str, Any]] = []
        bad_error: str | None = None
        for q in queries:
            if is_trivial_expect(q.get("expect")):
                bad_error = f"expectation {q.get('expect')} is trivially true and cannot falsify the hypothesis"
                continue
            try:
                q["sql"] = validate_sql(q["sql"])
                valid.append(q)
            except UnsafeSQL as e:
                bad_error = f"query rejected by SQL safety: {e}"
        if valid:
            return valid, usage
        error = bad_error or "no valid queries"
    return [], usage


async def compile_all(
    hypotheses: list[dict[str, Any]],
    anomaly: Any,
    schema: str,
    concurrency: int = 10,
) -> tuple[list[tuple[list[dict[str, Any]], Usage]], Usage]:
    client = get_client()
    sem = asyncio.Semaphore(concurrency)
    results = await asyncio.gather(
        *(compile_hypothesis(client, h, anomaly, schema, sem) for h in hypotheses)
    )
    total = Usage()
    for _, u in results:
        total.add(u)
    return results, total
