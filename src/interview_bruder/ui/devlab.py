"""Dev Lab display helpers — Streamlit rendering for eval results.

Kept in ui/ (the only package under src/ permitted to import streamlit) rather than in
pages/9_Dev_Lab.py because pages must not define functions or classes.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from interview_bruder.eval.runner import VariantRun


def render_variant_run(label: str, run: VariantRun) -> None:
    """Render one VariantRun's summary metrics, error list, and per-item table."""
    s = run.settings
    st.subheader(label)
    n_items = len({o.item_id for o in run.outcomes})
    repeats = len(run.outcomes) // n_items if n_items else 1
    st.caption(
        f"Variant: `{s.variant}` · model: `{s.model}` · "
        f"temperature: {s.temperature if s.temperature is not None else 'default'} · "
        f"repeats: {repeats}"
    )

    m1, m2, m3, m4 = st.columns(4)
    pass_rate = run.assertion_pass_rate
    mean_score = run.mean_score
    corr = run.length_score_correlation
    cost = run.total_cost_usd

    with m1:
        st.metric(
            "Assertion pass rate",
            f"{pass_rate:.0%}" if pass_rate is not None else "—",
        )
    with m2:
        st.metric(
            "Mean judge score",
            f"{mean_score:.1f} / 25" if mean_score is not None else "—",
        )
    with m3:
        corr_label = f"{corr:+.2f}" if corr is not None else "—"
        corr_help = (
            "Length↔score correlation. A strong positive value means the judge rewards"
            " length, not quality."
        )
        st.metric("Length↔score r", corr_label, help=corr_help)
    with m4:
        st.metric("Judge cost", f"${cost:.4f}" if cost is not None else "—")

    if run.errors:
        with st.expander(f"{len(run.errors)} error(s)"):
            for err in run.errors:
                st.code(err)

    rows = []
    for o in run.outcomes:
        ar = o.assertion_result
        rows.append(
            {
                "Item": o.item_id,
                "Repeat": o.repeat,
                "Status": "blocked" if o.blocked else ("error" if o.error else "ok"),
                "Assertions": (
                    f"{ar.checked - len(ar.missing) - len(ar.forbidden)}/{ar.checked} pass"
                    if ar
                    else "—"
                ),
                "Score": o.score if o.score is not None else "—",
                "Chars": o.output_chars if o.output_chars else "—",
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)

    if corr is not None and corr > 0.6:
        st.warning(
            f"Length↔score correlation is {corr:+.2f}. "
            "The judge may be rewarding length rather than quality — "
            "treat these scores with extra scepticism."
        )
