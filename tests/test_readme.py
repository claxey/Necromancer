"""The README must describe resurrect honestly: a best-effort sandbox, not a secure one."""

import re
from pathlib import Path

import pytest

from necromancer.cli.main import RESURRECT_NOTICE

README = (Path(__file__).resolve().parent.parent / "README.md").read_text(encoding="utf-8")

SECURITY_HEADING = "Security and sandbox limits"

RESURRECT_OPTIONS = ["--max-attempts", "--max-llm-calls", "--no-llm", "--force"]

RESURRECT_SETTINGS = [
    "NECROMANCER_RESURRECT_MAX_ATTEMPTS",
    "NECROMANCER_RESURRECT_MAX_LLM_CALLS",
    "NECROMANCER_RESURRECT_MAX_CONTEXT_TOKENS",
    "NECROMANCER_SANDBOX_TEST_TIMEOUT",
    "NECROMANCER_SANDBOX_INSTALL_TIMEOUT",
    "NECROMANCER_SANDBOX_MAX_OUTPUT_BYTES",
]


def github_slug(heading: str) -> str:
    """GitHub's anchor for a heading: lowercase, drop punctuation, spaces to hyphens."""
    text = heading.strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def section(heading: str) -> str:
    """Text under a `## heading` up to the next `## ` heading."""
    match = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", README, re.M | re.S)
    assert match, f"README has no '## {heading}' section"
    return match.group(1)


def test_old_nothing_is_executed_claim_is_gone():
    assert "Nothing is executed" not in README


@pytest.mark.parametrize("phrase", ["best-effort", "not a full sandbox"])
def test_sandbox_limits_are_stated(phrase):
    assert phrase in README


def test_resurrect_command_is_named():
    assert "necromancer resurrect" in README


@pytest.mark.parametrize("option", RESURRECT_OPTIONS)
def test_resurrect_option_is_named(option):
    assert f"resurrect {option}" in README


def test_security_heading_exists():
    assert re.search(rf"^## {SECURITY_HEADING}$", README, re.M)


def test_cli_notice_anchor_matches_security_heading():
    match = re.search(r"README\.md#([\w-]+)", RESURRECT_NOTICE)
    assert match, "the CLI notice does not link to a README anchor"
    assert match.group(1) == github_slug(SECURITY_HEADING)


@pytest.mark.parametrize("pattern", [r"secure", r"isolated", r"safe for untrusted"])
def test_sandbox_is_not_called_secure_isolated_or_safe(pattern):
    # Checked against the whole README: none of these words appears anywhere in it.
    assert not re.search(rf"\b{pattern}\b", README, re.I)


@pytest.mark.parametrize("name", RESURRECT_SETTINGS)
def test_setting_is_listed_in_configuration_table(name):
    rows = [line for line in section("Configuration").splitlines() if line.startswith("|")]
    assert any(line.startswith(f"| `{name}` |") for line in rows)
