"""Interview Study Guide — questions and model answers from a job description."""

from __future__ import annotations

import streamlit as st

from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.pricing import format_usd, try_get_price_book
from interview_bruder.pipelines.errors import (
    BudgetExceeded,
    InputBlocked,
    LLMError,
    StructuredOutputError,
)
from interview_bruder.pipelines.study_guide import generate_study_guide
from interview_bruder.prompts.registry import PromptRegistry
from interview_bruder.schemas import QuestionCategory
from interview_bruder.security.guards import InputGuard
from interview_bruder.ui import (
    config_status,
    get_session_budget,
    page_setup,
    require_settings,
)

STATE_KEY = "study_guide_outcome"
JD_STATE_KEY = "job_description_outcome"

_CATEGORY_LABELS: dict[str, str] = {
    QuestionCategory.TECHNICAL.value: "Technical",
    QuestionCategory.BEHAVIORAL.value: "Behavioral",
    QuestionCategory.ROLE_SPECIFIC.value: "Role-Specific",
}

_SENIORITY_OPTIONS = ["junior", "mid", "senior", "staff", "principal"]

page_setup("Interview Study Guide", "📚")
config_status()
settings = require_settings()
registry = PromptRegistry()
budget = get_session_budget(settings)

st.title("Interview Study Guide")
st.caption("Choose question types and get model answers tailored to the role")

jd_outcome = st.session_state.get(JD_STATE_KEY)
if jd_outcome is None:
    st.info("Analyze a job description on the **Job Description Analyzer** page first")
    st.stop()

job_description_text = st.session_state.get("job_description_text", "")
job_analysis = jd_outcome.analysis
st.success(
    f"Using analysis: **{job_analysis.role_title}** "
    f"{'at ' + job_analysis.company if job_analysis.company else ''}"
)

model = st.session_state.get("settings_model", settings.model_default)
temperature = st.session_state.get("settings_temperature")
max_tokens = int(st.session_state.get("settings_max_tokens") or 16000)

# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

with st.form("study_guide_form"):
    col1, col2 = st.columns(2)
    with col1:
        selected_labels = st.multiselect(
            "Question categories",
            options=list(_CATEGORY_LABELS.values()),
            default=list(_CATEGORY_LABELS.values()),
            help="At least one category is required.",
        )
    with col2:
        seniority = st.selectbox("Seniority level", _SENIORITY_OPTIONS, index=1)

    submitted = st.form_submit_button("Generate questions", type="primary")

if submitted:
    label_to_value = {v: k for k, v in _CATEGORY_LABELS.items()}
    categories = [label_to_value[lbl] for lbl in selected_labels]

    if not categories:
        st.warning("Select at least one question category.")
    else:
        client = LLMClient(settings, price_book=try_get_price_book(settings))
        guard = InputGuard(settings, client=client, registry=registry)
        with st.spinner("Generating questions..."):
            try:
                budget.check()
                outcome = generate_study_guide(
                    job_description_text,
                    categories=categories,
                    seniority=seniority,
                    client=client,
                    registry=registry,
                    guard=guard,
                    model=model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                budget.record(outcome.usage, outcome.cost_usd)
                st.session_state[STATE_KEY] = outcome
            except BudgetExceeded as exc:
                st.session_state.pop(STATE_KEY, None)
                st.error(str(exc))
            except InputBlocked as exc:
                st.session_state.pop(STATE_KEY, None)
                st.warning(f"Input blocked by the security guard: {exc}")
            except StructuredOutputError as exc:
                st.session_state.pop(STATE_KEY, None)
                st.error("The model could not produce output matching the schema.")
                st.code(str(exc), language="text")
            except LLMError as exc:
                st.session_state.pop(STATE_KEY, None)
                st.error(f"{type(exc).__name__}")
                st.code(str(exc), language="text")

# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

outcome = st.session_state.get(STATE_KEY)
if outcome is not None:
    guide = outcome.guide

    st.subheader(guide.role_title)
    st.caption(f"Seniority: {guide.seniority.value} · {len(guide.questions)} questions")

    category_order = [
        QuestionCategory.TECHNICAL,
        QuestionCategory.BEHAVIORAL,
        QuestionCategory.ROLE_SPECIFIC,
    ]

    for cat in category_order:
        questions = guide.by_category(cat)
        if not questions:
            continue
        st.subheader(_CATEGORY_LABELS[cat.value])
        for i, q in enumerate(questions, 1):
            with st.expander(f"{i}. {q.question}"):
                st.caption(f"Why asked: {q.why_asked}")
                st.markdown("**Model answer**")
                st.write(q.model_answer)

    st.caption(
        f"{outcome.prompt_label} · checksum {outcome.prompt_checksum} · "
        f"served by {outcome.model} · "
        f"{format_usd(outcome.cost_usd)}"
    )
