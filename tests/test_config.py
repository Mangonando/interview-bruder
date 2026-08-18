import pytest

from interview_bruder.config import ConfigError, load_settings


@pytest.mark.parametrize("key", ["", "sk-or-v1-replace-me", None])
def test_bad_config_raises_config_error(monkeypatch, key):
    if key is not None:
        monkeypatch.setenv("OPENROUTER_API_KEY", key)
    with pytest.raises(ConfigError) as excinfo:
        load_settings(env_file=None)
    assert "OPENROUTER_API_KEY" in str(excinfo.value)
    assert "https://openrouter.ai/keys" in str(excinfo.value)


def test_valid_config_loads_correctly(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-do-not-print-me")
    monkeypatch.setenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1/")
    monkeypatch.setenv("MODEL_DEFAULT", "openai/gpt-5-mini")

    settings = load_settings(env_file=None)

    assert settings.model_default == "openai/gpt-5-mini"
    assert settings.dev_lab_enabled is False
    assert settings.openrouter_base_url == "https://openrouter.ai/api/v1"  # slash stripped
    assert "do-not-print-me" not in repr(settings)
    assert "do-not-print-me" not in str(settings.openrouter_api_key)
    assert settings.openrouter_api_key.get_secret_value() == "sk-or-v1-do-not-print-me"
