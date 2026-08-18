"""CV tailor pipeline: schemas, fabrication check, writer rendering."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from interview_bruder.schemas import (
    BulletDecision,
    CVContact,
    CVRole,
    MatchStrength,
    ParsedCV,
    RequirementCoverage,
    TailoredBullet,
    TailoredCV,
    TailoredRole,
    check_no_fabrication,
)

# ParsedCV schema


def _minimal_parsed_cv() -> ParsedCV:
    return ParsedCV(
        contact=CVContact(name="Jane Doe", email="jane@example.com"),
        roles=[
            CVRole(
                title="Software Engineer",
                company="Acme",
                start="2020-01",
                end="2023-06",
                bullets=["Built REST APIs serving 10k req/s"],
            )
        ],
    )


def test_parsed_cv_minimal_valid():
    cv = _minimal_parsed_cv()
    assert cv.contact.name == "Jane Doe"
    assert len(cv.roles) == 1


def test_parsed_cv_empty_roles_is_valid():
    cv = ParsedCV(contact=CVContact(name="Jane Doe"), roles=[])
    assert cv.roles == []


def test_cv_role_requires_at_least_one_bullet():
    with pytest.raises(ValidationError):
        CVRole(title="Eng", company="Co", start="2020", bullets=[])


# TailoredBullet validation


def test_tailored_bullet_revise_requires_revised():
    with pytest.raises(ValidationError, match="revised"):
        TailoredBullet(
            original="Built REST APIs",
            decision="revise",
            revised=None,
            reason="more specific",
        )


def test_tailored_bullet_keep_disallows_revised():
    with pytest.raises(ValidationError, match="revised"):
        TailoredBullet(
            original="Built REST APIs",
            decision="keep",
            revised="revised text",
            reason="looks fine",
        )


def test_tailored_bullet_keep_valid():
    tb = TailoredBullet(original="Built REST APIs", decision="keep", revised=None, reason="ok")
    assert tb.decision is BulletDecision.KEEP


def test_tailored_bullet_drop_valid():
    tb = TailoredBullet(original="Built REST APIs", decision="drop", revised=None, reason="OT")
    assert tb.decision is BulletDecision.DROP


def test_tailored_bullet_revise_valid():
    tb = TailoredBullet(
        original="Built REST APIs",
        decision="revise",
        revised="Built REST APIs serving 10k req/s, reducing p99 latency by 30%",
        reason="added metrics",
    )
    assert tb.decision is BulletDecision.REVISE
    assert tb.revised is not None


# TailoredCV schema


def _minimal_tailored_cv() -> TailoredCV:
    return TailoredCV(
        coverage=[
            RequirementCoverage(
                requirement_text="5+ years Python",
                match="strong",
                evidence="Built REST APIs serving 10k req/s",
            )
        ],
        roles=[
            TailoredRole(
                title="Software Engineer",
                company="Acme",
                bullets=[
                    TailoredBullet(
                        original="Built REST APIs serving 10k req/s",
                        decision="keep",
                        revised=None,
                        reason="already relevant",
                    )
                ],
            )
        ],
    )


def test_tailored_cv_minimal_valid():
    cv = _minimal_tailored_cv()
    assert len(cv.coverage) == 1
    assert cv.coverage[0].match is MatchStrength.STRONG


def test_tailored_cv_empty_coverage_invalid():
    with pytest.raises(ValidationError):
        TailoredCV(coverage=[], roles=[_minimal_tailored_cv().roles[0]])


def test_tailored_cv_empty_roles_invalid():
    with pytest.raises(ValidationError):
        TailoredCV(coverage=[_minimal_tailored_cv().coverage[0]], roles=[])


def test_match_strength_normalises():
    cov = RequirementCoverage(requirement_text="req", match="Strong", evidence=None)
    assert cov.match is MatchStrength.STRONG


# check_no_fabrication


def test_no_fabrication_when_numbers_match():
    parsed = _minimal_parsed_cv()  # bullet: "Built REST APIs serving 10k req/s" — no numbers
    tailored = TailoredCV(
        coverage=[RequirementCoverage(requirement_text="r", match="strong")],
        roles=[
            TailoredRole(
                title="Software Engineer",
                company="Acme",
                bullets=[
                    TailoredBullet(
                        original="Built REST APIs serving 10k req/s",
                        decision="revise",
                        revised="Built REST APIs serving 10k req/s",
                        reason="same",
                    )
                ],
            )
        ],
    )
    warnings = check_no_fabrication(tailored, parsed)
    assert warnings == []


def test_fabrication_detected_on_invented_number():
    parsed = ParsedCV(
        contact=CVContact(name="Jane"),
        roles=[CVRole(title="Eng", company="Co", start="2020", bullets=["Improved performance"])],
    )
    tailored = TailoredCV(
        coverage=[RequirementCoverage(requirement_text="r", match="strong")],
        roles=[
            TailoredRole(
                title="Eng",
                company="Co",
                bullets=[
                    TailoredBullet(
                        original="Improved performance",
                        decision="revise",
                        revised="Improved performance by 40%",  # 40 not in original
                        reason="added metric",
                    )
                ],
            )
        ],
    )
    warnings = check_no_fabrication(tailored, parsed)
    assert len(warnings) == 1
    assert "40" in warnings[0]


def test_kept_bullets_not_checked_for_fabrication():
    parsed = ParsedCV(
        contact=CVContact(name="Jane"),
        roles=[CVRole(title="Eng", company="Co", start="2020", bullets=["Some text"])],
    )
    tailored = TailoredCV(
        coverage=[RequirementCoverage(requirement_text="r", match="strong")],
        roles=[
            TailoredRole(
                title="Eng",
                company="Co",
                bullets=[
                    TailoredBullet(
                        original="Some text",
                        decision="keep",
                        revised=None,
                        reason="fine",
                    )
                ],
            )
        ],
    )
    assert check_no_fabrication(tailored, parsed) == []


# Writer: cv_to_markdown


def test_cv_to_markdown_includes_name():
    from interview_bruder.cvio.writer import cv_to_markdown

    md = cv_to_markdown(_minimal_parsed_cv(), _minimal_tailored_cv())
    assert "Jane Doe" in md


def test_cv_to_markdown_kept_bullet_appears():
    from interview_bruder.cvio.writer import cv_to_markdown

    md = cv_to_markdown(_minimal_parsed_cv(), _minimal_tailored_cv())
    assert "Built REST APIs serving 10k req/s" in md


def test_cv_to_markdown_revised_bullet_replaces_original():
    from interview_bruder.cvio.writer import cv_to_markdown

    parsed = _minimal_parsed_cv()
    tailored = TailoredCV(
        coverage=[RequirementCoverage(requirement_text="r", match="strong")],
        roles=[
            TailoredRole(
                title="Software Engineer",
                company="Acme",
                bullets=[
                    TailoredBullet(
                        original="Built REST APIs serving 10k req/s",
                        decision="revise",
                        revised="Architected high-throughput REST APIs (10k req/s)",
                        reason="stronger verb",
                    )
                ],
            )
        ],
    )
    md = cv_to_markdown(parsed, tailored)
    assert "Architected" in md
    assert "Built REST APIs serving 10k req/s" not in md


def test_cv_to_markdown_dropped_bullet_absent():
    from interview_bruder.cvio.writer import cv_to_markdown

    parsed = _minimal_parsed_cv()
    tailored = TailoredCV(
        coverage=[RequirementCoverage(requirement_text="r", match="strong")],
        roles=[
            TailoredRole(
                title="Software Engineer",
                company="Acme",
                bullets=[
                    TailoredBullet(
                        original="Built REST APIs serving 10k req/s",
                        decision="drop",
                        revised=None,
                        reason="irrelevant",
                    )
                ],
            )
        ],
    )
    md = cv_to_markdown(parsed, tailored)
    assert "Built REST APIs" not in md


def test_cv_to_markdown_pii_restored_via_vault():
    from interview_bruder.cvio.writer import cv_to_markdown
    from interview_bruder.security.pii import PIIVault

    vault = PIIVault()
    vault._store["[[EMAIL_1]]"] = "jane@real.com"
    vault._counters["EMAIL"] = 1

    parsed = ParsedCV(
        contact=CVContact(name="Jane Doe", email="[[EMAIL_1]]"),
        roles=[],
    )
    tailored = _minimal_tailored_cv()
    md = cv_to_markdown(parsed, tailored, vault=vault)
    assert "jane@real.com" in md
