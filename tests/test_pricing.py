"""Pricing: parse, cost arithmetic, cache, format_usd."""

from __future__ import annotations

import json
import time
from decimal import Decimal

import httpx
import pytest
import respx
from conftest import MODELS_PAYLOAD

from interview_bruder.llm.pricing import (
    PriceBook,
    PricingUnavailable,
    fetch_models_payload,
    format_usd,
    get_price_book,
    parse_models_payload,
)
from interview_bruder.llm.types import Usage

MODELS_URL = "https://openrouter.ai/api/v1/models"


def test_parse_models_payload_happy_path():
    book = PriceBook(parse_models_payload(MODELS_PAYLOAD))
    assert len(book) == 2  # auto-router (-1) and broken/model are dropped
    assert "openai/gpt-5-mini" in book
    assert "openai/gpt-5" in book


def test_dynamic_pricing_dropped():
    book = PriceBook(parse_models_payload(MODELS_PAYLOAD))
    assert book.get("openrouter/auto") is None


def test_malformed_row_dropped():
    book = PriceBook(parse_models_payload(MODELS_PAYLOAD))
    assert book.get("broken/model") is None


def test_routing_suffix_stripped():
    book = PriceBook(parse_models_payload(MODELS_PAYLOAD))
    assert book.get("openai/gpt-5-mini:nitro") is not None


def test_cost_of_known_model():
    book = PriceBook(parse_models_payload(MODELS_PAYLOAD))
    usage = Usage(prompt_tokens=100, completion_tokens=50)
    cost = book.cost_of(usage, "openai/gpt-5-mini")
    assert cost is not None
    assert cost > 0


def test_cost_of_unknown_model_returns_none():
    book = PriceBook(parse_models_payload(MODELS_PAYLOAD))
    usage = Usage(prompt_tokens=100, completion_tokens=50)
    assert book.cost_of(usage, "unknown/model") is None


def test_cached_tokens_use_cache_read_rate():
    book = PriceBook(parse_models_payload(MODELS_PAYLOAD))
    # gpt-5-mini cache_read = 0.000000025, prompt = 0.00000025
    # 100 cached prompt tokens should cost less than 100 non-cached
    usage_cached = Usage(prompt_tokens=100, completion_tokens=0, cached_prompt_tokens=100)
    usage_full = Usage(prompt_tokens=100, completion_tokens=0, cached_prompt_tokens=0)
    cost_cached = book.cost_of(usage_cached, "openai/gpt-5-mini")
    cost_full = book.cost_of(usage_full, "openai/gpt-5-mini")
    assert cost_cached < cost_full


@respx.mock
def test_fetch_models_payload_success(settings):
    respx.get(MODELS_URL).mock(return_value=httpx.Response(200, json=MODELS_PAYLOAD))
    payload = fetch_models_payload(settings.openrouter_base_url)
    assert "data" in payload


@respx.mock
def test_fetch_models_payload_raises_on_error(settings):
    respx.get(MODELS_URL).mock(return_value=httpx.Response(500, json={}))
    with pytest.raises(PricingUnavailable):
        fetch_models_payload(settings.openrouter_base_url)


@respx.mock
def test_get_price_book_writes_disk_cache(settings, tmp_path):
    respx.get(MODELS_URL).mock(return_value=httpx.Response(200, json=MODELS_PAYLOAD))
    cache_file = tmp_path / "models.json"
    get_price_book(settings, cache_path=cache_file, ttl_s=3600)
    assert cache_file.exists()
    blob = json.loads(cache_file.read_text())
    assert "fetched_at" in blob


@respx.mock
def test_get_price_book_reads_disk_cache(settings, tmp_path):
    cache_file = tmp_path / "models.json"
    cache_file.write_text(
        json.dumps({"fetched_at": time.time(), "payload": MODELS_PAYLOAD}), encoding="utf-8"
    )
    # No network mock — if it hits the network this will fail
    book = get_price_book(settings, cache_path=cache_file, ttl_s=3600)
    assert len(book) == 2


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        (None, "unknown"),
        (Decimal("0"), "$0.00"),
        (Decimal("0.000042"), "$0.000042"),
        (Decimal("1.23"), "$1.23"),
        (Decimal("0.005"), "$0.005000"),
    ],
)
def test_format_usd(amount, expected):
    assert format_usd(amount) == expected
