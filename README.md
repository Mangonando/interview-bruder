# Interview Bruder

AI-powered interview preparation coach. Paste a job description, tailor your CV, generate a cover letter, run a mock interview, and pull a study guide — all in one Streamlit app backed by OpenRouter.

---

## Features

| Page | What it does |
|---|---|
| **Job Description Analyzer** | Parses any job posting into must-haves vs nice-to-haves, ATS keywords, red flags, interview topics, and evidence quotes |
| **CV Tailor** | Uploads your CV (PDF, DOCX, or TXT), rewrites each bullet to match the role, flags gaps and partial matches |
| **Cover Letter** | Drafts a targeted letter, runs an adversarial critique, and revises it — all in one click |
| **Mock Interview** | Live multi-turn AI interviewer with configurable persona (friendly / neutral / strict) and difficulty, plus STAR coaching after each answer |
| **Interview Study Guide** | Generates a bank of technical, behavioral, and role-specific questions with model answers tailored to seniority level |
| **Settings** | Configure API key, model tiers, temperature, token limits, and per-session cost budget |
| **Dev Lab** | A/B test prompt variants against a golden dataset with LLM-as-judge scoring and paired statistical significance testing |

### Recommended workflow

1. **Settings** → confirm API key and model preferences
2. **Job Description Analyzer** → paste the posting
3. **CV Tailor** → upload your CV (uses the analysis from step 2)
4. **Cover Letter** → generated from your tailored CV
5. **Mock Interview** or **Study Guide** → finish your prep

---

## Tech stack

- **Python 3.9+**
- **Streamlit 1.40+** — web UI
- **Pydantic 2.7+** — strict data validation and LLM output schemas
- **OpenAI SDK 1.40+** — pointed at OpenRouter via `base_url` override
- **OpenRouter** — LLM routing (`openai/gpt-5-nano`, `openai/gpt-5-mini`, `openai/gpt-5`)
- **pypdf / python-docx / fpdf2** — CV parsing and export
- **pandas** — results tables in Dev Lab
- **uv** — dependency management and lockfile
- **ruff** — linting and formatting
- **pytest + respx** — fully offline test suite (no API calls)

---

## Setup

### 1. Clone and install

```bash
git clone git@github.com:Mangonando/interview-bruder.git
cd interview-bruder
uv sync --all-extras
```

### 2. Configure credentials

Copy the example env file:

```bash
cp .env.example .env
```

Open `.env` and set your OpenRouter API key:

```env
OPENROUTER_API_KEY=sk-or-v1-your-key-here
```

Alternatively, create `.streamlit/secrets.toml` (takes priority over `.env`):

```toml
OPENROUTER_API_KEY = "sk-or-v1-your-key-here"
```

Get an API key at [openrouter.ai/keys](https://openrouter.ai/keys).

### 3. Run

```bash
uv run streamlit run app.py
```

Open [http://localhost:8501](http://localhost:8501).

---

## Configuration

All settings can be set via environment variables, `.env`, or `.streamlit/secrets.toml`. Secrets in `secrets.toml` take highest priority.

| Variable | Default | Description |
|---|---|---|
| `OPENROUTER_API_KEY` | — | **Required.** Your OpenRouter API key |
| `OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | API endpoint |
| `MODEL_CHEAP` | `openai/gpt-5-nano` | Used for parsing and drafting |
| `MODEL_DEFAULT` | `openai/gpt-5-mini` | Used for most tasks |
| `MODEL_STRONG` | `openai/gpt-5` | Used for judging and deep reasoning |
| `MAX_OUTPUT_TOKENS` | `1500` | Default token cap per request |
| `MAX_RETRIES` | `3` | Retry attempts on transient failures |
| `SESSION_MAX_CALLS` | `60` | Max API calls per session |
| `SESSION_MAX_TOKENS` | `400000` | Max tokens per session |
| `SESSION_MAX_COST_USD` | `1.00` | Cost ceiling per session |
| `GUARD_CLASSIFIER_ENABLED` | `true` | Enable LLM-based injection classifier |
| `REDACT_PII` | `true` | Redact email, phone, NI, SSN before sending to LLM |
| `DEV_LAB_ENABLED` | `false` | Unlock the Dev Lab page |

See `.env.example` for the full list.

---

## Project structure

```
interview-bruder/
├── app.py                          # Home page
├── pages/
│   ├── 1_Job_Description_Analyzer.py
│   ├── 2_CV_Tailor.py
│   ├── 3_Cover_Letter.py
│   ├── 4_Mock_Interview.py
│   ├── 5_Interview_Study_Guide.py
│   ├── 8_Settings.py
│   └── 9_Dev_Lab.py
├── src/interview_bruder/
│   ├── config.py                   # Settings (pydantic-settings)
│   ├── schemas.py                  # All Pydantic contracts (LLM output)
│   ├── llm/
│   │   ├── client.py               # OpenAI SDK wrapper with retry logic
│   │   ├── structured.py           # JSON mode + validation + one-shot repair
│   │   ├── pricing.py              # OpenRouter price lookups with 24h cache
│   │   ├── tokens.py               # Token budgeting for conversation trimming
│   │   └── types.py                # Usage, ModelPrice, LLMResponse
│   ├── pipelines/                  # Pure business logic (no Streamlit imports)
│   │   ├── job_description_analysis.py
│   │   ├── cv_tailor.py
│   │   ├── cover_letter.py
│   │   ├── interview.py
│   │   ├── study_guide.py
│   │   └── errors.py
│   ├── prompts/                    # Versioned prompt files (.v1.md, .v2.md)
│   │   └── registry.py             # Prompt loading, rendering, checksums
│   ├── security/
│   │   ├── guards.py               # Two-layer guard: deterministic + LLM classifier
│   │   ├── injection.py            # Regex-based injection pattern scanner
│   │   ├── pii.py                  # PII detection and stable-token redaction
│   │   └── budget.py               # Per-session spend limits
│   ├── cvio/
│   │   ├── reader.py               # PDF/DOCX/TXT extraction with hidden text detection
│   │   └── writer.py               # CV + cover letter → Markdown / DOCX / PDF
│   ├── eval/
│   │   ├── runner.py               # Prompt variant comparison with paired t-test
│   │   ├── judge.py                # LLM-as-judge on 5-dimension rubric
│   │   └── golden.py               # Golden dataset items with assertions
│   └── ui/
│       ├── bootstrap.py            # Session init, secrets promotion, nav, spinner
│       ├── hero.py                 # Animated SVG hero banner
│       ├── colors.py               # Brand palette constants
│       └── devlab.py               # Dev Lab rendering helpers
├── tests/                          # 23 test files — fully offline
├── scripts/
│   ├── smoke_call.py               # CLI tool to verify LLM access and pricing
│   └── generate_hero.py            # Regenerate the animated SVG hero
├── .streamlit/
│   ├── config.toml                 # Theme (green/black/peach palette)
│   └── secrets.toml.example        # Template for local secrets
├── .github/workflows/ci.yml        # GitHub Actions: lint → format → test
├── pyproject.toml
└── uv.lock
```

---

## Security

Every piece of user input goes through a two-layer guard before reaching any LLM:

1. **Deterministic scanner** — Unicode normalization, invisible character stripping, regex pattern matching for known injection signals (prompt override, role change, data exfiltration, etc.), plus a base64 decode pass to catch obfuscated payloads
2. **LLM classifier** — triggered when the deterministic layer flags a borderline input; uses the cheapest model to make a final allow/deny decision with a category label and reason

Additional protections:
- **PII redaction** — emails, phone numbers, IBANs, credit card numbers, and national IDs are replaced with stable tokens (`[[EMAIL_1]]`) before being sent to any LLM, then restored in the output
- **Hidden text detection** — PDFs are scanned for white-on-white text, invisible render modes, off-page content, and tiny fonts; detected spans are treated as BLOCK-severity signals
- **Per-session budget** — configurable ceilings on API calls, tokens, and USD spend; enforced before every pipeline call
- **Audit log** — every guard decision is written to `logs/guard_audit.csv`

---

## LLM layer

- **Retry logic** — equal-jitter exponential backoff (not the SDK's own retry) with `Retry-After` header support (seconds and HTTP-date)
- **Structured output** — JSON mode with Pydantic validation; one repair attempt if the first response fails schema validation, with the exact error messages fed back to the model
- **Cost tracking** — prices fetched from OpenRouter's `/api/v1/models` endpoint, cached to disk for 24 hours; reported cost (what OpenRouter actually charged) preferred over estimate
- **Model routing** — three tiers: cheap (parsing/drafting), default (most tasks), strong (judge/deep reasoning)

---

## Prompts

Prompts live in `src/interview_bruder/prompts/` as Markdown files with YAML frontmatter. Each file is versioned (`.v1.md`, `.v2.md`) for A/B testing via the Dev Lab.

| Prompt | Task |
|---|---|
| `job_description_analysis.v1/v2` | Parse job posting → structured requirements |
| `cv_parse.v1` | Raw CV text → ParsedCV schema |
| `cv_tailor.v1` | ParsedCV + job analysis → TailoredCV with bullet decisions |
| `cover_letter_draft.v1` | Draft cover letter |
| `cover_letter_critique.v1` | Adversarial review of draft |
| `cover_letter_revise.v1` | Rewrite draft based on critique |
| `interview_turn.v1` | One interviewer turn (question + reply) |
| `answer_coach.v1` | STAR scoring + rewritten answer |
| `study_guide.v1` | Bank of interview questions with model answers |
| `injection_classifier.v1` | Classify borderline inputs (benign vs injection) |
| `judge.v1` | LLM-as-judge on 5-dimension rubric |
| `repair.v1` | Generic repair prompt for schema validation failures |

User content is wrapped in nonce-tagged blocks (e.g. `<jd-a3f7b2c1>...</jd-a3f7b2c1>`) to prevent injected content from closing its own data tag.

---

## Development

### Run tests

```bash
uv run pytest
```

All 23 test files run offline — `respx` intercepts every HTTP call and fails loudly on any unmocked request. No `OPENROUTER_API_KEY` is needed.

### Lint and format

```bash
uv run ruff check .
uv run ruff format .
```

### Verify LLM access

```bash
uv run python scripts/smoke_call.py
# With options:
uv run python scripts/smoke_call.py --model openai/gpt-5 --reasoning-effort high
```

### Enable Dev Lab

Set `DEV_LAB_ENABLED=true` in your `.env` or `secrets.toml`, then open the **Dev Lab** page to run prompt variants against the golden dataset with LLM-as-judge scoring and statistical significance testing.

---

## CI

GitHub Actions runs on every push to `main` and on pull requests:

1. Install deps via `uv sync --all-extras` (uses `uv.lock` for reproducible builds)
2. `ruff check .` — lint
3. `ruff format --check .` — format
4. `pytest -q` — full test suite (no API key, all HTTP mocked)
