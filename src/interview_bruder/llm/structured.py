"""Getting a validated Pydantic object out of an LLM, with exactly one repair attempt.

The loop is: call -> extract JSON -> validate -> on failure, tell the model precisely what
was wrong and ask once more -> on second failure, give up loudly.

Why JSON mode rather than strict `json_schema` structured outputs: this project routes
across gpt-5-nano, mini, and full via OpenRouter, and strict schema support varies by
model and provider. Strict mode also forbids optional fields, defaults, and `min_length`,
so the schemas here would have to be flattened to fit it. JSON mode plus Pydantic
validation plus one repair works everywhere and keeps the contracts expressive. The cost
is the occasional repair call, which is measurable — see `StructuredResult.repairs`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.types import LLMResponse, Usage
from interview_bruder.prompts.registry import Prompt, PromptRegistry, wrap_as_data

ModelT = TypeVar("ModelT", bound=BaseModel)

JSON_OBJECT_FORMAT: dict[str, str] = {"type": "json_object"}
_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
_DROP_SCHEMA_KEYS = frozenset({"title", "default", "additionalProperties", "$defs", "$schema"})


class StructuredOutputError(RuntimeError):
    """The model could not produce output matching the contract, even after a repair."""


class TruncatedOutputError(StructuredOutputError):
    """The response hit max_tokens. Repairing is pointless — it will truncate again."""


@dataclass(frozen=True)
class StructuredResult(Generic[ModelT]):
    """A validated object plus the accounting for how much getting it cost."""

    value: ModelT
    responses: list[LLMResponse] = field(default_factory=list)

    @property
    def repairs(self) -> int:
        """0 means first-pass valid. Watch this number when you change a prompt."""
        return max(len(self.responses) - 1, 0)

    @property
    def usage(self) -> Usage:
        total = Usage(prompt_tokens=0, completion_tokens=0, calls=0)
        for response in self.responses:
            total = total + response.usage
        return total

    @property
    def latency_s(self) -> float:
        return sum(r.latency_s for r in self.responses)

    @property
    def cost_usd(self) -> Decimal | None:
        costs = [r.cost_usd for r in self.responses if r.cost_usd is not None]
        return sum(costs) if costs else None


def _resolve_refs(node: Any, defs: dict[str, Any], depth: int = 0) -> Any:
    if depth > 12:
        return {"type": "object"}
    if isinstance(node, list):
        return [_resolve_refs(item, defs, depth + 1) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        key = str(node["$ref"]).rsplit("/", 1)[-1]
        target = _resolve_refs(defs.get(key, {}), defs, depth + 1)
        siblings = {
            k: _resolve_refs(v, defs, depth + 1)
            for k, v in node.items()
            if k != "$ref" and k not in _DROP_SCHEMA_KEYS
        }
        return {**target, **siblings} if isinstance(target, dict) else target
    return {
        key: _resolve_refs(value, defs, depth + 1)
        for key, value in node.items()
        if key not in _DROP_SCHEMA_KEYS
    }


def schema_for_prompt(model: type[BaseModel]) -> str:
    """A compact, $ref-free rendering of the model's JSON Schema, for embedding in a prompt.

    Generated from the Pydantic model rather than hand-written, because a hand-written copy
    drifts the moment you add a field — and every call then fails validation, repairs, and
    fails again. `tests/test_structured.py` asserts every required field appears here.
    """
    schema = model.model_json_schema()
    defs = schema.get("$defs", {})
    return json.dumps(_resolve_refs(schema, defs), indent=2, ensure_ascii=False)


def extract_json_object(text: str) -> dict[str, Any]:
    """Pull the JSON object out of a response, tolerating fences and stray prose."""
    candidate = text.strip()
    fenced = _FENCE.search(candidate)
    if fenced:
        candidate = fenced.group(1).strip()
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        start, end = candidate.find("{"), candidate.rfind("}")
        if start == -1 or end <= start:
            raise
        parsed = json.loads(candidate[start : end + 1])
    if not isinstance(parsed, dict):
        raise json.JSONDecodeError("Top level was not a JSON object", candidate, 0)
    return parsed


def format_validation_errors(exc: ValidationError, *, limit: int = 12) -> str:
    """Turn Pydantic's error list into instructions a model can act on."""
    lines: list[str] = []
    for err in exc.errors()[:limit]:
        location = ".".join(str(part) for part in err["loc"]) or "(root)"
        line = f"- field `{location}`: {err['msg']}"
        if err["type"] == "extra_forbidden":
            line += " (remove this field entirely)"
        lines.append(line)
    remaining = len(exc.errors()) - limit
    if remaining > 0:
        lines.append(f"- ...and {remaining} more")
    return "\n".join(lines)


def _assert_json_mode_is_legal(messages: list[dict[str, str]]) -> None:
    """OpenAI rejects json_object mode unless the word 'json' appears in the messages."""
    if not any("json" in message.get("content", "").lower() for message in messages):
        raise StructuredOutputError(
            "json_object response_format requires the word 'json' somewhere in the "
            "messages. Add it to the prompt's system section."
        )


def complete_structured(
    client: LLMClient,
    schema: type[ModelT],
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    reasoning_effort: str | None = None,
    repair_prompt: Prompt | None = None,
    registry: PromptRegistry | None = None,
    max_repairs: int = 1,
) -> StructuredResult:
    """Call the model until the output validates, or raise. At most `max_repairs` retries."""
    _assert_json_mode_is_legal(messages)
    if repair_prompt is None:
        repair_prompt = (registry or PromptRegistry()).get("repair")

    conversation = list(messages)
    responses: list[LLMResponse] = []
    last_error: Exception | None = None

    for attempt in range(max_repairs + 1):
        response = client.complete(
            conversation,
            model=model,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=JSON_OBJECT_FORMAT,
            reasoning_effort=reasoning_effort,
        )
        responses.append(response)

        if response.truncated:
            raise TruncatedOutputError(
                f"Response hit the token cap after {response.usage.completion_tokens} "
                f"completion tokens. Raise max_tokens rather than retrying."
            )

        try:
            return StructuredResult(
                value=schema.model_validate(extract_json_object(response.text)),
                responses=responses,
            )
        except (ValidationError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt == max_repairs:
                break
            problems = (
                format_validation_errors(exc)
                if isinstance(exc, ValidationError)
                else f"- the response was not valid JSON: {exc.msg}"
            )
            conversation = [
                *conversation,
                {"role": "assistant", "content": response.text},
                {
                    "role": "user",
                    "content": repair_prompt.messages(
                        problems=problems,
                        schema=schema_for_prompt(schema),
                        previous_output=wrap_as_data(response.text, "previous_output").text,
                    )[1]["content"],
                },
            ]

    detail = (
        format_validation_errors(last_error)
        if isinstance(last_error, ValidationError)
        else str(last_error)
    )
    raise StructuredOutputError(
        f"{schema.__name__} did not validate after {len(responses)} call(s):\n{detail}"
    ) from last_error
