"""Mock Interview — live interviewer seeded from the job description and CV."""

from __future__ import annotations

import streamlit as st

from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.pricing import try_get_price_book
from interview_bruder.pipelines.errors import (
    BudgetExceeded,
    InputBlocked,
    LLMError,
    StructuredOutputError,
)
from interview_bruder.pipelines.interview import (
    CoachingOutcome,
    InterviewSession,
    TurnOutcome,
    coach_answer,
    next_turn,
    start_session,
)
from interview_bruder.prompts.registry import PromptRegistry
from interview_bruder.schemas import Difficulty, InterviewerPersona
from interview_bruder.security.guards import InputGuard
from interview_bruder.ui import (
    config_status,
    get_session_budget,
    next_steps,
    page_setup,
    require_settings,
)

SESSION_KEY = "interview_session"
OUTCOME_KEY = "interview_last_outcome"
COACH_KEY = "interview_last_coaching"
JD_STATE_KEY = "job_description_outcome"
CV_STATE_KEY = "cv_tailor_outcome"

page_setup("Mock Interview", "🎤")
config_status()
settings = require_settings()
registry = PromptRegistry()
budget = get_session_budget(settings)

st.title("Mock Interview")
st.caption(
    "A live interviewer grills you on your gaps and must-haves, "
    "seeded from the job description and your CV when available"
)

jd_outcome = st.session_state.get(JD_STATE_KEY)
if jd_outcome is None:
    st.info("Analyze a job description on the **Job Description Analyzer** page first")
    st.stop()

cv_outcome = st.session_state.get(CV_STATE_KEY)
job_analysis = jd_outcome.analysis
tailored_cv = cv_outcome.tailored_cv if cv_outcome else None

# ---------------------------------------------------------------------------
# Session controls (shown before the interview starts)
# ---------------------------------------------------------------------------

session: InterviewSession | None = st.session_state.get(SESSION_KEY)

if session is None:
    st.success(
        f"Interviewing for **{job_analysis.role_title}**"
        f"{' at ' + job_analysis.company if job_analysis.company else ''}."
    )
    if tailored_cv is None:
        st.caption("Tip: tailor your CV first, gaps and partial matches sharpen the focus list")

    col1, col2 = st.columns(2)
    with col1:
        persona_label = st.selectbox(
            "Interviewer style",
            options=["Neutral", "Friendly", "Strict"],
            index=0,
        )
    with col2:
        difficulty_label = st.selectbox(
            "Difficulty",
            options=["Standard", "Warmup", "Hard"],
            index=0,
        )

    if st.button("Start Interview", type="primary"):
        persona_map = {
            "Neutral": InterviewerPersona.NEUTRAL,
            "Friendly": InterviewerPersona.FRIENDLY,
            "Strict": InterviewerPersona.STRICT,
        }
        difficulty_map = {
            "Warmup": Difficulty.WARMUP,
            "Standard": Difficulty.STANDARD,
            "Hard": Difficulty.HARD,
        }
        session = start_session(
            job_analysis,
            tailored=tailored_cv,
            persona=persona_map[persona_label],
            difficulty=difficulty_map[difficulty_label],
        )
        st.session_state[SESSION_KEY] = session
        st.session_state.pop(OUTCOME_KEY, None)
        st.session_state.pop(COACH_KEY, None)
        st.rerun()
    st.stop()

# ---------------------------------------------------------------------------
# Active interview
# ---------------------------------------------------------------------------

model = st.session_state.get("settings_model", settings.model_default)
temperature = st.session_state.get("settings_temperature")
client = LLMClient(settings, price_book=try_get_price_book(settings))
guard = InputGuard(settings, client=client, registry=registry)

# Stop button — always visible during an active interview
if not session.closed and st.button("Stop Interview", type="secondary"):
    st.session_state.pop(SESSION_KEY, None)
    st.session_state.pop(OUTCOME_KEY, None)
    st.session_state.pop(COACH_KEY, None)
    st.rerun()

# Render the transcript
for message in session.transcript:
    role = "assistant" if message["role"] == "assistant" else "user"
    with st.chat_message(role):
        st.write(message["content"])

# Opening turn — fire automatically if transcript is empty
if not session.started:
    with st.spinner("Starting the interview..."):
        try:
            budget.check(planned_calls=1, planned_tokens=1200)
            outcome: TurnOutcome = next_turn(
                session,
                None,
                client=client,
                guard=guard,
                registry=registry,
                model=model,
                temperature=temperature,
            )
            budget.record(outcome.usage, outcome.cost_usd)
            st.session_state[OUTCOME_KEY] = outcome
        except BudgetExceeded as exc:
            st.error(str(exc))
            st.stop()
        except (LLMError, StructuredOutputError) as exc:
            st.error(f"Error starting interview: {exc}")
            st.stop()
    st.rerun()

# Input area
if session.closed:
    st.info("The interview is complete. See the debrief below.")
else:
    answer = st.chat_input("Your answer…")
    if answer:
        with st.spinner("Interviewer is responding..."):
            try:
                budget.check(planned_calls=1, planned_tokens=1200)
                outcome = next_turn(
                    session,
                    answer,
                    client=client,
                    guard=guard,
                    registry=registry,
                    model=model,
                )
                budget.record(outcome.usage, outcome.cost_usd)
                st.session_state[OUTCOME_KEY] = outcome
                st.session_state.pop(COACH_KEY, None)
            except InputBlocked as exc:
                st.warning(f"Input blocked: {exc}")
            except BudgetExceeded as exc:
                st.error(str(exc))
            except (LLMError, StructuredOutputError) as exc:
                st.error(f"Error: {exc}")
        st.rerun()

# ---------------------------------------------------------------------------
# STAR coach — shown after each answered turn
# ---------------------------------------------------------------------------

last_outcome: TurnOutcome | None = st.session_state.get(OUTCOME_KEY)
last_coaching: CoachingOutcome | None = st.session_state.get(COACH_KEY)

if last_outcome and session.transcript and not session.closed:
    last_question = last_outcome.turn.question
    user_turns = [m for m in session.transcript if m["role"] == "user"]

    if last_question and user_turns:
        with st.expander("Coach my last answer (STAR analysis)"):
            if last_coaching is None:
                if st.button("Analyze", key="coach_btn"):
                    with st.spinner("Scoring your answer..."):
                        try:
                            budget.check(planned_calls=1, planned_tokens=2500)
                            coaching = coach_answer(
                                last_question,
                                user_turns[-1]["content"],
                                client=client,
                                guard=guard,
                                registry=registry,
                                model=model,
                            )
                            budget.record(coaching.usage, coaching.cost_usd)
                            st.session_state[COACH_KEY] = coaching
                        except (
                            InputBlocked,
                            BudgetExceeded,
                            LLMError,
                            StructuredOutputError,
                        ) as exc:
                            st.error(f"Coach error: {exc}")
                    st.rerun()
            else:
                c = last_coaching.coaching
                st.metric("Overall STAR score", f"{c.overall} / 20")

                cols = st.columns(4)
                for col, score in zip(cols, c.scores):
                    with col:
                        st.metric(score.component.value.capitalize(), f"{score.score}/5")
                        if score.evidence:
                            st.caption(f'"{score.evidence}"')
                        st.caption(score.improvement)

                if c.filler_phrases:
                    st.warning("Filler phrases: " + " · ".join(f'"{p}"' for p in c.filler_phrases))

                st.subheader("Stronger version")
                st.write(c.rewritten)
                st.caption(c.verdict)

                if last_coaching.fabrication_warnings:
                    for w in last_coaching.fabrication_warnings:
                        st.error(w)

# ---------------------------------------------------------------------------
# Debrief — shown when the interview closes
# ---------------------------------------------------------------------------

if session.closed:
    st.subheader("Debrief")

    if session.notes:
        st.markdown("**Interviewer notes (not shown during the session):**")
        for note in session.notes:
            st.markdown(f"- {note}")
    else:
        st.caption("No interviewer notes recorded")

    if session.topics_covered:
        st.markdown("**Topics covered:**")
        st.write(", ".join(session.topics_covered))

    if st.button("Start a new interview"):
        st.session_state.pop(SESSION_KEY, None)
        st.session_state.pop(OUTCOME_KEY, None)
        st.session_state.pop(COACH_KEY, None)
        st.rerun()

    next_steps([("/Interview_Study_Guide", "Study Guide")])
