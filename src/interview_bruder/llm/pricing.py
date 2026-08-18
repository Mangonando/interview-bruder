"""OpenRouter's price list: fetch once, cache, turn Usage into dollars.

Three facts that catch people out:

1. `/api/v1/models` quotes prices as **strings**, in USD **per token** — not per million.
   Reading them as per-million understates cost by a factor of a million.
2. `"-1"` means dynamic pricing (the auto-router). It is not free.
3. A model missing from the list is not free either. Unknown returns None so the UI can
   print "unknown" instead of confidently printing $0.00.

Money is Decimal throughout. Per-token rates are ~1e-7, and floats accumulating those
across a session drift in exactly the digits a cost readout displays.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import httpx

from interview_bruder.config import PROJECT_ROOT, Settings, get_settings
from interview_bruder.llm.types import ModelPrice, Usage

DEFAULT_TTL_S = 24 * 60 * 60
CACHE_PATH = PROJECT_ROOT / ".cache" / "openrouter_models.json"


class PricingUnavailable(RuntimeError):
    """The price list could not be fetched. Callers should degrade, not crash."""


def _to_decimal(value: Any) -> Decimal | None:
    """Parse a price string. Returns None for absent, unparseable, or negative values."""
    if value is None:
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return None if parsed < 0 else parsed


def parse_models_payload(payload: Mapping[str, Any]) -> dict[str, ModelPrice]:
    """Turn a raw /models response into a price lookup. Unpriced models are dropped."""
    prices: dict[str, ModelPrice] = {}
    for entry in payload.get("data") or []:
        model_id = entry.get("id")
        if not model_id:
            continue
        pricing = entry.get("pricing") or {}
        prompt = _to_decimal(pricing.get("prompt"))
        completion = _to_decimal(pricing.get("completion"))
        if prompt is None or completion is None:
            continue  # dynamic or unpriced; better absent than wrong
        prices[model_id] = ModelPrice(
            model_id=model_id,
            prompt=prompt,
            completion=completion,
            request=_to_decimal(pricing.get("request")) or Decimal(0),
            cache_read=_to_decimal(pricing.get("input_cache_read")),
            context_length=entry.get("context_length"),
        )
    return prices


class PriceBook:
    """Immutable snapshot of the price list plus the cost arithmetic."""

    def __init__(
        self, prices: Mapping[str, ModelPrice], *, fetched_at: float | None = None
    ) -> None:
        self._prices = dict(prices)
        self.fetched_at = time.time() if fetched_at is None else fetched_at

    def __len__(self) -> int:
        return len(self._prices)

    def __contains__(self, model_id: str) -> bool:
        return self.get(model_id) is not None

    def get(self, model_id: str) -> ModelPrice | None:
        """Look up a model, tolerating OpenRouter's routing suffixes (:free, :nitro, :floor)."""
        price = self._prices.get(model_id)
        if price is not None:
            return price
        return self._prices.get(model_id.split(":", 1)[0])

    def cost_of(self, usage: Usage, model_id: str) -> Decimal | None:
        """USD for one call, or None if the model is not in the book."""
        price = self.get(model_id)
        if price is None:
            return None
        cache_rate = price.cache_read if price.cache_read is not None else price.prompt
        return (
            Decimal(usage.billable_prompt_tokens) * price.prompt
            + Decimal(usage.cached_prompt_tokens) * cache_rate
            + Decimal(usage.completion_tokens) * price.completion
            + price.request * Decimal(usage.calls)
        )


def fetch_models_payload(base_url: str, *, timeout: float = 15.0) -> dict[str, Any]:
    """GET /models. Public endpoint — deliberately unauthenticated, so no key leaks here."""
    url = f"{base_url.rstrip('/')}/models"
    try:
        response = httpx.get(url, timeout=timeout)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, json.JSONDecodeError) as exc:
        raise PricingUnavailable(f"Could not fetch {url}: {exc}") from exc


def _read_disk_cache(path: Path, ttl_s: float) -> PriceBook | None:
    if not path.exists():
        return None
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    fetched_at = float(blob.get("fetched_at") or 0)
    if time.time() - fetched_at > ttl_s:
        return None
    return PriceBook(parse_models_payload(blob.get("payload") or {}), fetched_at=fetched_at)


def _write_disk_cache(path: Path, payload: Mapping[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"fetched_at": time.time(), "payload": payload}), encoding="utf-8"
        )
    except (OSError, TypeError):
        pass  # a cache write must never be the reason a call fails


_MEMORY: PriceBook | None = None


def get_price_book(
    settings: Settings | None = None,
    *,
    refresh: bool = False,
    cache_path: Path = CACHE_PATH,
    ttl_s: float = DEFAULT_TTL_S,
) -> PriceBook:
    """Memory cache -> disk cache -> network. Raises PricingUnavailable on a cold miss."""
    global _MEMORY  # noqa: PLW0603
    if _MEMORY is not None and not refresh and time.time() - _MEMORY.fetched_at <= ttl_s:
        return _MEMORY
    if not refresh:
        cached = _read_disk_cache(cache_path, ttl_s)
        if cached is not None:
            _MEMORY = cached
            return cached
    settings = settings or get_settings()
    payload = fetch_models_payload(settings.openrouter_base_url, timeout=settings.request_timeout_s)
    _write_disk_cache(cache_path, payload)
    _MEMORY = PriceBook(parse_models_payload(payload))
    return _MEMORY


def try_get_price_book(settings: Settings | None = None, **kwargs: Any) -> PriceBook | None:
    """Non-fatal variant. A pricing outage must not stop the app from answering."""
    try:
        return get_price_book(settings, **kwargs)
    except PricingUnavailable:
        return None


def reset_price_cache() -> None:
    global _MEMORY  # noqa: PLW0603
    _MEMORY = None


def format_usd(amount: Decimal | None) -> str:
    """Render money for a UI. Sub-cent amounts keep six places; anything else keeps two."""
    if amount is None:
        return "unknown"
    if amount == 0:
        return "$0.00"
    places = Decimal("0.000001") if amount < Decimal("0.01") else Decimal("0.01")
    return f"${amount.quantize(places, rounding=ROUND_HALF_UP):f}"
