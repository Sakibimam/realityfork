from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import AsyncOpenAI

BASE_URL = "https://api.fireworks.ai/inference/v1"
MODEL = "auto"

# Fallback rates only used if the provider response carries no cost field.
_FALLBACK_IN_PER_MTOK = 0.90
_FALLBACK_OUT_PER_MTOK = 0.90


@dataclass
class Usage:
    prompt: int = 0
    completion: int = 0
    total: int = 0
    cost_usd: float = 0.0
    model: str | None = None
    calls: int = 0
    models: dict[str, int] = field(default_factory=dict)

    def add(self, other: "Usage") -> None:
        self.prompt += other.prompt
        self.completion += other.completion
        self.total += other.total
        self.cost_usd += other.cost_usd
        self.calls += other.calls
        if other.model:
            self.model = other.model
        for name, count in other.models.items():
            self.models[name] = self.models.get(name, 0) + count

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt": self.prompt,
            "completion": self.completion,
            "total": self.total,
            "cost_usd": round(self.cost_usd, 6),
            "model": self.model,
            "calls": self.calls,
            "models": dict(self.models),
        }


def load_env() -> None:
    env = os.environ.get("NEXUS_KEY")
    if env:
        return
    here = Path(__file__).resolve()
    for parent in [here.parent, *here.parents]:
        candidate = parent / ".env"
        if candidate.is_file():
            load_dotenv(candidate)
            break


def get_client() -> AsyncOpenAI:
    load_env()
    key = os.environ.get("NEXUS_KEY")
    if not key:
        raise RuntimeError("NEXUS_KEY is not set (expected in repo .env)")
    return AsyncOpenAI(base_url=BASE_URL, api_key=key, max_retries=4, timeout=90.0)


def usage_from_response(resp: Any) -> Usage:
    served = getattr(resp, "model", None)
    served = str(served) if served else None
    models = {served: 1} if served else {}
    u = getattr(resp, "usage", None)
    if u is None:
        return Usage(model=served, calls=1, models=models)
    prompt = int(getattr(u, "prompt_tokens", 0) or 0)
    completion = int(getattr(u, "completion_tokens", 0) or 0)
    total = int(getattr(u, "total_tokens", prompt + completion) or 0)
    cost = getattr(u, "cost", None)
    if cost is None:
        extra = getattr(u, "model_extra", None) or {}
        cost = extra.get("cost")
    if cost is None:
        cost = (prompt / 1e6) * _FALLBACK_IN_PER_MTOK + (completion / 1e6) * _FALLBACK_OUT_PER_MTOK
    return Usage(
        prompt=prompt,
        completion=completion,
        total=total,
        cost_usd=float(cost),
        model=served,
        calls=1,
        models=models,
    )


def parse_json(text: str) -> Any:
    """Extract the first JSON object/array from a model reply, tolerating fences and prose."""
    if not text:
        raise ValueError("empty model reply")
    s = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", s, re.S)
    if fence:
        s = fence.group(1).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(s):
        if ch in "[{":
            try:
                obj, _ = dec.raw_decode(s[i:])
                return obj
            except json.JSONDecodeError:
                continue
    raise ValueError(f"no JSON found in model reply: {s[:200]!r}")


async def chat_json(
    client: AsyncOpenAI,
    system: str,
    user: str,
    temperature: float = 0.4,
    max_tokens: int = 6000,
    extra_body: dict[str, Any] | None = None,
) -> tuple[Any, Usage]:
    usage = Usage()
    last_err: Exception | None = None
    for attempt in range(3):
        kwargs: dict[str, Any] = {}
        if extra_body:
            kwargs["extra_body"] = extra_body
        resp = await client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=temperature,
            max_tokens=max_tokens if extra_body else min(max_tokens * (1 + attempt), 6000),
            **kwargs,
        )
        usage.add(usage_from_response(resp))
        text = (resp.choices[0].message.content or "").strip()
        if not text:
            last_err = ValueError("empty model reply")
            continue
        try:
            return parse_json(text), usage
        except ValueError as e:
            last_err = e
    raise last_err or ValueError("empty model reply")
