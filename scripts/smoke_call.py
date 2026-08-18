#!/usr/bin/env python
"""M2 gate. One real call, outside the UI, printing what came back and what it cost.

    python scripts/smoke_call.py
    python scripts/smoke_call.py --model openai/gpt-5 --reasoning-effort high
    python scripts/smoke_call.py --prompt "Name three signs of a weak STAR answer."

Exit codes: 0 success, 2 misconfigured, 3 the call failed.
"""

from __future__ import annotations

import argparse
import sys

from interview_bruder.config import ConfigError, load_settings
from interview_bruder.llm.client import LLMClient, LLMError
from interview_bruder.llm.pricing import format_usd, try_get_price_book

DEFAULT_PROMPT = "In one sentence, what makes a job description hard to write a CV against?"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Make one real OpenRouter call.")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--model", default=None, help="Defaults to MODEL_DEFAULT.")
    parser.add_argument("--reasoning-effort", default=None, choices=["low", "medium", "high"])
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--refresh-prices", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2

    book = try_get_price_book(settings, refresh=args.refresh_prices)
    if book is None:
        print("! price list unavailable — cost will show as unknown\n", file=sys.stderr)
    else:
        print(f"price book: {len(book)} models\n")

    client = LLMClient(settings, price_book=book)
    try:
        result = client.complete(
            [
                {"role": "system", "content": "You are terse and concrete."},
                {"role": "user", "content": args.prompt},
            ],
            model=args.model,
            max_tokens=args.max_tokens,
            reasoning_effort=args.reasoning_effort,
        )
    except LLMError as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 3

    usage = result.usage
    print(result.text)
    print("\n" + "-" * 60)
    rows = [
        ("model", result.model),
        ("latency", f"{result.latency_s:.2f}s"),
        ("attempts", str(result.attempts)),
        ("finish", str(result.finish_reason)),
        ("prompt tokens", f"{usage.prompt_tokens} ({usage.cached_prompt_tokens} cached)"),
        ("completion tokens", f"{usage.completion_tokens} ({usage.reasoning_tokens} reasoning)"),
        ("estimated cost", format_usd(result.estimated_cost_usd)),
        ("reported cost", format_usd(result.reported_cost_usd)),
    ]
    for label, value in rows:
        print(f"{label:>20}  {value}")

    if result.estimated_cost_usd is not None and result.reported_cost_usd is not None:
        delta = abs(result.estimated_cost_usd - result.reported_cost_usd)
        verdict = "ok" if delta <= result.reported_cost_usd * 1 / 100 else "MISMATCH"
        print(f"{'estimate delta':>20}  {format_usd(delta)}  [{verdict}]")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
