"""CV tailoring pipeline: file extraction → guard → parse → tailor → fabrication check.

Supported input formats: PDF, DOCX, TXT.

Steps
-----
1. guard_file_bytes — size / magic-byte check on raw file.
2. extract_file — text extraction with hidden-text detection (PDF only).
3. guard.check — injection scan of visible text + hidden_signals.
4. PII redaction — vault created here, reused in writer.
5. cv_parse — LLM call: raw text → ParsedCV.
6. cv_tailor — LLM call: ParsedCV × JobDescriptionAnalysis → TailoredCV.
7. check_no_fabrication — warn on invented numbers.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from decimal import Decimal

from interview_bruder.cvio.reader import ExtractedCV, extract_file
from interview_bruder.cvio.writer import render_cv
from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.structured import (
    StructuredResult,
    complete_structured,
    schema_for_prompt,
)
from interview_bruder.llm.types import Usage
from interview_bruder.prompts.registry import PromptRegistry, wrap_as_data
from interview_bruder.schemas import (
    JobDescriptionAnalysis,
    ParsedCV,
    TailoredCV,
    check_no_fabrication,
)
from interview_bruder.security.guards import GuardDecision, InputBlocked, InputGuard
from interview_bruder.security.pii import PIIVault, redact

PARSE_PROMPT = "cv_parse"
TAILOR_PROMPT = "cv_tailor"
DEFAULT_MAX_TOKENS = 16000


@dataclass(frozen=True)
class CVTailorOutcome:
    parsed_cv: ParsedCV
    tailored_cv: TailoredCV
    rendered_md: str
    fabrication_warnings: list[str]
    vault: PIIVault
    guard: GuardDecision
    extracted: ExtractedCV
    parse_result: StructuredResult[ParsedCV]
    tailor_result: StructuredResult[TailoredCV]
    latency_s: float
    cost_usd: Decimal | None = None

    @property
    def usage(self) -> Usage:
        return self.parse_result.usage + self.tailor_result.usage

    @property
    def repairs(self) -> int:
        return self.parse_result.repairs + self.tailor_result.repairs


def tailor_cv(
    file_bytes: bytes,
    job_analysis: JobDescriptionAnalysis,
    *,
    client: LLMClient,
    registry: PromptRegistry,
    guard: InputGuard | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float | None = None,
    filename: str = "cv.pdf",
    model: str = "openai/gpt-5-nano",
    parse_model: str | None = None,
) -> CVTailorOutcome:
    """Run the full CV tailoring pipeline. Raises InputBlocked or FileRejected on guard failures."""
    start = time.perf_counter()
    settings = guard.settings if guard else None

    # Step 1: File validation
    if guard:
        guard.guard_file_bytes(file_bytes, filename=filename)

    # Step 2: Text extraction
    extracted = extract_file(file_bytes, filename)

    if not extracted.visible_text.strip():
        raise InputBlocked("The uploaded file contains no extractable text.")

    # Step 3: Guard the extracted text
    if guard:
        decision = guard.check(
            extracted.visible_text,
            source="cv_tailor",
            extra_signals=extracted.hidden_signals,
            min_chars=100,
            surface="cv_upload",
        )
        if not decision.allowed:
            raise InputBlocked(decision.reason)
    else:
        from interview_bruder.schemas import GuardCategory
        from interview_bruder.security.guards import GuardDecision

        decision = GuardDecision(
            allowed=True,
            blocked_by=None,
            category=GuardCategory.BENIGN,
            reason="Guard not configured.",
            redacted_text=None,
        )

    # Step 4: PII redaction
    clean_text = decision.redacted_text or extracted.visible_text
    redacted_text, vault = redact(clean_text)

    # Step 5: Parse CV
    parse_prompt = registry.get(PARSE_PROMPT)
    cv_block = wrap_as_data(redacted_text, "cv")
    parse_messages = parse_prompt.messages(
        schema=schema_for_prompt(ParsedCV),
        data_tag=cv_block.tag,
        cv_wrapped=cv_block.text,
    )

    # Both steps use at least model_default: cheap models produce invalid JSON on the
    # complex ParsedCV schema and don't follow 1-page instructions reliably for tailoring.
    _default = settings.model_default if settings else "openai/gpt-5-mini"
    model = model or _default
    _parse_model = parse_model or _default
    parse_result: StructuredResult[ParsedCV] = complete_structured(
        client,
        ParsedCV,
        parse_messages,
        model=_parse_model,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    parsed_cv = parse_result.value

    # Step 6: Tailor CV against JD
    tailor_prompt = registry.get(TAILOR_PROMPT)
    jd_block = wrap_as_data(job_analysis.model_dump_json(indent=2), "job_analysis")
    cv_json_block = wrap_as_data(parsed_cv.model_dump_json(indent=2), "parsed_cv")
    tailor_messages = tailor_prompt.messages(
        schema=schema_for_prompt(TailoredCV),
        jd_data_tag=jd_block.tag,
        job_analysis_wrapped=jd_block.text,
        cv_data_tag=cv_json_block.tag,
        parsed_cv_wrapped=cv_json_block.text,
    )

    tailor_result: StructuredResult[TailoredCV] = complete_structured(
        client,
        TailoredCV,
        tailor_messages,
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    tailored_cv = tailor_result.value

    # Step 7: Fabrication check
    fab_warnings = check_no_fabrication(tailored_cv, parsed_cv)

    rendered_md = render_cv(parsed_cv, tailored_cv, vault=vault)
    latency_s = time.perf_counter() - start

    costs = [c for c in (parse_result.cost_usd, tailor_result.cost_usd) if c is not None]
    return CVTailorOutcome(
        parsed_cv=parsed_cv,
        tailored_cv=tailored_cv,
        rendered_md=rendered_md,
        fabrication_warnings=fab_warnings,
        vault=vault,
        guard=decision,
        extracted=extracted,
        parse_result=parse_result,
        tailor_result=tailor_result,
        latency_s=latency_s,
        cost_usd=sum(costs) if costs else None,
    )
