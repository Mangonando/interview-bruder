"""Cover letter schemas: CoverLetter, CoverLetterCritique, CritiquePoint validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from interview_bruder.schemas import (
    CoverLetter,
    CoverLetterCritique,
    CritiquePoint,
    CritiqueSeverity,
)

# CritiquePoint


def test_critique_point_must_fix_requires_fix():
    with pytest.raises(ValidationError, match="fix"):
        CritiquePoint(
            severity="must_fix",
            section="opening",
            observation="The opening is weak.",
            fix=None,
        )


def test_critique_point_praise_no_fix_required():
    p = CritiquePoint(
        severity="praise",
        section="closing",
        observation="Strong call to action.",
        fix=None,
    )
    assert p.severity is CritiqueSeverity.PRAISE


def test_critique_point_must_fix_valid():
    p = CritiquePoint(
        severity="must_fix",
        section="opening",
        observation="No hook.",
        fix="Start with a specific achievement.",
    )
    assert p.fix is not None


def test_critique_point_severity_normalises():
    p = CritiquePoint(
        severity="Must Fix",
        section="body",
        observation="x",
        fix="do this",
    )
    assert p.severity is CritiqueSeverity.MUST_FIX


# CoverLetterCritique


def _must_fix_point() -> CritiquePoint:
    return CritiquePoint(
        severity="must_fix",
        section="opening",
        observation="Weak opening.",
        fix="Add a hook.",
    )


def _praise_point() -> CritiquePoint:
    return CritiquePoint(severity="praise", section="closing", observation="Good CTA.")


def test_cover_letter_critique_revise_true_with_must_fix():
    c = CoverLetterCritique(points=[_must_fix_point()], revise=True)
    assert c.revise is True


def test_cover_letter_critique_revise_false_no_must_fix():
    c = CoverLetterCritique(points=[_praise_point()], revise=False)
    assert c.revise is False


def test_cover_letter_critique_revise_true_without_must_fix_raises():
    with pytest.raises(ValidationError, match="must_fix"):
        CoverLetterCritique(points=[_praise_point()], revise=True)


def test_cover_letter_critique_revise_false_with_must_fix_raises():
    with pytest.raises(ValidationError, match="must_fix"):
        CoverLetterCritique(points=[_must_fix_point()], revise=False)


def test_cover_letter_critique_empty_points_invalid():
    with pytest.raises(ValidationError):
        CoverLetterCritique(points=[], revise=False)


# CoverLetter


def _letter(body: str, word_count: int | None = None) -> CoverLetter:
    actual = len(body.split())
    return CoverLetter(
        salutation="Dear Hiring Manager,",
        body=body,
        word_count=word_count if word_count is not None else actual,
    )


def test_cover_letter_valid():
    body = " ".join(["word"] * 250)
    letter = _letter(body)
    assert letter.word_count == 250


def test_cover_letter_word_count_too_low():
    with pytest.raises(ValidationError):
        CoverLetter(salutation="Hello,", body="short", word_count=1)  # ge=50


def test_cover_letter_word_count_too_high():
    with pytest.raises(ValidationError):
        body = " ".join(["word"] * 601)
        CoverLetter(salutation="Hello,", body=body, word_count=601)  # le=600


def test_cover_letter_word_count_mismatch_raises():
    body = " ".join(["word"] * 250)
    with pytest.raises(ValidationError, match="word_count"):
        CoverLetter(salutation="Hello,", body=body, word_count=100)  # differs by > 30


def test_cover_letter_word_count_within_tolerance():
    body = " ".join(["word"] * 250)
    # 250 - 25 = 225, within 30 tolerance
    letter = CoverLetter(salutation="Hello,", body=body, word_count=225)
    assert letter.word_count == 225


# render_cover_letter


def test_render_cover_letter_includes_salutation():
    from interview_bruder.cvio.writer import render_cover_letter

    body = " ".join(["word"] * 200)
    letter = _letter(body)
    md = render_cover_letter(letter)
    assert "Dear Hiring Manager," in md
    assert body in md


def test_render_cover_letter_restores_pii():
    from interview_bruder.cvio.writer import render_cover_letter
    from interview_bruder.security.pii import PIIVault

    vault = PIIVault()
    vault._store["[[EMAIL_1]]"] = "roberta@real.com"
    vault._counters["EMAIL"] = 1

    body = " ".join(["word"] * 200) + " [[EMAIL_1]]"
    letter = CoverLetter(
        salutation="Hello,",
        body=body,
        word_count=201,
    )
    md = render_cover_letter(letter, vault=vault)
    assert "roberta@real.com" in md
    assert "[[EMAIL_1]]" not in md
