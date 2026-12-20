from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class Hypothesis:
    id: str
    category: str
    statement: str
    queries: list[dict[str, Any]] = field(default_factory=list)
    verdict: str = "unknown"
    evidence: list[dict[str, Any]] = field(default_factory=list)
    model: str | None = None
    latency_ms: int = 0
    tokens: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TournamentResult:
    id: str
    anomaly: dict[str, Any]
    hypotheses: list[Hypothesis]
    tokens: dict[str, int] = field(default_factory=lambda: {"prompt": 0, "completion": 0, "total": 0})
    cost_usd: float = 0.0
    wall_clock_ms: int = 0
    rounds: int = 1
    model: str = "auto"
    models: dict[str, int] = field(default_factory=dict)
    llm_calls: int = 0
    deduped: int = 0
    early_stopped: bool = False
    timed_out: bool = False
    abstained: bool = False
    abstain_reason: str | None = None

    def counts(self) -> dict[str, int]:
        out = {"survived": 0, "rejected": 0, "unknown": 0}
        for h in self.hypotheses:
            out[h.verdict] = out.get(h.verdict, 0) + 1
        return out

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["counts"] = self.counts()
        return d
