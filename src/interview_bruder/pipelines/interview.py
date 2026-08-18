"""Mock interview turns and STAR answer coaching.

The session object is deliberately mutable and framework-free: Streamlit holds it in
`session_state`, but nothing here knows that. A FastAPI handler could keep the same
object in Redis and the pipeline would not notice.

Two things make the interview work over a long conversation:

* History is trimmed by token budget, not message count. Twelve short exchanges and
  twelve long ones are not the same amount of context, and a message-count limit either
  wastes the window or blows it depending on how talkative the candidate is.
* `topics_covered` accumulates across turns and is injected into every system message.
  It is what stops the interviewer re-asking a question whose exchange has already been
  trimmed out of the window. Without it, token-budget trimming would make the interviewer
  amnesiac in a way the candidate would immediately notice.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal

from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.structured import complete_structured, schema_for_prompt
from interview_bruder.llm.tokens import ContextBudget, TrimResult
from interview_bruder.llm.types import Usage
from interview_bruder.prompts.registry import PromptRegistry, wrap_as_data
from interview_bruder.schemas import (
    AnswerCoaching,
    Difficulty,
    InterviewerPersona,
    InterviewTurn,
    JobDescriptionAnalysis,
    MatchStrength,
    RequirementKind,
    Seniority,
    TailoredCV,
    check_invented_numbers,
)
from interview_bruder.security.budget import SessionBudget
from interview_bruder.security.guards import GuardDecision, InputBlocked, InputGuard

ANSWER_TAG = "candidate_answer"
SURFACE = "mock_interview"
COACH_SURFACE = "answer_coach"
MIN_ANSWER_CHARS = 1
TURN_MAX_TOKENS = 1200
COACH_MAX_TOKENS = 2500
MAX_EXCHANGES = 14


@dataclass
class InterviewSession:
    """Transcript plus calibration. Mutated in place by `next_turn`.

    Mutable on purpose. A chat is stateful, and returning a new session per turn would
    mean the caller reassigning it correctly every time or silently losing the transcript.
    """

    role_title: str
    seniority: Seniority = Seniority.UNSPECIFIED
    persona: InterviewerPersona = InterviewerPersona.NEUTRAL
    difficulty: Difficulty = Difficulty.STANDARD
    focus: list[str] = field(default_factory=list)
    transcript: list[dict[str, str]] = field(default_factory=list)
    topics_covered: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    context: ContextBudget = field(default_factory=ContextBudget)
    closed: bool = False

    @property
    def exchanges(self) -> int:
        return sum(1 for message in self.transcript if message["role"] == "assistant")

    @property
    def started(self) -> bool:
        return bool(self.transcript)

    def record_topic(self, topic: str) -> None:
        """Deduplicated case-insensitively; the model will not spell it the same way twice."""
        key = topic.strip().lower()
        if key and key not in {existing.lower() for existing in self.topics_covered}:
            self.topics_covered.append(topic.strip())


def build_focus(analysis: JobDescriptionAnalysis, tailored: TailoredCV | None = None) -> list[str]:
    """What to probe, hardest first.

    Gaps come first on purpose. An interview that only asks about a candidate's strengths
    is a pleasant waste of everyone's afternoon — the point of the exercise is to rehearse
    the questions that are going to be uncomfortable.
    """
    focus: list[str] = []
    if tailored is not None:
        focus += [
            f"GAP — no CV evidence: {item.requirement_text}"
            for item in tailored.coverage
            if item.match is MatchStrength.MISSING
        ]
        focus += [
            f"PARTIAL — thin CV evidence: {item.requirement_text}"
            for item in tailored.coverage
            if item.match is MatchStrength.PARTIAL
        ]
    focus += [
        f"MUST-HAVE: {requirement.text}"
        for requirement in analysis.requirements
        if requirement.kind is RequirementKind.MUST_HAVE
    ]
    focus += [f"TOPIC: {topic}" for topic in analysis.likely_interview_topics]

    seen: dict[str, None] = {}
    for item in focus:
        seen.setdefault(item, None)
    return list(seen)


def start_session(
    analysis: JobDescriptionAnalysis,
    *,
    tailored: TailoredCV | None = None,
    persona: InterviewerPersona = InterviewerPersona.NEUTRAL,
    difficulty: Difficulty = Difficulty.STANDARD,
    max_prompt_tokens: int = 12_000,
) -> InterviewSession:
    """Seed a session from the JD analysis, and the CV mapping when there is one."""
    return InterviewSession(
        role_title=analysis.role_title,
        seniority=analysis.seniority,
        persona=persona,
        difficulty=difficulty,
        focus=build_focus(analysis, tailored),
        context=ContextBudget(max_prompt_tokens=max_prompt_tokens),
    )


@dataclass(frozen=True)
class TurnOutcome:
    """One interviewer turn and the accounting behind it."""

    turn: InterviewTurn
    guard: GuardDecision | None
    trim: TrimResult
    usage: Usage = field(default_factory=lambda: Usage(calls=0))
    latency_s: float = 0.0
    repairs: int = 0
    cost_usd: Decimal | None = None
    prompt_label: str = ""


@dataclass(frozen=True)
class CoachingOutcome:
    """STAR coaching result and its accounting."""

    coaching: AnswerCoaching
    guard: GuardDecision | None
    fabrication_warnings: list[str]
    usage: Usage = field(default_factory=lambda: Usage(calls=0))
    latency_s: float = 0.0
    repairs: int = 0
    cost_usd: Decimal | None = None
    prompt_label: str = ""


# ---------------------------------------------------------------------------
# Few-shot examples for the answer coach
# ---------------------------------------------------------------------------

# Built as dicts and validated in tests. A schema change must break the test rather than
# silently teaching the model a stale shape.
_EXAMPLE_WEAK: dict = {
    "scores": [
        {
            "component": "situation",
            "score": 1,
            "evidence": "performance was a real issue",
            "improvement": "Name the system and the metric that was wrong.",
        },
        {
            "component": "task",
            "score": 0,
            "evidence": None,
            "improvement": "State what you specifically owned, as opposed to the team.",
        },
        {
            "component": "action",
            "score": 1,
            "evidence": "I dug into it",
            "improvement": "Say what you profiled, what you found, and what you changed.",
        },
        {
            "component": "result",
            "score": 1,
            "evidence": "we ended up making things a lot faster",
            "improvement": "Give the before and after figures.",
        },
    ],
    "overall": 3,
    "filler_phrases": [
        "I'm quite passionate about performance work",
        "which everyone was happy about",
        "we ended up making things a lot faster",
    ],
    "rewritten": (
        "At my last company we had a performance problem that I investigated and helped fix, "
        "and the system got faster afterwards. (This is as far as the original answer allows. "
        "The system, the metric, your specific role, what you changed, and the before and "
        "after numbers are all missing and only you can supply them.)"
    ),
    "verdict": ("Nothing here is checkable. Every clause would fit any engineer at any company."),
}

_EXAMPLE_STRONG: dict = {
    "scores": [
        {
            "component": "situation",
            "score": 5,
            "evidence": "Our payments API had a p99 of 1200 ms and the SLA was 500",
            "improvement": "Already strong. Keep the metric and the SLA in every answer.",
        },
        {
            "component": "task",
            "score": 5,
            "evidence": "I owned the fix",
            "improvement": "Perfect — single ownership stated clearly.",
        },
        {
            "component": "action",
            "score": 5,
            "evidence": (
                "I profiled it and found the settlement endpoint was doing an N+1 "
                "across the ledger table, so I replaced the loop with a single windowed "
                "query and added a covering index"
            ),
            "improvement": "Already excellent. Diagnosis → decision → change is the ideal pattern.",
        },
        {
            "component": "result",
            "score": 4,
            "evidence": "p99 came down to 180 ms",
            "improvement": (
                "Add the business impact if you know it — SLA restored, no more breach alerts."
            ),
        },
    ],
    "overall": 19,
    "filler_phrases": [],
    "rewritten": (
        "Our payments API had a p99 of 1200 ms against a 500 ms SLA. I owned the fix. "
        "I profiled the service and found the settlement endpoint doing an N+1 across the "
        "ledger table. I replaced it with a single windowed query and added a covering index. "
        "p99 came down to 180 ms. I left the write path alone because the ledger is "
        "append-only and I did not want to trade correctness for latency."
    ),
    "verdict": (
        "Near-perfect STAR. Every component is present, specific, and verifiable. "
        "The only addition that would strengthen it is the business outcome of meeting SLA."
    ),
}


# ---------------------------------------------------------------------------
# Pipeline functions
# ---------------------------------------------------------------------------


def next_turn(
    session: InterviewSession,
    answer: str | None,
    *,
    client: LLMClient,
    guard: InputGuard,
    registry: PromptRegistry | None = None,
    budget: SessionBudget | None = None,
    model: str | None = None,
    variant: str | None = None,
    temperature: float | None = None,
) -> TurnOutcome:
    """Advance the interview by one turn. Mutates `session`.

    Pass `answer=None` for the opening turn. Raises InputBlocked if the answer is refused,
    leaving the transcript untouched so the user can rephrase and retry.
    """
    decision: GuardDecision | None = None
    if answer is not None:
        # Every turn, not just the first. A conversation that guards only its opening is
        # one an attacker starts politely.
        decision = guard.check(answer, surface=SURFACE, min_chars=MIN_ANSWER_CHARS)
        if not decision.allowed:
            raise InputBlocked(decision.reason)
        answer = decision.redacted_text or answer

    if budget is not None:
        budget.check(planned_calls=1, planned_tokens=TURN_MAX_TOKENS)

    registry = registry or PromptRegistry()
    prompt = registry.get("interview_turn", variant)
    block = wrap_as_data(answer or "", ANSWER_TAG)

    scaffold = prompt.messages(
        schema=schema_for_prompt(InterviewTurn),
        data_tag=block.tag,
        role_title=session.role_title,
        seniority=session.seniority.value,
        persona=session.persona.value,
        difficulty=session.difficulty.value,
        focus="\n".join(f"- {item}" for item in session.focus) or "- General fit for the role.",
        covered=("\n".join(f"- {topic}" for topic in session.topics_covered) or "- (none yet)"),
        answer_wrapped=block.text,
    )
    trim = session.context.trim(scaffold[0], session.transcript, scaffold[1])

    result = complete_structured(
        client,
        InterviewTurn,
        trim.messages,
        model=model,
        max_tokens=TURN_MAX_TOKENS,
        temperature=temperature,
        registry=registry,
    )
    turn = result.value

    # Calibrate before appending: this is the one moment a real prompt-token count is
    # available for a message list whose character count is known exactly.
    session.context.observe(trim.messages, result.responses[-1].usage.prompt_tokens)

    if answer is not None:
        session.transcript.append({"role": "user", "content": answer})
    session.transcript.append({"role": "assistant", "content": turn.reply})
    session.record_topic(turn.topic)
    if turn.answer_note:
        session.notes.append(turn.answer_note)
    if turn.should_close or session.exchanges >= MAX_EXCHANGES:
        session.closed = True

    if budget is not None:
        budget.record(result.usage, result.cost_usd)

    return TurnOutcome(
        turn=turn,
        guard=decision,
        trim=trim,
        usage=result.usage,
        latency_s=result.latency_s,
        repairs=result.repairs,
        cost_usd=result.cost_usd,
        prompt_label=f"{prompt.label} ({prompt.checksum})",
    )


def coach_answer(
    question: str,
    answer: str,
    *,
    client: LLMClient,
    guard: InputGuard,
    registry: PromptRegistry | None = None,
    budget: SessionBudget | None = None,
    model: str | None = None,
    variant: str | None = None,
    temperature: float | None = None,
) -> CoachingOutcome:
    """Score one answer against STAR and rewrite it using only what the candidate said."""
    decision = guard.check(answer, surface=COACH_SURFACE, min_chars=20)
    if not decision.allowed:
        raise InputBlocked(decision.reason)
    cleaned = decision.redacted_text or answer

    if budget is not None:
        budget.check(planned_calls=1, planned_tokens=COACH_MAX_TOKENS)

    registry = registry or PromptRegistry()
    prompt = registry.get("answer_coach", variant)
    block = wrap_as_data(cleaned, ANSWER_TAG)

    result = complete_structured(
        client,
        AnswerCoaching,
        prompt.messages(
            schema=schema_for_prompt(AnswerCoaching),
            data_tag=block.tag,
            question=question.strip() or "(no question recorded)",
            answer_wrapped=block.text,
            example_one=json.dumps(_EXAMPLE_WEAK, indent=2),
            example_two=json.dumps(_EXAMPLE_STRONG, indent=2),
        ),
        model=model,
        max_tokens=COACH_MAX_TOKENS,
        temperature=temperature,
        registry=registry,
    )

    if budget is not None:
        budget.record(result.usage, result.cost_usd)

    return CoachingOutcome(
        coaching=result.value,
        guard=decision,
        # A rewritten answer with an invented metric is worse than a bad answer: the
        # candidate rehearses it and then says the number out loud in a real interview.
        fabrication_warnings=check_invented_numbers(result.value.rewritten, cleaned),
        usage=result.usage,
        latency_s=result.latency_s,
        repairs=result.repairs,
        cost_usd=result.cost_usd,
        prompt_label=f"{prompt.label} ({prompt.checksum})",
    )
