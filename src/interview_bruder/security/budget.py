"""Per-session LLM spend limits.

SessionBudget lives in st.session_state (created by ui/bootstrap.py). Limits are
checked *before* the call and recorded *after*. clamp_output_tokens lowers max_tokens
so the session token ceiling is never exceeded mid-stream.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from interview_bruder.config import Settings
from interview_bruder.llm.types import Usage


class BudgetExceeded(RuntimeError):
    """A session ceiling was reached. The message is safe to show directly in the UI."""


@dataclass
class SessionBudget:
    """Mutable spend tracker. Updated after every successful pipeline call."""

    max_calls: int
    max_tokens: int
    max_cost_usd: float | None

    calls: int = field(default=0)
    tokens: int = field(default=0)
    cost_usd: Decimal = field(default_factory=lambda: Decimal(0))

    @classmethod
    def from_settings(cls, settings: Settings) -> SessionBudget:
        return cls(
            max_calls=settings.session_max_calls,
            max_tokens=settings.session_max_tokens,
            max_cost_usd=settings.session_max_cost_usd,
        )

    def check(self, *, planned_calls: int = 0, planned_tokens: int = 0) -> None:
        """Raise BudgetExceeded if any ceiling has already been reached.

        planned_calls and planned_tokens are lookahead values: they let you check whether
        the *next* pipeline operation would exceed the budget before making any API calls.
        """
        if self.calls + planned_calls >= self.max_calls:
            raise BudgetExceeded(
                f"Session limit reached: {self.calls} calls used "
                f"(max {self.max_calls}). Reload the page to start a new session."
            )
        if self.tokens + planned_tokens >= self.max_tokens:
            raise BudgetExceeded(
                f"Session token limit reached: {self.tokens:,} tokens used "
                f"(max {self.max_tokens:,}). Reload the page to start a new session."
            )
        if self.max_cost_usd is not None and self.cost_usd >= Decimal(str(self.max_cost_usd)):
            raise BudgetExceeded(
                f"Session cost limit reached: ${self.cost_usd:.4f} spent "
                f"(max ${self.max_cost_usd:.2f}). Reload the page to start a new session."
            )

    def record(self, usage: Usage, cost: Decimal | None = None) -> None:
        """Add usage counters after a successful call."""
        self.calls += usage.calls
        self.tokens += usage.total_tokens
        if cost is not None:
            self.cost_usd += cost

    def clamp_output_tokens(self, requested: int) -> int:
        """Lower requested max_tokens so session token budget is not overshot."""
        remaining = self.max_tokens - self.tokens
        return min(requested, max(1, remaining))
