"""Token estimation and history trimming, without a tokeniser dependency.

`tiktoken` is not in this stack, and adding it would mean shipping a vocabulary file and a
Rust wheel to solve a problem that a ratio solves well enough. The estimate here is
characters divided by a ratio, and — this is the part that makes it defensible — the ratio
calibrates itself. Every real response reports `usage.prompt_tokens` for a message list
whose exact character count is known, so after one call the app is measuring rather than
guessing.

The default of 3.8 characters per token is deliberately below the usual English figure of
roughly 4.0. Underestimating the ratio overestimates the token count, and for a budget
that is the safe direction to be wrong in.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

# Conservative on purpose: a low ratio means a high token estimate.
DEFAULT_CHARS_PER_TOKEN = 3.8
# Role labels and message framing cost tokens that the content does not account for.
PER_MESSAGE_OVERHEAD = 4
# Bounds on calibration, so one weird response cannot poison the estimate.
MIN_RATIO = 2.0
MAX_RATIO = 6.0
# Weight given to a new observation. Low, so the ratio moves but does not lurch.
CALIBRATION_WEIGHT = 0.25


def estimate_tokens(text: str, *, chars_per_token: float = DEFAULT_CHARS_PER_TOKEN) -> int:
    """Estimated token count for a string. Never returns 0 for non-empty input."""
    if not text:
        return 0
    return max(1, round(len(text) / max(chars_per_token, MIN_RATIO)))


def estimate_message_tokens(
    messages: Sequence[Mapping[str, Any]], *, chars_per_token: float = DEFAULT_CHARS_PER_TOKEN
) -> int:
    """Estimated prompt tokens for a message list, including per-message framing."""
    total = 0
    for message in messages:
        content = str(message.get("content") or "")
        total += estimate_tokens(content, chars_per_token=chars_per_token) + PER_MESSAGE_OVERHEAD
    return total


def calibrate_ratio(
    messages: Sequence[Mapping[str, Any]],
    observed_prompt_tokens: int,
    *,
    current: float = DEFAULT_CHARS_PER_TOKEN,
    weight: float = CALIBRATION_WEIGHT,
) -> float:
    """Refine the ratio from one real response, smoothed and clamped.

    `observed_prompt_tokens` came back from the API for exactly these messages, so the
    true ratio for this content is characters / (tokens - framing). Blended into the
    current value rather than replacing it, because a single short exchange is a noisy
    sample and the framing overhead is itself an approximation.
    """
    if observed_prompt_tokens <= 0:
        return current
    characters = sum(len(str(m.get("content") or "")) for m in messages)
    payload_tokens = observed_prompt_tokens - PER_MESSAGE_OVERHEAD * len(messages)
    if characters <= 0 or payload_tokens <= 0:
        return current
    measured = characters / payload_tokens
    blended = current * (1 - weight) + measured * weight
    return min(max(blended, MIN_RATIO), MAX_RATIO)


@dataclass(frozen=True)
class TrimResult:
    """The message list that fits, and what it cost to make it fit."""

    messages: list[dict[str, Any]]
    dropped: int
    estimated_tokens: int
    max_tokens: int
    chars_per_token: float = DEFAULT_CHARS_PER_TOKEN

    @property
    def was_trimmed(self) -> bool:
        return self.dropped > 0

    @property
    def over_budget(self) -> bool:
        """True when the system message plus the newest turn alone exceed the budget.

        Not a bug — those two are undroppable by design. It means the guard's input cap is
        set too high relative to the context budget, and the caller should say so rather
        than silently sending an oversized request.
        """
        return self.estimated_tokens > self.max_tokens


def trim_history(
    system: Mapping[str, Any],
    history: Sequence[Mapping[str, Any]],
    latest: Mapping[str, Any],
    *,
    max_tokens: int,
    chars_per_token: float = DEFAULT_CHARS_PER_TOKEN,
    note_template: str = "[{count} earlier exchange(s) omitted to stay within the context budget.]",
) -> TrimResult:
    """Fit `system + history + latest` into `max_tokens`, dropping the oldest turns first.

    Three rules, each there because the obvious alternative is worse:

    1. The system message is never dropped. It carries the persona, the schema, and the
       instruction hierarchy. An interview without it is a different application.
    2. The newest turn is never dropped. If a single answer will not fit, it goes anyway
       and the estimate reports the overflow. The guard's length cap prevents that case.
    3. Turns are dropped in pairs, oldest first. Dropping one half of an exchange leaves
       an answer with no question, and the model reads the transcript as incoherent.

    A one-line note replaces what was dropped — not a summary, because a summary means
    another call per turn.
    """
    fixed = estimate_message_tokens([system, latest], chars_per_token=chars_per_token)
    # The omission note costs tokens too. Reserving worst case up front stops the
    # result from overshooting the cap by exactly the size of its own explanation.
    if history:
        fixed += (
            estimate_tokens(
                note_template.format(count=len(history)), chars_per_token=chars_per_token
            )
            + PER_MESSAGE_OVERHEAD
        )
    remaining = max_tokens - fixed

    kept: list[Mapping[str, Any]] = []
    # Walk backwards in pairs so recency wins and exchanges stay intact.
    index = len(history)
    while index > 0:
        start = max(index - 2, 0)
        chunk = list(history[start:index])
        cost = estimate_message_tokens(chunk, chars_per_token=chars_per_token)
        if cost > remaining:
            break
        kept = chunk + kept
        remaining -= cost
        index = start

    dropped = len(history) - len(kept)
    messages: list[dict[str, Any]] = [dict(system)]
    if dropped:
        messages.append({"role": "user", "content": note_template.format(count=dropped)})
    messages.extend(dict(message) for message in kept)
    messages.append(dict(latest))

    return TrimResult(
        messages=messages,
        dropped=dropped,
        estimated_tokens=estimate_message_tokens(messages, chars_per_token=chars_per_token),
        max_tokens=max_tokens,
        chars_per_token=chars_per_token,
    )


@dataclass
class ContextBudget:
    """A per-session, self-calibrating view of how much context fits.

    Held in session state alongside the transcript. Mutable because calibration is the
    whole point: the ratio it starts with is a guess and the ratio it ends with is a
    measurement.
    """

    max_prompt_tokens: int = 12_000
    chars_per_token: float = field(default=DEFAULT_CHARS_PER_TOKEN)
    observations: int = 0
    last_estimated: int = 0
    last_observed: int = 0

    def trim(
        self,
        system: Mapping[str, Any],
        history: Sequence[Mapping[str, Any]],
        latest: Mapping[str, Any],
    ) -> TrimResult:
        result = trim_history(
            system,
            history,
            latest,
            max_tokens=self.max_prompt_tokens,
            chars_per_token=self.chars_per_token,
        )
        self.last_estimated = result.estimated_tokens
        return result

    def observe(self, messages: Sequence[Mapping[str, Any]], prompt_tokens: int) -> None:
        """Feed a real prompt-token count back in."""
        if prompt_tokens <= 0:
            return
        self.chars_per_token = calibrate_ratio(
            messages, prompt_tokens, current=self.chars_per_token
        )
        self.observations += 1
        self.last_observed = prompt_tokens

    @property
    def estimate_error(self) -> float | None:
        """Signed relative error of the last estimate. Worth showing in the Dev Lab."""
        if not self.last_observed:
            return None
        return (self.last_estimated - self.last_observed) / self.last_observed
