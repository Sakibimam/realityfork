"""Meter real LLM token usage and cost by wrapping the OpenAI client.

Fireworks' OpenAI-compatible responses carry `usage` including a `cost` field
(USD). We record every chat completion / response call made inside the meter,
regardless of which module issues it, so tournament and baseline numbers come
from the same source: the provider's own usage report.
"""
from __future__ import annotations

import threading
from typing import Any


def _usage_dict(resp: Any) -> dict[str, Any] | None:
    usage = getattr(resp, "usage", None)
    if usage is None and isinstance(resp, dict):
        usage = resp.get("usage")
    if usage is None:
        return None
    get = usage.get if isinstance(usage, dict) else (lambda k, d=None: getattr(usage, k, d))
    model = getattr(resp, "model", None)
    if model is None and isinstance(resp, dict):
        model = resp.get("model")
    return {
        "model": model,
        "prompt_tokens": int(get("prompt_tokens", 0) or 0),
        "completion_tokens": int(get("completion_tokens", 0) or 0),
        "total_tokens": int(get("total_tokens", 0) or 0),
        "cost": get("cost", None),
    }


class LLMUsageMeter:
    """Context manager accumulating usage across all OpenAI client calls."""

    def __init__(self) -> None:
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0
        self.cost_usd = 0.0
        self.cost_known = True
        self.models: dict[str, int] = {}
        self._lock = threading.Lock()
        self._patches: list[tuple[Any, str, Any]] = []

    def record(self, resp: Any) -> Any:
        u = _usage_dict(resp)
        if u is not None:
            with self._lock:
                self.calls += 1
                self.prompt_tokens += u["prompt_tokens"]
                self.completion_tokens += u["completion_tokens"]
                self.total_tokens += u["total_tokens"]
                if u["cost"] is None:
                    self.cost_known = False
                else:
                    self.cost_usd += float(u["cost"])
                if u["model"]:
                    self.models[u["model"]] = self.models.get(u["model"], 0) + 1
        return resp

    def _wrap(self, owner: Any, attr: str) -> None:
        original = getattr(owner, attr)
        meter = self

        if attr == "create" and getattr(original, "__self__", None) is not None:
            # Bound method on an instance: patch the instance attribute.
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                res = original(*args, **kwargs)
                if hasattr(res, "__await__"):
                    async def _await() -> Any:
                        return meter.record(await res)
                    return _await()
                return meter.record(res)
        else:
            def wrapper(*args: Any, **kwargs: Any) -> Any:  # type: ignore[misc]
                res = original(*args, **kwargs)
                if hasattr(res, "__await__"):
                    async def _await() -> Any:
                        return meter.record(await res)
                    return _await()
                return meter.record(res)
        setattr(owner, attr, wrapper)
        self._patches.append((owner, attr, original))

    def __enter__(self) -> "LLMUsageMeter":
        from openai.resources.chat.completions import AsyncCompletions, Completions
        from openai.resources.responses import AsyncResponses, Responses

        self._wrap(Completions, "create")
        self._wrap(AsyncCompletions, "create")
        self._wrap(Responses, "create")
        self._wrap(AsyncResponses, "create")
        return self

    def __exit__(self, *exc: Any) -> None:
        for owner, attr, original in reversed(self._patches):
            try:
                setattr(owner, attr, original)
            except Exception:
                pass
        self._patches.clear()

    def summary(self) -> dict[str, Any]:
        return {
            "llm_calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": round(self.cost_usd, 6) if self.cost_known else None,
            "cost_source": "provider_usage.cost" if self.cost_known and self.calls else "unavailable",
            "models": dict(self.models),
        }
