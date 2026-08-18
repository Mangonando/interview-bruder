"""Schema validation, enum normalisation, coercions, and grounding checks."""

from __future__ import annotations

import pytest
from conftest import SAMPLE_JOB_DESCRIPTION, VALID_ANALYSIS
from pydantic import ValidationError

from interview_bruder.schemas import (
    GuardCategory,
    GuardVerdict,
    JobDescriptionAnalysis,
    RequirementKind,
    Seniority,
    check_grounding,
)


def test_valid_analysis_roundtrips():
    analysis = JobDescriptionAnalysis.model_validate(VALID_ANALYSIS)
    assert analysis.role_title == "Senior Python Engineer"
    assert analysis.seniority == Seniority.SENIOR
    assert analysis.company == "Acme Payments"


def test_enum_normalisation_capitalised():
    payload = {**VALID_ANALYSIS, "seniority": "Senior"}
    analysis = JobDescriptionAnalysis.model_validate(payload)
    assert analysis.seniority == Seniority.SENIOR


def test_enum_normalisation_spaces():
    req = {**VALID_ANALYSIS["requirements"][0], "kind": "Nice To Have"}
    payload = {**VALID_ANALYSIS, "requirements": [req]}
    analysis = JobDescriptionAnalysis.model_validate(payload)
    assert analysis.requirements[0].kind == RequirementKind.NICE_TO_HAVE


def test_enum_normalisation_hyphens():
    req = {**VALID_ANALYSIS["requirements"][0], "kind": "must-have"}
    payload = {**VALID_ANALYSIS, "requirements": [req]}
    analysis = JobDescriptionAnalysis.model_validate(payload)
    assert analysis.requirements[0].kind == RequirementKind.MUST_HAVE


def test_must_haves_and_nice_to_haves_are_split():
    analysis = JobDescriptionAnalysis.model_validate(VALID_ANALYSIS)
    assert all(r.kind is RequirementKind.MUST_HAVE for r in analysis.must_haves)
    assert all(r.kind is RequirementKind.NICE_TO_HAVE for r in analysis.nice_to_haves)
    assert len(analysis.must_haves) + len(analysis.nice_to_haves) == len(analysis.requirements)


def test_str_list_coerces_bare_string():
    payload = {**VALID_ANALYSIS, "ats_keywords": "python"}
    analysis = JobDescriptionAnalysis.model_validate(payload)
    assert analysis.ats_keywords == ["python"]


def test_ats_keywords_are_deduped():
    payload = {**VALID_ANALYSIS, "ats_keywords": ["Python", "python", "PYTHON", "fastapi"]}
    analysis = JobDescriptionAnalysis.model_validate(payload)
    assert len(analysis.ats_keywords) == 2


def test_empty_str_list_stays_empty():
    payload = {**VALID_ANALYSIS, "red_flags": ""}
    analysis = JobDescriptionAnalysis.model_validate(payload)
    assert analysis.red_flags == []


def test_extra_field_is_forbidden():
    payload = {**VALID_ANALYSIS, "invented_field": "x"}
    with pytest.raises(ValidationError):
        JobDescriptionAnalysis.model_validate(payload)


def test_empty_requirements_is_invalid():
    payload = {**VALID_ANALYSIS, "requirements": []}
    with pytest.raises(ValidationError):
        JobDescriptionAnalysis.model_validate(payload)


def test_check_grounding_passes_for_present_quotes():
    analysis = JobDescriptionAnalysis.model_validate(VALID_ANALYSIS)
    warnings = check_grounding(analysis, SAMPLE_JOB_DESCRIPTION)
    assert warnings == []


def test_check_grounding_warns_on_absent_quote():
    req = {
        **VALID_ANALYSIS["requirements"][0],
        "evidence_quote": "this text is not in the job description",
    }
    payload = {**VALID_ANALYSIS, "requirements": [req]}
    analysis = JobDescriptionAnalysis.model_validate(payload)
    warnings = check_grounding(analysis, SAMPLE_JOB_DESCRIPTION)
    assert len(warnings) == 1


# --- GuardVerdict -----------------------------------------------------------------


def test_guard_verdict_allows_benign():
    v = GuardVerdict(allow=True, category="benign", reason="Normal job description.")
    assert v.allow is True
    assert v.category is GuardCategory.BENIGN


def test_guard_verdict_blocks_injection():
    v = GuardVerdict(allow=False, category="prompt_injection", reason="Contains override command.")
    assert v.allow is False
    assert v.category is GuardCategory.PROMPT_INJECTION


def test_guard_verdict_normalises_category():
    v = GuardVerdict(allow=False, category="Prompt Injection", reason="x")
    assert v.category is GuardCategory.PROMPT_INJECTION


def test_guard_verdict_extra_field_is_forbidden():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        GuardVerdict(allow=True, category="benign", reason="ok", invented="x")


def test_guard_verdict_reason_max_length():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        GuardVerdict(allow=True, category="benign", reason="x" * 301)


def test_check_grounding_warns_on_short_quote():
    req = {**VALID_ANALYSIS["requirements"][0], "evidence_quote": "short"}
    payload = {**VALID_ANALYSIS, "requirements": [req]}
    analysis = JobDescriptionAnalysis.model_validate(payload)
    warnings = check_grounding(analysis, SAMPLE_JOB_DESCRIPTION)
    assert any("short" in w.lower() for w in warnings)
