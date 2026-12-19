"""Shared eval helpers: incident loading, DB access, ground-truth matching, scoring."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

FIREWORKS_BASE_URL = "https://api.fireworks.ai/inference/v1"
MODEL = os.environ.get("REALITYFORK_EVAL_MODEL", "auto")

_STOP = {
    "the", "a", "an", "of", "on", "in", "for", "to", "and", "or", "is", "are", "was",
    "were", "be", "been", "by", "with", "from", "that", "this", "it", "its", "as",
    "at", "has", "have", "had", "due", "caused", "cause", "causes", "because", "which",
    "were", "all", "one", "day", "days", "data", "sales", "revenue",
}

# Synonyms per incident kind, used only to make lexical matching robust to phrasing.
KIND_SYNONYMS = {
    "duplicate_ingestion": {
        "duplicate", "duplicated", "duplicates", "double", "doubled", "twice", "ingested",
        "ingestion", "repeated", "repeat", "double-counted", "doublecounted", "loaded",
    },
    "currency_unit_change": {
        "currency", "unit", "units", "price", "prices", "pricing", "conversion", "converted",
        "denominated", "gbp", "eur", "usd", "exchange",
    },
    "missing_country_feed": {
        "missing", "feed", "absent", "dropped", "gap", "omitted", "unreported", "no",
    },
    "sku_remap": {
        "sku", "skus", "remap", "remapped", "stock_code", "stockcode", "split", "mapped",
        "renamed", "reassigned", "recode", "recoded", "duplicated",
    },
    "promo_spike": {
        "promo", "promotion", "promotion", "promotion", "promotional", "spike", "campaign",
        "discount", "genuine", "increase", "surge", "demand",
    },
}


def _stem(t: str) -> str:
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    for suf in ("ing", "ed", "ion"):
        if len(t) > 4 and t.endswith(suf):
            t = t[: -len(suf)]
            break
    if len(t) > 4 and t.endswith("s") and not t.endswith("ss"):
        t = t[:-1]
    if len(t) > 4 and t.endswith("e"):
        t = t[:-1]
    return t


def tokenize(text: str) -> set[str]:
    raw = re.findall(r"\d{4}-\d{2}(?:-\d{2})?|\d+\.\d+|[a-z][a-z0-9_]*", (text or "").lower())
    return {_stem(t) for t in raw if t not in _STOP and len(t) > 1}


def ground_truth_text(incident: dict[str, Any]) -> str:
    gt = incident.get("ground_truth_hypothesis")
    if isinstance(gt, dict):
        return " ".join(str(gt.get(k, "")) for k in ("statement", "description", "text", "predicate"))
    return str(gt or "")


def match_score(incident: dict[str, Any], statement: str) -> float:
    """Recall of ground-truth tokens covered by a hypothesis statement."""
    gt_tokens = tokenize(ground_truth_text(incident))
    if not gt_tokens:
        return 0.0
    hyp_tokens = tokenize(statement)
    # add kind synonyms present in statement so paraphrases match
    kind = str(incident.get("kind", ""))
    for syn in KIND_SYNONYMS.get(kind, set()):
        if _stem(syn) in hyp_tokens:
            gt_tokens = gt_tokens | {_stem(syn)}
    hit = gt_tokens & hyp_tokens
    return len(hit) / len(gt_tokens)


def _has_any(tokens: set[str], words: set[str]) -> bool:
    return any(_stem(w) in tokens for w in words)


def _date_tokens(incident: dict[str, Any]) -> set[str]:
    start = str(incident.get("start") or "")
    end = str(incident.get("end") or "")
    out = set()
    for d in (start, end):
        if len(d) >= 7:
            out.add(d[:7])  # YYYY-MM
        if len(d) >= 10:
            out.add(d[:10])  # YYYY-MM-DD
    return out


def _country_alias_hit(text: str, country: str) -> bool:
    c = (country or "").lower().strip()
    if not c:
        return False
    if c in text:
        return True
    if c == "united kingdom" and re.search(r"\buk\b", text):
        return True
    return False


def kind_signal_match(incident: dict[str, Any], statement: str) -> bool:
    """Kind-specific evidence check: the statement names this incident's mechanism and target."""
    kind = str(incident.get("kind", ""))
    params = incident.get("params") or {}
    toks = tokenize(statement)
    text = (statement or "").lower()
    date_hit = any(d in text for d in _date_tokens(incident))
    country = str(params.get("country") or incident.get("value") or "")
    value = str(incident.get("value") or "").lower()

    if kind == "duplicate_ingestion":
        mech = _has_any(toks, {"duplicate", "duplicated", "duplicating", "double", "doubled",
                               "twice", "repeated", "replayed", "replaying", "reingested",
                               "reinserted", "two"}) or any(p in text for p in (
            "re-ingest", "re-insert", "two identical", "two copies", "second time",
        ))
        load_level = _has_any(toks, {"ingest", "ingestion", "ingested", "load", "loaded",
                                     "loading", "batch", "replay", "replayed", "etl",
                                     "feed", "source", "extract", "file", "files",
                                     "delivered", "delivery", "retry", "insert", "inserted",
                                     "reinsert", "reinserted", "append", "appended", "union"})
        return mech and load_level and date_hit
    if kind == "currency_unit_change":
        mech = bool(re.search(
            r"\b(currency|currencies|conversion|converted|convert|pence|cents|eur|usd|gbp|denominated|denomination)\b",
            text,
        )) or any(p in text for p in (
            "exchange rate", "unit-conversion", "unit conversion", "price-scale", "price scale",
            "1.4", "mis-scaled", "scaled", "scale change",
        ))
        has_price = "price" in text
        target = date_hit or _country_alias_hit(text, country)
        return mech and has_price and target
    if kind == "missing_country_feed":
        mech = _has_any(toks, {"omitted", "omission"}) or any(p in text for p in (
            "not ingested", "never ingested", "not delivered", "never delivered",
            "not loaded", "never loaded", "did not load", "failed to load",
            "did not arrive", "never arrived", "not arrive",
            "missing feed", "feed was missing", "feed missing", "feed failed", "feed failure",
            "no feed", "no rows", "truncated",
        )) or ("absent" in text and "being absent" not in text and "not absent" not in text)
        return mech and date_hit and _country_alias_hit(text, country)
    if kind == "sku_remap":
        old = str(params.get("old_sku", "")).lower()
        new = str(params.get("new_sku", "")).lower()
        mech = _has_any(toks, {"remap", "remapped", "remapping", "renamed", "renaming",
                               "split", "successor", "mapped", "mapping"}) or any(p in text for p in (
            "new stock code", "new code", "re-coded", "recoded",
        )) or bool(new and old and new in text and old in text)
        return mech and bool(((old and old in text) or (new and new in text)))
    if kind == "promo_spike":
        mech = _has_any(toks, {"promo", "promotion", "promotional", "campaign"})
        target = date_hit or bool(value and value in text) or ("christmas" in text)
        return mech and target
    return False


def is_true_cause(incident: dict[str, Any], statement: str, threshold: float = 0.85) -> bool:
    return kind_signal_match(incident, statement) or match_score(incident, statement) >= threshold


def incident_to_anomaly(incident: dict[str, Any]) -> dict[str, Any]:
    """Build an Anomaly-shaped payload from an Incident (matches CONTRACT fields)."""
    det = incident.get("detected_anomaly") or {}
    return {
        "id": str(incident.get("id", "")),
        "metric": incident.get("metric", "revenue"),
        "dimension": incident.get("dimension", "country"),
        "value": incident.get("value"),
        "date": det.get("date") or incident.get("start") or incident.get("date"),
        "start": incident.get("start"),
        "end": incident.get("end"),
        "observed": incident.get("observed", det.get("observed")),
        "expected": incident.get("expected", det.get("expected")),
        "z": incident.get("z", det.get("z")),
        "description": incident.get("description", ""),
    }


def load_incidents(path: str | Path | None = None) -> list[dict[str, Any]]:
    p = Path(path) if path else ROOT / "data" / "incidents.json"
    data = json.loads(p.read_text())
    if isinstance(data, dict):
        data = data.get("incidents", data.get("items", []))
    return list(data)


def enrich_incidents(con: Any, incidents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach the detected anomaly (observed/expected/z/date) to each incident.

    Uses the data lane's detect_anomalies on the injected DB; picks the strongest
    |z| anomaly matching the incident's dimension/value/date window. Falls back
    to the incident's own fields when detection finds no match.
    """
    try:
        from realityfork.data.detect import detect_anomalies
    except Exception:
        return incidents
    cache: dict[str, list[Any]] = {}
    out = []
    for inc in incidents:
        dim = str(inc.get("dimension", ""))
        if dim not in cache:
            try:
                cache[dim] = detect_anomalies(con, dims=[dim], max_anomalies=5000)
            except Exception:
                cache[dim] = []
        start, end = str(inc.get("start", "")), str(inc.get("end", ""))
        hits = [
            a for a in cache[dim]
            if str(getattr(a, "value", "")) == str(inc.get("value"))
            and (not start or getattr(a, "date", "") >= start)
            and (not end or getattr(a, "date", "") <= end)
        ]
        enriched = dict(inc)
        if hits:
            best = max(hits, key=lambda a: abs(float(getattr(a, "z", 0) or 0)))
            enriched.setdefault("observed", getattr(best, "observed", None))
            enriched.setdefault("expected", getattr(best, "expected", None))
            enriched.setdefault("z", getattr(best, "z", None))
            enriched["detected_anomaly"] = {
                "id": getattr(best, "id", None),
                "date": getattr(best, "date", None),
                "observed": getattr(best, "observed", None),
                "expected": getattr(best, "expected", None),
                "z": getattr(best, "z", None),
            }
        out.append(enriched)
    return out


def find_injected_db() -> Path:
    env = os.environ.get("REALITYFORK_DB")
    if env and Path(env).exists():
        return Path(env)
    candidates = [
        ROOT / "data" / "injected.duckdb",
        ROOT / "data" / "retail_injected.duckdb",
        ROOT / "data" / "retail_incidents.duckdb",
        ROOT / "data" / "retail.duckdb",
    ]
    for c in candidates:
        if c.exists():
            return c
    return candidates[0]


def connect_db(path: str | Path | None = None):
    import duckdb

    p = Path(path) if path else find_injected_db()
    if not p.is_absolute() and not p.exists():
        p = ROOT / p
    if not p.exists():
        raise FileNotFoundError(f"duckdb database not found: {p}")
    return duckdb.connect(str(p), read_only=True)


def hypothesis_statement(h: Any) -> str:
    if isinstance(h, dict):
        return str(h.get("statement", ""))
    return str(getattr(h, "statement", ""))


def hypothesis_verdict(h: Any) -> str:
    if isinstance(h, dict):
        return str(h.get("verdict", "unknown"))
    return str(getattr(h, "verdict", "unknown"))


def result_hypotheses(result: Any) -> list[Any]:
    if result is None:
        return []
    if isinstance(result, dict):
        return list(result.get("hypotheses", []))
    return list(getattr(result, "hypotheses", []))


def score_hypotheses(incident: dict[str, Any], hypotheses: list[Any]) -> dict[str, Any]:
    """Score a list of Hypothesis-like objects against one incident."""
    total = len(hypotheses)
    matched = [h for h in hypotheses if is_true_cause(incident, hypothesis_statement(h))]
    decoys = [h for h in hypotheses if h not in matched]
    true_survived = any(hypothesis_verdict(h) == "survived" for h in matched)
    decoys_rejected = sum(1 for h in decoys if hypothesis_verdict(h) == "rejected")
    unknown = sum(1 for h in hypotheses if hypothesis_verdict(h) == "unknown")
    survived = sum(1 for h in hypotheses if hypothesis_verdict(h) == "survived")
    rejected = sum(1 for h in hypotheses if hypothesis_verdict(h) == "rejected")
    gt_text = ground_truth_text(incident)
    best_match = max(
        ((match_score(incident, hypothesis_statement(h)), hypothesis_statement(h)) for h in hypotheses),
        default=(0.0, ""),
    )
    return {
        "n_hypotheses": total,
        "true_cause_generated": bool(matched),
        "true_cause_survived": true_survived,
        "true_cause_statements": [hypothesis_statement(h) for h in matched],
        "ground_truth_hypothesis": gt_text,
        "best_match_score": round(best_match[0], 3),
        "best_match_statement": best_match[1],
        "decoys_total": len(decoys),
        "decoys_rejected": decoys_rejected,
        "decoys_rejected_pct": round(100.0 * decoys_rejected / len(decoys), 1) if decoys else None,
        "survived": survived,
        "rejected": rejected,
        "unknown": unknown,
        "unknown_pct": round(100.0 * unknown / total, 1) if total else None,
        "verdicts": [
            {
                "statement": hypothesis_statement(h),
                "category": (h.get("category") if isinstance(h, dict) else getattr(h, "category", None)),
                "verdict": hypothesis_verdict(h),
                "is_true_cause": h in matched,
                "match_score": round(match_score(incident, hypothesis_statement(h)), 3),
            }
            for h in hypotheses
        ],
    }


def is_abstain_incident(incident: dict[str, Any]) -> bool:
    return str(incident.get("expected_outcome", "")) == "abstain" or str(incident.get("kind", "")) == "unknown_absent_country"


def verdict_timing(incident: dict[str, Any], items: list[dict[str, Any]]) -> dict[str, Any]:
    """Timing/accuracy metrics from verdicts ordered by completion time.

    items: [{time_s, statement, verdict}, ...] in completion order.
    """
    first_verdict = items[0]["time_s"] if items else None
    first_falsification = next((i["time_s"] for i in items if i["verdict"] == "rejected"), None)
    first_useful = next((i["time_s"] for i in items if i["verdict"] == "survived"), None)
    first_true = next(
        (i["time_s"] for i in items if i["verdict"] == "survived" and is_true_cause(incident, i["statement"])),
        None,
    )
    survivors = [i for i in items if i["verdict"] == "survived"]
    true_survivors = [i for i in survivors if is_true_cause(incident, i["statement"])]
    false_survivors = len(survivors) - len(true_survivors)
    correct_rank = None
    if true_survivors:
        first_true_item = true_survivors[0]
        correct_rank = next(idx + 1 for idx, i in enumerate(survivors) if i is first_true_item)
    abstain = is_abstain_incident(incident)
    return {
        "hypotheses_tested": len(items),
        "falsified": sum(1 for i in items if i["verdict"] == "rejected"),
        "survived": len(survivors),
        "unknown": sum(1 for i in items if i["verdict"] == "unknown"),
        "unknown_pct": round(100.0 * sum(1 for i in items if i["verdict"] == "unknown") / len(items), 1) if items else None,
        "false_survivors": false_survivors,
        "true_cause_survived": bool(true_survivors),
        "correct_cause_rank": correct_rank,
        "time_to_first_verdict_s": first_verdict,
        "time_to_first_falsification_s": first_falsification,
        "time_to_first_useful_verdict_s": first_useful,
        "time_to_first_true_cause_survivor_s": first_true,
        "expected_outcome": "abstain" if abstain else "cause",
        "abstained": (len(survivors) == 0) if abstain else None,
    }


def summarize_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(results)
    cause_rows = [r for r in results if r.get("expected_outcome", "cause") != "abstain"]
    abstain_rows = [r for r in results if r.get("expected_outcome") == "abstain"]
    scores = [r.get("score") or {} for r in cause_rows]
    survived = sum(1 for s in scores if s.get("true_cause_survived"))
    decoys = [s["decoys_rejected_pct"] for s in scores if s.get("decoys_rejected_pct") is not None]
    unknown = [s["unknown_pct"] for s in scores if s.get("unknown_pct") is not None]
    wall = sum(float(r.get("wall_clock_s") or 0) for r in results)
    abstained = sum(
        1 for r in abstain_rows
        if (r.get("timing") or {}).get("abstained", (r.get("score") or {}).get("survived", 1) == 0)
    )
    return {
        "incidents": n,
        "cause_incidents": len(cause_rows),
        "abstain_incidents": len(abstain_rows),
        "abstained": abstained,
        "hypotheses_total": sum(int((r.get("score") or {}).get("n_hypotheses") or 0) for r in results),
        "true_cause_survived": survived,
        "true_cause_survived_pct": round(100.0 * survived / len(cause_rows), 1) if cause_rows else 0.0,
        "decoys_rejected_pct_mean": round(sum(decoys) / len(decoys), 1) if decoys else None,
        "unknown_pct_mean": round(sum(unknown) / len(unknown), 1) if unknown else None,
        "wall_clock_s_total": round(wall, 3),
        "wall_clock_s_mean": round(wall / n, 3) if n else 0.0,
        "total_tokens": sum(int(r.get("total_tokens") or 0) for r in results),
        "cost_usd_total": round(sum(float(r.get("cost_usd") or 0) for r in results), 6),
    }


def write_json(path: str | Path, payload: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, indent=2, default=str) + "\n")
