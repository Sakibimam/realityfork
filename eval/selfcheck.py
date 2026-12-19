"""Runnable self-check for eval logic (no network): scoring, SQL guard, verdict.

Run: python -m eval.selfcheck
"""
from __future__ import annotations

import duckdb

from .baseline_sequential import check_sql, evaluate_hypothesis, run_sql
from .common import is_true_cause, score_hypotheses


def main() -> None:
    inc = {
        "id": "inc_dup",
        "kind": "duplicate_ingestion",
        "ground_truth_hypothesis": "Duplicate ingestion of invoices on 2010-12-09",
    }
    good = {"statement": "Invoices were ingested twice on 2010-12-09 causing duplicate rows", "verdict": "survived"}
    bad = {"statement": "A currency change in Germany lowered unit prices", "verdict": "rejected"}
    unk = {"statement": "Seasonality shifted weekday demand", "verdict": "unknown"}
    assert is_true_cause(inc, good["statement"])
    assert not is_true_cause(inc, bad["statement"])
    s = score_hypotheses(inc, [good, bad, unk])
    assert s["true_cause_survived"] is True
    assert s["decoys_rejected_pct"] == 50.0
    assert s["unknown_pct"] == 33.3
    s2 = score_hypotheses(inc, [{**good, "verdict": "rejected"}, bad, unk])
    assert s2["true_cause_survived"] is False

    assert check_sql("SELECT count(*) FROM sales") is None
    assert check_sql("DELETE FROM sales") is not None
    assert check_sql("SELECT * FROM other_table") is not None
    assert check_sql("SELECT 1; DROP TABLE sales") is not None
    assert check_sql("WITH x AS (SELECT 1) SELECT * FROM sales") is None

    con = duckdb.connect()
    con.execute("CREATE TABLE sales(revenue DOUBLE)")
    con.execute("INSERT INTO sales VALUES (10), (20), (20)")
    ev = evaluate_hypothesis(con, {"sql": "SELECT count(*) FROM sales WHERE revenue = 20", "expect": {"op": "==", "value": 2}})
    assert ev["verdict"] == "survived", ev
    ev = evaluate_hypothesis(con, {"sql": "SELECT count(*) FROM sales WHERE revenue = 20", "expect": {"op": "==", "value": 1}})
    assert ev["verdict"] == "rejected", ev
    ev = evaluate_hypothesis(con, {"sql": "SELECT count(*) FROM nope", "expect": {"op": "==", "value": 1}})
    assert ev["verdict"] == "unknown", ev
    r = run_sql(con, "SELECT revenue FROM sales")
    assert r["error"] is None and len(r["rows"]) == 3
    print("eval selfcheck OK")


if __name__ == "__main__":
    main()
