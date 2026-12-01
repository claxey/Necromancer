"""End-to-end autopsy on the fixture, with fake LLM, embedder, and registry."""

import httpx
import pytest

from necromancer.core.autopsy import AutopsyEnvelope, run_autopsy
from necromancer.core.config import Settings
from necromancer.core.errors import WorkspaceNotIndexedError
from necromancer.core.llm import FakeEmbedder, FakeProvider, GroqProvider, RetryPolicy
from necromancer.core.workspace import Workspace
from tests.helpers import REGISTRY_NOW, FakeRegistry, expected_findings, make_indexed_workspace

FAKE_KEY = "gsk_test_not_a_real_key_123"
SUMMARY = "Graveyard is a small Python 2 tool that turns CSV files into HTML reports."


@pytest.fixture
def ws(tmp_path) -> Workspace:
    return make_indexed_workspace(tmp_path)


def autopsy(ws, **kwargs):
    kwargs.setdefault("provider", FakeProvider(reply=SUMMARY))
    kwargs.setdefault("embedder", FakeEmbedder())
    kwargs.setdefault("fetch_json", FakeRegistry())
    kwargs.setdefault("settings", Settings())
    kwargs.setdefault("now", REGISTRY_NOW)
    return run_autopsy(ws.path, **kwargs)


# ---------- the full report ----------


def test_full_report_on_fixture(ws):
    messages: list[str] = []
    result = autopsy(ws, on_progress=messages.append)
    report = result.report

    assert result.output_path == ws.report_path
    envelope = AutopsyEnvelope.model_validate_json(ws.autopsy_json_path.read_text("utf-8"))
    assert (result.json_path, envelope.schema_version, envelope.report) == (
        ws.autopsy_json_path, 1, report)
    assert result.warnings == []
    assert report.project == "ghost/graveyard"
    assert report.source == "https://github.com/ghost/graveyard"
    assert report.summary == SUMMARY

    status = {(d.ecosystem, d.name.lower(), d.manifest): d.status for d in report.dependencies}
    assert status == {
        ("pypi", "django", "requirements.txt"): "outdated",
        ("pypi", "nose", "requirements.txt"): "dead",
        ("pypi", "requests", "requirements.txt"): "alive",
        ("pypi", "django", "setup.py"): "outdated",
        ("pypi", "nose", "setup.py"): "dead",
        ("pypi", "pil", "setup.py"): "dead",
        ("npm", "left-pad", "package.json"): "dead",
        ("npm", "grunt", "package.json"): "outdated",
    }

    found = {(f.path, f.line, f.rule_id) for f in report.findings}
    assert found == expected_findings()

    # 3 dead packages (nose, PIL, left-pad; nose counted once) x3 = 9
    # 2 outdated packages (Django counted once, grunt) = 2
    # 17 errors, capped at 10; 2 warnings -> 1
    assert report.risk.score == 22
    assert report.risk.level == "Critical"

    md = ws.report_path.read_text(encoding="utf-8")
    assert md.startswith("# 🪦 Autopsy Report: ghost/graveyard")
    assert SUMMARY in md
    assert "💀 dead" in md and "⚠️ outdated" in md
    assert "**Critical** (score 22)" in md
    assert messages[-1] == f"Wrote {ws.report_path}"


def test_output_to_file(ws, tmp_path):
    out = tmp_path / "reports" / "graveyard.md"
    result = autopsy(ws, output=out)
    assert result.output_path == out
    assert out.read_text(encoding="utf-8").startswith("# 🪦 Autopsy Report")
    assert not ws.report_path.exists()


def test_output_to_existing_folder(ws, tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    result = autopsy(ws, output=folder)
    assert result.output_path == folder / "AUTOPSY.md"
    assert result.output_path.is_file()


def test_rerun_overwrites_report(ws):
    autopsy(ws, provider=FakeProvider(reply="first"))
    autopsy(ws, provider=FakeProvider(reply="second"))
    md = ws.report_path.read_text(encoding="utf-8")
    assert "second" in md and "first" not in md


# ---------- workspace problems ----------


def test_not_a_workspace(tmp_path):
    with pytest.raises(WorkspaceNotIndexedError, match="necromancer exhume"):
        run_autopsy(tmp_path / "nowhere", settings=Settings())


def test_workspace_without_index(tmp_path):
    ws = make_indexed_workspace(tmp_path, index=False)
    with pytest.raises(WorkspaceNotIndexedError, match="--force"):
        autopsy(ws)
    assert not ws.report_path.exists()


# ---------- the LLM can fail; the report is still written ----------


def assert_rule_sections_present(ws):
    md = ws.report_path.read_text(encoding="utf-8")
    assert "_Summary unavailable:" in md
    assert "| nose |" in md
    assert "print(...)" in md  # findings table rendered
    assert "**Critical** (score 22)" in md
    return md


def test_provider_failure_falls_back(ws, failing_provider):
    result = autopsy(ws, provider=failing_provider)
    assert result.report.summary is None
    assert result.report.summary_error == "Fake LLM provider is set to fail."
    assert result.warnings == ["Summary unavailable: Fake LLM provider is set to fail."]
    assert_rule_sections_present(ws)


def test_missing_groq_key_falls_back(ws):
    result = autopsy(ws, provider=None, settings=Settings(groq_model="some-model"))
    assert "GROQ_API_KEY is not set" in result.report.summary_error
    assert_rule_sections_present(ws)


def test_exhausted_retries_fall_back(ws):
    def always_rate_limited(request):
        return httpx.Response(429, json={"error": {"message": "slow down"}})

    provider = GroqProvider(
        api_key=FAKE_KEY,
        model="some-model",
        transport=httpx.MockTransport(always_rate_limited),
        retry=RetryPolicy(max_attempts=2, sleep=lambda s: None),
    )
    result = autopsy(ws, provider=provider)
    assert "rate limit" in result.report.summary_error
    md = assert_rule_sections_present(ws)
    assert FAKE_KEY not in md


def test_key_never_written_to_report(ws):
    def rejected(request):
        return httpx.Response(401, json={"error": {"message": f"Invalid API Key {FAKE_KEY}"}})

    provider = GroqProvider(
        api_key=FAKE_KEY, model="m", transport=httpx.MockTransport(rejected),
        retry=RetryPolicy(max_attempts=1),
    )
    autopsy(ws, provider=provider)
    for path in ws.path.rglob("*"):
        if path.is_file() and path.suffix in {".md", ".json"}:
            assert FAKE_KEY not in path.read_text(encoding="utf-8", errors="ignore")


def test_embedder_failure_falls_back(ws, failing_embedder):
    result = autopsy(ws, embedder=failing_embedder)
    assert result.report.summary is None
    assert "Fake embedder" in result.report.summary_error
    assert_rule_sections_present(ws)


# ---------- registry offline ----------


def test_registry_offline_marks_unknown_and_warns(ws):
    result = autopsy(ws, fetch_json=FakeRegistry(offline=True))
    assert {d.status for d in result.report.dependencies} == {"unknown"}
    assert any("could not be checked" in r for r in result.report.risk.reasons)
    assert any("registry unavailable" in w for w in result.warnings)
    assert ws.report_path.is_file()


# ---------- settings reach the summary ----------


def test_token_budget_setting_is_used(ws):
    from necromancer.core.autopsy.summary import estimate_tokens

    provider = FakeProvider(reply="ok")
    autopsy(ws, provider=provider, settings=Settings(llm_max_input_tokens=600))
    assert provider.prompts
    for prompt, system in provider.prompts:
        assert estimate_tokens(prompt) + estimate_tokens(system or "") <= 600
