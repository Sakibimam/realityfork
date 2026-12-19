"""Live gate on the data lane's real injected incident (duplicate_ingestion, 2011-03-25).

Usage: .venv/bin/python tests/tournament/gate_real.py
Writes tests/tournament/evidence/gate_real_incident.json.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import duckdb  # noqa: E402

from realityfork.data.detect import Anomaly  # noqa: E402
from realityfork.tournament import run_tournament  # noqa: E402

EVIDENCE = Path(__file__).resolve().parent / "evidence" / "gate_real_incident.json"


async def main() -> int:
    incidents = json.loads((ROOT / "data" / "incidents.json").read_text())
    inc = next(i for i in incidents if i["kind"] == "duplicate_ingestion")
    import shutil, tempfile
    tmp = Path(tempfile.mkdtemp(prefix="rf-real-")) / "injected.duckdb"
    shutil.copy2(ROOT / "data" / "injected.duckdb", tmp)
    con = duckdb.connect(str(tmp), read_only=True)
    d = inc["start"]
    row = con.execute(
        "SELECT SUM(revenue) FROM sales WHERE country = ? AND invoice_date::DATE = CAST(? AS DATE)",
        [inc["value"], d],
    ).fetchone()
    baseline = con.execute(
        "SELECT AVG(rev) FROM (SELECT invoice_date::DATE dd, SUM(revenue) rev FROM sales "
        "WHERE country = ? AND invoice_date::DATE != CAST(? AS DATE) "
        "AND DAYOFWEEK(invoice_date::DATE) = DAYOFWEEK(CAST(? AS DATE)) GROUP BY 1) t",
        [inc["value"], d, d],
    ).fetchone()
    observed = float(row[0])
    expected = float(baseline[0])
    anomaly = Anomaly(
        id="real-" + inc["id"], metric=inc["metric"], dimension=inc["dimension"],
        value=inc["value"], date=d, observed=round(observed, 2), expected=round(expected, 2),
        z=round((observed - expected) / (expected * 0.05 or 1.0), 2),
    )
    events = []
    t0 = time.perf_counter()
    result = await run_tournament(con, anomaly, n=40, on_event=lambda k, p: events.append((k, p)))
    wall = time.perf_counter() - t0
    survivors = [h for h in result.hypotheses if h.verdict == "survived"]
    rejected = [h for h in result.hypotheses if h.verdict == "rejected"]
    unknown = [h for h in result.hypotheses if h.verdict == "unknown"]
    markers = ("duplicat", "twice", "double")
    true_surv = [h for h in survivors if any(m in h.statement.lower() for m in markers)]
    decoys = [h for h in result.hypotheses if not any(m in h.statement.lower() for m in markers)]
    decoy_rej = [h for h in decoys if h.verdict == "rejected"]
    pct = round(100.0 * len(decoy_rej) / len(decoys), 1) if decoys else 0.0
    evidence = {
        "gate": "live_run_real_injected_incident",
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "incident": inc,
        "anomaly": result.anomaly,
        "n_hypotheses": len(result.hypotheses),
        "deduped": result.deduped,
        "counts": result.counts(),
        "rounds": result.rounds,
        "wall_clock_s": round(wall, 2),
        "tokens": result.tokens,
        "cost_usd": result.cost_usd,
        "true_cause_survived": bool(true_surv),
        "true_survivors": [{"id": h.id, "statement": h.statement} for h in true_surv],
        "decoys_total": len(decoys),
        "decoys_rejected": len(decoy_rej),
        "decoys_rejected_pct": pct,
        "unknown_pct": round(100.0 * len(unknown) / len(result.hypotheses), 1) if result.hypotheses else 0.0,
        "result": result.to_dict(),
    }
    EVIDENCE.write_text(json.dumps(evidence, indent=2, default=str))
    con.close()
    passed = bool(true_surv) and pct >= 50.0
    print(json.dumps({k: evidence[k] for k in (
        "n_hypotheses", "deduped", "counts", "rounds", "wall_clock_s", "tokens", "cost_usd",
        "true_cause_survived", "true_survivors", "decoys_rejected_pct", "unknown_pct")} | {"passed": passed}, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
