from pathlib import Path
from typing import Annotated

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
ModelId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    openai_api_key: SecretStr | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    offline: bool = Field(default=False, validation_alias="XINDUS_OFFLINE")
    live_clock: bool = Field(default=False, validation_alias="XINDUS_LIVE_CLOCK")
    duplicate_demo: bool = Field(default=False, validation_alias="XINDUS_DUPLICATE_DEMO")
    tool_limit: int = Field(default=10, gt=0, validation_alias="XINDUS_TOOL_LIMIT")
    model: ModelId = Field(default="gpt-6.2-sol", validation_alias="XINDUS_MODEL")
    smoke_model: ModelId = Field(default="gpt-6-luna", validation_alias="XINDUS_SMOKE_MODEL")
    debug_openai: bool = Field(default=False, validation_alias="XINDUS_DEBUG_OPENAI")

    @classmethod
    def from_env_file(cls, path: Path) -> "Settings":
        values = dotenv_values(path, interpolate=False)
        values["OPENAI_API_KEY"] = (values.get("OPENAI_API_KEY") or "").strip() or None
        return cls.model_validate(values)


settings = Settings.from_env_file(ENV_FILE)
