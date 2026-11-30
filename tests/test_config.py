import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from necromancer.core.config import Settings, load_settings

FAKE_KEY = "gsk_test_not_a_real_key_123"


def test_defaults_when_env_empty():
    s = Settings.from_env({})
    assert s.provider == "groq"
    assert s.groq_model is None
    assert s.groq_api_key is None
    assert s.ollama_host == "http://localhost:11434"
    assert s.ollama_model == "llama3.2"
    assert s.embed_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert s.workspaces_dir == Path("workspaces")
    assert s.llm_timeout == 120.0
    assert s.llm_max_retries == 5
    assert s.llm_max_input_tokens == 4000
    assert s.llm_max_batches == 3


def test_env_overrides():
    s = Settings.from_env(
        {
            "NECROMANCER_PROVIDER": "ollama",
            "NECROMANCER_GROQ_MODEL": "some-groq-model",
            "GROQ_API_KEY": FAKE_KEY,
            "NECROMANCER_OLLAMA_HOST": "http://gpu-box:11434",
            "NECROMANCER_OLLAMA_MODEL": "llama3.2:1b",
            "NECROMANCER_EMBED_MODEL": "sentence-transformers/paraphrase-MiniLM-L3-v2",
            "NECROMANCER_WORKSPACES_DIR": "/tmp/graves",
            "NECROMANCER_LLM_TIMEOUT": "30",
            "NECROMANCER_LLM_MAX_RETRIES": "2",
            "NECROMANCER_LLM_MAX_INPUT_TOKENS": "8000",
            "NECROMANCER_LLM_MAX_BATCHES": "1",
        }
    )
    assert s.provider == "ollama"
    assert s.groq_model == "some-groq-model"
    assert s.groq_api_key.get_secret_value() == FAKE_KEY
    assert s.ollama_host == "http://gpu-box:11434"
    assert s.ollama_model == "llama3.2:1b"
    assert s.embed_model == "sentence-transformers/paraphrase-MiniLM-L3-v2"
    assert s.workspaces_dir == Path("/tmp/graves")
    assert s.llm_timeout == 30.0
    assert s.llm_max_retries == 2
    assert s.llm_max_input_tokens == 8000
    assert s.llm_max_batches == 1


def test_provider_is_case_insensitive():
    assert Settings.from_env({"NECROMANCER_PROVIDER": "Ollama"}).provider == "ollama"


def test_unknown_provider_rejected():
    with pytest.raises(ValidationError):
        Settings.from_env({"NECROMANCER_PROVIDER": "openai"})


def test_api_key_uses_standard_name_only():
    s = Settings.from_env({"NECROMANCER_GROQ_API_KEY": FAKE_KEY})
    assert s.groq_api_key is None


def test_blank_values_fall_back_to_defaults():
    s = Settings.from_env({"NECROMANCER_OLLAMA_MODEL": "  ", "GROQ_API_KEY": ""})
    assert s.ollama_model == "llama3.2"
    assert s.groq_api_key is None


def test_unrelated_env_ignored():
    s = Settings.from_env({"OLLAMA_MODEL": "other", "NECROMANCER_UNKNOWN": "x"})
    assert s.ollama_model == "llama3.2"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("NECROMANCER_LLM_TIMEOUT", "0"),
        ("NECROMANCER_LLM_MAX_RETRIES", "0"),
        ("NECROMANCER_LLM_MAX_INPUT_TOKENS", "10"),
        ("NECROMANCER_LLM_MAX_BATCHES", "0"),
    ],
)
def test_invalid_limits_rejected(name, value):
    with pytest.raises(ValidationError):
        Settings.from_env({name: value})


def test_key_hidden_in_repr_and_dump():
    s = Settings.from_env({"GROQ_API_KEY": FAKE_KEY})
    assert FAKE_KEY not in repr(s)
    assert FAKE_KEY not in str(s)
    assert FAKE_KEY not in s.model_dump_json()


def test_load_settings_reads_dotenv(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        f"GROQ_API_KEY={FAKE_KEY}\nNECROMANCER_GROQ_MODEL=model-from-file\n", encoding="utf-8"
    )
    s = load_settings(dotenv, environ={})
    assert s.groq_api_key.get_secret_value() == FAKE_KEY
    assert s.groq_model == "model-from-file"


def test_real_env_overrides_dotenv(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "NECROMANCER_GROQ_MODEL=model-from-file\nNECROMANCER_PROVIDER=groq\n", encoding="utf-8"
    )
    s = load_settings(dotenv, environ={"NECROMANCER_PROVIDER": "ollama"})
    assert s.provider == "ollama"
    assert s.groq_model == "model-from-file"


def test_load_settings_without_dotenv(tmp_path):
    s = load_settings(tmp_path / "missing.env", environ={"NECROMANCER_OLLAMA_MODEL": "x"})
    assert s.ollama_model == "x"


def test_load_settings_does_not_modify_os_environ(tmp_path, monkeypatch):
    monkeypatch.delenv("NECROMANCER_GROQ_MODEL", raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text("NECROMANCER_GROQ_MODEL=model-from-file\n", encoding="utf-8")
    load_settings(dotenv)
    assert "NECROMANCER_GROQ_MODEL" not in os.environ
