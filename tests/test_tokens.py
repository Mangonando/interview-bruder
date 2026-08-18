"""Token estimation, history trimming, and ContextBudget calibration."""

from __future__ import annotations

import pytest

from interview_bruder.llm.tokens import (
    DEFAULT_CHARS_PER_TOKEN,
    MAX_RATIO,
    MIN_RATIO,
    ContextBudget,
    TrimResult,
    calibrate_ratio,
    estimate_message_tokens,
    estimate_tokens,
    trim_history,
)

SYSTEM = {"role": "system", "content": "You are an interviewer."}
LATEST = {"role": "user", "content": "My answer to the last question."}


def history(n: int) -> list[dict]:
    """Alternating user/assistant turns."""
    turns = []
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        turns.append({"role": role, "content": f"Turn {i}: some content here."})
    return turns


# estimate_tokens


def test_estimate_tokens_empty_string():
    assert estimate_tokens("") == 0


def test_estimate_tokens_non_empty_never_zero():
    assert estimate_tokens("x") >= 1


def test_estimate_tokens_scales_with_length():
    short = estimate_tokens("hello")
    long = estimate_tokens("hello " * 100)
    assert long > short


def test_estimate_tokens_custom_ratio():
    text = "a" * 100
    low_ratio = estimate_tokens(text, chars_per_token=2.0)
    high_ratio = estimate_tokens(text, chars_per_token=5.0)
    assert low_ratio > high_ratio


# estimate_message_tokens


def test_estimate_message_tokens_empty_list():
    assert estimate_message_tokens([]) == 0


def test_estimate_message_tokens_adds_overhead():
    msg = {"role": "user", "content": "hello"}
    total = estimate_message_tokens([msg])
    content_only = estimate_tokens("hello")
    assert total > content_only


def test_estimate_message_tokens_scales_with_count():
    one = estimate_message_tokens([{"role": "user", "content": "text"}])
    two = estimate_message_tokens(
        [{"role": "user", "content": "text"}, {"role": "assistant", "content": "text"}]
    )
    assert two > one


# calibrate_ratio


def test_calibrate_ratio_returns_current_on_zero_tokens():
    result = calibrate_ratio([], 0, current=3.8)
    assert result == 3.8


def test_calibrate_ratio_clamps_to_min():
    msgs = [{"role": "user", "content": "x" * 100}]
    result = calibrate_ratio(msgs, 10_000, current=3.8)
    assert result >= MIN_RATIO


def test_calibrate_ratio_clamps_to_max():
    msgs = [{"role": "user", "content": "x" * 10_000}]
    result = calibrate_ratio(msgs, 1, current=3.8)
    assert result <= MAX_RATIO


def test_calibrate_ratio_moves_toward_measured():
    msgs = [{"role": "user", "content": "a" * 800}]
    # 800 chars / (200 - 4 overhead) tokens ≈ 4.08, above default 3.8
    result = calibrate_ratio(msgs, 200, current=DEFAULT_CHARS_PER_TOKEN)
    assert result > DEFAULT_CHARS_PER_TOKEN


# trim_history


def test_trim_history_all_fits():
    result = trim_history(SYSTEM, history(4), LATEST, max_tokens=10_000)
    assert result.dropped == 0
    assert not result.was_trimmed


def test_trim_history_drops_oldest_first():
    result = trim_history(SYSTEM, history(20), LATEST, max_tokens=150)
    assert result.dropped > 0
    # The last message before LATEST should be the most recent history turn
    second_to_last = result.messages[-2]
    assert "Turn" in second_to_last["content"]


def test_exchanges_are_dropped_in_pairs():
    """Half an exchange reads as incoherent, not as shortened."""
    for cap in (600, 900, 1200, 1800, 2400):
        result = trim_history(SYSTEM, history(20), LATEST, max_tokens=cap)
        assert result.dropped % 2 == 0, f"orphaned a turn at cap={cap}"


def test_the_note_cost_is_reserved_so_the_result_fits():
    """Otherwise the output overshoots the cap by exactly the size of its own explanation."""
    for cap in (400, 700, 900, 1500, 3000):
        result = trim_history(SYSTEM, history(20), LATEST, max_tokens=cap)
        if not result.over_budget:
            assert result.estimated_tokens <= cap, f"overshot at cap={cap}"


def test_trimming_by_tokens_is_not_trimming_by_count():
    """The same number of messages can be wildly different context."""
    terse = [{"role": "user", "content": "yes"} for _ in range(20)]
    verbose = [{"role": "user", "content": "words " * 200} for _ in range(20)]
    cap = 2000
    assert trim_history(SYSTEM, terse, LATEST, max_tokens=cap).dropped == 0
    assert trim_history(SYSTEM, verbose, LATEST, max_tokens=cap).dropped > 0


def test_system_message_is_never_dropped():
    result = trim_history(SYSTEM, history(20), LATEST, max_tokens=200)
    assert result.messages[0]["role"] == "system"
    assert SYSTEM["content"] in result.messages[0]["content"]


def test_latest_message_is_always_last():
    result = trim_history(SYSTEM, history(20), LATEST, max_tokens=200)
    assert result.messages[-1]["content"] == LATEST["content"]


def test_omission_note_appears_when_dropped():
    result = trim_history(SYSTEM, history(20), LATEST, max_tokens=300)
    if result.dropped:
        note_messages = [m for m in result.messages if "omitted" in m.get("content", "")]
        assert len(note_messages) == 1


def test_over_budget_flag():
    tiny_system = {"role": "system", "content": "x" * 10_000}
    result = trim_history(tiny_system, [], LATEST, max_tokens=100)
    assert result.over_budget


def test_empty_history_no_note():
    result = trim_history(SYSTEM, [], LATEST, max_tokens=10_000)
    assert result.dropped == 0
    note_messages = [m for m in result.messages if "omitted" in m.get("content", "")]
    assert len(note_messages) == 0


def test_trim_result_is_frozen():
    result = trim_history(SYSTEM, [], LATEST, max_tokens=1000)
    with pytest.raises((AttributeError, TypeError)):
        result.dropped = 99  # type: ignore[misc]


# ContextBudget


def test_context_budget_trim_delegates():
    budget = ContextBudget(max_prompt_tokens=10_000)
    result = budget.trim(SYSTEM, [], LATEST)
    assert isinstance(result, TrimResult)


def test_context_budget_observe_calibrates():
    budget = ContextBudget()
    initial = budget.chars_per_token
    msgs = [{"role": "user", "content": "a" * 500}]
    budget.observe(msgs, 200)
    assert budget.chars_per_token != initial
    assert budget.observations == 1


def test_context_budget_estimate_error_none_before_observation():
    budget = ContextBudget()
    assert budget.estimate_error is None


def test_context_budget_estimate_error_after_observation():
    budget = ContextBudget()
    budget.last_estimated = 110
    budget.last_observed = 100
    assert budget.estimate_error == pytest.approx(0.1)
