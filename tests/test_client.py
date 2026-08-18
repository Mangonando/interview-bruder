"""Client behaviour, entirely offline. respx intercepts httpx, which is what the SDK uses."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest
import respx
from conftest import MODELS_PAYLOAD, completion_payload

from interview_bruder.llm.client import (
    LLMAuthError,
    LLMBadRequest,
    LLMBadResponse,
    LLMClient,
    LLMServerError,
)
from interview_bruder.llm.pricing import PriceBook, parse_models_payload

CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"


@respx.mock
def test_success_returns_text_and_usage(settings, sleeper):
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200, json=completion_payload("Yes, ship it.", cached_tokens=40, reasoning_tokens=12)
        )
    )
    result = LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    assert result.text == "Yes, ship it."
    assert result.usage.prompt_tokens == 120
    assert result.usage.completion_tokens == 30
    assert result.usage.cached_prompt_tokens == 40
    assert result.usage.reasoning_tokens == 12
    assert result.usage.billable_prompt_tokens == 80
    assert result.usage.total_tokens == 150  # reasoning is inside completion, never added on top
    assert result.attempts == 1
    assert result.truncated is False
    assert route.call_count == 1
    assert sleeper.calls == []


@respx.mock
def test_temperature_omitted_unless_asked(settings, sleeper):
    """gpt-5 rejects a non-default temperature with a 400, so we must not send one by default."""
    route = respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=completion_payload()))
    LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    body = respx.calls.last.request.content.decode()
    assert '"temperature"' not in body
    assert '"max_tokens":256' in body.replace(" ", "")
    assert route.call_count == 1


@respx.mock
def test_attribution_headers_are_sent(sleeper, settings):
    tuned = settings.model_copy(
        update={"openrouter_app_url": "http://localhost:8501", "openrouter_app_title": "IB"}
    )
    respx.post(CHAT_URL).mock(return_value=httpx.Response(200, json=completion_payload()))
    LLMClient(tuned, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    headers = respx.calls.last.request.headers
    assert headers["http-referer"] == "http://localhost:8501"
    assert headers["x-title"] == "IB"


@respx.mock
def test_retries_on_429_and_honours_retry_after(settings, sleeper):
    route = respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "0.25"}, json={"error": "slow down"}),
            httpx.Response(200, json=completion_payload("Recovered.")),
        ]
    )
    result = LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    assert result.text == "Recovered."
    assert result.attempts == 2
    assert route.call_count == 2
    assert sleeper.calls == [0.25]  # header wins over computed backoff


@respx.mock
def test_retries_on_5xx_with_jittered_backoff(settings, sleeper):
    route = respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(503, json={"error": "upstream down"}),
            httpx.Response(502, json={"error": "bad gateway"}),
            httpx.Response(200, json=completion_payload("Third time lucky.")),
        ]
    )
    result = LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    assert result.attempts == 3
    assert route.call_count == 3
    assert len(sleeper.calls) == 2
    # Equal jitter: each delay sits in [window/2, window]. Both > 0.
    for delay in sleeper.calls:
        assert delay > 0


@respx.mock
def test_auth_error_not_retried(settings, sleeper):
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(401, json={"error": "invalid key"})
    )
    with pytest.raises(LLMAuthError):
        LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    assert route.call_count == 1
    assert sleeper.calls == []


@respx.mock
def test_exhausted_retries_raises(settings, sleeper):
    respx.post(CHAT_URL).mock(side_effect=[httpx.Response(503, json={"error": "down"})] * 3)
    with pytest.raises(LLMServerError):
        LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    assert len(sleeper.calls) == 2  # max_retries=2 → 3 attempts, 2 sleeps


@respx.mock
def test_reported_cost_preferred_over_estimate(settings, sleeper):
    book = PriceBook(parse_models_payload(MODELS_PAYLOAD))
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(200, json=completion_payload(cost=0.000042))
    )
    result = LLMClient(settings, price_book=book, sleeper=sleeper).complete(
        [{"role": "user", "content": "hi"}]
    )

    from decimal import Decimal

    assert result.reported_cost_usd == Decimal("0.000042")
    assert result.cost_usd == result.reported_cost_usd


@respx.mock
def test_error_body_in_200_raises_bad_response(settings, sleeper):
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200, json={"error": {"message": "no endpoints available", "code": 503}}
        )
    )
    with pytest.raises(LLMBadResponse, match="no endpoints available"):
        LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])


@respx.mock
def test_truncated_flag_set_on_length_finish(settings, sleeper):
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200, json=completion_payload("cut off here", finish_reason="length")
        )
    )
    result = LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])
    assert result.truncated is True


@respx.mock
def test_retry_after_http_date_header(settings, sleeper):
    future = datetime.now(timezone.utc) + timedelta(seconds=1)
    http_date = format_datetime(future, usegmt=True)
    respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": http_date}, json={"error": "slow"}),
            httpx.Response(200, json=completion_payload()),
        ]
    )
    LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    assert len(sleeper.calls) == 1
    assert sleeper.calls[0] > 0


@respx.mock
def test_bad_request_not_retried(settings, sleeper):
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(400, json={"error": "bad payload"})
    )
    with pytest.raises(LLMBadRequest):
        LLMClient(settings, sleeper=sleeper).complete([{"role": "user", "content": "hi"}])

    assert route.call_count == 1
    assert sleeper.calls == []
