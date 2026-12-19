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

    from realityfork.tournament.verdict import decide_verdict, is_trivial_expect
    assert is_trivial_expect({"kind": "rows", "op": ">=", "value": 1})
    assert is_trivial_expect({"kind": "scalar", "op": ">=", "value": 0})
    assert not is_trivial_expect({"kind": "scalar", "op": ">=", "value": 1.5})
    assert not is_trivial_expect({"kind": "rows", "op": ">=", "value": 2})
    # A trivial pass alone cannot support a hypothesis.
    assert decide_verdict([{"passed": True, "expect": {"kind": "rows", "op": ">=", "value": 1}}]) == "unknown"
    assert decide_verdict([
        {"passed": True, "expect": {"kind": "rows", "op": ">=", "value": 1}},
        {"passed": True, "expect": {"kind": "scalar", "op": ">=", "value": 1.5}},
    ]) == "survived"
    assert decide_verdict([
        {"passed": True, "expect": {"kind": "scalar", "op": ">=", "value": 1.5}},
        {"passed": False, "expect": {"kind": "scalar", "op": ">=", "value": 1.5}},
    ]) == "rejected"

    from realityfork.tournament.run import data_preflight
    con2 = duckdb.connect()
    con2.execute(
        "CREATE TABLE sales(invoice VARCHAR, stock_code VARCHAR, description VARCHAR, quantity BIGINT, "
        "invoice_date TIMESTAMP, price DOUBLE, customer_id DOUBLE, country VARCHAR, revenue DOUBLE)"
    )
    con2.execute("INSERT INTO sales VALUES ('1','A','x',1,TIMESTAMP '2011-05-10','1',1,'United Kingdom',1)")
    assert data_preflight(con2, {"dimension": "country", "value": "United Kingdom", "start": "2011-05-10", "end": "2011-05-10"}) is None
    assert "zero rows" in data_preflight(con2, {"dimension": "country", "value": "Germany", "start": "2011-05-10", "end": "2011-05-10"})
    assert "stale" in data_preflight(con2, {"dimension": "country", "value": "United Kingdom", "start": "2011-05-18", "end": "2011-05-18"})

    from eval.frozen_race import summarize_arm
    inc_c = {"expected_outcome": "cause", "kind": "duplicate_ingestion", "start": "2010-12-09", "end": "2010-12-09",
             "ground_truth_hypothesis": "Duplicate ingestion on 2010-12-09"}
    rec_true = {"statement": "Invoices were ingested twice on 2010-12-09 producing duplicate rows", "verdict": "survived",
                "evidence": [{"passed": True}], "time_to_verdict_s": 2.0, "compile_s": 1.0, "sql_s": 0.1}
    rec_decoy = {"statement": "A promo on 2010-12-09 raised sales", "verdict": "survived",
                 "evidence": [{"passed": True}], "time_to_verdict_s": 1.0, "compile_s": 0.5, "sql_s": 0.1}
    arm = {"arm": "c1", "concurrency": 1, "abstained": False, "abstain_reason": None, "incomplete": False,
           "incomplete_reason": None, "cap_exceeded": False, "processed": 2, "total_candidates": 2,
           "records": [rec_true, rec_decoy], "usage": {"prompt": 10, "completion": 5, "total": 15, "cost_usd": 0.001},
           "wall_clock_s": 2.1, "llm_calls": 2}
    sm = summarize_arm(inc_c, arm)
    assert sm["false_survivors"] == 1 and sm["false_clearances"] == 0 and sm["recall"] == 1
    assert sm["time_to_first_sql_supported_correct_conclusion_s"] == 2.0
    inc_a = {"expected_outcome": "abstain", "kind": "unknown_stale_snapshot"}
    arm_a = {"arm": "c1", "concurrency": 1, "abstained": True, "abstain_reason": "stale", "incomplete": False,
             "incomplete_reason": None, "cap_exceeded": False, "processed": 0, "total_candidates": 0,
             "records": [], "usage": {"prompt": 0, "completion": 0, "total": 0, "cost_usd": 0.0},
             "wall_clock_s": 0.0, "llm_calls": 0}
    sm_a = summarize_arm(inc_a, arm_a)
    assert sm_a["abstain_correct"] is True and sm_a["miss"] is False and sm_a["time_to_first_sql_supported_correct_conclusion_s"] == 0.0

    # Work cap: an arm that reaches the token or dollar cap stops and reports incomplete.
    import asyncio
    from eval import frozen_race as fr
    from realityfork.tournament.llm import Usage
    assert fr._cap_reached(Usage(total=100, cost_usd=0.0), 100, 1.0)
    assert fr._cap_reached(Usage(total=1, cost_usd=0.2), 1000, 0.2)
    assert not fr._cap_reached(Usage(total=99, cost_usd=0.19), 100, 0.2)
    con3 = duckdb_connect()
    con3.execute(
        "CREATE TABLE sales(invoice VARCHAR, stock_code VARCHAR, description VARCHAR, quantity BIGINT, "
        "invoice_date TIMESTAMP, price DOUBLE, customer_id DOUBLE, country VARCHAR, revenue DOUBLE)"
    )
    con3.execute("INSERT INTO sales VALUES ('1','A','x',1,TIMESTAMP '2011-03-25','1',1,'United Kingdom',1)")
    inc_cap = {"id": "x", "expected_outcome": "cause", "kind": "duplicate_ingestion",
               "ground_truth_hypothesis": "Duplicate ingestion on 2011-03-25"}
    anomaly_cap = {"id": "x", "metric": "revenue", "dimension": "country", "value": "United Kingdom",
                   "date": "2011-03-25", "start": "2011-03-25", "end": "2011-03-25", "observed": 2.0, "expected": 1.0, "z": 3.0}
    cands = [{"id": f"c{i:02d}", "category": "data quality", "statement": f"duplicate row hypothesis {i}"} for i in range(1, 6)]
    orig_compile = fr.compile_hypothesis

    async def stub_compile(client, hypothesis, anomaly, schema, sem, terse=False):
        return [], Usage(prompt=40, completion=10, total=50, cost_usd=0.05)

    fr.compile_hypothesis = stub_compile
    try:
        cap_arm = asyncio.run(fr.run_arm(con3, inc_cap, anomaly_cap, cands, 1, token_cap=120, dollar_cap=10.0))
    finally:
        fr.compile_hypothesis = orig_compile
    assert cap_arm["incomplete"] is True and cap_arm["incomplete_reason"] == "work_cap", cap_arm
    assert cap_arm["processed"] < len(cands) and cap_arm["cap_exceeded"] is True
    print("eval selfcheck OK")


def duckdb_connect():
    import duckdb
    return duckdb.connect()


if __name__ == "__main__":
    main()
