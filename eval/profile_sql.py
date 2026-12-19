"""Profile the frozen-candidate race: stage attribution and DuckDB EXPLAIN ANALYZE.

Reads eval/results/frozen/race_frozen.json, attributes wall time per incident/arm to
LLM compile wait, SQL execution and queueing, and runs EXPLAIN ANALYZE on the slowest
compiled queries. Writes eval/results/frozen/profile.json.

Run: python -m eval.profile_sql [--results ...] [--out ...] [--top 3]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import duckdb


def _stage_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for r in data["incidents"]:
        recs = r["records"]
        out.append({
            "incident_id": r["incident_id"],
            "arm": r["arm"],
            "wall_clock_s": r["wall_clock_s"],
            "compile_s_sum": round(sum(x["compile_s"] for x in recs), 4),
            "sql_s_sum": round(sum(x["sql_s"] for x in recs), 4),
            "compile_s_mean": round(sum(x["compile_s"] for x in recs) / len(recs), 4) if recs else None,
            "sql_s_mean": round(sum(x["sql_s"] for x in recs) / len(recs), 4) if recs else None,
            "wait_before_start_s_mean": round(
                sum(max(0.0, x["time_to_verdict_s"] - x["compile_s"] - x["sql_s"]) for x in recs) / len(recs), 4
            ) if recs else None,
            "processed": r["processed"],
            "llm_calls": r["llm_calls"],
        })
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="eval/results/frozen/race_frozen.json")
    ap.add_argument("--out", default="eval/results/frozen/profile.json")
    ap.add_argument("--top", type=int, default=3)
    args = ap.parse_args(argv)
    data = json.loads(Path(args.results).read_text())

    slowest: list[dict[str, Any]] = []
    for r in data["incidents"]:
        for rec in r["records"]:
            for e in rec.get("evidence") or []:
                ms = e.get("latency_ms")
                if isinstance(ms, (int, float)):
                    slowest.append({
                        "incident_id": r["incident_id"],
                        "arm": r["arm"],
                        "hypothesis_id": rec["id"],
                        "sql_ms": ms,
                        "sql": e.get("sql"),
                        "rows_returned": len(e.get("rows") or []),
                        "error": e.get("error"),
                    })
    slowest.sort(key=lambda x: x["sql_ms"], reverse=True)
    top = slowest[: args.top]

    explains: list[dict[str, Any]] = []
    by_id = {i["incident_id"]: i for i in data["incidents"]}
    seen: set[tuple[str, str]] = set()
    for item in top:
        key = (item["incident_id"], item["sql"])
        if key in seen:
            continue
        seen.add(key)
        inc = by_id[item["incident_id"]]
        con = duckdb.connect(inc["db"], read_only=True)
        try:
            plan = con.execute("EXPLAIN ANALYZE " + item["sql"]).fetchall()
            text = "\n".join(str(row[1]) for row in plan)
        except Exception as e:  # noqa: BLE001
            text = f"EXPLAIN ANALYZE failed: {e}"
        finally:
            con.close()
        explains.append({
            "incident_id": item["incident_id"],
            "hypothesis_id": item["hypothesis_id"],
            "sql_ms_recorded": item["sql_ms"],
            "sql": item["sql"],
            "explain_analyze": text[:4000],
        })

    payload = {
        "source": args.results,
        "stage_attribution": _stage_rows(data),
        "slowest_queries": top,
        "explain_analyze": explains,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, default=str) + "\n")
    print(f"wrote {out}: {len(explains)} EXPLAIN ANALYZE plans, {len(slowest)} queries profiled")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
