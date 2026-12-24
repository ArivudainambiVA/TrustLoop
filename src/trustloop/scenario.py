from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from trustloop.policies import Policy


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env")
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "llama3.1:8b"
    llm_api_key: SecretStr = SecretStr("ollama")
    trustloop_db_path: Path = Path("data/trustloop.db")
    max_steps: PositiveInt = 10
    max_wall_seconds: PositiveInt = 120
    max_tokens: PositiveInt = 50000
    allowed_recipient_domains: list[str] = ["example.com"]
    allowed_tables: list[str] = []
    citerag_base_url: str = "http://localhost:8001"
    citerag_api_key: SecretStr = SecretStr("")

    @property
    def policy(self) -> Policy:
        return Policy(recipient_domains=self.allowed_recipient_domains, tables=self.allowed_tables)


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
        return cls.parse(yaml.safe_load(path.read_text(encoding="utf-8")), settings)

    @classmethod
    def parse(cls, data: Any, settings: Settings) -> "Scenario":
        """Validate a scenario mapping, taking missing budgets from settings."""
        if not isinstance(data, dict) or not isinstance(data.get("budgets", {}), dict):
            raise TypeError("Expected a scenario mapping with optional budget mapping")
        defaults = settings.model_dump(include=set(Limits.model_fields))
        return cls.model_validate({**data, "budgets": defaults | data.get("budgets", {})})
