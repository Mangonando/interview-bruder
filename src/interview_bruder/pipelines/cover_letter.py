"""Cover letter generation pipeline: draft → critique → conditional revise.

Three LLM calls at most:
1. cover_letter_draft  — produce initial letter from CV + JD.
2. cover_letter_critique — adversarial review; returns CoverLetterCritique.
3. cover_letter_revise  — only if critique.revise is True.

The critique step uses an adversarial persona to surface must-fix issues. If the
draft already passes, the revise call is skipped (saving one API call and latency).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal

from interview_bruder.cvio.writer import render_cover_letter
from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.structured import (
    StructuredResult,
    complete_structured,
    schema_for_prompt,
)
from interview_bruder.llm.types import Usage
from interview_bruder.prompts.registry import PromptRegistry, wrap_as_data
from interview_bruder.schemas import (
    CoverLetter,
    CoverLetterCritique,
    JobDescriptionAnalysis,
    ParsedCV,
)
from interview_bruder.security.pii import PIIVault

DRAFT_PROMPT = "cover_letter_draft"
CRITIQUE_PROMPT = "cover_letter_critique"
REVISE_PROMPT = "cover_letter_revise"
DEFAULT_MAX_TOKENS = 16000


@dataclass(frozen=True)
class CoverLetterOutcome:
    """What the cover letter page renders."""

    draft: CoverLetter
    critique: CoverLetterCritique
    final: CoverLetter  # same as draft if no revision was needed
    rendered_md: str
    revised: bool
    draft_result: StructuredResult[CoverLetter]
    critique_result: StructuredResult[CoverLetterCritique]
    revise_result: StructuredResult[CoverLetter] | None
    latency_s: float
    cost_usd: Decimal | None = None

    @property
    def usage(self) -> Usage:
        total = self.draft_result.usage + self.critique_result.usage
        if self.revise_result:
            total = total + self.revise_result.usage
        return total

    @property
    def repairs(self) -> int:
        r = self.draft_result.repairs + self.critique_result.repairs
        if self.revise_result:
            r += self.revise_result.repairs
        return r


def generate_cover_letter(
    parsed_cv: ParsedCV,
    job_analysis: JobDescriptionAnalysis,
    *,
    client: LLMClient,
    registry: PromptRegistry,
    vault: PIIVault | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float | None = None,
    model: str = "openai/gpt-5-nano",
) -> CoverLetterOutcome:
    """Draft, critique, and optionally revise a cover letter. Returns the full outcome."""
    start = time.perf_counter()

    cv_block = wrap_as_data(parsed_cv.model_dump_json(indent=2), "parsed_cv")
    jd_block = wrap_as_data(job_analysis.model_dump_json(indent=2), "job_analysis")

    # Step 1: Draft
    draft_prompt = registry.get(DRAFT_PROMPT)
    draft_messages = draft_prompt.messages(
        schema=schema_for_prompt(CoverLetter),
        cv_data_tag=cv_block.tag,
        parsed_cv_wrapped=cv_block.text,
        jd_data_tag=jd_block.tag,
        job_analysis_wrapped=jd_block.text,
    )
    draft_result: StructuredResult[CoverLetter] = complete_structured(
        client,
        CoverLetter,
        draft_messages,
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    draft = draft_result.value

    # Step 2: Critique
    critique_prompt = registry.get(CRITIQUE_PROMPT)
    letter_block = wrap_as_data(draft.body, "cover_letter")
    critique_messages = critique_prompt.messages(
        schema=schema_for_prompt(CoverLetterCritique),
        jd_data_tag=jd_block.tag,
        job_analysis_wrapped=jd_block.text,
        letter_data_tag=letter_block.tag,
        cover_letter_wrapped=letter_block.text,
    )
    critique_result: StructuredResult[CoverLetterCritique] = complete_structured(
        client,
        CoverLetterCritique,
        critique_messages,
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    critique = critique_result.value

    # Step 3: Revise (conditional)
    revise_result: StructuredResult[CoverLetter] | None = None
    final = draft
    revised = False

    if critique.revise:
        revise_prompt = registry.get(REVISE_PROMPT)
        critique_block = wrap_as_data(critique.model_dump_json(indent=2), "critique")
        revise_messages = revise_prompt.messages(
            schema=schema_for_prompt(CoverLetter),
            cv_data_tag=cv_block.tag,
            parsed_cv_wrapped=cv_block.text,
            jd_data_tag=jd_block.tag,
            job_analysis_wrapped=jd_block.text,
            letter_data_tag=letter_block.tag,
            cover_letter_wrapped=letter_block.text,
            critique_data_tag=critique_block.tag,
            critique_wrapped=critique_block.text,
        )
        revise_result = complete_structured(
            client,
            CoverLetter,
            revise_messages,
            model=model,
            max_tokens=max_tokens,
        )
        final = revise_result.value
        revised = True

    rendered_md = render_cover_letter(final, vault=vault)
    latency_s = time.perf_counter() - start

    raw_costs = [draft_result.cost_usd, critique_result.cost_usd]
    if revise_result:
        raw_costs.append(revise_result.cost_usd)
    costs = [c for c in raw_costs if c is not None]
    return CoverLetterOutcome(
        draft=draft,
        critique=critique,
        final=final,
        rendered_md=rendered_md,
        revised=revised,
        draft_result=draft_result,
        critique_result=critique_result,
        revise_result=revise_result,
        latency_s=latency_s,
        cost_usd=sum(costs) if costs else None,
    )
