import csv
import json
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from realityfork.api import app as api
from realityfork.data import uploads

ROOT = Path(__file__).resolve().parent.parent.parent

MAPPING = {
    "date": "Invoice Date",
    "quantity": "Units",
    "price": "Unit Price",
    "dimensions": {"country": "Market", "stock_code": "SKU"},
}

SALES_SCHEMA = [
    ("invoice", "VARCHAR"),
    ("stock_code", "VARCHAR"),
    ("description", "VARCHAR"),
    ("quantity", "INTEGER"),
    ("invoice_date", "TIMESTAMP"),
    ("price", "DOUBLE"),
    ("customer_id", "BIGINT"),
    ("country", "VARCHAR"),
    ("revenue", "DOUBLE"),
]


@pytest.fixture
def upload_dir(tmp_path, monkeypatch):
    d = tmp_path / "uploads"
    monkeypatch.setattr(uploads, "UPLOAD_DIR", d)
    api._dataset_caches.clear()
    yield d
    api._dataset_caches.clear()
    if d.exists():
        for p in d.iterdir():
            p.unlink()


@pytest.fixture
def client(upload_dir):
    with TestClient(api.app) as c:
        yield c


def retail_csv(tmp_path: Path) -> Path:
    """Write a real 2000-row slice of the Online Retail II data to a CSV with custom headers."""
    db = ROOT / "data" / "retail.duckdb"
    if not db.exists():
        db = ROOT / "data" / "injected.duckdb"
    assert db.exists(), f"no source database at {db}"
    con = duckdb.connect(str(db), read_only=True)
    try:
        rows = con.execute(
            "SELECT invoice_date, country, stock_code, quantity, price "
            "FROM sales USING SAMPLE 2000 (reservoir, 42)"
        ).fetchall()
    finally:
        con.close()
    assert len(rows) == 2000
    path = tmp_path / "retail_sample.csv"
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Invoice Date", "Market", "SKU", "Units", "Unit Price"])
        for invoice_date, country, stock_code, quantity, price in rows:
            w.writerow([invoice_date.isoformat(sep=" "), country, stock_code, quantity, price])
    return path


def upload(client: TestClient, csv_path: Path, mapping: dict, filename: str = "retail.csv"):
    with open(csv_path, "rb") as fh:
        return client.post(
            "/api/datasets",
            files={"file": (filename, fh, "text/csv")},
            data={"mapping": json.dumps(mapping)},
        )


def test_upload_loads_dataset_with_tournament_schema(client, upload_dir, tmp_path):
    csv_path = retail_csv(tmp_path)
    r = upload(client, csv_path, MAPPING)
    assert r.status_code == 200, r.text
    body = r.json()
    dataset_id = body["dataset_id"]
    assert dataset_id
    assert body["rows"] == 2000
    assert body["dimensions"] == ["country", "stock_code"]
    assert len(body["date_range"]) == 2
    assert body["date_range"][0] <= body["date_range"][1]
    assert body["date_range"][0].startswith("2009-12-01")

    db_path = upload_dir / f"{dataset_id}.duckdb"
    assert db_path.exists()
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        schema = [(row[0], row[1]) for row in con.execute("DESCRIBE sales").fetchall()]
        assert schema == SALES_SCHEMA
        rows, dmin, dmax, derived_ok = con.execute(
            "SELECT COUNT(*), MIN(invoice_date), MAX(invoice_date), "
            "SUM(CASE WHEN ABS(revenue - quantity * price) < 1e-6 THEN 1 ELSE 0 END) "
            "FROM sales WHERE quantity IS NOT NULL AND price IS NOT NULL"
        ).fetchone()
        assert rows == 2000
        assert dmin.isoformat()[:10] == body["date_range"][0]
        assert dmax.isoformat()[:10] == body["date_range"][1]
        assert derived_ok == rows
    finally:
        con.close()

    r2 = client.get("/api/anomalies", params={"dataset_id": dataset_id})
    assert r2.status_code == 200, r2.text
    anomalies = r2.json()
    assert isinstance(anomalies, list)
    for a in anomalies:
        assert set(a) >= {"id", "metric", "dimension", "value", "date", "observed", "expected", "z"}


@pytest.mark.parametrize(
    "csv_text",
    [
        "Invoice Date,Market,Units,Unit Price\n2020-01-01,DE,2,10.0\n2020-01-02,DE,3\n",
        'Invoice Date,Market,Units,Unit Price\n2020-01-01,DE,2,10.0\n2020-01-02,DE,"3,10.0\n',
    ],
)
def test_malformed_csv_returns_400(client, tmp_path, csv_text):
    bad = tmp_path / "malformed.csv"
    bad.write_text(csv_text, encoding="utf-8")
    r = upload(client, bad, MAPPING, filename="malformed.csv")
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert detail and ("CSV" in detail or "malformed" in detail.lower())


def test_invalid_mapping_returns_400(client, tmp_path):
    csv_path = retail_csv(tmp_path)
    bad_mapping = {
        "date": "No Such Column",
        "revenue": "Units",
        "dimensions": {"country": "Market"},
    }
    r = upload(client, csv_path, bad_mapping)
    assert r.status_code == 400
    assert "No Such Column" in r.json()["detail"]


def test_unknown_dataset_id_returns_404(client):
    assert client.get("/api/anomalies", params={"dataset_id": "doesnotexist"}).status_code == 404
    r = client.post(
        "/api/tournaments", json={"anomaly_id": "x", "n": 2, "dataset_id": "doesnotexist"}
    )
    assert r.status_code == 404


def test_tournament_with_dataset_id_uses_dataset_anomalies(client, upload_dir, tmp_path, monkeypatch):
    csv_path = retail_csv(tmp_path)
    r = upload(client, csv_path, MAPPING)
    assert r.status_code == 200, r.text
    dataset_id = r.json()["dataset_id"]

    async def noop_run(t, anomaly):
        await t.finish("done", result={"hypotheses": [], "anomaly": anomaly})

    monkeypatch.setattr(api, "_run_tournament", noop_run)

    # An anomaly known only to the default dataset must not resolve on the uploaded dataset.
    saved_anomalies = api._anomaly_cache.anomalies
    saved_by_id = api._anomaly_cache.by_id
    api._anomaly_cache.anomalies = [
        {"id": "default-only-anomaly", "metric": "revenue", "dimension": "country", "value": "DE", "z": -4.2}
    ]
    api._anomaly_cache.by_id = {"default-only-anomaly": {"id": "default-only-anomaly"}}
    try:
        resp = client.post(
            "/api/tournaments",
            json={"anomaly_id": "default-only-anomaly", "n": 2, "dataset_id": dataset_id},
        )
        assert resp.status_code == 404
        # And the default dataset still resolves its own anomaly through the unchanged path.
        resp_default = client.post(
            "/api/tournaments", json={"anomaly_id": "default-only-anomaly", "n": 2}
        )
        assert resp_default.status_code == 200
    finally:
        api._anomaly_cache.anomalies = saved_anomalies
        api._anomaly_cache.by_id = saved_by_id
