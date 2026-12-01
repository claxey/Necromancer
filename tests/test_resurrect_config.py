import pytest
from pydantic import ValidationError

from necromancer.core.config import Settings, load_settings

# field -> (env var, default, valid non-default value as env string, expected parsed value)
RESURRECT_SETTINGS = {
    "resurrect_max_attempts": ("NECROMANCER_RESURRECT_MAX_ATTEMPTS", 5, "2", 2),
    "resurrect_max_llm_calls": ("NECROMANCER_RESURRECT_MAX_LLM_CALLS", 6, "0", 0),
    "resurrect_max_context_tokens": ("NECROMANCER_RESURRECT_MAX_CONTEXT_TOKENS", 3000, "500", 500),
    "sandbox_test_timeout": ("NECROMANCER_SANDBOX_TEST_TIMEOUT", 120.0, "30.5", 30.5),
    "sandbox_install_timeout": ("NECROMANCER_SANDBOX_INSTALL_TIMEOUT", 300.0, "60", 60.0),
    "sandbox_max_output_bytes": ("NECROMANCER_SANDBOX_MAX_OUTPUT_BYTES", 200_000, "1000", 1000),
}


@pytest.mark.parametrize("field", RESURRECT_SETTINGS)
def test_env_var_names(field):
    assert Settings.env_name(field) == RESURRECT_SETTINGS[field][0]


def test_defaults_when_env_empty():
    s = Settings.from_env({})
    for field, (_, default, _, _) in RESURRECT_SETTINGS.items():
        assert getattr(s, field) == default, field


def test_env_overrides():
    env = {name: raw for name, _, raw, _ in RESURRECT_SETTINGS.values()}
    s = Settings.from_env(env)
    for field, (_, _, _, expected) in RESURRECT_SETTINGS.items():
        assert getattr(s, field) == expected, field


def test_blank_values_fall_back_to_defaults():
    s = Settings.from_env({"NECROMANCER_SANDBOX_TEST_TIMEOUT": "  "})
    assert s.sandbox_test_timeout == 120.0


def test_dotenv_in_working_directory_is_loaded(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        "NECROMANCER_RESURRECT_MAX_ATTEMPTS=3\nNECROMANCER_SANDBOX_INSTALL_TIMEOUT=45\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    s = load_settings(environ={})
    assert s.resurrect_max_attempts == 3
    assert s.sandbox_install_timeout == 45.0
    assert s.resurrect_max_llm_calls == 6


def test_real_env_overrides_dotenv(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("NECROMANCER_RESURRECT_MAX_LLM_CALLS=4\n", encoding="utf-8")
    s = load_settings(dotenv, environ={"NECROMANCER_RESURRECT_MAX_LLM_CALLS": "1"})
    assert s.resurrect_max_llm_calls == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("resurrect_max_attempts", "0"),
        ("resurrect_max_llm_calls", "-1"),
        ("resurrect_max_context_tokens", "499"),
        ("sandbox_test_timeout", "0"),
        ("sandbox_install_timeout", "-5"),
        ("sandbox_max_output_bytes", "999"),
        ("resurrect_max_attempts", "many"),
        ("sandbox_test_timeout", "soon"),
    ],
)
def test_invalid_values_rejected_naming_the_variable(field, value):
    env_var = RESURRECT_SETTINGS[field][0]
    with pytest.raises(ValidationError) as excinfo:
        Settings.from_env({env_var: value})
    errors = excinfo.value.errors()
    assert [e["loc"] for e in errors] == [(field,)]
    assert field in str(excinfo.value)


def test_invalid_value_in_dotenv_rejected(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("NECROMANCER_SANDBOX_MAX_OUTPUT_BYTES=10\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValidationError, match="sandbox_max_output_bytes"):
        load_settings(environ={})
