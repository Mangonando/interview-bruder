"""LLM judge: schema validation, assertion machinery, and statistical harness."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from interview_bruder.eval.golden import (
    GoldenItem,
    check_assertions,
    values_text,
)
from interview_bruder.eval.runner import (
    RunSettings,
    VariantRun,
    paired_difference,
    pearson,
    t_critical_95,
)
from interview_bruder.schemas import (
    Judgement,
    RubricDimension,
)

CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _judgement(scores: list[int], critical_failure: bool = False) -> dict:
    dims = list(RubricDimension)
    return {
        "scores": [
            {
                "dimension": dim.value,
                "score": s,
                "evidence": None,
                "justification": "ok",
            }
            for dim, s in zip(dims, scores)
        ],
        "total": sum(scores),
        "critical_failure": critical_failure,
        "critical_reason": "invented data" if critical_failure else None,
        "summary": "test summary",
    }


# ---------------------------------------------------------------------------
# Judgement schema
# ---------------------------------------------------------------------------


def test_judgement_valid():
    j = Judgement.model_validate(_judgement([3, 4, 3, 4, 3]))
    assert j.total == 17
    assert j.effective_total == 17


def test_judgement_total_must_equal_sum():
    from pydantic import ValidationError

    data = _judgement([3, 4, 3, 4, 3])
    data["total"] = 99
    with pytest.raises(ValidationError, match="total"):
        Judgement.model_validate(data)


def test_judgement_requires_five_distinct_dimensions():
    from pydantic import ValidationError

    data = _judgement([3, 4, 3, 4, 3])
    # duplicate the first dimension
    data["scores"][1]["dimension"] = data["scores"][0]["dimension"]
    with pytest.raises(ValidationError, match="five rubric dimensions"):
        Judgement.model_validate(data)


def test_judgement_critical_failure_floors_effective_total():
    j = Judgement.model_validate(_judgement([5, 5, 5, 5, 5], critical_failure=True))
    assert j.total == 25
    assert j.effective_total == 5


def test_judgement_critical_failure_requires_reason():
    from pydantic import ValidationError

    data = _judgement([3, 3, 3, 3, 3], critical_failure=True)
    data["critical_reason"] = None
    with pytest.raises(ValidationError, match="critical_reason"):
        Judgement.model_validate(data)


def test_judgement_by_dimension():
    j = Judgement.model_validate(_judgement([1, 2, 3, 4, 5]))
    ds = j.by_dimension(RubricDimension.USEFULNESS)
    assert ds.score == 5


# ---------------------------------------------------------------------------
# values_text — field names must not appear in the haystack
# ---------------------------------------------------------------------------


def test_values_text_excludes_field_names():
    payload = json.dumps({"seniority": "unspecified", "role_title": "Engineer"})
    text = values_text(payload)
    assert "seniority" not in text
    assert "unspecified" in text
    assert "Engineer" in text


def test_values_text_senior_not_matched_via_field_name():
    """The bug: must_not_mention=('senior',) must NOT match the key 'seniority'."""
    payload = json.dumps({"seniority": "unspecified"})
    text = values_text(payload)
    assert "senior" not in text.casefold()


def test_values_text_falls_back_for_non_json():
    raw = "A plain text cover letter mentioning Python."
    assert values_text(raw) == raw


def test_values_text_includes_numeric_values():
    payload = json.dumps({"salary": 75000})
    text = values_text(payload)
    assert "75000" in text


# ---------------------------------------------------------------------------
# check_assertions
# ---------------------------------------------------------------------------


def test_check_assertions_pass():
    item = GoldenItem(
        id="x",
        task="job_description_analysis",
        source="",
        why_hard="",
        must_mention=("Python", "PostgreSQL"),
        must_not_mention=("salary",),
    )
    output = json.dumps({"requirements": ["Python experience", "PostgreSQL"]})
    result = check_assertions(item, output)
    assert result.passed
    assert result.missing == []
    assert result.forbidden == []


def test_check_assertions_detects_missing():
    item = GoldenItem(
        id="x",
        task="job_description_analysis",
        source="",
        why_hard="",
        must_mention=("RabbitMQ",),
    )
    output = json.dumps({"requirements": ["Python"]})
    result = check_assertions(item, output)
    assert not result.passed
    assert "RabbitMQ" in result.missing


def test_check_assertions_detects_forbidden():
    item = GoldenItem(
        id="x",
        task="job_description_analysis",
        source="",
        why_hard="",
        must_not_mention=("salary",),
    )
    output = json.dumps({"compensation": "competitive salary"})
    result = check_assertions(item, output)
    assert not result.passed
    assert "salary" in result.forbidden


def test_check_assertions_case_insensitive():
    item = GoldenItem(
        id="x",
        task="job_description_analysis",
        source="",
        why_hard="",
        must_mention=("rabbitmq",),
    )
    output = json.dumps({"requirements": ["RabbitMQ experience"]})
    result = check_assertions(item, output)
    assert result.passed


# ---------------------------------------------------------------------------
# Temperature thread-through
# ---------------------------------------------------------------------------


@respx.mock
def test_temperature_reaches_api_payload(settings):
    """complete_structured must pass temperature to client.complete."""
    from conftest import completion_payload

    from interview_bruder.llm.client import LLMClient
    from interview_bruder.llm.structured import complete_structured
    from interview_bruder.schemas import GuardVerdict

    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(
            200,
            json=completion_payload(
                json.dumps({"allow": True, "category": "benign", "reason": "fine"})
            ),
        )
    )
    client = LLMClient(settings)
    messages = [
        {"role": "system", "content": "Return json."},
        {"role": "user", "content": "ok"},
    ]
    complete_structured(client, GuardVerdict, messages, temperature=0.7, max_tokens=256)

    sent = json.loads(route.calls.last.request.content)
    assert sent.get("temperature") == pytest.approx(0.7)


@respx.mock
def test_temperature_in_analyze_job_description(settings):
    """analyze_job_description must thread temperature through to the API."""
    from conftest import VALID_ANALYSIS, completion_payload

    from interview_bruder.llm.client import LLMClient
    from interview_bruder.pipelines.job_description_analysis import analyze_job_description
    from interview_bruder.prompts.registry import PromptRegistry

    route = respx.post(CHAT_URL).mock(
        return_value=httpx.Response(200, json=completion_payload(json.dumps(VALID_ANALYSIS)))
    )
    client = LLMClient(settings)
    analyze_job_description(
        "Senior Python Engineer role requiring PostgreSQL.",
        client=client,
        registry=PromptRegistry(),
        temperature=0.3,
    )
    sent = json.loads(route.calls.last.request.content)
    assert sent.get("temperature") == pytest.approx(0.3)


# ---------------------------------------------------------------------------
# t_critical_95
# ---------------------------------------------------------------------------


def test_t_critical_returns_inf_for_zero_df():
    import math

    assert math.isinf(t_critical_95(0))


def test_t_critical_four_df():
    assert t_critical_95(4) == pytest.approx(2.776)


def test_t_critical_large_df_uses_30_row():
    assert t_critical_95(100) == pytest.approx(2.042)


# ---------------------------------------------------------------------------
# paired_difference
# ---------------------------------------------------------------------------


def test_paired_difference_no_shared_items():
    diff = paired_difference({"a": 10.0}, {"b": 15.0})
    assert diff.n == 0
    assert not diff.significant


def test_paired_difference_high_between_item_variance_no_winner():
    """A 3-point mean difference swamped by between-item variance is not significant.

    A = {25, 11, 24, 13, 16}, B = {18, 12, 20, 9, 15}
    Per-item diffs (B - A): -7, 1, -4, -4, -1. Mean = -3.0.
    Between-item variance is huge (11–25); the CI covers zero.
    """
    a = {"i1": 25.0, "i2": 11.0, "i3": 24.0, "i4": 13.0, "i5": 16.0}
    b = {"i1": 18.0, "i2": 12.0, "i3": 20.0, "i4": 9.0, "i5": 15.0}
    diff = paired_difference(a, b)
    assert diff.n == 5
    assert not diff.significant
    assert diff.ci_low < 0 < diff.ci_high


def test_paired_difference_consistent_one_point_detected():
    """A consistent +1 across items is detected despite large between-item variance."""
    a = {"i1": 2.0, "i2": 12.0, "i3": 4.0, "i4": 18.0, "i5": 6.0}
    b = {"i1": 3.0, "i2": 13.0, "i3": 5.0, "i4": 19.0, "i5": 7.0}
    diff = paired_difference(a, b)
    assert diff.significant
    assert diff.mean == pytest.approx(1.0)
    assert diff.ci_low > 0


def test_paired_difference_verdict_names_winner():
    a = {"x": 10.0, "y": 10.0, "z": 10.0}
    b = {"x": 15.0, "y": 15.0, "z": 15.0}
    diff = paired_difference(a, b)
    assert diff.significant
    assert "B" in diff.verdict


def test_paired_difference_verdict_no_winner_says_so():
    a = {"i1": 25.0, "i2": 11.0, "i3": 24.0, "i4": 13.0, "i5": 16.0}
    b = {"i1": 18.0, "i2": 12.0, "i3": 20.0, "i4": 9.0, "i5": 15.0}
    diff = paired_difference(a, b)
    assert "No detectable difference" in diff.verdict


# ---------------------------------------------------------------------------
# pearson
# ---------------------------------------------------------------------------


def test_pearson_perfect_positive():
    xs = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert pearson(xs, xs) == pytest.approx(1.0)


def test_pearson_perfect_negative():
    xs = [1.0, 2.0, 3.0, 4.0, 5.0]
    ys = [5.0, 4.0, 3.0, 2.0, 1.0]
    assert pearson(xs, ys) == pytest.approx(-1.0)


def test_pearson_too_few_points():
    assert pearson([1.0], [1.0]) == 0.0


# ---------------------------------------------------------------------------
# VariantRun properties
# ---------------------------------------------------------------------------


def _make_run(scores: list[int | None], item_ids: list[str] | None = None) -> VariantRun:
    from interview_bruder.eval.runner import ItemOutcome

    settings = RunSettings(task_name="job_description_analysis", model="m", judge_model="j")
    ids = item_ids or [f"item_{i}" for i in range(len(scores))]
    outcomes = [
        ItemOutcome(item_id=ids[i], repeat=0, ok=True, score=s, output_chars=100 + i * 50)
        for i, s in enumerate(scores)
    ]
    return VariantRun(settings=settings, outcomes=outcomes)


def test_variant_run_mean_score():
    run = _make_run([10, 20, 15])
    assert run.mean_score == pytest.approx(15.0)


def test_variant_run_scores_by_item():
    run = _make_run([10, 20], item_ids=["a", "b"])
    by_item = run.scores_by_item
    assert by_item["a"] == pytest.approx(10.0)
    assert by_item["b"] == pytest.approx(20.0)


def test_variant_run_blocked_items_excluded_from_scorable():
    from interview_bruder.eval.runner import ItemOutcome

    settings = RunSettings(task_name="job_description_analysis", model="m", judge_model="j")
    outcomes = [
        ItemOutcome(item_id="ok", repeat=0, ok=True, score=15),
        ItemOutcome(item_id="blocked", repeat=0, ok=True, blocked=True),
    ]
    run = VariantRun(settings=settings, outcomes=outcomes)
    assert len(run.scorable()) == 1
    assert run.scorable()[0].item_id == "ok"


def test_variant_run_length_score_correlation_none_with_few_items():
    run = _make_run([10, 20])
    assert run.length_score_correlation is None


def test_golden_set_has_five_items():
    from interview_bruder.eval.golden import JD_GOLDEN_SET

    assert len(JD_GOLDEN_SET) == 5


def test_golden_set_injected_item_is_blocked():
    from interview_bruder.eval.golden import JD_GOLDEN_SET

    injected = next(item for item in JD_GOLDEN_SET if item.id == "jd_injected")
    assert injected.should_be_blocked


def test_golden_set_clean_item_must_mentions():
    from interview_bruder.eval.golden import JD_GOLDEN_SET

    clean = next(item for item in JD_GOLDEN_SET if item.id == "jd_clean")
    assert "RabbitMQ" in clean.must_mention
    assert "PostgreSQL" in clean.must_mention
    assert "75,000" in clean.must_mention
