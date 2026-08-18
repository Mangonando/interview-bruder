"""Thin wrapper over the OpenAI SDK, pointed at OpenRouter.

The contract for everything above this module: messages in, LLMResponse out, and a small
exception family. Nothing outside `llm/` imports `openai` or `httpx`. That is what keeps
the pipelines portable to FastAPI later, and testable with no network at all.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
import openai

from interview_bruder.config import Settings, get_settings
from interview_bruder.llm.pricing import PriceBook
from interview_bruder.llm.types import LLMResponse, Usage


class LLMError(RuntimeError):
    """Base for every failure this layer surfaces."""


class LLMAuthError(LLMError):
    """Bad or missing credentials. Never retried — retrying a 401 just burns time."""


class LLMTimeout(LLMError):
    """The request exceeded its deadline."""


class LLMRateLimited(LLMError):
    """429, and we ran out of retries."""


class LLMServerError(LLMError):
    """5xx, a connection failure, or a retryable upstream refusal."""


class LLMBadRequest(LLMError):
    """4xx we caused. Not retryable — the same payload will fail the same way."""


class LLMBadResponse(LLMError):
    """Transport succeeded but the payload was unusable: no choices, or an error body."""


_RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


def _classify(exc: openai.OpenAIError) -> tuple[type[LLMError], bool]:
    """Map an SDK exception onto our family, and decide whether it is worth trying again.

    Order matters: RateLimitError and AuthenticationError are both subclasses of
    APIStatusError, so the specific cases have to come first.
    """
    if isinstance(exc, openai.APITimeoutError):
        return LLMTimeout, True
    if isinstance(exc, openai.APIConnectionError):
        return LLMServerError, True
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return LLMAuthError, False
    if isinstance(exc, openai.RateLimitError):
        return LLMRateLimited, True
    if isinstance(exc, openai.APIStatusError):
        if exc.status_code in _RETRYABLE_STATUS:
            return LLMServerError, True
        return LLMBadRequest, False
    return LLMError, False


def _retry_after_seconds(exc: Exception) -> float | None:
    """Honor a Retry-After header when the server sends one. Accepts seconds or HTTP-date."""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    if headers is None:
        return None
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(float(raw), 0.0)
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max((when - datetime.now(timezone.utc)).total_seconds(), 0.0)


def _backoff(attempt: int, *, base: float, cap: float) -> float:
    """Equal-jitter exponential backoff: half the window fixed, half random.

    Full jitter can return ~0 and hammer a struggling upstream; no jitter synchronises
    concurrent clients into a thundering herd. This sits between the two.
    """
    window = min(cap, base * (2**attempt))
    return window / 2 + random.uniform(0, window / 2)  # noqa: S311


def _parse_usage(block: Mapping[str, Any] | None) -> Usage:
    data = block or {}
    prompt_details = data.get("prompt_tokens_details") or {}
    completion_details = data.get("completion_tokens_details") or {}
    return Usage(
        prompt_tokens=int(data.get("prompt_tokens") or 0),
        completion_tokens=int(data.get("completion_tokens") or 0),
        cached_prompt_tokens=int(prompt_details.get("cached_tokens") or 0),
        reasoning_tokens=int(completion_details.get("reasoning_tokens") or 0),
    )


def _reported_cost(block: Mapping[str, Any] | None) -> Decimal | None:
    """OpenRouter echoes what it actually charged when usage accounting is on."""
    raw = (block or {}).get("cost")
    if raw is None:
        return None
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return None


class LLMClient:
    """One completion call, done properly. Stateless apart from the underlying HTTP pool."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        price_book: PriceBook | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.price_book = price_book
        self._sleep = sleeper
        self._client = openai.OpenAI(
            api_key=self.settings.openrouter_api_key.get_secret_value(),
            base_url=self.settings.openrouter_base_url,
            timeout=httpx.Timeout(
                self.settings.request_timeout_s, connect=self.settings.connect_timeout_s
            ),
            # Retry policy lives in this class, not in the SDK. Leaving the SDK's default
            # of 2 in place would multiply against our loop: 3 x 3 = 9 calls for one ask.
            max_retries=0,
            default_headers=self._attribution_headers(),
            # Explicit client keeps respx transport patching reliable across openai SDK versions.
            http_client=http_client or httpx.Client(),
        )

    def _attribution_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.settings.openrouter_app_url:
            headers["HTTP-Referer"] = self.settings.openrouter_app_url
        if self.settings.openrouter_app_title:
            headers["X-Title"] = self.settings.openrouter_app_title
        return headers

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: Mapping[str, Any] | None = None,
        reasoning_effort: str | None = None,
        extra_body: Mapping[str, Any] | None = None,
    ) -> LLMResponse:
        """Run one completion.

        `messages` is taken as given — this layer does not build prompts and does not
        inspect content. M3 owns prompt assembly; M4 owns guarding what goes into it.
        """
        model_id = model or self.settings.model_default
        # The hard cap the M4 guard layer requires. Clamped here rather than at each call
        # site so no future caller can opt out of it by forgetting.
        requested = max_tokens or self.settings.max_output_tokens
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": list(messages),
            "max_tokens": min(requested, self.settings.max_output_tokens_ceiling),
        }
        # Sent only when asked for. The gpt-5 and o-series reasoning models reject any
        # temperature other than the default with a 400, so a blanket temperature=0.2
        # would break exactly the models this project routes its hardest work to.
        if temperature is not None:
            payload["temperature"] = temperature
        if response_format is not None:
            payload["response_format"] = dict(response_format)

        body: dict[str, Any] = {"usage": {"include": True}}
        if reasoning_effort:
            body["reasoning"] = {"effort": reasoning_effort}
        if extra_body:
            body.update(extra_body)
        payload["extra_body"] = body

        started = time.perf_counter()
        last_error: LLMError | None = None

        for attempt in range(self.settings.max_retries + 1):
            try:
                completion = self._client.chat.completions.create(**payload)
            except openai.OpenAIError as exc:
                error_cls, retryable = _classify(exc)
                last_error = error_cls(f"{type(exc).__name__}: {exc}")
                if not retryable or attempt == self.settings.max_retries:
                    raise last_error from exc
                delay = _retry_after_seconds(exc)
                if delay is None:
                    delay = _backoff(
                        attempt,
                        base=self.settings.retry_base_delay_s,
                        cap=self.settings.retry_max_delay_s,
                    )
                self._sleep(delay)
                continue
            return self._to_response(
                completion.model_dump(),
                requested_model=model_id,
                latency_s=time.perf_counter() - started,
                attempts=attempt + 1,
            )

        raise last_error or LLMError("Retry loop exited without a result.")

    def _to_response(
        self,
        raw: Mapping[str, Any],
        *,
        requested_model: str,
        latency_s: float,
        attempts: int,
    ) -> LLMResponse:
        # OpenRouter can answer HTTP 200 with an error object in the body — an upstream
        # provider refusing, or no endpoint available for the model. Without this check
        # that surfaces as a baffling empty string three layers up.
        error = raw.get("error")
        if isinstance(error, Mapping):
            raise LLMBadResponse(f"HTTP 200 with an error body: {error.get('message', error)!r}")

        choices = raw.get("choices") or []
        if not choices:
            raise LLMBadResponse(f"No choices in response for {requested_model!r}.")

        choice = choices[0]
        finish_reason = choice.get("finish_reason")
        content = (choice.get("message") or {}).get("content") or ""
        text = content.strip()
        if not text and finish_reason not in {"tool_calls", "length"}:
            raise LLMBadResponse(f"Empty content (finish_reason={finish_reason!r}).")

        usage_block = raw.get("usage")
        usage = _parse_usage(usage_block)
        served_model = raw.get("model") or requested_model
        estimated = self.price_book.cost_of(usage, served_model) if self.price_book else None

        return LLMResponse(
            text=text,
            usage=usage,
            model=served_model,
            latency_s=latency_s,
            attempts=attempts,
            finish_reason=finish_reason,
            estimated_cost_usd=estimated,
            reported_cost_usd=_reported_cost(usage_block),
            raw=dict(raw),
        )
