import pytest
from pydantic import ValidationError

from shipment_agent.config import Settings


def test_reads_dotenv_without_inheriting_shell_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "shell-only")
    monkeypatch.setenv("XINDUS_MODEL", "shell-model")
    env_file = tmp_path / ".env"
    env_file.write_text(
        'OPENAI_API_KEY=" file-only "\nXINDUS_TOOL_LIMIT=5\nXINDUS_DEBUG_OPENAI=1\n',
        encoding="utf-8",
    )

    config = Settings.from_env_file(env_file)

    assert config.openai_api_key.get_secret_value() == "file-only"
    assert "file-only" not in repr(config)
    assert config.tool_limit == 5
    assert config.debug_openai is True
    assert config.model == Settings().model


def test_missing_and_blank_key_are_unconfigured(tmp_path):
    env_file = tmp_path / ".env"
    assert Settings.from_env_file(env_file).openai_api_key is None
    env_file.write_text('OPENAI_API_KEY="  "\n', encoding="utf-8")
    assert Settings.from_env_file(env_file).openai_api_key is None


def test_invalid_setting_reports_the_field_without_its_value(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("XINDUS_TOOL_LIMIT=sensitive-value\n", encoding="utf-8")
    with pytest.raises(ValidationError, match="XINDUS_TOOL_LIMIT") as error:
        Settings.from_env_file(env_file)
    assert "sensitive-value" not in str(error.value)
