"""Session budget: ceiling checks, recording, and token clamping."""

from __future__ import annotations

from decimal import Decimal

import pytest

from interview_bruder.llm.types import Usage
from interview_bruder.security.budget import BudgetExceeded, SessionBudget


def _budget(**kwargs) -> SessionBudget:
    defaults = {"max_calls": 10, "max_tokens": 100_000, "max_cost_usd": 1.00}
    defaults.update(kwargs)
    return SessionBudget(**defaults)


def _usage(calls: int = 1, prompt: int = 100, completion: int = 50) -> Usage:
    return Usage(prompt_tokens=prompt, completion_tokens=completion, calls=calls)


# --- check() raises when ceiling already reached ----------------------------------


def test_call_ceiling_raises():
    b = _budget(max_calls=2)
    b.calls = 2
    with pytest.raises(BudgetExceeded, match="calls used"):
        b.check()


def test_token_ceiling_raises():
    b = _budget(max_tokens=500)
    b.tokens = 500
    with pytest.raises(BudgetExceeded, match="token limit"):
        b.check()


def test_cost_ceiling_raises():
    b = _budget(max_cost_usd=0.10)
    b.cost_usd = Decimal("0.10")
    with pytest.raises(BudgetExceeded, match="cost limit"):
        b.check()


def test_no_cost_ceiling_never_raises_on_cost():
    b = _budget(max_cost_usd=None)
    b.cost_usd = Decimal("999")
    b.check()  # must not raise


def test_check_passes_when_under_all_limits():
    b = _budget(max_calls=10, max_tokens=100_000, max_cost_usd=1.00)
    b.calls = 5
    b.tokens = 50_000
    b.cost_usd = Decimal("0.50")
    b.check()  # no exception


# --- record() accumulates ---------------------------------------------------------


def test_record_accumulates_calls_and_tokens():
    b = _budget()
    b.record(_usage(calls=1, prompt=100, completion=50))
    assert b.calls == 1
    assert b.tokens == 150


def test_record_accumulates_cost():
    b = _budget()
    b.record(_usage(), cost=Decimal("0.01"))
    b.record(_usage(), cost=Decimal("0.02"))
    assert b.cost_usd == Decimal("0.03")


def test_record_without_cost_does_not_change_cost():
    b = _budget()
    b.record(_usage())
    assert b.cost_usd == Decimal(0)


# --- clamp_output_tokens() --------------------------------------------------------


def test_clamp_reduces_requested_when_near_ceiling():
    b = _budget(max_tokens=1000)
    b.tokens = 800
    assert b.clamp_output_tokens(500) == 200


def test_clamp_is_noop_when_far_from_ceiling():
    b = _budget(max_tokens=100_000)
    b.tokens = 100
    assert b.clamp_output_tokens(4000) == 4000


def test_clamp_returns_at_least_one():
    b = _budget(max_tokens=100)
    b.tokens = 100
    assert b.clamp_output_tokens(500) == 1
