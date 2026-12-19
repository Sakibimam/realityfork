"""Data lane gate: loader, incident injector, and detector against the injected DB."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import duckdb
import pytest

from realityfork.data import Anomaly, Incident, detect_anomalies, inject_incidents, load_retail

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = ROOT / "data" / "retail.duckdb"
INJECTED_PATH = ROOT / "data" / "injected.duckdb"
INCIDENTS_PATH = ROOT / "data" / "incidents.json"

KINDS = {
    "duplicate_ingestion",
    "currency_unit_change",
    "missing_country_feed",
    "sku_remap",
    "promo_spike",
}


@pytest.fixture(scope="module")
def clean_con():
    con = load_retail(DB_PATH)
    yield con
    con.close()


@pytest.fixture(scope="module")
def injected():
    incidents = inject_incidents(DB_PATH, INJECTED_PATH, seed=42)
    con = duckdb.connect(str(INJECTED_PATH), read_only=True)
    yield con, incidents
    con.close()


@pytest.fixture(scope="module")
def clean_anomalies(clean_con):
    return detect_anomalies(clean_con)


@pytest.fixture(scope="module")
def injected_anomalies(injected):
    con, _ = injected
    return detect_anomalies(con)


def _matching(anomalies, inc):
    return [
        a
        for a in anomalies
        if a.dimension == inc.dimension
        and a.value == inc.value
        and inc.start <= a.date <= inc.end
    ]


def test_loader_schema_and_both_sheets(clean_con):
    cols = [r[0] for r in clean_con.execute("DESCRIBE sales").fetchall()]
    assert cols == [
        "invoice",
        "stock_code",
        "description",
        "quantity",
        "invoice_date",
        "price",
        "customer_id",
        "country",
        "revenue",
    ]
    n, dmin, dmax, countries, skus = clean_con.execute(
        "SELECT COUNT(*), MIN(invoice_date), MAX(invoice_date), "
        "COUNT(DISTINCT country), COUNT(DISTINCT stock_code) FROM sales"
    ).fetchone()
    assert n == 1_044_848
    assert dmin.year == 2009 and dmin.month == 12
    assert dmax.year == 2011 and dmax.month == 12
    assert countries >= 40 and skus >= 5000
    # both workbook sheets are loaded
    assert clean_con.execute(
        "SELECT COUNT(*) FROM sales WHERE invoice_date < TIMESTAMP '2010-12-10'"
    ).fetchone()[0] > 500_000
    assert clean_con.execute(
        "SELECT COUNT(*) FROM sales WHERE invoice_date >= TIMESTAMP '2010-12-10'"
    ).fetchone()[0] > 500_000
    # revenue is quantity * price
    bad = clean_con.execute(
        "SELECT COUNT(*) FROM sales WHERE ABS(revenue - quantity * price) > 1e-6"
    ).fetchone()[0]
    assert bad == 0
    # the cross-sheet overlap (2010-12-01..09) is loaded once, not twice
    overlap = clean_con.execute(
        "SELECT COUNT(*) FROM sales WHERE CAST(invoice_date AS DATE) BETWEEN DATE '2010-12-01' AND DATE '2010-12-09'"
    ).fetchone()[0]
    assert overlap == 22_523


def test_loader_is_idempotent(clean_con):
    again = load_retail(DB_PATH)
    try:
        assert again.execute("SELECT COUNT(*) FROM sales").fetchone()[0] == 1_044_848
    finally:
        again.close()


def test_inject_writes_five_labeled_incidents(injected):
    con, incidents = injected
    assert [i.kind for i in incidents] == [
        "duplicate_ingestion",
        "currency_unit_change",
        "missing_country_feed",
        "sku_remap",
        "promo_spike",
    ]
    assert {i.kind for i in incidents} == KINDS
    for inc in incidents:
        assert isinstance(inc, Incident)
        for field in (
            "id",
            "kind",
            "description",
            "metric",
            "dimension",
            "value",
            "start",
            "end",
            "ground_truth_hypothesis",
        ):
            assert getattr(inc, field), f"{inc.kind} missing {field}"
        assert inc.start <= inc.end

    on_disk = json.loads(INCIDENTS_PATH.read_text())
    assert isinstance(on_disk, list) and len(on_disk) == 5
    assert [d["kind"] for d in on_disk] == [i.kind for i in incidents]
    assert on_disk[0]["id"] == incidents[0].id
    assert on_disk[0]["ground_truth_hypothesis"] == incidents[0].ground_truth_hypothesis

    # the injected DB differs from clean in the ways the labels claim
    dup = incidents[0]
    dup_rows = con.execute(
        "SELECT COUNT(*) FROM sales WHERE CAST(invoice_date AS DATE) = CAST(? AS DATE)",
        [dup.start],
    ).fetchone()[0]
    assert dup_rows == 2 * dup.params["rows_duplicated"]
    missing = incidents[2]
    assert con.execute(
        "SELECT COUNT(*) FROM sales WHERE country = ? AND CAST(invoice_date AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)",
        [missing.value, missing.start, missing.end],
    ).fetchone()[0] == 0
    remap = incidents[3]
    assert con.execute(
        "SELECT COUNT(*) FROM sales WHERE stock_code = ? AND CAST(invoice_date AS DATE) >= CAST(? AS DATE)",
        [remap.value, remap.start],
    ).fetchone()[0] == 0
    assert con.execute(
        "SELECT COUNT(*) FROM sales WHERE stock_code = ? AND CAST(invoice_date AS DATE) >= CAST(? AS DATE)",
        [remap.params["new_sku"], remap.start],
    ).fetchone()[0] > 0


def test_inject_is_deterministic_for_a_seed(tmp_path):
    out_a = tmp_path / "a.duckdb"
    out_b = tmp_path / "b.duckdb"
    out_c = tmp_path / "c.duckdb"
    a = inject_incidents(DB_PATH, out_a, seed=42)
    b = inject_incidents(DB_PATH, out_b, seed=42)
    c = inject_incidents(DB_PATH, out_c, seed=7)
    assert [dataclasses.asdict(i) for i in a] == [dataclasses.asdict(i) for i in b]
    assert (out_a.parent / "incidents.json").exists()
    assert [dataclasses.asdict(i) for i in a] != [dataclasses.asdict(i) for i in c]
    with duckdb.connect(str(out_a), read_only=True) as ca, duckdb.connect(str(out_b), read_only=True) as cb:
        assert ca.execute("SELECT COUNT(*), ROUND(SUM(revenue), 2) FROM sales").fetchone() == cb.execute(
            "SELECT COUNT(*), ROUND(SUM(revenue), 2) FROM sales"
        ).fetchone()


def test_every_injected_incident_is_detected(injected_anomalies, clean_anomalies, injected):
    _, incidents = injected
    assert len(incidents) == 5
    clean_keys = {(a.dimension, a.value, a.date) for a in clean_anomalies}
    for inc in incidents:
        hits = _matching(injected_anomalies, inc)
        assert hits, f"{inc.kind} not detected: no anomaly for {inc.dimension}={inc.value} in {inc.start}..{inc.end}"
        new_hits = [a for a in hits if (a.dimension, a.value, a.date) not in clean_keys]
        assert new_hits, f"{inc.kind} only matched anomalies already present in the clean DB"


def test_detector_threshold_is_load_bearing(injected):
    con, incidents = injected
    strict = detect_anomalies(con, z_threshold=1000.0)
    for inc in incidents:
        assert not _matching(strict, inc), f"{inc.kind} still detected with z_threshold=1000"


def test_anomaly_shape_and_input_validation(clean_con, injected_anomalies):
    assert injected_anomalies
    a = injected_anomalies[0]
    assert isinstance(a, Anomaly)
    assert dataclasses.is_dataclass(a)
    assert set(f.name for f in dataclasses.fields(a)) == {
        "id",
        "metric",
        "dimension",
        "value",
        "date",
        "observed",
        "expected",
        "z",
    }
    assert a.metric == "revenue"
    assert len(a.date) == 10 and a.date[4] == "-" and a.date[7] == "-"
    assert abs(a.z) >= 3.0
    assert a.id == f"{a.dimension}:{a.value}:{a.date}:{a.metric}"
    with pytest.raises(ValueError):
        detect_anomalies(clean_con, metric="revenue; DROP TABLE sales")
    with pytest.raises(ValueError):
        detect_anomalies(clean_con, dims=["country; DROP TABLE sales"])
