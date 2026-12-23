from pathlib import Path

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "llama3.1:8b"
    llm_api_key: SecretStr = SecretStr("ollama")
    trustloop_db_path: Path = Path("data/trustloop.db")
    max_steps: PositiveInt = 10
    max_wall_seconds: PositiveInt = 120
    max_tokens: PositiveInt = 50000


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    max_steps: PositiveInt
    max_wall_seconds: PositiveInt
    max_tokens: PositiveInt


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task: str = Field(min_length=1)
    tools: list[str] = Field(min_length=1)
    budgets: Limits

    @classmethod
    def load(cls, path: Path, settings: Settings) -> "Scenario":
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("budgets", {}), dict):
            raise TypeError("Expected a scenario mapping with optional budget mapping")
        data["budgets"] = settings.model_dump(include=set(Limits.model_fields)) | data.get(
            "budgets", {}
        )
        return cls.model_validate(data)
