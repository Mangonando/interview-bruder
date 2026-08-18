"""Study guide: likely interview questions with model answers from a job description."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.structured import StructuredResult, complete_structured, schema_for_prompt
from interview_bruder.llm.types import Usage
from interview_bruder.prompts.registry import PromptRegistry, wrap_as_data
from interview_bruder.schemas import GuardCategory, StudyGuide
from interview_bruder.security.guards import GuardDecision, InputBlocked, InputGuard

PROMPT_NAME = "study_guide"
DEFAULT_MAX_TOKENS = 8000
_NO_CV = "No CV provided — generate model answers based on the job description alone."


@dataclass(frozen=True)
class StudyGuideOutcome:
    guide: StudyGuide
    prompt_label: str
    prompt_checksum: str
    model: str
    usage: Usage
    latency_s: float
    repairs: int
    cost_usd: Decimal | None
    guard: GuardDecision


def generate_study_guide(
    job_description_text: str,
    *,
    cv_text: str | None = None,
    categories: list[str],
    seniority: str,
    client: LLMClient,
    registry: PromptRegistry | None = None,
    guard: InputGuard | None = None,
    variant: str | None = None,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> StudyGuideOutcome:
    """Generate interview questions and model answers from a job description.

    `categories` is a list of QuestionCategory values (e.g. ["technical", "behavioral"]).
    `seniority` is a Seniority enum value (e.g. "junior", "mid", "senior").
    """
    registry = registry or PromptRegistry()

    if guard is not None:
        guard_decision = guard.check(job_description_text, source=PROMPT_NAME)
        if not guard_decision.allowed:
            raise InputBlocked(guard_decision.reason)
        clean_jd = guard_decision.redacted_text or job_description_text.strip()
    else:
        clean_jd = job_description_text.strip()
        guard_decision = GuardDecision(
            allowed=True,
            blocked_by=None,
            category=GuardCategory.BENIGN,
            reason="Guard not configured.",
            redacted_text=clean_jd,
        )

    prompt = registry.get(PROMPT_NAME, variant)
    jd_block = wrap_as_data(clean_jd, "job_description")
    cv_content = (cv_text.strip() or _NO_CV) if cv_text else _NO_CV
    cv_block = wrap_as_data(cv_content, "candidate_cv")

    result: StructuredResult = complete_structured(
        client,
        StudyGuide,
        prompt.messages(
            schema=schema_for_prompt(StudyGuide),
            data_tag=f"{jd_block.tag} and {cv_block.tag}",
            seniority=seniority,
            categories=", ".join(categories),
            job_description_wrapped=jd_block.text,
            cv_wrapped=cv_block.text,
        ),
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
        registry=registry,
    )

    return StudyGuideOutcome(
        guide=result.value,
        prompt_label=prompt.label,
        prompt_checksum=prompt.checksum,
        model=result.responses[-1].model,
        usage=result.usage,
        latency_s=result.latency_s,
        repairs=result.repairs,
        cost_usd=result.cost_usd,
        guard=guard_decision,
    )
