"""Markdown incident report for one tournament, rendered from its recorded events.

The renderer consumes exactly what the tournament stream emitted (the
`on_event(kind, payload)` series plus the final result dict), so the API
endpoint and any client-side re-implementation can produce the same report
from the same event list.
"""
from __future__ import annotations

from typing import Any

_MAX_ROWS = 3
_MAX_COLS = 6
_TOP_REJECTIONS = 3


def _fmt_int(v: Any) -> str:
    try:
        return f"{int(v):,}"
    except (TypeError, ValueError):
        return str(v)


def _fmt_cost(v: Any) -> str:
    try:
        return f"${float(v):.4f}"
    except (TypeError, ValueError):
        return str(v)


def _fmt_wall(ms: Any) -> str:
    try:
        return f"{float(ms) / 1000.0:.1f} s"
    except (TypeError, ValueError):
        return str(ms)


def _cell(v: Any) -> str:
    return str(v if v is not None else "null").replace("|", "\\|").replace("\n", " ")


def _rows_table(rows: list[dict[str, Any]] | None) -> str:
    rows = rows or []
    if not rows:
        return "No rows returned."
    cols = [str(c) for c in list(rows[0].keys())[:_MAX_COLS]]
    lines = [
        "| " + " | ".join(cols) + " |",
        "| " + " | ".join("---" for _ in cols) + " |",
    ]
    for r in rows[:_MAX_ROWS]:
        lines.append("| " + " | ".join(_cell(r.get(c)) for c in cols) + " |")
    return "\n".join(lines)


def _query_blocks(evidence: list[dict[str, Any]]) -> list[str]:
    out: list[str] = []
    for i, ev in enumerate(evidence, start=1):
        if ev.get("error"):
            status = f"Query {i}: ERROR ({ev['error']})"
        elif ev.get("passed") is True:
            status = f"Query {i}: PASSED"
        elif ev.get("passed") is False:
            status = f"Query {i}: FALSIFIED"
        else:
            status = f"Query {i}: NO DECISION"
        block = [f"- {status}"]
        if ev.get("predicate"):
            block.append(f"  - Predicate: {ev['predicate']}")
        if ev.get("sql"):
            block.append("  - SQL:")
            block.append("  ```sql")
            for line in str(ev["sql"]).splitlines():
                block.append(f"  {line}")
            block.append("  ```")
        block.append(f"  - First rows (up to {_MAX_ROWS}):")
        block.append("")
        block.append(_rows_table(ev.get("rows")))
        out.append("\n".join(block))
    return out


def _served_line(h: dict[str, Any]) -> str:
    parts: list[str] = []
    if h.get("model"):
        parts.append(f"served by {h['model']}")
    if isinstance(h.get("latency_ms"), (int, float)) and h["latency_ms"]:
        parts.append(f"latency {_fmt_int(h['latency_ms'])} ms")
    if isinstance(h.get("tokens"), (int, float)) and h["tokens"]:
        parts.append(f"{_fmt_int(h['tokens'])} tokens")
    return " · ".join(parts)


def _hypothesis_block(rank: int, h: dict[str, Any]) -> str:
    lines = [f"### {rank}. {h['id']} · {h.get('category', 'uncategorised')}", "", str(h.get("statement", "")), ""]
    served = _served_line(h)
    if served:
        lines += [f"- {served}", ""]
    lines += _query_blocks(h.get("evidence") or [])
    lines.append("")
    return "\n".join(lines)


def _unknown_reason(h: dict[str, Any]) -> str:
    ev = h.get("evidence") or []
    if any(e.get("error") for e in ev):
        return "query error"
    if not ev:
        return "no falsification query compiled"
    if any(e.get("passed") is True for e in ev):
        return "predicates held but none decisive"
    return "no predicate could be decided on the returned rows"


def render_report(events: list[tuple[str, Any]], result: dict[str, Any] | None = None) -> str:
    """Render the markdown report from a tournament's event stream.

    `events` is the (kind, payload) series emitted by run_tournament, in
    order; `result` is the final TournamentResult dict (used as a fallback
    for aggregate numbers and for abstained runs that never emitted
    hypothesis events).
    """
    result = result or {}
    hyps: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    verdict_order: list[str] = []
    done: dict[str, Any] = {}
    for kind, payload in events:
        if not isinstance(payload, dict):
            continue
        if kind in ("hypothesis", "verdict"):
            h = payload.get("hypothesis")
            if not isinstance(h, dict) or not h.get("id"):
                continue
            h = dict(h)
            hid = str(h["id"])
            if kind == "hypothesis" and hid not in hyps:
                order.append(hid)
            elif kind == "verdict":
                if hid in verdict_order:
                    verdict_order.remove(hid)
                verdict_order.append(hid)
                h.setdefault("evidence", [])
            merged = dict(hyps.get(hid) or {})
            merged.update(h)
            if kind == "hypothesis":
                merged["evidence"] = []
                merged["verdict"] = "unknown"
            hyps[hid] = merged
        elif kind == "done" and payload.get("counts") is not None:
            done = payload

    if not hyps and isinstance(result.get("hypotheses"), list):
        for h in result["hypotheses"]:
            if isinstance(h, dict) and h.get("id"):
                hyps[str(h["id"])] = dict(h)
                order.append(str(h["id"]))

    ordered = [hyps[i] for i in order if i in hyps]
    for h in ordered:
        h["evidence"] = h.get("evidence") or []
    survivors = [h for h in ordered if h.get("verdict") == "survived"]
    survivors.sort(key=lambda h: verdict_order.index(h["id"]) if h["id"] in verdict_order else len(verdict_order))
    rejected = [h for h in ordered if h.get("verdict") == "rejected"]
    rejected.sort(
        key=lambda h: (
            -sum(1 for e in h["evidence"] if e.get("passed") is False),
            verdict_order.index(h["id"]) if h["id"] in verdict_order else len(verdict_order),
        )
    )
    unknowns = [h for h in ordered if h.get("verdict") == "unknown"]

    anomaly = result.get("anomaly") if isinstance(result.get("anomaly"), dict) else {}
    anomaly = anomaly or (done.get("anomaly") if isinstance(done.get("anomaly"), dict) else {})
    tokens = done.get("tokens") or result.get("tokens") or {}
    if isinstance(tokens, dict):
        total_tokens = tokens.get("total")
        prompt = tokens.get("prompt")
        completion = tokens.get("completion")
    else:
        total_tokens = prompt = completion = None
    models: dict[str, int] = dict(done.get("models") or result.get("models") or {})
    llm_calls = done.get("llm_calls") or result.get("llm_calls")
    wall_ms = done.get("wall_clock_ms") or result.get("wall_clock_ms")
    cost = done.get("cost_usd") if done.get("cost_usd") is not None else result.get("cost_usd")
    rounds = done.get("rounds") or result.get("rounds")

    out: list[str] = ["# RealityFork incident report", ""]

    a_lines = []
    if anomaly.get("metric") or anomaly.get("dimension"):
        a_lines.append(
            f"- Anomaly: {anomaly.get('metric', 'revenue')} anomaly in {anomaly.get('dimension', '?')} = "
            f"{anomaly.get('value', '?')} on {anomaly.get('date') or anomaly.get('start') or '?'}"
        )
    if anomaly.get("observed") is not None and anomaly.get("expected") is not None:
        a_lines.append(f"  - observed {anomaly['observed']}, expected {anomaly['expected']}, z {anomaly.get('z')}")
    if anomaly.get("description"):
        a_lines.append(f"  - {anomaly['description']}")
    if a_lines:
        out += a_lines + [""]

    if done.get("abstained") or result.get("abstained"):
        reason = done.get("abstain_reason") or result.get("abstain_reason") or "the data needed to decide is absent"
        out += [
            "## Abstained",
            "",
            f"The tournament abstained: {reason}",
            "",
            f"- Model calls: {llm_calls or 0}",
            f"- Wall clock: {_fmt_wall(wall_ms)}",
            "",
        ]
    else:
        t_lines = [f"- Tournament: {len(ordered)} hypotheses"]
        if rounds:
            t_lines[0] += f", {rounds} round(s)"
        if wall_ms is not None:
            t_lines.append(f"- Wall clock: {_fmt_wall(wall_ms)}")
        if llm_calls is not None:
            t_lines.append(f"- Model calls: {llm_calls}")
        if total_tokens is not None:
            tok_line = f"- Tokens: {_fmt_int(total_tokens)}"
            if prompt is not None and completion is not None:
                tok_line += f" ({_fmt_int(prompt)} prompt + {_fmt_int(completion)} completion)"
            t_lines.append(tok_line)
        if cost is not None:
            t_lines.append(f"- Cost: {_fmt_cost(cost)}")
        if models:
            t_lines.append("- Models: " + ", ".join(f"{m} ({c} calls)" for m, c in models.items()))
        out += t_lines + [""]

        out += [f"## Survivors ({len(survivors)})", ""]
        if survivors:
            for i, h in enumerate(survivors, start=1):
                out.append(_hypothesis_block(i, h))
        else:
            out += ["No hypothesis survived: every predicate was falsified by the data.", ""]

        out += [f"## Rejected ({len(rejected)})", ""]
        if rejected:
            out.append(f"Strongest rejections (top {_TOP_REJECTIONS} of {len(rejected)}, by failed predicates):")
            out.append("")
            for i, h in enumerate(rejected[:_TOP_REJECTIONS], start=1):
                out.append(_hypothesis_block(i, h))
        else:
            out += ["No hypothesis was rejected.", ""]

        out += [f"## Unknown ({len(unknowns)})", ""]
        if unknowns:
            for h in unknowns:
                out.append(f"- {h['id']} · {h.get('category', 'uncategorised')}: {h.get('statement', '')} ({_unknown_reason(h)})")
            out.append("")
        else:
            out += ["Every hypothesis was decided on evidence.", ""]

    if models:
        out += [
            "## Model usage",
            "",
            "| Model | Calls |",
            "| --- | ---: |",
        ]
        for m, c in sorted(models.items(), key=lambda kv: -kv[1]):
            out.append(f"| {m} | {c} |")
        out.append("")

    return "\n".join(out).rstrip() + "\n"
