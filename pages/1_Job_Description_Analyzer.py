"""Job Description Analyzer. One pure function call, one rendered result.

Zero business logic. If you find yourself writing an `if` about must-haves versus
nice-to-haves in here, it belongs in `pipelines/job_description_analysis.py`.
"""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.pricing import format_usd, try_get_price_book
from interview_bruder.pipelines.errors import (
    BudgetExceeded,
    InputBlocked,
    LLMError,
    StructuredOutputError,
)
from interview_bruder.pipelines.job_description_analysis import (
    analyze_job_description,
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

STATE_KEY = "job_description_outcome"
PIPELINE_NAME = "job_description_analysis"

page_setup("Job Description Analyzer", "🔍")
config_status()
settings = require_settings()
registry = PromptRegistry()
budget = get_session_budget(settings)

st.title("Job Description Analyzer")
st.caption("Paste a job description. Get back structured, evidence-backed requirements")

# Read model and variant from Settings page (session state), with sensible defaults.
model = st.session_state.get("settings_model", settings.model_default)
temperature = st.session_state.get("settings_temperature")
max_tokens = int(st.session_state.get("settings_max_tokens") or 8000)
variant = st.session_state.get(
    f"settings_variant_{PIPELINE_NAME}", registry.default_variant(PIPELINE_NAME)
)

with st.form("jd_form"):
    job_description_text = st.text_area(
        "Job description",
        height=280,
        placeholder="Paste the full posting, including the requirements and nice-to-haves",
    )
    submitted = st.form_submit_button("Analyze", type="primary")

if submitted:
    client = LLMClient(settings, price_book=try_get_price_book(settings))
    guard = InputGuard(settings, client=client, registry=registry)
    with st.spinner("Reading the posting..."):
        try:
            budget.check()
            outcome = analyze_job_description(
                job_description_text,
                client=client,
                registry=registry,
                guard=guard,
                variant=variant,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            budget.record(outcome.usage, outcome.cost_usd)
            st.session_state[STATE_KEY] = outcome
            st.session_state["job_description_text"] = job_description_text
            st.session_state["last_run_metrics"] = {
                "cost": format_usd(outcome.cost_usd),
                "tokens": f"{outcome.usage.total_tokens:,}",
                "calls": outcome.usage.calls,
                "repairs": outcome.repairs,
                "latency": f"{outcome.latency_s:.1f}s",
                "prompt_label": outcome.prompt_label,
                "prompt_checksum": outcome.prompt_checksum,
                "model": outcome.model,
            }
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

outcome = st.session_state.get(STATE_KEY)
if outcome is not None:
    analysis = outcome.analysis

    if outcome.grounding_warnings:
        with st.expander(f"{len(outcome.grounding_warnings)} quote(s) could not be verified"):
            st.caption(
                "Each requirement must quote the posting. These quotes were not found in the "
                "text that was sent, so treat those rows with suspicion."
            )
            for warning in outcome.grounding_warnings:
                st.markdown(f"- {warning}")

    st.subheader(analysis.role_title)
    st.caption(
        " · ".join(
            part
            for part in (
                analysis.company,
                analysis.seniority.value,
                analysis.location,
                analysis.remote_policy.value,
                analysis.compensation or "compensation not stated",
            )
            if part
        )
    )
    st.write(analysis.summary)

    st.subheader(
        f"Requirements ({len(analysis.must_haves)} must, {len(analysis.nice_to_haves)} nice)"
    )
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "Kind": req.kind.value,
                    "Category": req.category.value,
                    "Requirement": req.text,
                    "Keywords": ", ".join(req.keywords),
                    "Quoted from the posting": req.evidence_quote,
                }
                for req in analysis.requirements
            ]
        ),
        width="stretch",
        hide_index=True,
    )

    left, right = st.columns(2)
    with left:
        st.subheader("ATS keywords")
        st.write(" · ".join(analysis.ats_keywords) or "_none extracted_")
        st.subheader("Likely interview topics")
        for topic in analysis.likely_interview_topics or ["_none extracted_"]:
            st.markdown(f"- {topic}")
    with right:
        st.subheader("Red flags")
        for flag in analysis.red_flags or ["_none found_"]:
            st.markdown(f"- {flag}")
        st.subheader("Responsibilities")
        for item in analysis.responsibilities or ["_none extracted_"]:
            st.markdown(f"- {item}")

    payload = analysis.model_dump(mode="json")
    with st.expander("Validated JSON"):
        st.json(payload)
    st.download_button(
        "Download JSON",
        data=json.dumps(payload, indent=2, ensure_ascii=False),
        file_name="job_description_analysis.json",
        mime="application/json",
    )
    st.caption(
        f"{outcome.prompt_label} · checksum {outcome.prompt_checksum} · served by {outcome.model}"
    )

    next_steps(
        [
            ("/CV_Tailor", "CV Tailor"),
            ("/Cover_Letter", "Cover Letter"),
            ("/Mock_Interview", "Mock Interview"),
            ("/Interview_Study_Guide", "Study Guide"),
        ]
    )
