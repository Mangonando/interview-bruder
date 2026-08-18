"""Settings — model, prompt variants, and last-run metrics.

Selections are stored in st.session_state and read by every pipeline page.
"""

from __future__ import annotations

import streamlit as st

from interview_bruder.prompts.registry import PromptRegistry
from interview_bruder.ui import config_status, page_setup, require_settings

SESSION_MODEL = "settings_model"
SESSION_TEMPERATURE = "settings_temperature"
SESSION_MAX_TOKENS = "settings_max_tokens"
SESSION_VARIANT_PREFIX = "settings_variant_"
SESSION_LAST_RUN = "last_run_metrics"

page_setup("Settings", "🎛️")
config_status()
settings = require_settings()
registry = PromptRegistry()

st.title("Settings")
st.caption("Model and prompt choices apply to all pages")

# ── Model picker ────────────────────────────────────────────────────────
st.subheader("Model")

model_options = {
    settings.model_cheap: f"Cheap: {settings.model_cheap}",
    settings.model_default: f"Default: {settings.model_default}",
    settings.model_strong: f"Strong: {settings.model_strong}",
}

current_model = st.session_state.get(SESSION_MODEL, settings.model_default)
if current_model not in model_options:
    current_model = settings.model_default

selected_model = st.selectbox(
    "Model",
    options=list(model_options.keys()),
    format_func=lambda m: model_options[m],
    index=list(model_options.keys()).index(current_model),
    label_visibility="collapsed",
)
st.session_state[SESSION_MODEL] = selected_model

# ── Temperature & max tokens ────────────────────────────────────────────
st.subheader("Generation settings")

use_default_temp = st.checkbox(
    "Use model default temperature",
    value=st.session_state.get(SESSION_TEMPERATURE) is None,
    help="Uncheck to set an explicit temperature. 0 = deterministic, 1+ = more creative.",
)
if use_default_temp:
    st.session_state[SESSION_TEMPERATURE] = None
else:
    temp = st.slider(
        "Temperature",
        min_value=0.0,
        max_value=2.0,
        value=float(st.session_state.get(SESSION_TEMPERATURE) or 0.7),
        step=0.05,
    )
    st.session_state[SESSION_TEMPERATURE] = temp

max_tokens = st.slider(
    "Max tokens",
    min_value=256,
    max_value=16000,
    value=int(st.session_state.get(SESSION_MAX_TOKENS) or 8000),
    step=256,
    help="Maximum tokens the model may generate per call.",
)
st.session_state[SESSION_MAX_TOKENS] = max_tokens

# ── Prompt variants per pipeline ────────────────────────────────────────
multi_variant_names = [n for n in registry.names() if len(registry.variants(n)) > 1]

if multi_variant_names:
    st.subheader("Prompt variants")
    st.caption("Only pipelines with more than one version are shown here")

    for name in multi_variant_names:
        variants = registry.variants(name)
        session_key = f"{SESSION_VARIANT_PREFIX}{name}"
        default_variant = registry.default_variant(name)
        current_variant = st.session_state.get(session_key, default_variant)
        if current_variant not in variants:
            current_variant = default_variant

        chosen = st.selectbox(
            name.replace("_", " ").title(),
            variants,
            index=variants.index(current_variant),
        )
        st.session_state[session_key] = chosen

        prompt = registry.get(name, chosen)
        st.caption(
            f"`{prompt.label}` · checksum `{prompt.checksum}` · {prompt.meta.get('technique', '')}"
        )
        if prompt.meta.get("description"):
            st.caption(prompt.meta["description"])

# Ensure single-variant pipelines always have their default stored in session state.
for name in registry.names():
    if name not in multi_variant_names:
        st.session_state.setdefault(
            f"{SESSION_VARIANT_PREFIX}{name}", registry.default_variant(name)
        )

# ── Last run metrics ────────────────────────────────────────────────────
st.subheader("Last analysis")

metrics = st.session_state.get(SESSION_LAST_RUN)
if metrics is None:
    st.info("No analysis has been run yet in this session")
else:
    col_cost, col_tokens, col_calls, col_latency = st.columns(4)
    col_cost.metric("Cost", metrics["cost"])
    col_tokens.metric("Tokens", metrics["tokens"])
    col_calls.metric(
        "Calls",
        metrics["calls"],
        delta=f"{metrics['repairs']} repair" if metrics.get("repairs") else None,
        delta_color="inverse",
    )
    col_latency.metric("Latency", metrics["latency"])
    st.caption(
        f"{metrics['prompt_label']} · checksum {metrics['prompt_checksum']}"
        f" · served by {metrics['model']}"
    )
