"""Shared fixtures. Nothing here touches the network or the developer's real .env."""

from __future__ import annotations

from typing import Any

import pytest

from interview_bruder.config import Settings
from interview_bruder.llm import pricing

_MANAGED_ENV = (
    "OPENROUTER_API_KEY",
    "OPENROUTER_BASE_URL",
    "OPENROUTER_APP_URL",
    "OPENROUTER_APP_TITLE",
    "MODEL_DEFAULT",
    "MAX_RETRIES",
    "MAX_OUTPUT_TOKENS",
    "REQUEST_TIMEOUT_S",
)


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    """Your shell exports a real key. The suite must not notice, or CI will disagree."""
    for name in _MANAGED_ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _clear_price_cache():
    pricing.reset_price_cache()
    yield
    pricing.reset_price_cache()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        openrouter_api_key="sk-or-v1-test",
        openrouter_base_url="https://openrouter.ai/api/v1",
        model_default="openai/gpt-5-mini",
        max_retries=2,
        retry_base_delay_s=0.5,
        retry_max_delay_s=8.0,
        max_output_tokens=256,
        request_timeout_s=5.0,
        _env_file=None,
    )


class RecordingSleeper:
    """Stands in for time.sleep so retry tests assert on delays without spending them."""

    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def sleeper() -> RecordingSleeper:
    return RecordingSleeper()


def completion_payload(
    text: str = "Hello.",
    *,
    model: str = "openai/gpt-5-mini",
    prompt_tokens: int = 120,
    completion_tokens: int = 30,
    cached_tokens: int = 0,
    reasoning_tokens: int = 0,
    finish_reason: str = "stop",
    cost: float | None = None,
) -> dict[str, Any]:
    """A realistic OpenRouter chat-completion body."""
    usage: dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "prompt_tokens_details": {"cached_tokens": cached_tokens},
        "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
    }
    if cost is not None:
        usage["cost"] = cost
    return {
        "id": "gen-abc123",
        "object": "chat.completion",
        "created": 1_750_000_000,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": finish_reason,
            }
        ],
        "usage": usage,
    }


MODELS_PAYLOAD: dict[str, Any] = {
    "data": [
        {
            "id": "openai/gpt-5-mini",
            "context_length": 400_000,
            "pricing": {
                "prompt": "0.00000025",
                "completion": "0.000002",
                "request": "0",
                "input_cache_read": "0.000000025",
            },
        },
        {
            "id": "openai/gpt-5",
            "context_length": 400_000,
            "pricing": {"prompt": "0.00000125", "completion": "0.00001", "request": "0"},
        },
        {
            # The auto-router quotes -1: dynamic, not free.
            "id": "openrouter/auto",
            "pricing": {"prompt": "-1", "completion": "-1"},
        },
        {
            # Malformed rows happen. They must not take the whole book down.
            "id": "broken/model",
            "pricing": {"prompt": "not-a-number", "completion": "0.001"},
        },
    ]
}

# --- M6 additions -----------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_network():
    """Fail loudly on any HTTP request no test explicitly mocked.

    "Zero network in the test suite" was a promise from M2. Left as a convention it holds
    until someone forgets a decorator — then one test quietly calls a paid API and the
    suite is slow, flaky, and expensive for reasons nobody can find. respx raises on an
    unmatched request, turning the convention into a guarantee.
    """
    import respx

    with respx.mock(assert_all_called=False):
        yield


# --- M3 additions -----------------------------------------------------------------

SAMPLE_JOB_DESCRIPTION = """Senior Python Engineer — Acme Payments, Madrid (hybrid, 3 days on site)

About the role
We are looking for a Senior Python Engineer to own the backend services behind our
payments platform. You will work with a small team on high-volume transaction processing.

Requirements
- 5+ years of professional Python experience
- Strong experience with FastAPI or Django REST Framework
- You must have production experience with PostgreSQL and query optimisation
- Solid understanding of Docker and CI/CD pipelines
- Excellent written English

Nice to have
- Experience with Kafka or another event streaming platform
- Exposure to the payments or fintech domain is a plus
- AWS certification would be ideal

What we offer
Competitive salary, 25 days holiday, and a learning budget.
"""

VALID_ANALYSIS: dict[str, Any] = {
    "role_title": "Senior Python Engineer",
    "company": "Acme Payments",
    "seniority": "senior",
    "remote_policy": "hybrid",
    "location": "Madrid",
    "compensation": None,
    "summary": "Backend ownership of a high-volume payments platform in a small team.",
    "requirements": [
        {
            "text": "Five or more years of professional Python experience.",
            "kind": "must_have",
            "category": "experience",
            "keywords": ["python"],
            "evidence_quote": "5+ years of professional Python experience",
        },
        {
            "text": "Experience with Kafka or similar event streaming.",
            "kind": "nice_to_have",
            "category": "technical",
            "keywords": ["kafka"],
            "evidence_quote": "Experience with Kafka or another event streaming platform",
        },
    ],
    "responsibilities": ["Own the backend services behind the payments platform."],
    "ats_keywords": ["python", "fastapi", "postgresql", "docker"],
    "red_flags": [],
    "likely_interview_topics": ["High-volume transaction processing"],
}
