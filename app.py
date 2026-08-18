"""Home — landing page."""

import streamlit as st

from interview_bruder.ui import config_status, page_setup, require_settings
from interview_bruder.ui.hero import hero_html

page_setup("Home", "👽")
config_status()
settings = require_settings()

# ── Hero ─────────────────────────────────────────────────────────────────────
st.markdown(hero_html(), unsafe_allow_html=True)

st.markdown(
    "Stop winging it. Interview Bruder reads the job description, tailors your CV, "
    "writes your cover letter, and then puts you in the hot seat, so you walk into "
    "the real interview having already done it once"
)


# ── Features ─────────────────────────────────────────────────────────────────
st.markdown(
    "<h2 style='text-align:center;margin-bottom:1rem;'>What you can do</h2>", unsafe_allow_html=True
)

st.markdown(
    """
<style>
.ib-grid {
    display:grid;
    grid-template-columns:repeat(3, 1fr);
    gap:1rem;
    margin-bottom:1rem;
}
.ib-card {
    background:#0D2318;
    border:1px solid #6EE87E;
    border-radius:14px;
    padding:1.5rem;
    text-decoration:none;
    display:block;
    cursor:pointer;
    transition:background 0.2s ease, box-shadow 0.2s ease;
}
.ib-card:hover {
    background:#122e1e;
    box-shadow:0 0 0 1px #6EE87E, 0 0 18px 4px rgba(110,232,126,0.35);
}
.ib-card h3 {
    color:#F5EAD8; margin:0 0 0.6rem 0; font-size:1.05rem; font-weight:700;
}
.ib-card p { color:#F5EAD8; margin:0; opacity:.85; font-size:.92rem; line-height:1.55; }
</style>

<div class="ib-grid">
  <a class="ib-card" href="/Job_Description_Analyzer" target="_self">
    <h3>Job Description Analyzer</h3>
    <p>Paste any job posting and get back a structured breakdown: must-haves vs nice-to-haves,
    ATS keywords, red flags, likely interview topics, and evidence quotes
    straight from the posting</p>
  </a>
  <a class="ib-card" href="/CV_Tailor" target="_self">
    <h3>CV Tailor</h3>
    <p>Upload your CV and let the app rewrite it to match the role. Every change is grounded in
    what you actually said, nothing is invented</p>
  </a>
  <a class="ib-card" href="/Cover_Letter" target="_self">
    <h3>Cover Letter</h3>
    <p>Get a targeted cover letter drafted, critiqued by an adversarial reviewer,
    and revised (all in one click), focused on why you fit this specific role</p>
  </a>
  <a class="ib-card" href="/Mock_Interview" target="_self">
    <h3>Mock Interview</h3>
    <p>Face a live AI interviewer seeded from the job description and your CV. Choose your
    interviewer's style (friendly, neutral, strict) and difficulty.
    Get STAR coaching on every answer</p>
  </a>
  <a class="ib-card" href="/Interview_Study_Guide" target="_self">
    <h3>Study Guide</h3>
    <p>Generate a bank of likely interview questions (technical, behavioral, and role-specific)
    with model answers tailored to the seniority level and the exact role you are applying for</p>
  </a>
</div>
""",
    unsafe_allow_html=True,
)


# ── Workflow ──────────────────────────────────────────────────────────────────
st.markdown(
    "<h2 style='text-align:center;margin-bottom:1rem;'>Recommended workflow</h2>",
    unsafe_allow_html=True,
)
st.markdown(
    """
<ol style="line-height:2;padding-left:1.5rem;">
  <li>Go to <strong>Settings</strong> and confirm your API key and model preferences</li>
  <li>Paste the job posting into <strong>Job Description Analyzer</strong></li>
  <li>Upload your CV to <strong>CV Tailor</strong> (the app uses the analysis from step 2)</li>
  <li>Generate a <strong>Cover Letter</strong> from your tailored CV</li>
  <li>Run a <strong>Mock Interview</strong> or pull a <strong>Study Guide</strong>
  to finish your prep</li>
</ol>
""",
    unsafe_allow_html=True,
)
