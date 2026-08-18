"""Configuration. Pure Python: no Streamlit import, no network, no import-time side effects.

Precedence comes from pydantic-settings: constructor args > process env > .env > defaults.
`st.secrets` wins over `.env` because ui.bootstrap promotes it into the process env
*before* the first get_settings() call.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# src/interview_bruder/config.py -> src/interview_bruder -> src -> project root.
# Resolved from __file__ so the app works regardless of the shell's cwd.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

_PLACEHOLDERS = {"", "sk-or-v1-replace-me", "changeme", "your-key-here"}  # noqa: S105


class ConfigError(RuntimeError):
    """Configuration is missing or invalid. The message is written for a human to act on."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        # `model_cheap` and friends collide with Pydantic v2's reserved `model_` namespace.
        # Clearing it stops a UserWarning firing on every single import.
        protected_namespaces=(),
    )

    openrouter_api_key: SecretStr
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    model_cheap: str = "openai/gpt-5-nano"
    model_default: str = "openai/gpt-5-mini"
    model_strong: str = "openai/gpt-5"

    request_timeout_s: float = Field(default=60.0, gt=0)
    connect_timeout_s: float = Field(default=10.0, gt=0)
    max_retries: int = Field(default=3, ge=0, le=6)
    retry_base_delay_s: float = Field(default=0.5, gt=0)
    retry_max_delay_s: float = Field(default=8.0, gt=0)

    max_output_tokens: int = Field(default=1500, gt=0, le=32000)
    # Hard ceiling. Every request is clamped to this in LLMClient.complete, so no caller
    # anywhere in the codebase can ask for an unbounded generation.
    max_output_tokens_ceiling: int = Field(default=32000, gt=0, le=32000)

    guard_classifier_enabled: bool = True
    guard_fail_open_on_error: bool = False
    guard_max_input_chars: int = Field(default=20_000, gt=0)
    guard_max_upload_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    guard_max_pdf_pages: int = Field(default=15, gt=0)
    redact_pii: bool = True

    session_max_calls: int = Field(default=60, gt=0)
    session_max_tokens: int = Field(default=400_000, gt=0)
    session_max_cost_usd: float | None = 1.00

    openrouter_app_url: str | None = None
    openrouter_app_title: str | None = "Interview Bruder"

    dev_lab_enabled: bool = False

    @field_validator("openrouter_api_key")
    @classmethod
    def _reject_placeholder(cls, value: SecretStr) -> SecretStr:
        if value.get_secret_value().strip().lower() in _PLACEHOLDERS:
            raise ValueError("still set to the .env.example placeholder")
        return value

    @field_validator("openrouter_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        # The OpenAI SDK appends "/chat/completions"; a trailing slash yields a double slash,
        # which some proxies 404 on.
        return value.rstrip("/")


def _render_error(exc: ValidationError) -> str:
    problems = []
    for err in exc.errors():
        name = str(err["loc"][0]).upper() if err["loc"] else "(unknown field)"
        reason = "missing" if err["type"] == "missing" else err["msg"]
        problems.append(f"  - {name}: {reason}")

    return (
        "Interview Bruder is not configured.\n\n"
        + "\n".join(problems)
        + "\n\nSet these in ONE of the following (highest priority first):\n"
        "  1. .streamlit/secrets.toml\n"
        "     cp .streamlit/secrets.toml.example .streamlit/secrets.toml\n"
        "  2. shell environment         export OPENROUTER_API_KEY=sk-or-v1-...\n"
        f"  3. {ENV_FILE}\n"
        "                               cp .env.example .env\n\n"
        "Get a key at https://openrouter.ai/keys"
    )


def load_settings(env_file: Path | str | None = ENV_FILE) -> Settings:
    """Build Settings. Pass env_file=None to read process env only (used by tests)."""
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        raise ConfigError(_render_error(exc)) from exc


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached accessor. Call reset_settings_cache() if the environment changes underneath."""
    return load_settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
