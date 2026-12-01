"""Runtime settings, loaded from environment variables and an optional .env file."""

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, Field, SecretStr

ENV_PREFIX = "NECROMANCER_"

# Fields read from a variable other than NECROMANCER_<FIELD>.
# GROQ_API_KEY keeps its standard name so an existing Groq setup works unchanged.
_ENV_NAME_OVERRIDES = {"groq_api_key": "GROQ_API_KEY"}

ProviderName = Literal["groq", "ollama"]


class Settings(BaseModel):
    provider: ProviderName = "groq"
    groq_model: str | None = None
    groq_api_key: SecretStr | None = None
    ollama_host: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"
    embed_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    workspaces_dir: Path = Path("workspaces")
    no_banner: bool = False  # hide the start-up banner
    llm_timeout: float = Field(default=120.0, gt=0)
    llm_max_retries: int = Field(default=5, ge=1)
    llm_max_input_tokens: int = Field(default=4000, ge=500)
    llm_max_batches: int = Field(default=3, ge=1)
    # resurrect
    resurrect_max_attempts: int = Field(default=5, ge=1)
    resurrect_max_llm_calls: int = Field(default=6, ge=0)  # 0 disables LLM calls
    resurrect_max_context_tokens: int = Field(default=3000, ge=500)
    sandbox_test_timeout: float = Field(default=120.0, gt=0)
    sandbox_install_timeout: float = Field(default=300.0, gt=0)
    sandbox_max_output_bytes: int = Field(default=200_000, ge=1000)

    @staticmethod
    def env_name(field: str) -> str:
        return _ENV_NAME_OVERRIDES.get(field, ENV_PREFIX + field.upper())

    @classmethod
    def from_env(cls, env: Mapping[str, str | None] | None = None) -> "Settings":
        """Build settings from a mapping (default: os.environ). Unset or blank values use defaults.

        Missing Groq credentials are not an error here. They are checked when the
        provider is built, so commands that don't need the LLM work without them.
        """
        env = os.environ if env is None else env
        values: dict[str, str] = {}
        for field in cls.model_fields:
            raw = env.get(cls.env_name(field))
            if raw is not None and raw.strip():
                values[field] = raw.strip()
        if "provider" in values:
            values["provider"] = values["provider"].lower()
        return cls(**values)


def load_settings(
    dotenv_path: str | Path = ".env", environ: Mapping[str, str] | None = None
) -> Settings:
    """Settings from `.env` (if it exists) overlaid with real environment variables.

    Real environment variables win. `os.environ` is not modified.
    """
    environ = os.environ if environ is None else environ
    path = Path(dotenv_path)
    file_values = dotenv_values(path) if path.is_file() else {}
    merged: dict[str, str | None] = {**file_values, **environ}
    return Settings.from_env(merged)
