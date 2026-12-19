from __future__ import annotations

import asyncio
import difflib
import re
from typing import Any

import duckdb

from .llm import Usage, chat_json, get_client

CATEGORIES: list[tuple[str, str]] = [
    (
        "data quality",
        "duplicate rows or invoices, ingestion replay, corrupt or null fields, currency/unit errors, "
        "returns or cancellations miscoded, test/internal stock codes leaking into totals, outlier prices",
    ),
    (
        "pipeline",
        "missing or delayed feed for a country or source, partial load, ETL retry or truncation, "
        "join or dedup step failure, timezone or date-boundary shift, late-arriving records",
    ),
    (
        "definitional",
        "change in how the metric is defined or computed: currency conversion, tax or shipping inclusion, "
        "gross vs net, return netting, customer or product reassignment, aggregation grain change",
    ),
    (
        "business",
        "promotion or campaign spike, price change, large wholesale order or cancellation, stockout, "
        "customer churn or one-off big buyer, product launch or discontinuation, channel shift",
    ),
    (
        "seasonality",
        "day-of-week or holiday effect, month or quarter boundary, payday cycle, post-holiday lull, "
        "weather or event-driven demand, trend break or level shift in the underlying series",
    ),
]

_STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "for", "to", "and", "or", "is", "are", "was", "were",
    "by", "with", "from", "that", "this", "it", "as", "at", "be", "has", "have", "had", "due",
    "caused", "because", "which", "there", "their", "its", "some", "more", "than", "into",
}


def anomaly_dict(anomaly: Any) -> dict[str, Any]:
    keys = ("id", "metric", "dimension", "value", "date", "observed", "expected", "z")
    if isinstance(anomaly, dict):
        return {k: anomaly.get(k) for k in keys if k in anomaly}
    out = {}
    for k in keys:
        if hasattr(anomaly, k):
            v = getattr(anomaly, k)
            if hasattr(v, "isoformat"):
                v = v.isoformat()
            out[k] = v
    return out


def schema_summary(con: duckdb.DuckDBPyConnection) -> str:
    lines = ["Table sales (DuckDB):"]
    for row in con.execute("DESCRIBE sales").fetchall():
        lines.append(f"  {row[0]} {row[1]}")
    try:
        n, dmin, dmax, countries, skus = con.execute(
            "SELECT COUNT(*), MIN(invoice_date), MAX(invoice_date), "
            "COUNT(DISTINCT country), COUNT(DISTINCT stock_code) FROM sales"
        ).fetchone()
        lines.append(
            f"Rows: {n}; invoice_date range: {dmin} .. {dmax}; "
            f"distinct countries: {countries}; distinct stock_code: {skus}"
        )
    except Exception:  # noqa: BLE001
        pass
    try:
        sample = con.execute("SELECT * FROM sales LIMIT 3").fetchall()
        cols = [d[0] for d in con.execute("SELECT * FROM sales LIMIT 0").description]
        lines.append("Sample rows:")
        for r in sample:
            lines.append("  " + str(dict(zip(cols, r))))
    except Exception:  # noqa: BLE001
        pass
    lines.append(
        "Notes: invoice_date is TIMESTAMP; revenue = quantity * price; negative quantity means a return/cancellation; "
        "stock_code can be non-product codes (e.g. POST, M, D); one invoice has many line items; "
        "a duplicated invoice appears as extra rows sharing the same invoice number and invoice_date."
    )
    return "\n".join(lines)


def anomaly_brief(an: dict[str, Any]) -> str:
    return (
        f"Anomaly id={an.get('id')}: metric={an.get('metric')}, dimension={an.get('dimension')}, "
        f"value={an.get('value')!r}, date={an.get('date')}, observed={an.get('observed')}, "
        f"expected={an.get('expected')}, z={an.get('z')}."
    )


def _tokens(text: str) -> set[str]:
    toks = re.findall(r"[a-z0-9]+", text.lower())
    return {t for t in toks if t not in _STOPWORDS and len(t) > 1}


def similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    jaccard = len(ta & tb) / len(ta | tb)
    seq = difflib.SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()
    return max(jaccard, seq)


def dedupe_hypotheses(items: list[dict[str, Any]], threshold: float = 0.72) -> tuple[list[dict[str, Any]], int]:
    kept: list[dict[str, Any]] = []
    for item in items:
        stmt = str(item.get("statement", "")).strip()
        if not stmt:
            continue
        if any(similarity(stmt, k["statement"]) >= threshold for k in kept):
            continue
        kept.append(item)
    return kept, len(items) - len(kept)


async def generate_hypotheses(
    anomaly: Any,
    schema: str,
    n: int = 40,
) -> tuple[list[dict[str, Any]], Usage]:
    """Generate n hypotheses in parallel across the five categories."""
    client = get_client()
    an = anomaly_dict(anomaly)
    brief = anomaly_brief(an)
    per_cat = max(1, n // len(CATEGORIES))
    remainder = n - per_cat * len(CATEGORIES)
    plan: list[tuple[str, int]] = []
    for i, (cat, _) in enumerate(CATEGORIES):
        plan.append((cat, per_cat + (1 if i < remainder else 0)))

    sem = asyncio.Semaphore(8)
    system = (
        "You are a rigorous data analyst generating competing explanations for a metric anomaly. "
        "Each explanation must be specific, testable against the sales table with SQL, and distinct from the others. "
        "Never repeat an explanation in different words. Reply with JSON only."
    )

    async def one(cat: str, count: int, hint: str, extra: str = "") -> tuple[str, list[str], Usage]:
        user = (
            f"{brief}\n\n{schema}\n\n"
            f"Category: {cat}.\nAngles to consider: {hint}.\n"
            f"Generate exactly {count} distinct hypotheses in this category that could explain the anomaly. "
            "Each statement must be one concrete sentence naming the mechanism and the scope (dimension value / date / product). "
            f"{extra}\n"
            'Reply as JSON: {"hypotheses": [{"statement": "..."}]}'
        )
        async with sem:
            for attempt in range(2):
                try:
                    data, usage = await chat_json(client, system, user, temperature=0.8, max_tokens=6000)
                    arr = data.get("hypotheses") if isinstance(data, dict) else data
                    stmts = []
                    if isinstance(arr, list):
                        for it in arr:
                            s = it.get("statement") if isinstance(it, dict) else it
                            if isinstance(s, str) and s.strip():
                                stmts.append(s.strip())
                    if stmts:
                        return cat, stmts[:count], usage
                except Exception:  # noqa: BLE001
                    if attempt == 1:
                        raise
            return cat, [], Usage()

    hints = dict(CATEGORIES)
    tasks = [one(cat, count, hints[cat]) for cat, count in plan]
    results = await asyncio.gather(*tasks)
    usage = Usage()
    raw: list[dict[str, Any]] = []
    for cat, stmts, u in results:
        usage.add(u)
        for s in stmts:
            raw.append({"category": cat, "statement": s})

    # Top up if the model under-delivered.
    if len(raw) < n:
        need = n - len(raw)
        existing = "\n".join(f"- {r['statement']}" for r in raw)
        counts = {c: sum(1 for r in raw if r["category"] == c) for c, _ in CATEGORIES}
        cat = min(counts, key=lambda c: counts[c])
        hint = dict(CATEGORIES)[cat]
        _, stmts, u = await one(
            cat, need, hint,
            extra=f"Do not repeat these existing hypotheses:\n{existing}",
        )
        usage.add(u)
        for s in stmts:
            raw.append({"category": cat, "statement": s})

    return raw[: max(n, len(raw))], usage


async def generate_hypotheses_stream(
    anomaly: Any,
    schema: str,
    n: int = 40,
    terse: bool = False,
    batches_per_category: int = 2,
):
    """Yield (category, statements, Usage) batches as each concurrent call finishes.

    Splitting each category into smaller batches lets compilation start as soon as
    the first batch lands instead of waiting for every category. Terse mode caps
    completion tokens per hypothesis for fixed-time races.
    """
    client = get_client()
    an = anomaly_dict(anomaly)
    brief = anomaly_brief(an)
    hints = dict(CATEGORIES)
    batches_per_category = max(1, int(batches_per_category))
    per_cat = max(1, n // len(CATEGORIES))
    remainder = n - per_cat * len(CATEGORIES)
    per_cat_counts = [per_cat + (1 if i < remainder else 0) for i in range(len(CATEGORIES))]
    plan: list[tuple[str, int]] = []
    for (cat, _), total in zip(CATEGORIES, per_cat_counts):
        b = min(batches_per_category, total)
        base, rem = divmod(total, b)
        for j in range(b):
            plan.append((cat, base + (1 if j < rem else 0)))

    system = (
        "You are a rigorous data analyst generating competing explanations for a metric anomaly. "
        "Each explanation must be specific, testable against the sales table with SQL, and distinct from the others. "
        "Never repeat an explanation in different words. Reply with JSON only."
    )

    async def one(cat: str, count: int, batch_idx: int, extra: str = "") -> tuple[str, list[str], Usage]:
        hint = hints[cat]
        if terse:
            user = (
                f"{brief}\n\n{schema}\n\n"
                f"Category: {cat}. Angles: {hint}.\n"
                f"Generate exactly {count} distinct one-sentence hypotheses (<= 22 words each) naming the mechanism and scope.\n"
                f"{extra}\n"
                f'Compact JSON only: {{"hypotheses":[{{"statement":"..."}}]}}'
            )
            max_tokens = 100 + 100 * count
            temperature = 0.8
        else:
            user = (
                f"{brief}\n\n{schema}\n\n"
                f"Category: {cat}.\nAngles to consider: {hint}.\n"
                f"Generate exactly {count} distinct hypotheses in this category that could explain the anomaly. "
                "Each statement must be one concrete sentence naming the mechanism and the scope (dimension value / date / product).\n"
                f"{extra}\n"
                'Reply as JSON: {"hypotheses": [{"statement": "..."}]}'
            )
            max_tokens = 6000
            temperature = 0.8
        usage = Usage()
        for attempt in range(2):
            try:
                data, u = await chat_json(
                    client, system, user, temperature=temperature, max_tokens=max_tokens,
                    extra_body={"reasoning_effort": "none"} if terse else None,
                )
                usage.add(u)
                arr = data.get("hypotheses") if isinstance(data, dict) else data
                stmts = []
                if isinstance(arr, list):
                    for it in arr:
                        st = it.get("statement") if isinstance(it, dict) else it
                        if isinstance(st, str) and st.strip():
                            stmts.append(st.strip())
                if stmts:
                    return cat, stmts[:count], usage
            except Exception:  # noqa: BLE001
                if attempt == 1:
                    return cat, [], usage
        return cat, [], usage

    gen_sem = asyncio.Semaphore(4)

    async def guarded(cat: str, count: int, idx: int) -> tuple[str, list[str], Usage]:
        async with gen_sem:
            return await one(cat, count, idx)

    tasks = [asyncio.create_task(guarded(cat, count, idx)) for idx, (cat, count) in enumerate(plan)]
    produced = 0
    seen: list[str] = []
    try:
        for fut in asyncio.as_completed(tasks):
            cat, stmts, u = await fut
            if stmts:
                produced += len(stmts)
                seen.extend(stmts)
                yield cat, stmts, u
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
    # Top up if rate limits or truncated replies lost some batches.
    attempts = 0
    while produced < n and attempts < 6:
        attempts += 1
        need = min(4, n - produced)
        cat = "data quality"
        extra = "Do not repeat any of these statements:\n" + "\n".join(f"- {x}" for x in seen) if seen else ""
        try:
            _, stmts, u = await one(cat, need, 0, extra=extra)
        except Exception:  # noqa: BLE001
            await asyncio.sleep(1.0)
            continue
        if not stmts:
            await asyncio.sleep(1.0)
            continue
        seen.extend(stmts)
        produced += len(stmts)
        yield cat, stmts, u
