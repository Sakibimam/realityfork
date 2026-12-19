"""Live gate: run the tournament on one injected incident through real Fireworks calls.

Usage: .venv/bin/python tests/tournament/gate.py
Writes tests/tournament/evidence/gate_run.json and exits non-zero unless the true
cause survives and most decoys are rejected.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from realityfork.tournament import run_tournament  # noqa: E402
from tests.tournament.fixture import build_fixture  # noqa: E402

EVIDENCE = Path(__file__).resolve().parent / "evidence" / "gate_run.json"
TRUE_MARKERS = ("duplicat", "twice", "double-loaded", "loaded twice", "double load")


def is_true_cause(statement: str) -> bool:
    s = statement.lower()
    return any(m in s for m in TRUE_MARKERS) and ("invoice" in s or "day" in s or "row" in s or "load" in s)


async def main() -> int:
    db_path = os.path.join(tempfile.mkdtemp(prefix="rf-gate-"), "retail.duckdb")
    con, anomaly, truth = build_fixture(db_path)
    events: list[tuple[str, dict]] = []

    def on_event(kind: str, payload: dict) -> None:
        events.append((kind, payload))

    t0 = time.perf_counter()
    result = await run_tournament(con, anomaly, n=40, on_event=on_event)
    wall = time.perf_counter() - t0

    survivors = [h for h in result.hypotheses if h.verdict == "survived"]
    rejected = [h for h in result.hypotheses if h.verdict == "rejected"]
    unknown = [h for h in result.hypotheses if h.verdict == "unknown"]
    true_survivors = [h for h in survivors if is_true_cause(h.statement)]
    decoys = [h for h in result.hypotheses if not is_true_cause(h.statement)]
    decoys_rejected = [h for h in decoys if h.verdict == "rejected"]
    decoy_reject_pct = round(100.0 * len(decoys_rejected) / len(decoys), 1) if decoys else 0.0
    unknown_pct = round(100.0 * len(unknown) / len(result.hypotheses), 1) if result.hypotheses else 0.0

    evidence = {
        "gate": "live_run_one_injected_incident",
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "fixture": {
            "incident": truth["incident_kind"],
            "date": truth["date"],
            "anomaly": result.anomaly,
        },
        "model": result.model,
        "n_requested": 40,
        "n_hypotheses": len(result.hypotheses),
        "deduped": result.deduped,
        "counts": result.counts(),
        "rounds": result.rounds,
        "wall_clock_s": round(wall, 2),
        "tokens": result.tokens,
        "cost_usd": result.cost_usd,
        "true_cause_survived": bool(true_survivors),
        "true_cause_survivors": [
            {"id": h.id, "statement": h.statement, "evidence": h.evidence} for h in true_survivors
        ],
        "decoys_total": len(decoys),
        "decoys_rejected": len(decoys_rejected),
        "decoys_rejected_pct": decoy_reject_pct,
        "unknown_pct": unknown_pct,
        "events": {
            "hypothesis": sum(1 for k, _ in events if k == "hypothesis"),
            "query": sum(1 for k, _ in events if k == "query"),
            "verdict": sum(1 for k, _ in events if k == "verdict"),
            "round": sum(1 for k, _ in events if k == "round"),
            "done": sum(1 for k, _ in events if k == "done"),
        },
        "result": result.to_dict(),
    }
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(evidence, indent=2, default=str))
    con.close()

    passed = bool(true_survivors) and decoy_reject_pct >= 50.0
    print(json.dumps({
        "passed": passed,
        "n_hypotheses": len(result.hypotheses),
        "counts": result.counts(),
        "true_cause_survived": bool(true_survivors),
        "true_survivor_ids": [h.id for h in true_survivors],
        "true_survivor_statements": [h.statement for h in true_survivors],
        "decoys_rejected_pct": decoy_reject_pct,
        "unknown_pct": unknown_pct,
        "rounds": result.rounds,
        "wall_clock_s": round(wall, 2),
        "tokens": result.tokens,
        "cost_usd": result.cost_usd,
        "events": evidence["events"],
        "evidence_path": str(EVIDENCE),
    }, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
