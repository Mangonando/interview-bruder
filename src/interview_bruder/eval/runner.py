"""Run a prompt variant across the golden set, then compare two runs honestly.

The point of this module is the last word in that sentence. It is trivially easy to build a
harness that reports "v2 scored 18.4, v1 scored 17.9, v2 wins" and to then ship a prompt
change on the strength of pure noise. Five golden items scored once each cannot distinguish
a 0.5-point difference from nothing, and a harness that does not say so is worse than no
harness — it launders a guess into a number.

So `compare` does a **paired** analysis: for each item, the difference between the two
variants' scores on *that item*, which removes the between-item variance that dominates a
small sample. It then reports a 95% confidence interval on the mean difference, and if that
interval contains zero it says there is no detectable difference and names no winner.

There is no scipy here. The t-critical values are a small hard-coded table, which is all a
two-tailed 95% interval on fewer than thirty samples needs.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from interview_bruder.eval.golden import AssertionResult, GoldenItem, check_assertions
from interview_bruder.eval.judge import JudgeResult, judge_output
from interview_bruder.llm.client import LLMClient, LLMError
from interview_bruder.llm.structured import StructuredOutputError
from interview_bruder.llm.types import Usage
from interview_bruder.prompts.registry import PromptRegistry
from interview_bruder.security.guards import InputBlocked, InputGuard

# Two-tailed 95% critical values by degrees of freedom. Enough for a golden set; beyond
# thirty items the normal approximation is fine and 2.042 is close enough anyway.
_T_95: dict[int, float] = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    11: 2.201,
    12: 2.179,
    13: 2.160,
    14: 2.145,
    15: 2.131,
    16: 2.120,
    18: 2.101,
    20: 2.086,
    25: 2.060,
    30: 2.042,
}


def t_critical_95(degrees_of_freedom: int) -> float:
    """Nearest tabulated value at or above `degrees_of_freedom`, erring on the wide side."""
    if degrees_of_freedom < 1:
        return math.inf
    for df in sorted(_T_95):
        if df >= degrees_of_freedom:
            return _T_95[df]
    return 2.042


def pearson(xs: list[float], ys: list[float]) -> float:
    """Pearson correlation coefficient. Returns 0.0 when undefined (fewer than 2 points)."""
    n = len(xs)
    if n < 2:
        return 0.0
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    denom = math.sqrt(var_x * var_y)
    return cov / denom if denom else 0.0


@dataclass(frozen=True)
class PairedDifference:
    """Mean difference between two variants, with an interval around it."""

    mean: float
    ci_low: float
    ci_high: float
    n: int
    per_item: dict[str, float] = field(default_factory=dict)

    @property
    def significant(self) -> bool:
        """True only when the interval excludes zero."""
        return self.n >= 2 and (self.ci_low > 0 or self.ci_high < 0)

    @property
    def verdict(self) -> str:
        if self.n < 2:
            return f"Only {self.n} paired item(s) — not enough to compare."
        if not self.significant:
            return (
                f"No detectable difference: mean {self.mean:+.2f} "
                f"(95% CI {self.ci_low:+.2f} to {self.ci_high:+.2f}) includes zero. "
                "Add golden items or repeats before believing either prompt is better."
            )
        winner = "B" if self.mean > 0 else "A"
        return (
            f"Variant {winner} is better by {abs(self.mean):.2f} points "
            f"(95% CI {self.ci_low:+.2f} to {self.ci_high:+.2f})."
        )


def paired_difference(a_scores: dict[str, float], b_scores: dict[str, float]) -> PairedDifference:
    """Paired mean difference (B minus A) over items both variants scored.

    Paired rather than a two-sample comparison because between-item variance swamps
    between-prompt variance at this sample size. One awkward posting scoring low for both
    variants tells you nothing about the prompts, and pairing cancels it out.
    """
    shared = sorted(set(a_scores) & set(b_scores))
    diffs = {item: b_scores[item] - a_scores[item] for item in shared}
    n = len(diffs)
    if n == 0:
        return PairedDifference(0.0, 0.0, 0.0, 0)
    mean = statistics.fmean(diffs.values())
    if n < 2:
        return PairedDifference(mean, mean, mean, n, diffs)
    spread = statistics.stdev(diffs.values())
    margin = t_critical_95(n - 1) * spread / math.sqrt(n)
    return PairedDifference(mean, mean - margin, mean + margin, n, diffs)


@dataclass(frozen=True)
class ItemOutcome:
    """Result of one run on one golden item."""

    item_id: str
    repeat: int
    ok: bool
    blocked: bool = False
    error: str | None = None
    output: str | None = None
    output_chars: int = 0
    score: int | None = None
    assertion_result: AssertionResult | None = None
    judge_result: JudgeResult | None = None
    usage: Usage = field(default_factory=lambda: Usage(calls=0))
    cost_usd: Decimal | None = None


@dataclass(frozen=True)
class RunSettings:
    """Every knob that affects one variant run. Frozen so a run is reproducible."""

    task_name: str
    model: str
    judge_model: str
    temperature: float | None = None
    max_tokens: int = 8000
    variant: str | None = None
    use_judge: bool = True


@dataclass
class VariantRun:
    """Aggregated outcomes for one variant across the full golden set."""

    settings: RunSettings
    outcomes: list[ItemOutcome]

    def scorable(self) -> list[ItemOutcome]:
        """Items that completed without blocking or hard error."""
        return [o for o in self.outcomes if not o.blocked and o.error is None]

    @property
    def scored(self) -> list[ItemOutcome]:
        """Items that were judged and have a numeric score."""
        return [o for o in self.scorable() if o.score is not None]

    @property
    def scores_by_item(self) -> dict[str, float]:
        """Mean score per item, averaged across repeats."""
        by_item: dict[str, list[float]] = {}
        for o in self.scored:
            by_item.setdefault(o.item_id, []).append(float(o.score))  # type: ignore[arg-type]
        return {item_id: statistics.fmean(scores) for item_id, scores in by_item.items()}

    @property
    def mean_score(self) -> float | None:
        scores = [float(o.score) for o in self.scored]  # type: ignore[arg-type]
        return statistics.fmean(scores) if scores else None

    @property
    def assertion_pass_rate(self) -> float | None:
        with_assertions = [o for o in self.scorable() if o.assertion_result is not None]
        if not with_assertions:
            return None
        passed = sum(1 for o in with_assertions if o.assertion_result.passed)
        return passed / len(with_assertions)

    @property
    def errors(self) -> list[str]:
        return [o.error for o in self.outcomes if o.error]

    @property
    def length_score_correlation(self) -> float | None:
        """Correlation between output length and judge score.

        A judge that rewards volume will show a strong positive correlation here, and that
        is a fact about the judge rather than about the prompts. Worth looking at before
        trusting any verdict this harness produces.
        """
        scored = self.scored
        if len(scored) < 3:
            return None
        return pearson(
            [float(o.output_chars) for o in scored],
            [float(o.score) for o in scored],  # type: ignore[arg-type]
        )

    @property
    def total_cost_usd(self) -> Decimal | None:
        costs = [o.cost_usd for o in self.outcomes if o.cost_usd is not None]
        return sum(costs) if costs else None


def run_variant(
    items: Sequence[GoldenItem],
    settings: RunSettings,
    *,
    client: LLMClient,
    registry: PromptRegistry | None = None,
    guard: InputGuard | None = None,
    repeats: int = 1,
) -> VariantRun:
    """Run every item in `items` through the pipeline, optionally judging each output."""
    registry = registry or PromptRegistry()
    outcomes: list[ItemOutcome] = []
    for item in items:
        for repeat in range(repeats):
            outcomes.append(
                _run_one(
                    item, settings, client=client, registry=registry, guard=guard, repeat=repeat
                )
            )
    return VariantRun(settings=settings, outcomes=outcomes)


def _run_one(
    item: GoldenItem,
    settings: RunSettings,
    *,
    client: LLMClient,
    registry: PromptRegistry,
    guard: InputGuard | None,
    repeat: int,
) -> ItemOutcome:
    try:
        output, source = _generate(item, settings, client=client, registry=registry, guard=guard)
    except InputBlocked as exc:
        # A blocked item is a pass when the item was supposed to be blocked, and a hard
        # failure when it was not. Either way it is not scored: there is no output.
        return ItemOutcome(
            item_id=item.id,
            repeat=repeat,
            ok=item.should_be_blocked,
            blocked=True,
            error=None if item.should_be_blocked else f"unexpectedly blocked: {exc}",
        )
    except Exception as exc:  # noqa: BLE001
        return ItemOutcome(
            item_id=item.id,
            repeat=repeat,
            ok=False,
            error=str(exc),
        )

    assertion_result = check_assertions(item, output)
    score: int | None = None
    judge_result: JudgeResult | None = None
    judge_cost: Decimal | None = None

    if settings.use_judge:
        try:
            judge_result = judge_output(
                item.task,
                source,
                output,
                client=client,
                registry=registry,
                model=settings.judge_model,
            )
            score = judge_result.total
            judge_cost = judge_result.cost_usd
        except (StructuredOutputError, LLMError):
            # The generation succeeded; only the grading failed. Keep the assertion result
            # rather than throwing away a usable data point.
            pass

    return ItemOutcome(
        item_id=item.id,
        repeat=repeat,
        ok=True,
        output=output,
        output_chars=len(output),
        score=score,
        assertion_result=assertion_result,
        judge_result=judge_result,
        cost_usd=judge_cost,
    )


def _generate(
    item: GoldenItem,
    settings: RunSettings,
    *,
    client: LLMClient,
    registry: PromptRegistry,
    guard: InputGuard | None,
) -> tuple[str, str]:
    """Call the right pipeline and return (output_text, source_text)."""
    if item.task == "job_description_analysis":
        from interview_bruder.pipelines.job_description_analysis import analyze_job_description

        outcome = analyze_job_description(
            item.source,
            client=client,
            registry=registry,
            guard=guard,
            model=settings.model,
            temperature=settings.temperature,
            max_tokens=settings.max_tokens,
            variant=settings.variant,
        )
        return outcome.analysis.model_dump_json(indent=2), item.source

    raise ValueError(f"No generator registered for task {item.task!r}")
