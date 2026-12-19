"""Runnable self-check for eval logic (no network): scoring, SQL guard, verdict.

Run: python -m eval.selfcheck
"""
from __future__ import annotations

import duckdb

from .baseline_sequential import check_sql, evaluate_hypothesis, run_sql
from .common import is_true_cause, kind_signal_match, score_hypotheses


def main() -> None:
    inc = {
        "id": "inc_dup",
        "kind": "duplicate_ingestion",
        "start": "2010-12-09",
        "end": "2010-12-09",
        "ground_truth_hypothesis": "Duplicate ingestion of invoices on 2010-12-09",
    }
    good = {"statement": "Invoices were ingested twice on 2010-12-09 causing duplicate rows", "verdict": "survived"}
    bad = {"statement": "A currency change in Germany lowered unit prices", "verdict": "rejected"}
    unk = {"statement": "Seasonality shifted weekday demand", "verdict": "unknown"}
    assert is_true_cause(inc, good["statement"])
    assert not is_true_cause(inc, bad["statement"])
    assert kind_signal_match(inc, "Duplicate rows on 2010-12-09 doubled revenue")
    assert not kind_signal_match(inc, "Duplicate rows in the pipeline generally")
    inc_sku = {"kind": "sku_remap", "value": "85123A", "start": "2011-06-13", "end": "2011-12-09",
               "ground_truth_hypothesis": "SKU remap split 85123A to 85123B",
               "params": {"old_sku": "85123A", "new_sku": "85123B"}}
    assert is_true_cause(inc_sku, "Product 85123A was remapped to stock code 85123B from 2011-06-13")
    assert not is_true_cause(inc_sku, "A promotion tripled demand for CHRISTMAS products")
    inc_feed = {"kind": "missing_country_feed", "value": "United Kingdom", "start": "2011-07-04",
                "end": "2011-07-07", "params": {"country": "United Kingdom"},
                "ground_truth_hypothesis": "United Kingdom feed missing"}
    assert is_true_cause(inc_feed, "United Kingdom rows are missing on 2011-07-05 because the feed did not load")
    assert not is_true_cause(inc_feed, "United Kingdom prices were multiplied by 1.4 on 2011-07-05")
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
