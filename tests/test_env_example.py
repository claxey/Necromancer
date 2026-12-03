"""`.env.example` must list the resurrect settings with the code defaults and no real keys."""

import re
from pathlib import Path

import pytest

from necromancer.core.config import Settings

ENV_EXAMPLE = Path(__file__).resolve().parent.parent / ".env.example"

# env var -> (Settings field, expected text in the file)
RESURRECT_ENTRIES = {
    "NECROMANCER_RESURRECT_MAX_ATTEMPTS": ("resurrect_max_attempts", "5"),
    "NECROMANCER_RESURRECT_MAX_LLM_CALLS": ("resurrect_max_llm_calls", "6"),
    "NECROMANCER_RESURRECT_MAX_CONTEXT_TOKENS": ("resurrect_max_context_tokens", "3000"),
    "NECROMANCER_SANDBOX_TEST_TIMEOUT": ("sandbox_test_timeout", "120"),
    "NECROMANCER_SANDBOX_INSTALL_TIMEOUT": ("sandbox_install_timeout", "300"),
    "NECROMANCER_SANDBOX_MAX_OUTPUT_BYTES": ("sandbox_max_output_bytes", "200000"),
}

REAL_KEY_PATTERNS = [re.compile(r"gsk_\w{20,}"), re.compile(r"AIza"), re.compile(r"AQ\.Ab")]


def parse_env_example() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


@pytest.mark.parametrize("name", sorted(RESURRECT_ENTRIES))
def test_resurrect_setting_present_with_default(name):
    assert parse_env_example().get(name) == RESURRECT_ENTRIES[name][1]


@pytest.mark.parametrize("name", sorted(RESURRECT_ENTRIES))
def test_example_default_matches_settings_default(name):
    field, _ = RESURRECT_ENTRIES[name]
    default = Settings.model_fields[field].default
    assert float(parse_env_example()[name]) == float(default)


def test_no_value_looks_like_a_real_key():
    for name, value in parse_env_example().items():
        for pattern in REAL_KEY_PATTERNS:
            assert not pattern.search(value), f"{name} looks like a real key"
