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


def tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9_]+", (text or "").lower()) if t not in _STOP and len(t) > 1}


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
        if syn in hyp_tokens:
            gt_tokens = gt_tokens | {syn}
    hit = gt_tokens & hyp_tokens
    return len(hit) / len(gt_tokens)


def is_true_cause(incident: dict[str, Any], statement: str, threshold: float = 0.5) -> bool:
    return match_score(incident, statement) >= threshold


def incident_to_anomaly(incident: dict[str, Any]) -> dict[str, Any]:
    """Build an Anomaly-shaped payload from an Incident (matches CONTRACT fields)."""
    return {
        "id": str(incident.get("id", "")),
        "metric": incident.get("metric", "revenue"),
        "dimension": incident.get("dimension", "country"),
        "value": incident.get("value"),
        "date": incident.get("start") or incident.get("date"),
        "start": incident.get("start"),
        "end": incident.get("end"),
        "observed": incident.get("observed"),
        "expected": incident.get("expected"),
        "z": incident.get("z"),
        "description": incident.get("description", ""),
    }


def load_incidents(path: str | Path | None = None) -> list[dict[str, Any]]:
    p = Path(path) if path else ROOT / "data" / "incidents.json"
    data = json.loads(p.read_text())
    if isinstance(data, dict):
        data = data.get("incidents", data.get("items", []))
    return list(data)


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
    if not p.exists():
        raise FileNotFoundError(f"duckdb database not found: {p}")
    return duckdb.connect(str(p))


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


def write_json(path: str | Path, payload: Any) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(payload, indent=2, default=str) + "\n")
