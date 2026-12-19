from __future__ import annotations

from typing import Any

_OPS = {
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    "==": lambda a, b: a == b,
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<>": lambda a, b: a != b,
}


def evaluate_expect(expect: dict[str, Any] | None, rows: list[dict[str, Any]]) -> bool | None:
    """Deterministically check a query result against its declared expectation.

    Returns True (consistent with hypothesis), False (falsified), or None (indeterminate).
    """
    if not isinstance(expect, dict):
        return None
    op = str(expect.get("op", "")).strip()
    fn = _OPS.get(op)
    if fn is None:
        return None
    try:
        target = float(expect.get("value"))
    except (TypeError, ValueError):
        return None
    kind = str(expect.get("kind", "scalar")).strip().lower()
    if kind == "rows":
        observed: Any = len(rows)
    elif kind == "scalar":
        if not rows:
            return False
        first = next(iter(rows[0].values()), None)
        if first is None:
            return False
        observed = first
    else:
        return None
    try:
        observed_f = float(observed)
    except (TypeError, ValueError):
        return False
    if observed_f != observed_f:  # NaN
        return False
    return bool(fn(observed_f, target))


def is_trivial_expect(expect: dict[str, Any] | None) -> bool:
    """True when the expectation is satisfied by almost any result (no falsifying power)."""
    if not isinstance(expect, dict):
        return False
    op = str(expect.get("op", "")).strip()
    try:
        value = float(expect.get("value"))
    except (TypeError, ValueError):
        return False
    kind = str(expect.get("kind", "scalar")).strip().lower()
    if kind == "rows":
        if op == ">=" and value <= 1:
            return True
        if op == ">" and value <= 0:
            return True
        if op == "!=" and value < 0:
            return True
    elif kind == "scalar":
        if op == ">=" and value <= 0:
            return True
        if op == ">" and value < 0:
            return True
    return False


def decide_verdict(evidence: list[dict[str, Any]]) -> str:
    """survived if every executed query matched a non-trivial predicate; rejected if any contradicted it.

    An expectation that is trivially true (e.g. rows >= 1) cannot support a hypothesis, so
    evidence made only of trivial passes yields unknown rather than survived.
    """
    if not evidence:
        return "unknown"
    passed = [e.get("passed") for e in evidence]
    if any(p is False for p in passed):
        return "rejected"
    if all(p is True for p in passed):
        if any(not is_trivial_expect(e.get("expect")) for e in evidence):
            return "survived"
        return "unknown"
    return "unknown"
