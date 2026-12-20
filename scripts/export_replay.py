"""Export a recorded tournament from eval/results/tournament.json as a replay file.

The output is an ordered event list with the same payload shapes the API stream
(`GET /api/tournaments/{id}/stream`) emits: hypothesis, query, verdict, round and
done, each with a relative timestamp `t` in seconds from run start.

What is recorded and what is derived:
- Statements, queries, evidence rows, predicates, verdicts, per-query latency_ms,
  tokens, cost, model call counts and wall clock all come straight from the
  recorded tournament entry.
- The event interleaving and relative timestamps are derived from the recorded
  per-query latencies: hypotheses advance round-robin (mirroring the run's
  concurrent fan-out) and the clock is scaled so the last event lands on the
  recorded wall clock. No statement, row or verdict is invented.
- Per-hypothesis model attribution is emitted only when a single served model is
  recorded for the whole incident; per-hypothesis tokens are emitted only if the
  recording carries them.

Usage:
    python scripts/export_replay.py \
        --src eval/results/tournament.json \
        --out web/public/replays \
        --only missing_country_feed,duplicate_ingestion
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from realityfork.tournament.verdict import decide_verdict  # noqa: E402

DEFAULT_INCIDENTS = ("missing_country_feed", "duplicate_ingestion")


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text())


def _recorded_at(src: Path) -> str:
    try:
        rel = src.resolve().relative_to(ROOT)
        out = subprocess.run(
            ["git", "log", "-1", "--format=%cI", "--", str(rel)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        stamp = out.stdout.strip()
        if out.returncode == 0 and stamp:
            return stamp
    except Exception:  # noqa: BLE001
        pass
    return datetime.fromtimestamp(src.stat().st_mtime, tz=timezone.utc).isoformat()


def _find_incident(tournament: dict[str, Any], incident_id: str) -> dict[str, Any]:
    for inc in tournament.get("incidents") or []:
        if str(inc.get("incident_id")) == incident_id:
            return inc
    raise KeyError(f"incident {incident_id!r} not found in tournament recording")


def _incident_definition(incident_id: str, incidents_path: Path | None) -> dict[str, Any]:
    candidates = [incidents_path] if incidents_path else [ROOT / "data" / "incidents_all.json", ROOT / "data" / "incidents.json"]
    for path in candidates:
        if path is None or not path.exists():
            continue
        data = _load_json(path)
        items = data.get("incidents", data.get("items", [])) if isinstance(data, dict) else data
        for inc in items:
            if str(inc.get("id")) == incident_id:
                return inc
    return {}


def _anomaly(incident_id: str, definition: dict[str, Any]) -> dict[str, Any]:
    detected = definition.get("detected_anomaly") or {}
    return {
        "id": incident_id,
        "metric": definition.get("metric", "revenue"),
        "dimension": definition.get("dimension", "country"),
        "value": definition.get("value"),
        "date": detected.get("date") or definition.get("start") or definition.get("date"),
        "start": definition.get("start"),
        "end": definition.get("end"),
        "observed": definition.get("observed", detected.get("observed")),
        "expected": definition.get("expected", detected.get("expected")),
        "z": definition.get("z", detected.get("z")),
        "description": definition.get("description", ""),
    }


def _query_event(hid: str, ev: dict[str, Any], round_no: int) -> dict[str, Any]:
    return {
        "hypothesis_id": hid,
        "round": int(ev.get("round") or round_no),
        "sql": ev.get("sql", ""),
        "predicate": ev.get("predicate", ""),
        "expect": ev.get("expect"),
        "rows": ev.get("rows") or [],
        "passed": ev.get("passed"),
        "error": ev.get("error"),
        "latency_ms": ev.get("latency_ms", 0),
    }


def build_events(incident: dict[str, Any]) -> list[dict[str, Any]]:
    """Build the ordered, timestamped event list for one recorded incident."""
    hyps = [h for h in (incident.get("hypotheses") or []) if isinstance(h, dict) and h.get("id")]
    wall_s = float(incident.get("wall_clock_s") or 0.0)
    total_ms = sum(
        float(ev.get("latency_ms") or 0)
        for h in hyps
        for ev in (h.get("evidence") or [])
    )
    scale = (wall_s / (total_ms / 1000.0)) if total_ms > 0 and wall_s > 0 else 0.0
    models = incident.get("models") or {}
    single_model = next(iter(models)) if len(models) == 1 else None

    def served_model(h: dict[str, Any]) -> str | None:
        recorded = h.get("model")
        if recorded not in (None, "", "auto"):
            return str(recorded)
        return single_model

    def latency_ms(h: dict[str, Any], evidence: list[dict[str, Any]]) -> int:
        recorded = h.get("latency_ms")
        if isinstance(recorded, (int, float)) and recorded:
            return int(recorded)
        return int(sum(float(ev.get("latency_ms") or 0) for ev in evidence))

    def tokens(h: dict[str, Any]) -> int | None:
        recorded = h.get("tokens")
        return int(recorded) if isinstance(recorded, (int, float)) else None

    events: list[dict[str, Any]] = []
    clock = 0.0
    announced: set[str] = set()

    def emit(kind: str, payload: dict[str, Any]) -> None:
        events.append({"kind": kind, "t": round(min(max(0.0, clock), wall_s), 3), "payload": payload})

    def hypothesis_payload(h: dict[str, Any]) -> dict[str, Any]:
        return {
            "hypothesis": {
                "id": h["id"],
                "category": h.get("category"),
                "statement": h.get("statement"),
                "queries": [],
                "verdict": "unknown",
                "evidence": [],
                "model": None,
                "latency_ms": 0,
                "tokens": None,
            }
        }

    def verdict_payload(
        h: dict[str, Any], evidence: list[dict[str, Any]], verdict: str, queries: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return {
            "hypothesis": {
                "id": h["id"],
                "category": h.get("category"),
                "statement": h.get("statement"),
                "queries": queries,
                "verdict": verdict,
                "evidence": evidence,
                "model": served_model(h),
                "latency_ms": latency_ms(h, evidence),
                "tokens": tokens(h),
            }
        }

    def round_evidence(h: dict[str, Any], round_no: int) -> list[dict[str, Any]]:
        return [ev for ev in (h.get("evidence") or []) if int(ev.get("round") or 1) == round_no]

    def run_round(round_no: int, final: bool) -> None:
        nonlocal clock
        pending: dict[str, list[dict[str, Any]]] = {}
        for h in hyps:
            evs = round_evidence(h, round_no)
            if evs:
                pending[str(h["id"])] = list(evs)
            elif round_no == 1:
                announced.add(str(h["id"]))
                emit("hypothesis", hypothesis_payload(h))
                emit("verdict", verdict_payload(h, [], str(h.get("verdict") or "unknown"), list(h.get("queries") or [])))
        while pending:
            progressed = False
            for h in hyps:
                hid = str(h["id"])
                evs = pending.get(hid)
                if not evs:
                    continue
                progressed = True
                if hid not in announced:
                    announced.add(hid)
                    emit("hypothesis", hypothesis_payload(h))
                ev = evs.pop(0)
                emit("query", _query_event(hid, ev, round_no))
                clock += scale * (float(ev.get("latency_ms") or 0) / 1000.0)
                if not evs:
                    if final:
                        verdict = str(h.get("verdict") or "unknown")
                        evidence = list(h.get("evidence") or [])
                        queries = list(h.get("queries") or [])
                    else:
                        evidence = round_evidence(h, round_no)
                        verdict = decide_verdict(evidence)
                        queries = [
                            q for q in (h.get("queries") or []) if int(q.get("_round") or 1) == round_no
                        ]
                    emit("verdict", verdict_payload(h, evidence, verdict, queries))
                    del pending[hid]
            if not progressed:
                break

    run_round(1, final=False)
    if incident.get("round2_triggered"):
        # Mirror the run's round event: survivors are the hypotheses that
        # survived round 1, i.e. every round-1 predicate held.
        round1_survivors = [h for h in hyps if decide_verdict(round_evidence(h, 1)) == "survived"]
        emit(
            "round",
            {"round": 2, "survivors": [str(h["id"]) for h in round1_survivors], "count": len(round1_survivors)},
        )
        run_round(2, final=True)

    counts = {"survived": 0, "rejected": 0, "unknown": 0}
    for h in hyps:
        verdict = str(h.get("verdict") or "unknown")
        counts[verdict] = counts.get(verdict, 0) + 1
    result_usage = incident.get("result_usage") or {}
    done_payload: dict[str, Any] = {
        "id": incident.get("incident_id"),
        "counts": counts,
        "wall_clock_ms": int(round(wall_s * 1000)),
        "tokens": {
            "prompt": int(incident.get("prompt_tokens") or 0),
            "completion": int(incident.get("completion_tokens") or 0),
            "total": int(incident.get("total_tokens") or 0),
        },
        "cost_usd": incident.get("cost_usd"),
        "rounds": int(result_usage.get("rounds") or (2 if incident.get("round2_triggered") else 1)),
        "deduped": int(result_usage.get("deduped") or 0),
        "models": dict(models),
        "llm_calls": int(incident.get("llm_calls") or 0),
        "early_stopped": bool(incident.get("early_stopped")),
        "timed_out": bool(incident.get("timed_out")),
    }
    if incident.get("abstained"):
        done_payload["abstained"] = True
        done_payload["abstain_reason"] = incident.get("abstain_reason")
    events.append({"kind": "done", "t": round(wall_s, 3), "payload": done_payload})
    return events


def build_replay(
    src: Path,
    incident_id: str,
    incidents_path: Path | None = None,
    recorded_at: str | None = None,
) -> dict[str, Any]:
    tournament = _load_json(src)
    incident = _find_incident(tournament, incident_id)
    definition = _incident_definition(incident_id, incidents_path)
    events = build_events(incident)
    return {
        "meta": {
            "name": incident_id,
            "recorded_at": recorded_at or _recorded_at(src),
            "source": str(src.resolve().relative_to(ROOT)) if src.resolve().is_relative_to(ROOT) else str(src),
            "model": tournament.get("model", "auto"),
            "models": dict(incident.get("models") or {}),
            "llm_calls": int(incident.get("llm_calls") or 0),
            "tokens": {
                "prompt": int(incident.get("prompt_tokens") or 0),
                "completion": int(incident.get("completion_tokens") or 0),
                "total": int(incident.get("total_tokens") or 0),
            },
            "cost_usd": incident.get("cost_usd"),
            "wall_clock_s": float(incident.get("wall_clock_s") or 0.0),
            "anomaly": _anomaly(incident_id, definition),
            "description": definition.get("description", ""),
            "timeline": (
                "Event order and relative times are derived from the recorded per-query latencies, "
                "interleaved round-robin across hypotheses and scaled to the recorded wall clock."
            ),
        },
        "events": events,
    }


def export_incident(
    src: Path,
    incident_id: str,
    out_dir: Path,
    incidents_path: Path | None = None,
) -> Path:
    replay = build_replay(src, incident_id, incidents_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{incident_id}.json"
    out.write_text(json.dumps(replay, indent=2, default=str) + "\n")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export recorded tournaments as replay files")
    ap.add_argument("--src", default="eval/results/tournament.json")
    ap.add_argument("--incidents", default=None, help="incident definitions file (default data/incidents_all.json)")
    ap.add_argument("--out", default="web/public/replays")
    ap.add_argument("--only", default=",".join(DEFAULT_INCIDENTS), help="comma-separated incident ids")
    args = ap.parse_args(argv)

    src = Path(args.src)
    if not src.is_absolute():
        src = ROOT / src
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    incidents_path = Path(args.incidents) if args.incidents else None
    if incidents_path is not None and not incidents_path.is_absolute():
        incidents_path = ROOT / incidents_path

    for incident_id in [i.strip() for i in args.only.split(",") if i.strip()]:
        out = export_incident(src, incident_id, out_dir, incidents_path)
        print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
