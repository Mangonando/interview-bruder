"""Cover Letter — draft, critique, and conditionally revise using the parsed CV."""

from __future__ import annotations

import re

import streamlit as st

from interview_bruder.cvio.writer import cover_letter_to_docx_bytes, cover_letter_to_pdf_bytes
from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.pricing import try_get_price_book
from interview_bruder.pipelines.cover_letter import generate_cover_letter
from interview_bruder.pipelines.errors import BudgetExceeded, LLMError, StructuredOutputError
from interview_bruder.prompts.registry import PromptRegistry
from interview_bruder.ui import (
    config_status,
    get_session_budget,
    next_steps,
    page_setup,
    require_settings,
)

STATE_KEY = "cover_letter_outcome"
JD_STATE_KEY = "job_description_outcome"
CV_STATE_KEY = "cv_tailor_outcome"

page_setup("Cover Letter", "📝")
config_status()
settings = require_settings()
registry = PromptRegistry()
budget = get_session_budget(settings)

st.title("Cover Letter")
st.caption(
    "Generates, critiques, and revises a cover letter using your parsed CV and the job description"
)

jd_outcome = st.session_state.get(JD_STATE_KEY)
cv_outcome = st.session_state.get(CV_STATE_KEY)

if jd_outcome is None:
    st.info("Analyze a job description on the **Job Description Analyzer** page first")
    st.stop()

if cv_outcome is None:
    st.info("Tailor your CV on the **CV Tailor** page first.")
    st.stop()

job_analysis = jd_outcome.analysis
parsed_cv = cv_outcome.parsed_cv
vault = cv_outcome.vault

st.success(
    f"Generating a cover letter for **{job_analysis.role_title}** "
    f"{'at ' + job_analysis.company if job_analysis.company else ''} "
    f"using **{parsed_cv.contact.name}**'s CV."
)

submitted = st.button("Generate Cover Letter", type="primary")

if submitted:
    client = LLMClient(settings, price_book=try_get_price_book(settings))
    model = st.session_state.get("settings_model", settings.model_cheap)

    with st.spinner("Drafting, critiquing, and revising..."):
        try:
            budget.check(planned_calls=3)
            outcome = generate_cover_letter(
                parsed_cv,
                job_analysis,
                client=client,
                registry=registry,
                vault=vault,
                model=model,
                temperature=st.session_state.get("settings_temperature"),
                max_tokens=int(st.session_state.get("settings_max_tokens") or 16000),
            )
            budget.record(outcome.usage, outcome.cost_usd)
            st.session_state[STATE_KEY] = outcome
        except BudgetExceeded as exc:
            st.session_state.pop(STATE_KEY, None)
            st.error(str(exc))
        except StructuredOutputError as exc:
            st.session_state.pop(STATE_KEY, None)
            st.error("The model could not produce valid output.")
            st.code(str(exc), language="text")
        except LLMError as exc:
            st.session_state.pop(STATE_KEY, None)
            st.error(f"{type(exc).__name__}")
            st.code(str(exc), language="text")

outcome = st.session_state.get(STATE_KEY)
if outcome is not None:
    must_fix = [p for p in outcome.critique.points if p.severity.value == "must_fix"]
    suggestions = [p for p in outcome.critique.points if p.severity.value == "suggestion"]
    praise = [p for p in outcome.critique.points if p.severity.value == "praise"]

    revised_label = " (revised after critique)" if outcome.revised else " (no revision needed)"
    st.subheader(f"Final Letter{revised_label}")
    st.markdown(outcome.rendered_md)

    with st.expander(
        f"Critique: {len(must_fix)} must-fix · {len(suggestions)} suggestions · {len(praise)} praise"  # noqa: E501
    ):
        if must_fix:
            st.markdown("**Must fix:**")
            for p in must_fix:
                st.markdown(f"- *{p.section}*: {p.observation}")
                if p.fix:
                    st.caption(f"  Fix: {p.fix}")
        if suggestions:
            st.markdown("**Suggestions:**")
            for p in suggestions:
                st.markdown(f"- *{p.section}*: {p.observation}")
        if praise:
            st.markdown("**Praised:**")
            for p in praise:
                st.markdown(f"- *{p.section}*: {p.observation}")

    if outcome.revised:
        with st.expander("Original draft (before revision)"):
            st.markdown(outcome.draft.body)

    st.subheader("Download")
    _company = job_analysis.company or "company"
    _slug = re.sub(r"[^\w]+", "_", _company.lower()).strip("_")
    _stem = f"001_moendel_cover_letter_{_slug}"

    col1, col2, col3 = st.columns(3)
    with col1:
        st.download_button(
            "Markdown (.md)",
            data=outcome.rendered_md.encode("utf-8"),
            file_name=f"{_stem}.md",
            mime="text/markdown",
        )
    with col2:
        try:
            docx_bytes = cover_letter_to_docx_bytes(outcome.final, vault=vault)
            st.download_button(
                "Word (.docx)",
                data=docx_bytes,
                file_name=f"{_stem}.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        except ImportError:
            st.caption("Install `python-docx` for .docx export.")
    with col3:
        try:
            pdf_bytes = cover_letter_to_pdf_bytes(outcome.final, vault=vault)
            st.download_button(
                "PDF (.pdf)",
                data=pdf_bytes,
                file_name=f"{_stem}.pdf",
                mime="application/pdf",
            )
        except ImportError:
            st.caption("Install `fpdf2` for PDF export.")

    st.caption(
        f"{'Revised' if outcome.revised else 'No revision'} · "
        f"{outcome.repairs} repair(s) · "
        f"{outcome.latency_s:.1f}s · "
        f"{outcome.usage.total_tokens:,} tokens"
    )

    next_steps(
        [
            ("/Mock_Interview", "Mock Interview"),
            ("/Interview_Study_Guide", "Study Guide"),
        ]
    )
