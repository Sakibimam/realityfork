import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from realityfork.api import app as api


@pytest.fixture
def seeded_cache():
    api._anomaly_cache.anomalies = [
        {"id": "rev-country-DE-2010-12-01", "metric": "revenue", "dimension": "country", "value": "DE", "z": -4.2}
    ]
    api._anomaly_cache.by_id = {"rev-country-DE-2010-12-01": {"id": "rev-country-DE-2010-12-01"}}
    yield
    api._anomaly_cache.anomalies = None
    api._anomaly_cache.by_id = {}


@pytest.fixture
def client():
    with TestClient(api.app) as c:
        yield c


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True


def test_unknown_tournament_404(client):
    assert client.get("/api/tournaments/nope").status_code == 404
    assert client.get("/api/tournaments/nope/stream").status_code == 404


def test_create_tournament_unknown_anomaly_404(client, seeded_cache):
    r = client.post("/api/tournaments", json={"anomaly_id": "missing", "n": 5})
    assert r.status_code == 404


def test_tournament_runs_streams_and_returns_result(client, seeded_cache, monkeypatch):
    events_seen = []

    async def fake_run(t, anomaly):
        await t.push("hypothesis", {"id": "h1", "statement": "dup ingestion"})
        await t.push("verdict", {"id": "h1", "verdict": "survived"})
        await t.finish("done", result={"hypotheses": [{"id": "h1", "verdict": "survived"}], "anomaly": anomaly})

    monkeypatch.setattr(api, "_run_tournament", fake_run)
    r = client.post("/api/tournaments", json={"anomaly_id": "rev-country-DE-2010-12-01", "n": 5})
    assert r.status_code == 200
    tid = r.json()["id"]

    with client.stream("GET", f"/api/tournaments/{tid}/stream") as s:
        assert s.status_code == 200
        assert s.headers["content-type"].startswith("text/event-stream")
        for line in s.iter_lines():
            if line.startswith("event: "):
                events_seen.append(line.split(": ", 1)[1])
            if line.startswith("data: "):
                json.loads(line.split(": ", 1)[1])

    assert events_seen == ["hypothesis", "verdict", "done"]

    body = client.get(f"/api/tournaments/{tid}").json()
    assert body["status"] == "done"
    assert body["result"]["hypotheses"][0]["verdict"] == "survived"
    assert body["result"]["anomaly"]["id"] == "rev-country-DE-2010-12-01"


def test_tournament_error_is_reported(client, seeded_cache, monkeypatch):
    async def failing_run(t, anomaly):
        raise RuntimeError("boom")

    monkeypatch.setattr(api, "_run_tournament", failing_run)
    tid = client.post("/api/tournaments", json={"anomaly_id": "rev-country-DE-2010-12-01"}).json()["id"]
    with client.stream("GET", f"/api/tournaments/{tid}/stream") as s:
        text = "".join(s.iter_text())
    assert "event: error" in text
    body = client.get(f"/api/tournaments/{tid}").json()
    assert body["status"] == "error" and "boom" in body["error"]
