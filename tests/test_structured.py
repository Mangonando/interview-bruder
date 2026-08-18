"""The validate -> repair -> give up loop, and the prompt-facing schema."""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from conftest import VALID_ANALYSIS, completion_payload

from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.structured import (
    StructuredOutputError,
    TruncatedOutputError,
    complete_structured,
    extract_json_object,
    format_validation_errors,
    schema_for_prompt,
)
from interview_bruder.prompts.registry import PROMPTS_DIR, PromptRegistry
from interview_bruder.schemas import JobDescriptionAnalysis, Requirement

CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"


@pytest.fixture
def registry() -> PromptRegistry:
    return PromptRegistry(PROMPTS_DIR)


@pytest.fixture
def messages(registry) -> list:
    return registry.get("job_description_analysis", "v1").messages(
        schema=schema_for_prompt(JobDescriptionAnalysis),
        data_tag="job_description-test0001",
        job_description_wrapped="<job_description-test0001>x</job_description-test0001>",
    )


# --- schema rendering -------------------------------------------------------------


def test_prompt_schema_is_ref_free_and_covers_every_required_field():
    """Drift detector: a new required field that never reaches the prompt fails here."""
    rendered = schema_for_prompt(JobDescriptionAnalysis)
    assert "$ref" not in rendered
    assert "$defs" not in rendered
    for name, info in JobDescriptionAnalysis.model_fields.items():
        if info.is_required():
            assert f'"{name}"' in rendered, f"{name} missing from the prompt schema"


def test_prompt_schema_inlines_nested_models_and_enums():
    rendered = schema_for_prompt(JobDescriptionAnalysis)
    assert "evidence_quote" in rendered
    assert "must_have" in rendered
    assert "nice_to_have" in rendered


def test_prompt_schema_keeps_descriptions_and_drops_titles():
    rendered = json.loads(schema_for_prompt(Requirement))
    assert "title" not in rendered
    assert "must_have" in rendered["properties"]["kind"]["description"]


# --- JSON extraction --------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        '{"a": 1}',
        '```json\n{"a": 1}\n```',
        '```\n{"a": 1}\n```',
        'Here you go:\n{"a": 1}\nHope that helps.',
        '  \n {"a": 1} \n ',
    ],
)
def test_extract_json_object_tolerates_wrapping(raw):
    assert extract_json_object(raw) == {"a": 1}


def test_extract_json_object_rejects_a_bare_array():
    with pytest.raises(json.JSONDecodeError):
        extract_json_object("[1, 2, 3]")


def test_extract_json_object_rejects_prose():
    with pytest.raises(json.JSONDecodeError):
        extract_json_object("I cannot help with that.")


# --- error formatting -------------------------------------------------------------


def test_validation_errors_name_fields_and_flag_extras():
    payload = {**VALID_ANALYSIS, "invented_field": True}
    del payload["summary"]
    with pytest.raises(Exception) as excinfo:
        JobDescriptionAnalysis.model_validate(payload)
    formatted = format_validation_errors(excinfo.value)
    assert "`summary`" in formatted
    assert "`invented_field`" in formatted
    assert "remove this field entirely" in formatted


# --- the repair loop --------------------------------------------------------------


@respx.mock
def test_first_pass_valid_means_no_repair(settings, sleeper, messages):
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(200, json=completion_payload(json.dumps(VALID_ANALYSIS)))
    )
    result = complete_structured(
        LLMClient(settings, sleeper=sleeper), JobDescriptionAnalysis, messages
    )
    assert result.value.role_title == "Senior Python Engineer"
    assert result.repairs == 0
    assert result.usage.calls == 1
    assert route.call_count == 1


@respx.mock
def test_invalid_output_is_repaired_in_exactly_one_extra_call(settings, sleeper, messages):
    broken = {**VALID_ANALYSIS, "seniority": "extremely senior indeed"}
    route = respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(200, json=completion_payload(json.dumps(broken))),
            httpx.Response(200, json=completion_payload(json.dumps(VALID_ANALYSIS))),
        ]
    )
    result = complete_structured(
        LLMClient(settings, sleeper=sleeper), JobDescriptionAnalysis, messages
    )
    assert result.repairs == 1
    assert result.usage.calls == 2
    assert route.call_count == 2


@respx.mock
def test_repair_call_carries_the_errors_and_the_bad_output(settings, sleeper, messages):
    broken = {k: v for k, v in VALID_ANALYSIS.items() if k != "summary"}
    respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(200, json=completion_payload(json.dumps(broken))),
            httpx.Response(200, json=completion_payload(json.dumps(VALID_ANALYSIS))),
        ]
    )
    complete_structured(LLMClient(settings, sleeper=sleeper), JobDescriptionAnalysis, messages)

    sent = json.loads(respx.calls.last.request.content)["messages"]
    roles = [m["role"] for m in sent]
    assert roles == ["system", "user", "assistant", "user"]
    repair_text = sent[-1]["content"]
    assert "`summary`" in repair_text
    assert "<previous_output-" in repair_text  # nonce-tagged boundary


@respx.mock
def test_two_failures_raise_with_the_validation_detail(settings, sleeper, messages):
    broken = {**VALID_ANALYSIS, "requirements": []}
    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(200, json=completion_payload(json.dumps(broken)))
    )
    with pytest.raises(StructuredOutputError, match="requirements"):
        complete_structured(LLMClient(settings, sleeper=sleeper), JobDescriptionAnalysis, messages)
    assert route.call_count == 2


@respx.mock
def test_unparseable_prose_also_triggers_a_repair(settings, sleeper, messages):
    respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(200, json=completion_payload("Sure! Here's my analysis of the role.")),
            httpx.Response(200, json=completion_payload(json.dumps(VALID_ANALYSIS))),
        ]
    )
    result = complete_structured(
        LLMClient(settings, sleeper=sleeper), JobDescriptionAnalysis, messages
    )
    assert result.repairs == 1


@respx.mock
def test_truncated_output_raises_without_repair(settings, sleeper, messages):
    respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200, json=completion_payload(json.dumps(VALID_ANALYSIS), finish_reason="length")
        )
    )
    with pytest.raises(TruncatedOutputError):
        complete_structured(LLMClient(settings, sleeper=sleeper), JobDescriptionAnalysis, messages)


@respx.mock
def test_usage_accumulates_across_repairs(settings, sleeper, messages):
    broken = {**VALID_ANALYSIS, "seniority": "not-a-valid-seniority"}
    respx.post(CHAT_URL).mock(
        side_effect=[
            httpx.Response(200, json=completion_payload(json.dumps(broken))),
            httpx.Response(200, json=completion_payload(json.dumps(VALID_ANALYSIS))),
        ]
    )
    result = complete_structured(
        LLMClient(settings, sleeper=sleeper), JobDescriptionAnalysis, messages
    )
    assert result.usage.calls == 2
    assert result.latency_s >= 0
