"""Dev Lab — prompt A/B, model picker, LLM judge. Gated behind DEV_LAB_ENABLED."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from interview_bruder.eval.golden import JD_GOLDEN_SET
from interview_bruder.eval.runner import RunSettings, VariantRun, paired_difference, run_variant
from interview_bruder.llm.client import LLMClient
from interview_bruder.llm.pricing import try_get_price_book
from interview_bruder.prompts.registry import PromptRegistry
from interview_bruder.security.guards import InputGuard
from interview_bruder.ui import (
    config_status,
    get_session_budget,
    page_setup,
    render_variant_run,
    require_settings,
)

RUN_A_KEY = "devlab_run_a"
RUN_B_KEY = "devlab_run_b"
TASK = "job_description_analysis"  # only JD items in the golden set right now

page_setup("Dev Lab", "🧪")
config_status()
settings = require_settings()
budget = get_session_budget(settings)

if not settings.dev_lab_enabled:
    st.warning("Dev Lab is off. Set `DEV_LAB_ENABLED=true` in .env or secrets.toml to unlock.")
    st.stop()

st.title("Dev Lab")
st.caption(
    "Run prompt variants against the golden set, score with an LLM judge, "
    "and compare with a paired confidence interval"
)

registry = PromptRegistry()
available_variants = registry.variants(TASK)

# ---------------------------------------------------------------------------
# Controls
# ---------------------------------------------------------------------------

st.subheader("Run settings")

col1, col2 = st.columns(2)
with col1:
    variant_a = st.selectbox("Variant A", available_variants, index=0, key="devlab_va")
with col2:
    default_b_index = min(1, len(available_variants) - 1)
    variant_b = st.selectbox(
        "Variant B", available_variants, index=default_b_index, key="devlab_vb"
    )

col3, col4, col5 = st.columns(3)
with col3:
    model = st.selectbox(
        "Generator model",
        [settings.model_cheap, settings.model_default, settings.model_strong],
        index=1,
    )
with col4:
    temperature_val = st.slider("Temperature", 0.0, 1.0, 0.0, 0.05)
    temperature: float | None = temperature_val if temperature_val > 0 else None
with col5:
    repeats = st.number_input("Repeats per item", min_value=1, max_value=3, value=1)

use_judge = st.toggle(
    "Run LLM judge (uses model_strong, costs more)",
    value=False,
    help="Off by default. Assertions are free and run regardless.",
)

st.caption(
    f"Golden set: {len(JD_GOLDEN_SET)} items · Judge model: {settings.model_strong} · Task: {TASK}"
)

# ---------------------------------------------------------------------------
# Run buttons
# ---------------------------------------------------------------------------

col_a, col_b, _ = st.columns(3)
with col_a:
    run_a_clicked = st.button("Run Variant A", type="primary")
with col_b:
    run_b_clicked = st.button("Run Variant B", type="primary")

if run_a_clicked or run_b_clicked:
    chosen_variant = variant_a if run_a_clicked else variant_b
    run_settings = RunSettings(
        task_name=TASK,
        model=model,
        judge_model=settings.model_strong,
        temperature=temperature,
        variant=chosen_variant,
        use_judge=use_judge,
    )
    client = LLMClient(settings, price_book=try_get_price_book(settings))
    guard = InputGuard(settings, client=client, registry=registry)

    n_items = sum(1 for item in JD_GOLDEN_SET if not item.should_be_blocked)
    judge_note = f" + {n_items} judge call(s)" if use_judge else ""
    with st.spinner(
        f"Running {TASK}.{chosen_variant} on {len(JD_GOLDEN_SET)} items "
        f"× {repeats} repeat(s){judge_note}…"
    ):
        run = run_variant(
            JD_GOLDEN_SET,
            run_settings,
            client=client,
            registry=registry,
            guard=guard,
            repeats=repeats,
        )

    state_key = RUN_A_KEY if run_a_clicked else RUN_B_KEY
    st.session_state[state_key] = run
    st.rerun()

# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

run_a: VariantRun | None = st.session_state.get(RUN_A_KEY)
run_b: VariantRun | None = st.session_state.get(RUN_B_KEY)

if run_a:
    render_variant_run(f"Variant A: `{run_a.settings.variant}`", run_a)

if run_b:
    render_variant_run(f"Variant B: `{run_b.settings.variant}`", run_b)

# ---------------------------------------------------------------------------
# Paired comparison
# ---------------------------------------------------------------------------

if run_a and run_b:
    st.subheader("Paired comparison (B vs A)")

    diff = paired_difference(run_a.scores_by_item, run_b.scores_by_item)

    if diff.n == 0:
        st.info("No items scored in both runs, run both variants with the judge enabled")
    else:
        verdict_type = (
            "success"
            if diff.significant and diff.mean > 0
            else ("error" if diff.significant and diff.mean < 0 else "info")
        )
        getattr(st, verdict_type)(diff.verdict)

        if diff.per_item:
            per_item_rows = [
                {"Item": item_id, "B − A": f"{delta:+.1f}"}
                for item_id, delta in sorted(diff.per_item.items())
            ]
            st.dataframe(pd.DataFrame(per_item_rows), hide_index=True, use_container_width=True)

    st.caption(
        "Paired 95% CI on the mean per-item score difference. "
        "If the interval contains zero, there is no detectable difference at this sample size"
    )

if not run_a and not run_b:
    st.info("Run at least one variant to see results.")
