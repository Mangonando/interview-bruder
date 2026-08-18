"""Job description analysis. A pure function: text in, validated analysis out.

No Streamlit, no globals, no I/O beyond the LLM call. Everything it needs is injected,
so the page is a thin caller and the test suite runs offline.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.structured import (
    StructuredResult,
    complete_structured,
    schema_for_prompt,
)
from interview_bruder.llm.types import Usage
from interview_bruder.prompts.registry import PromptRegistry, wrap_as_data
from interview_bruder.schemas import GuardCategory, JobDescriptionAnalysis, check_grounding
from interview_bruder.security.guards import GuardDecision, InputBlocked, InputGuard

PROMPT_NAME = "job_description_analysis"

# A dense posting yields 15-25 requirements, each with a quote. 1500 truncates it.
DEFAULT_MAX_TOKENS = 8000

_BENIGN_DECISION = GuardDecision(
    allowed=True,
    blocked_by=None,
    category=GuardCategory.BENIGN,
    reason="Guard not configured.",
    redacted_text=None,
)


@dataclass(frozen=True)
class JobDescriptionAnalysisOutcome:
    """What the page renders: the analysis, its caveats, and what it cost."""

    analysis: JobDescriptionAnalysis
    grounding_warnings: list[str]
    prompt_label: str
    prompt_checksum: str
    model: str
    usage: Usage
    latency_s: float
    repairs: int
    cost_usd: Decimal | None
    guard: GuardDecision


def analyze_job_description(
    job_description_text: str,
    *,
    client: LLMClient,
    registry: PromptRegistry | None = None,
    guard: InputGuard | None = None,
    variant: str | None = None,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    reasoning_effort: str | None = None,
) -> JobDescriptionAnalysisOutcome:
    """Analyze a job description and return validated, evidence-checked structure."""
    registry = registry or PromptRegistry()

    # Guard layer: sanitise, scan for injection, redact PII, enforce size limits.
    # When no guard is supplied (tests, scripts) a permissive pass-through is used.
    if guard is not None:
        guard_decision = guard.check(job_description_text, source=PROMPT_NAME)
        if not guard_decision.allowed:
            raise InputBlocked(guard_decision.reason)
        clean_text = guard_decision.redacted_text or job_description_text.strip()
    else:
        clean_text = job_description_text.strip()
        guard_decision = GuardDecision(
            allowed=True,
            blocked_by=None,
            category=GuardCategory.BENIGN,
            reason="Guard not configured.",
            redacted_text=clean_text,
        )

    prompt = registry.get(PROMPT_NAME, variant)
    block = wrap_as_data(clean_text, "job_description")

    result: StructuredResult = complete_structured(
        client,
        JobDescriptionAnalysis,
        prompt.messages(
            schema=schema_for_prompt(JobDescriptionAnalysis),
            data_tag=block.tag,
            job_description_wrapped=block.text,
        ),
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        reasoning_effort=reasoning_effort,
        registry=registry,
    )

    return JobDescriptionAnalysisOutcome(
        analysis=result.value,
        grounding_warnings=check_grounding(result.value, clean_text),
        prompt_label=prompt.label,
        prompt_checksum=prompt.checksum,
        model=result.responses[-1].model,
        usage=result.usage,
        latency_s=result.latency_s,
        repairs=result.repairs,
        cost_usd=result.cost_usd,
        guard=guard_decision,
    )
