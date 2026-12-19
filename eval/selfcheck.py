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
    assert kind_signal_match(inc, "The 2010-12-09 batch was ingested twice, producing duplicate rows that doubled revenue")
    assert not kind_signal_match(inc, "Duplicate rows in the pipeline generally")
    assert is_true_cause(inc, "An ETL retry re-inserted the same invoice batch twice on 2010-12-09")
    assert not is_true_cause(
        inc, "Line-level duplication within United Kingdom invoices on 2010-12-09 inflated revenue"
    )
    assert not is_true_cause(
        inc, "Negative-quantity return lines dated 2010-12-09 were duplicated as positive quantities"
    )
    from .common import tokenize
    assert tokenize("2011-09-20") == {"2011-09-20"}, tokenize("2011-09-20")
    inc_sku = {"kind": "sku_remap", "value": "85123A", "start": "2011-06-13", "end": "2011-12-09",
               "ground_truth_hypothesis": "SKU remap split 85123A to 85123B",
               "params": {"old_sku": "85123A", "new_sku": "85123B"}}
    assert is_true_cause(inc_sku, "Product 85123A was remapped to stock code 85123B from 2011-06-13")
    assert not is_true_cause(inc_sku, "A promotion tripled demand for CHRISTMAS products")
    assert not is_true_cause(
        inc_sku,
        "Customer/geography reassignment: stock_code 85123A sales on 2011-06-15 were reassigned to a country outside scope",
    )
    assert not is_true_cause(
        inc_sku,
        "Date-grain change: stock_code 85123A sales on 2011-06-15 were reassigned to an adjacent day",
    )
    inc_feed = {"kind": "missing_country_feed", "value": "United Kingdom", "start": "2011-07-04",
                "end": "2011-07-07", "params": {"country": "United Kingdom"},
                "ground_truth_hypothesis": "United Kingdom feed missing"}
    assert is_true_cause(inc_feed, "United Kingdom rows are missing on 2011-07-05 because the feed did not load")
    assert is_true_cause(inc_feed, "The UK partition for 2011-07-07 was never delivered by the source feed")
    assert not is_true_cause(inc_feed, "United Kingdom prices were multiplied by 1.4 on 2011-07-05")
    assert not is_true_cause(
        inc_feed,
        "The country/customer join failed for UK customers on 2011-07-07, leaving rows with NULL country, so the UK bucket is zero",
    )
    inc_cur = {"kind": "currency_unit_change", "value": "United Kingdom", "start": "2011-09-12",
               "end": "2011-09-23", "params": {"country": "United Kingdom", "price_factor": 1.4},
               "ground_truth_hypothesis": "A currency/unit conversion error on United Kingdom orders multiplied unit prices by 1.4"}
    assert is_true_cause(inc_cur, "United Kingdom prices were recorded in pence without conversion on 2011-09-20")
    assert not is_true_cause(
        inc_cur,
        "Day-of-week seasonality: United Kingdom revenue is higher on Tuesdays, including 2011-09-20",
    )
    assert not is_true_cause(inc_cur, "A UK price increase effective 2011-09-20 raised revenue per unit")
    assert not is_true_cause(
        inc_cur,
        "A UTC-to-local timezone conversion shifted UK invoice timestamps into the 2011-09-20 partition",
    )
    assert not is_true_cause(
        inc_cur,
        "A many-to-many join to a currency dimension during the 2011-09-20 load multiplied UK revenue",
    )
    inc_promo = {"kind": "promo_spike", "value": "22086", "start": "2011-10-17", "end": "2011-10-23",
                 "params": {}, "ground_truth_hypothesis": "A genuine promotion on the CHRISTMAS product group tripled unit sales"}
    assert is_true_cause(inc_promo, "A promotional campaign for stock_code 22086 on 2011-10-17 tripled units sold")
    assert not is_true_cause(
        inc_promo,
        "A bulk B2B order for stock_code 22086 on 2011-10-17 was booked at retail price instead of discounted wholesale price",
    )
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
