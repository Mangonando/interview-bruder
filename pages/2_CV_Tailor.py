"""CV Tailor — upload a CV (PDF, DOCX, or TXT), tailor it, and export."""

from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from interview_bruder.cvio.writer import cv_to_docx_bytes, cv_to_pdf_bytes
from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.pricing import try_get_price_book
from interview_bruder.pipelines.cv_tailor import tailor_cv
from interview_bruder.pipelines.errors import (
    BudgetExceeded,
    FileRejected,
    InputBlocked,
    LLMError,
    StructuredOutputError,
)
from interview_bruder.prompts.registry import PromptRegistry
from interview_bruder.security.guards import InputGuard
from interview_bruder.ui import (
    config_status,
    get_session_budget,
    next_steps,
    page_setup,
    require_settings,
)

STATE_KEY = "cv_tailor_outcome"
JD_STATE_KEY = "job_description_outcome"

page_setup("CV Tailor", "📄")
config_status()
settings = require_settings()
registry = PromptRegistry()
budget = get_session_budget(settings)

st.title("CV Tailor")
st.caption("Upload your CV (PDF, DOCX, or TXT) and tailor it to the analyzed job description")

jd_outcome = st.session_state.get(JD_STATE_KEY)
if jd_outcome is None:
    st.info("Analyze a job description on the **Job Description Analyzer** page first")
    st.stop()

job_analysis = jd_outcome.analysis
st.success(
    f"Using analysis: **{job_analysis.role_title}** "
    f"{'at ' + job_analysis.company if job_analysis.company else ''}"
)

uploaded = st.file_uploader("Upload your CV", type=["pdf", "docx", "txt"])
submitted = st.button("Tailor CV", type="primary", disabled=uploaded is None)

if submitted and uploaded is not None:
    client = LLMClient(settings, price_book=try_get_price_book(settings))
    guard = InputGuard(settings, client=client, registry=registry)
    file_bytes = uploaded.read()

    with st.spinner("Extracting, guarding, and tailoring your CV..."):
        try:
            budget.check(planned_calls=2)
            outcome = tailor_cv(
                file_bytes,
                job_analysis,
                client=client,
                registry=registry,
                guard=guard,
                filename=uploaded.name,
                model=st.session_state.get("settings_model", settings.model_cheap),
                temperature=st.session_state.get("settings_temperature"),
                max_tokens=int(st.session_state.get("settings_max_tokens") or 16000),
            )
            budget.record(outcome.usage, outcome.cost_usd)
            st.session_state[STATE_KEY] = outcome
        except BudgetExceeded as exc:
            st.session_state.pop(STATE_KEY, None)
            st.error(str(exc))
        except FileRejected as exc:
            st.session_state.pop(STATE_KEY, None)
            st.warning(f"File rejected: {exc}")
        except InputBlocked as exc:
            st.session_state.pop(STATE_KEY, None)
            st.warning(f"Input blocked: {exc}")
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
    if outcome.fabrication_warnings:
        with st.expander(f"⚠️ {len(outcome.fabrication_warnings)} possible fabrication warning(s)"):
            st.caption(
                "These revised bullets contain numbers not found in your original CV. "
                "Review them carefully before submitting"
            )
            for w in outcome.fabrication_warnings:
                st.markdown(f"- {w}")

    st.subheader("Requirement Coverage")
    cov_data = [
        {
            "Requirement": c.requirement_text[:80],
            "Match": c.match.value,
            "Evidence": (c.evidence or "_none_")[:80],
        }
        for c in outcome.tailored_cv.coverage
    ]
    st.dataframe(pd.DataFrame(cov_data), hide_index=True, use_container_width=True)

    st.subheader("Tailored CV")
    st.markdown(outcome.rendered_md)

    st.subheader("Download")
    _company = job_analysis.company or "company"
    _slug = re.sub(r"[^\w]+", "_", _company.lower()).strip("_")
    _stem = f"001_moendel_cv_{_slug}"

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
            docx_bytes = cv_to_docx_bytes(
                outcome.parsed_cv, outcome.tailored_cv, vault=outcome.vault
            )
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
            pdf_bytes = cv_to_pdf_bytes(outcome.parsed_cv, outcome.tailored_cv, vault=outcome.vault)
            st.download_button(
                "PDF (.pdf)",
                data=pdf_bytes,
                file_name=f"{_stem}.pdf",
                mime="application/pdf",
            )
        except ImportError:
            st.caption("Install `fpdf2` for PDF export.")

    if outcome.extracted.hidden_spans:
        with st.expander(
            f"🔍 {len(outcome.extracted.hidden_spans)} hidden text span(s) detected in PDF"
        ):
            st.caption("These were found in the PDF but not sent to the LLM")
            for span in outcome.extracted.hidden_spans:
                st.code(f"Page {span.page} ({span.reason.value}): {span.text[:200]}")

    st.caption(
        f"Format: {outcome.extracted.fmt} · "
        f"Parse: {outcome.parse_result.repairs} repair(s) · "
        f"Tailor: {outcome.tailor_result.repairs} repair(s) · "
        f"{outcome.latency_s:.1f}s · "
        f"{outcome.usage.total_tokens:,} tokens"
    )

    next_steps(
        [
            ("/Cover_Letter", "Cover Letter"),
            ("/Mock_Interview", "Mock Interview"),
            ("/Interview_Study_Guide", "Study Guide"),
        ]
    )
