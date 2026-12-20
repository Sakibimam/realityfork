"""Tests for scripts/export_replay.py.

Exports the real recorded tournament in eval/results/tournament.json and checks
that the replay files carry the same event shapes the API stream emits, in order,
with relative timestamps bounded by the recorded wall clock. Fails if the exporter
or any event field is removed.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import export_replay  # noqa: E402

RECORDED = ROOT / "eval" / "results" / "tournament.json"
INCIDENTS = ("missing_country_feed", "duplicate_ingestion")

HYPOTHESIS_KEYS = {
    "id",
    "category",
    "statement",
    "queries",
    "verdict",
    "evidence",
    "model",
    "latency_ms",
    "tokens",
}
QUERY_KEYS = {
    "hypothesis_id",
    "round",
    "sql",
    "predicate",
    "expect",
    "rows",
    "passed",
    "error",
    "latency_ms",
}
DONE_KEYS = {
    "id",
    "counts",
    "wall_clock_ms",
    "tokens",
    "cost_usd",
    "rounds",
    "deduped",
    "models",
    "llm_calls",
    "early_stopped",
    "timed_out",
}


def _recorded(incident_id: str) -> dict:
    data = json.loads(RECORDED.read_text())
    return next(i for i in data["incidents"] if i["incident_id"] == incident_id)


def _exported(tmp_path: Path, incident_id: str) -> dict:
    out = export_replay.export_incident(RECORDED, incident_id, tmp_path)
    assert out == tmp_path / f"{incident_id}.json"
    assert out.exists()
    return json.loads(out.read_text())


def test_exports_both_recorded_incidents(tmp_path):
    for incident_id in INCIDENTS:
        replay = _exported(tmp_path, incident_id)
        assert replay["meta"]["name"] == incident_id
        assert replay["meta"]["recorded_at"]
        assert replay["meta"]["wall_clock_s"] > 0
        assert replay["meta"]["anomaly"]["dimension"] == "country"
        assert replay["meta"]["anomaly"]["value"] == "United Kingdom"
        assert replay["meta"]["timeline"]


def test_event_shapes_match_stream_and_are_ordered(tmp_path):
    for incident_id in INCIDENTS:
        incident = _recorded(incident_id)
        replay = _exported(tmp_path, incident_id)
        events = replay["events"]
        wall = float(incident["wall_clock_s"])

        kinds = [e["kind"] for e in events]
        assert set(kinds) <= {"hypothesis", "query", "verdict", "round", "done"}
        assert kinds[0] == "hypothesis"
        assert kinds[-1] == "done"
        assert kinds.count("done") == 1
        assert "query" in kinds and "verdict" in kinds
        if incident["round2_triggered"]:
            assert "round" in kinds

        # Relative timestamps are ordered and stay inside the recorded wall clock.
        times = [e["t"] for e in events]
        assert times == sorted(times)
        assert min(times) >= 0.0
        assert max(times) <= wall + 1e-6
        assert events[-1]["t"] == round(wall, 3)

        announced: set[str] = set()
        queried: set[str] = set()
        for e in events:
            payload = e["payload"]
            if e["kind"] == "hypothesis":
                h = payload["hypothesis"]
                assert set(h.keys()) == HYPOTHESIS_KEYS
                assert h["queries"] == [] and h["evidence"] == []
                announced.add(h["id"])
            elif e["kind"] == "query":
                assert set(payload.keys()) == QUERY_KEYS
                assert payload["hypothesis_id"] in announced
                assert isinstance(payload["sql"], str) and payload["sql"]
                assert isinstance(payload["rows"], list)
                queried.add(payload["hypothesis_id"])
            elif e["kind"] == "verdict":
                h = payload["hypothesis"]
                assert set(h.keys()) == HYPOTHESIS_KEYS
                assert h["id"] in announced
                assert h["verdict"] in {"survived", "rejected", "unknown"}
                if h["id"] in queried:
                    assert h["evidence"], f"{h['id']} verdict carries no evidence"
            elif e["kind"] == "round":
                assert payload["round"] == 2
                assert payload["count"] == len(payload["survivors"])
                assert payload["count"] > 0

        done = events[-1]["payload"]
        assert DONE_KEYS <= set(done.keys())
        assert done["wall_clock_ms"] == int(round(wall * 1000))
        assert done["tokens"]["total"] == incident["total_tokens"]
        assert done["cost_usd"] == incident["cost_usd"]
        assert done["models"] == incident["models"]
        assert done["llm_calls"] == incident["llm_calls"]

        # Every recorded hypothesis is announced exactly once.
        hyp_events = [e["payload"]["hypothesis"]["id"] for e in events if e["kind"] == "hypothesis"]
        recorded_ids = [h["id"] for h in incident["hypotheses"]]
        assert sorted(hyp_events) == sorted(recorded_ids)
        assert len(hyp_events) == len(recorded_ids)

        # Final verdict counts and statements come from the recording, not invented.
        recorded_counts = {"survived": 0, "rejected": 0, "unknown": 0}
        for h in incident["hypotheses"]:
            recorded_counts[h["verdict"]] += 1
        assert done["counts"] == recorded_counts
        final_verdicts: dict[str, str] = {}
        for e in events:
            if e["kind"] == "verdict":
                h = e["payload"]["hypothesis"]
                final_verdicts[h["id"]] = h["verdict"]
        assert final_verdicts == {h["id"]: h["verdict"] for h in incident["hypotheses"]}
        statements = {
            e["payload"]["hypothesis"]["id"]: e["payload"]["hypothesis"]["statement"]
            for e in events
            if e["kind"] == "verdict"
        }
        assert statements == {h["id"]: h["statement"] for h in incident["hypotheses"]}


def test_query_payloads_match_recorded_evidence(tmp_path):
    incident = _recorded("duplicate_ingestion")
    replay = _exported(tmp_path, "duplicate_ingestion")
    recorded_rows = {}
    for h in incident["hypotheses"]:
        for ev in h["evidence"]:
            recorded_rows[(h["id"], ev["sql"], int(ev.get("round") or 1))] = ev
    queries = [e["payload"] for e in replay["events"] if e["kind"] == "query"]
    assert queries
    for q in queries:
        key = (q["hypothesis_id"], q["sql"], q["round"])
        assert key in recorded_rows
        recorded = recorded_rows[key]
        assert q["rows"] == recorded["rows"]
        assert q["passed"] == recorded["passed"]
        assert q["predicate"] == recorded["predicate"]
        assert q["latency_ms"] == recorded["latency_ms"]


def test_cli_writes_requested_incident(tmp_path):
    rc = export_replay.main(
        ["--src", str(RECORDED), "--out", str(tmp_path), "--only", "duplicate_ingestion"]
    )
    assert rc == 0
    assert (tmp_path / "duplicate_ingestion.json").exists()
    assert not (tmp_path / "missing_country_feed.json").exists()
