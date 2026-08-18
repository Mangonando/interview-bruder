"""Usage and LLMResponse dataclass behaviour."""

from __future__ import annotations

from decimal import Decimal

from interview_bruder.llm.types import LLMResponse, Usage


def test_usage_total_tokens():
    u = Usage(prompt_tokens=100, completion_tokens=50)
    assert u.total_tokens == 150


def test_usage_billable_prompt_excludes_cache():
    u = Usage(prompt_tokens=100, cached_prompt_tokens=40)
    assert u.billable_prompt_tokens == 60


def test_usage_billable_clamps_at_zero():
    # cached > prompt should never happen in practice, but must not go negative
    u = Usage(prompt_tokens=10, cached_prompt_tokens=20)
    assert u.billable_prompt_tokens == 0


def test_usage_add():
    a = Usage(prompt_tokens=100, completion_tokens=50, calls=1)
    b = Usage(prompt_tokens=200, completion_tokens=80, calls=1)
    total = a + b
    assert total.prompt_tokens == 300
    assert total.completion_tokens == 130
    assert total.calls == 2


def test_usage_add_returns_not_implemented_for_wrong_type():
    u = Usage()
    assert u.__add__("not a usage") is NotImplemented


def test_llm_response_truncated():
    r = LLMResponse(text="cut", usage=Usage(), model="m", latency_s=0.1, finish_reason="length")
    assert r.truncated is True


def test_llm_response_not_truncated():
    r = LLMResponse(text="ok", usage=Usage(), model="m", latency_s=0.1, finish_reason="stop")
    assert r.truncated is False


def test_llm_response_cost_usd_prefers_reported():
    r = LLMResponse(
        text="ok",
        usage=Usage(),
        model="m",
        latency_s=0.1,
        estimated_cost_usd=Decimal("0.001"),
        reported_cost_usd=Decimal("0.002"),
    )
    assert r.cost_usd == Decimal("0.002")


def test_llm_response_cost_usd_falls_back_to_estimate():
    r = LLMResponse(
        text="ok",
        usage=Usage(),
        model="m",
        latency_s=0.1,
        estimated_cost_usd=Decimal("0.001"),
        reported_cost_usd=None,
    )
    assert r.cost_usd == Decimal("0.001")


def test_llm_response_with_cost():
    r = LLMResponse(text="ok", usage=Usage(), model="m", latency_s=0.1)
    r2 = r.with_cost(Decimal("0.005"))
    assert r2.estimated_cost_usd == Decimal("0.005")
    assert r.estimated_cost_usd is None  # original unchanged (frozen)
