"""Tests for GET /api/tournaments/{id}/report.md.

The tournaments under test are built from the recorded run in
eval/results/tournament.json (real evidence, real verdicts, real usage), so the
report is exercised end to end without fabricating data. Each test fails if the
report endpoint or its renderer is removed.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from realityfork.api import app as api  # noqa: E402
from scripts.export_replay import build_events  # noqa: E402

RECORDED = ROOT / "eval" / "results" / "tournament.json"


def _recorded_incident(incident_id: str) -> dict:
    import json

    data = json.loads(RECORDED.read_text())
    return next(i for i in data["incidents"] if i["incident_id"] == incident_id)


def _seed_tournament(client: TestClient, incident_id: str) -> str:
    """Register a finished tournament whose events are the recorded run's events."""
    incident = _recorded_incident(incident_id)
    events = build_events(incident)
    t = api._Tournament(f"report-{incident_id}", incident_id, int(incident.get("n_requested") or 40))
    for ev in events:
        t.events.append((ev["kind"], ev["payload"]))
    done = events[-1]["payload"]
    t.result = {
        "anomaly": {
            "id": incident_id,
            "metric": "revenue",
            "dimension": "country",
            "value": "United Kingdom",
            "date": "2011-07-07",
        },
        **{k: done[k] for k in ("counts", "tokens", "cost_usd", "wall_clock_ms", "rounds", "models", "llm_calls")},
    }
    t.status = "done"
    t.finished_at = t.started_at + float(incident["wall_clock_s"])
    tid = t.id
    api._tournaments[tid] = t
    return tid


@pytest.fixture
def client():
    with TestClient(api.app) as c:
        yield c


def test_report_unknown_tournament_404(client):
    assert client.get("/api/tournaments/nope/report.md").status_code == 404


def test_report_renders_recorded_tournament(client):
    incident = _recorded_incident("missing_country_feed")
    tid = _seed_tournament(client, "missing_country_feed")

    r = client.get(f"/api/tournaments/{tid}/report.md")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    md = r.text

    assert md.startswith("# RealityFork incident report")
    assert "Anomaly: revenue anomaly in country = United Kingdom" in md

    survivors = sum(1 for h in incident["hypotheses"] if h["verdict"] == "survived")
    rejected = sum(1 for h in incident["hypotheses"] if h["verdict"] == "rejected")
    assert f"## Survivors ({survivors})" in md
    assert f"## Rejected ({rejected})" in md
    assert "Strongest rejections" in md
    assert "## Unknown (0)" in md

    # A survivor's SQL and first evidence rows must appear.
    first_survivor = next(h for h in incident["hypotheses"] if h["verdict"] == "survived")
    assert first_survivor["statement"] in md
    assert first_survivor["evidence"][0]["sql"] in md
    first_cell = next(iter(first_survivor["evidence"][0]["rows"][0].values()))
    assert f"| {first_cell} |" in md

    # Usage lines from the recorded run.
    assert f"Model calls: {incident['llm_calls']}" in md
    assert f"- Tokens: {incident['total_tokens']:,}" in md
    assert f"({incident['prompt_tokens']:,} prompt + {incident['completion_tokens']:,} completion)" in md
    assert f"Cost: ${incident['cost_usd']:.4f}" in md
    assert f"- Wall clock: {incident['wall_clock_s']:.1f} s" in md

    # Model usage table from the recorded per-model call counts.
    assert "## Model usage" in md
    for model, calls in incident["models"].items():
        assert f"| {model} | {calls} |" in md


def test_report_renders_abstained_tournament(client):
    incident = _recorded_incident("abstain_absent_country")
    assert incident["abstained"] is True
    tid = _seed_tournament(client, "abstain_absent_country")

    r = client.get(f"/api/tournaments/{tid}/report.md")
    assert r.status_code == 200
    assert "## Abstained" in r.text
    assert incident["abstain_reason"] in r.text
    assert "Survivors" not in r.text
