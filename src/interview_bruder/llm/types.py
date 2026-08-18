"""Transport-level types shared by client.py and pricing.py.

These describe *how a call went*, not *what the model said*. Contracts for model output
live in schemas.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class Usage:
    """Token counts for one call.

    Two containment rules, both easy to get wrong and both worth stating:
      * `cached_prompt_tokens` is a subset of `prompt_tokens`.
      * `reasoning_tokens` is a subset of `completion_tokens`.
    Adding either on top of its parent double-counts and inflates your cost display.
    """

    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_prompt_tokens: int = 0
    reasoning_tokens: int = 0
    calls: int = 1

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def billable_prompt_tokens(self) -> int:
        """Prompt tokens charged at full rate, i.e. everything that was not a cache hit."""
        return max(self.prompt_tokens - self.cached_prompt_tokens, 0)

    def __add__(self, other: Usage) -> Usage:
        """Accumulate across a session. M4's token budget leans on this."""
        if not isinstance(other, Usage):
            return NotImplemented
        return Usage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            cached_prompt_tokens=self.cached_prompt_tokens + other.cached_prompt_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
            calls=self.calls + other.calls,
        )


@dataclass(frozen=True)
class ModelPrice:
    """One row of OpenRouter's price list, in USD **per token**."""

    model_id: str
    prompt: Decimal
    completion: Decimal
    request: Decimal = Decimal(0)
    cache_read: Decimal | None = None
    context_length: int | None = None


@dataclass(frozen=True)
class LLMResponse:
    """Everything one completion produced. A superset of the planned `(text, usage)`."""

    text: str
    usage: Usage
    model: str
    latency_s: float
    attempts: int = 1
    finish_reason: str | None = None
    estimated_cost_usd: Decimal | None = None
    reported_cost_usd: Decimal | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def truncated(self) -> bool:
        """True when the model hit max_tokens. Schema parsing in M3 will fail here first."""
        return self.finish_reason == "length"

    @property
    def cost_usd(self) -> Decimal | None:
        """Provider-reported cost if we got one, else our own estimate, else None."""
        if self.reported_cost_usd is not None:
            return self.reported_cost_usd
        return self.estimated_cost_usd

    def with_cost(self, estimated: Decimal | None) -> LLMResponse:
        return replace(self, estimated_cost_usd=estimated)
