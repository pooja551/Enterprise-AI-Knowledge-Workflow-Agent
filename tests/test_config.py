import pytest

from app.config import Settings


def test_settings_allow_mock_mode_without_api_key() -> None:
    settings = Settings(openai_api_key=None, mock_llm=True)
    settings.validate_runtime_configuration()


def test_settings_require_api_key_when_mock_mode_disabled() -> None:
    settings = Settings(openai_api_key=None, mock_llm=False)

    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        settings.validate_runtime_configuration()


def test_non_development_requires_strong_authentication_secret() -> None:
    settings = Settings(environment="production", auth_secret_key=None)

    with pytest.raises(RuntimeError, match="AUTH_SECRET_KEY"):
        settings.validate_runtime_configuration()

    with pytest.raises(ValueError, match="32 characters"):
        Settings(auth_secret_key="too-short").validate_runtime_configuration()
