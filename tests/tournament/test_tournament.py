"""Unit tests for the tournament lane (no network)."""
from __future__ import annotations

import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from realityfork.tournament.compile import normalize_queries  # noqa: E402
from realityfork.tournament.execute import QueryError, UnsafeSQL, execute_query, validate_sql  # noqa: E402
from realityfork.tournament.generate import dedupe_hypotheses, similarity  # noqa: E402
from realityfork.tournament.llm import parse_json  # noqa: E402
from realityfork.tournament.verdict import decide_verdict, evaluate_expect  # noqa: E402
from tests.tournament.fixture import build_fixture  # noqa: E402


@pytest.fixture(scope="module")
def fx(tmp_path_factory):
    p = tmp_path_factory.mktemp("db") / "retail.duckdb"
    con, anomaly, truth = build_fixture(str(p))
    yield con, anomaly, truth, str(p)
    con.close()


def test_fixture_incident_is_detectable(fx):
    con, anomaly, truth, _ = fx
    assert anomaly.z > 4
    assert anomaly.observed > anomaly.expected * 1.6
    dup = con.execute(
        "SELECT COUNT(*) FROM (SELECT invoice, invoice_date, stock_code, quantity, price, COUNT(*) c "
        "FROM sales GROUP BY ALL HAVING COUNT(*) > 1)"
    ).fetchone()[0]
    assert dup > 0


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM sales",
        "WITH t AS (SELECT country, SUM(revenue) r FROM sales GROUP BY 1) SELECT * FROM t ORDER BY r DESC",
        "SELECT * FROM sales WHERE invoice_date::DATE = DATE '2024-02-14'",
        "SELECT country, COUNT(*) c FROM sales GROUP BY country HAVING COUNT(*) > 5",
    ],
)
def test_validate_allows_select(sql):
    assert validate_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE sales",
        "DELETE FROM sales",
        "UPDATE sales SET revenue = 0",
        "INSERT INTO sales VALUES ('x','y','z',1,NOW(),1,'c','UK',1)",
        "SELECT * FROM sales; DROP TABLE sales",
        "SELECT * FROM other_table",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM main.sales",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM read_csv_auto('/etc/passwd')",
        "ATTACH '/tmp/x.db' AS x",
        "PRAGMA database_list",
        "COPY sales TO '/tmp/out.csv'",
        "CREATE TABLE x AS SELECT * FROM sales",
        "SELECT * FROM '/etc/passwd'",
        "SELECT getenv('NEXUS_KEY')",
        "",
        "SELECT 1; SELECT 2",
    ],
)
def test_validate_rejects_unsafe(sql):
    with pytest.raises(UnsafeSQL):
        validate_sql(sql)


def test_execute_row_cap_and_readonly(tmp_path):
    import duckdb

    path = str(tmp_path / "exec.duckdb")
    con, _, _ = build_fixture(path)
    con.close()
    ro = duckdb.connect(path, read_only=True)
    rows = execute_query(ro, "SELECT * FROM sales", row_cap=5)
    assert len(rows) == 5
    assert set(rows[0]) >= {"invoice", "revenue", "country"}
    with pytest.raises(QueryError):
        execute_query(ro, "SELECT * FROM sales WHERE revenue > 'abc'")
    ro.close()


def test_execute_timeout(tmp_path):
    import duckdb

    path = str(tmp_path / "timeout.duckdb")
    con, _, _ = build_fixture(path)
    con.close()
    ro = duckdb.connect(path, read_only=True)
    with pytest.raises(QueryError, match="timed out"):
        execute_query(ro, "SELECT COUNT(*) FROM sales a, sales b, sales c, sales d, sales e", timeout_s=0.3)
    # connection still usable after interrupt
    assert execute_query(ro, "SELECT 1 AS x")[0]["x"] == 1
    ro.close()


def test_evaluate_expect_deterministic():
    assert evaluate_expect({"kind": "scalar", "op": ">=", "value": 100}, [{"n": 120}]) is True
    assert evaluate_expect({"kind": "scalar", "op": ">=", "value": 100}, [{"n": 80}]) is False
    assert evaluate_expect({"kind": "scalar", "op": ">=", "value": 100}, []) is False
    assert evaluate_expect({"kind": "rows", "op": ">", "value": 0}, [{"a": 1}]) is True
    assert evaluate_expect({"kind": "rows", "op": "==", "value": 0}, [{"a": 1}]) is False
    assert evaluate_expect({"kind": "scalar", "op": ">=", "value": 1}, [{"n": None}]) is False
    assert evaluate_expect({"kind": "scalar", "op": "??", "value": 1}, [{"n": 1}]) is None
    assert evaluate_expect(None, [{"n": 1}]) is None


def test_decide_verdict():
    assert decide_verdict([]) == "unknown"
    assert decide_verdict([{"passed": True}]) == "survived"
    assert decide_verdict([{"passed": True}, {"passed": True}]) == "survived"
    assert decide_verdict([{"passed": True}, {"passed": False}]) == "rejected"
    assert decide_verdict([{"passed": None}]) == "unknown"
    assert decide_verdict([{"passed": True}, {"passed": None}]) == "unknown"


def test_dedupe_near_identical():
    items = [
        {"category": "data quality", "statement": "Duplicate ingestion of invoices on 2024-02-14 doubled UK revenue."},
        {"category": "data quality", "statement": "Duplicate ingestion of invoices on 2024-02-14 doubled United Kingdom revenue."},
        {"category": "seasonality", "statement": "Valentine's Day demand spike lifted UK revenue on 2024-02-14."},
    ]
    kept, dropped = dedupe_hypotheses(items, threshold=0.6)
    assert dropped == 1
    assert len(kept) == 2
    assert similarity(kept[0]["statement"], kept[1]["statement"]) < 0.6


def test_parse_json_robust():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Sure! {"hypotheses": [{"statement": "x"}]} done') == {"hypotheses": [{"statement": "x"}]}
    with pytest.raises(ValueError):
        parse_json("no json here")


def test_normalize_queries():
    qs = normalize_queries(
        {
            "queries": [
                {"sql": "SELECT 1 AS x;", "predicate": "p", "expect": {"kind": "scalar", "op": ">=", "value": "1"}},
                {"sql": "SELECT 1 AS x", "predicate": "dup", "expect": {"kind": "scalar", "op": ">=", "value": 1}},
                {"sql": "SELECT 2", "predicate": "bad expect", "expect": {"kind": "scalar", "op": "nope", "value": 1}},
            ]
        }
    )
    assert len(qs) == 1
    assert qs[0]["sql"] == "SELECT 1 AS x"
    assert qs[0]["expect"]["value"] == 1.0
