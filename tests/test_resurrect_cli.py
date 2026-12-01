"""CLI tests for `necromancer resurrect` (Requirement 14).

Settings are replaced with an in-memory `Settings`, the working directory is a temp
folder, and the core function is replaced with a fake for the summary tests, so these
never read the real .env, build a real LLM provider, or run a project's tests.
The workspace error tests call the real core function with `--no-llm`: it fails
before anything is installed or run.
"""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from necromancer.cli import main
from necromancer.core.autopsy.models import RiskAssessment
from necromancer.core.config import Settings
from necromancer.core.llm import FakeProvider
from necromancer.core.resurrect.llm_edit import AppliedChange
from necromancer.core.resurrect.loop import AttemptRecord
from necromancer.core.resurrect.orchestrate import ResurrectResult
from necromancer.core.resurrect.orchestrate import resurrect as real_core_resurrect
from necromancer.core.resurrect.plan import FixItem, FixPlan
from necromancer.core.resurrect.render import WORSE_RATING
from necromancer.core.resurrect.report_model import (
    ResurrectionReport,
    RiskDelta,
    TestResultSummary,
)
from necromancer.core.workspace import Workspace, WorkspaceMeta
from tests.helpers import FakeRegistry, make_indexed_workspace

runner = CliRunner()


# ---------- builders ----------


def _risk(level: str, score: int) -> RiskAssessment:
    return RiskAssessment(level=level, score=score, reasons=[f"score {score}"])


def _summary(outcome: str, passed: int, failed: int, errored: int) -> TestResultSummary:
    return TestResultSummary(outcome=outcome, passed=passed, failed=failed, errored=errored,
                             smoke_test_only=False)


def _report(working_copy: Path, **overrides) -> ResurrectionReport:
    rule = AppliedChange(file="app.py", source="rule:py2-print", lines_added=2, lines_removed=2)
    llm = AppliedChange(file="lib/util.py", source="llm", lines_added=4, lines_removed=3)
    fields = dict(
        project="ghost/graveyard",
        source="https://github.com/ghost/graveyard",
        interpreter_version="3.12.4",
        provider_name="groq",
        result="tests pass",
        stop_reason=None,
        risk=RiskDelta(before=_risk("High", 60), after=_risk("Low", 10), finding_count_delta=-2,
                       dependency_status_delta={"alive": 1, "outdated": -1, "dead": 0,
                                                "unknown": 0}),
        fix_plan=FixPlan(items=[FixItem(tier="syntax", kind="rule-fixable", source="finding",
                                        rule_id="py2-print", path="app.py", line=1,
                                        description="print statement")]),
        changes=[rule, llm],
        baseline=_summary("failed", 1, 4, 2),
        final=_summary("passed", 7, 0, 0),
        attempts=[
            AttemptRecord(number=1, kind="rule-based", changes=[rule], rejected_edits=[],
                          install_result="passed", test_result="failed", failed_count=1,
                          passed_count=6, errored_count=0, duration_seconds=1.5,
                          test_output="FAILED tests/test_util.py::test_x"),
            AttemptRecord(number=2, kind="llm", changes=[llm], rejected_edits=[],
                          install_result="skipped", test_result="passed", passed_count=7,
                          failed_count=0, errored_count=0, duration_seconds=2.0,
                          estimated_input_tokens=1234, test_output="7 passed"),
        ],
        test_file_changes=[],
        smoke_test_generated=False,
        not_fixed=[],
        skipped=[],
        skipped_env_files=[],
        llm_calls=1,
        working_copy=working_copy,
    )
    fields.update(overrides)
    return ResurrectionReport(**fields)


# ---------- fixtures ----------


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(workspaces_dir=tmp_path / "workspaces")


@pytest.fixture
def ws_path(tmp_path) -> Path:
    return tmp_path / "workspaces" / "ghost__graveyard"


@pytest.fixture(autouse=True)
def fakes(monkeypatch, tmp_path, settings, ws_path):
    """Fake settings, provider, registry, and core function. Tests can override `state`."""
    monkeypatch.chdir(tmp_path)  # no real .env in the working directory
    state = {
        "calls": [],
        "result": ResurrectResult(
            report=_report(ws_path / "resurrected"),
            report_path=ws_path / "RESURRECTION.md",
            working_copy=ws_path / "resurrected",
        ),
        "provider_built": [],
    }

    def fake_core(workspace, **kwargs):
        state["calls"].append({"workspace": workspace, **kwargs})
        return state["result"]

    def fake_provider(s):
        state["provider_built"].append(True)
        return FakeProvider(reply="unused")

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "get_provider", fake_provider)
    monkeypatch.setattr(main, "get_fetch_json", lambda: FakeRegistry())
    monkeypatch.setattr(main, "core_resurrect", fake_core)
    return state


@pytest.fixture
def real_core(monkeypatch):
    monkeypatch.setattr(main, "core_resurrect", real_core_resurrect)


def run(*args):
    return runner.invoke(main.app, ["resurrect", *args])


def assert_clean_failure(result):
    assert result.exit_code == 1, result.output
    assert "Traceback" not in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "Error:" in result.output


def _tree(path: Path) -> dict[str, bytes]:
    return {p.relative_to(path).as_posix(): p.read_bytes() for p in path.rglob("*")
            if p.is_file()}


# ---------- success summary ----------


def test_success_summary(ws_path, fakes):
    result = run(str(ws_path))
    assert result.exit_code == 0, result.output
    out = result.output
    assert "Result: tests pass" in out
    assert "Risk before: High (score 60)" in out
    assert "Risk after:  Low (score 10)" in out
    assert "Tests before: failed (1 passed, 4 failed, 2 errored)" in out
    assert "Tests after:  passed (7 passed, 0 failed, 0 errored)" in out
    assert "Attempts used: 2" in out
    assert "LLM calls used: 1" in out
    assert f"Working copy: {ws_path / 'resurrected'}" in out
    assert f"Resurrection report: {ws_path / 'RESURRECTION.md'}" in out
    assert "Warning:" not in out
    assert "Already healthy" not in out
    assert len(fakes["calls"]) == 1


def test_already_healthy_summary(ws_path, fakes):
    report = _report(ws_path / "baseline", result="no fixes needed", healthy_short_form=True,
                     changes=[], attempts=[], fix_plan=FixPlan(items=[]), llm_calls=0,
                     baseline=_summary("passed", 3, 0, 0), final=_summary("passed", 3, 0, 0),
                     risk=RiskDelta(before=_risk("Low", 5), after=_risk("Low", 5),
                                    finding_count_delta=0, dependency_status_delta={}))
    fakes["result"] = ResurrectResult(report=report, report_path=ws_path / "RESURRECTION.md",
                                      working_copy=None)
    result = run(str(ws_path), "--no-llm")
    assert result.exit_code == 0, result.output
    out = result.output
    assert "Already healthy" in out
    assert "Result: no fixes needed" in out
    assert "Attempts used: 0" in out
    assert "Working copy: not created (already healthy)" in out
    assert f"Resurrection report: {ws_path / 'RESURRECTION.md'}" in out
    # A healthy project needs no "tests still fail" or "LLM skipped" warning.
    assert "Warning:" not in out


# ---------- warnings (still exit 0) ----------


def test_tests_still_fail_warns(ws_path, fakes):
    fakes["result"] = ResurrectResult(
        report=_report(ws_path / "resurrected", result="stopped early",
                       stop_reason="max_attempts", final=_summary("failed", 5, 2, 0)),
        report_path=ws_path / "RESURRECTION.md", working_copy=ws_path / "resurrected")
    result = run(str(ws_path))
    assert result.exit_code == 0, result.output
    assert "Result: stopped early (the attempt limit was reached)" in result.output
    assert "Warning: The tests still fail (result: stopped early)" in result.output


def test_llm_skipped_warns(ws_path):
    result = run(str(ws_path), "--no-llm")
    assert result.exit_code == 0, result.output
    assert "Warning: The LLM was not used" in result.output


def test_llm_call_limit_zero_warns_and_builds_no_provider(ws_path, fakes):
    result = run(str(ws_path), "--max-llm-calls", "0")
    assert result.exit_code == 0, result.output
    assert "Warning: The LLM was not used" in result.output
    assert fakes["provider_built"] == []


def test_worse_rating_warns(ws_path, fakes):
    worse = RiskDelta(before=_risk("Low", 10), after=_risk("High", 60), finding_count_delta=3,
                      dependency_status_delta={})
    fakes["result"] = ResurrectResult(
        report=_report(ws_path / "resurrected", risk=worse),
        report_path=ws_path / "RESURRECTION.md", working_copy=ws_path / "resurrected")
    result = run(str(ws_path))
    assert result.exit_code == 0, result.output
    assert f"Warning: {WORSE_RATING}" in result.output


def test_result_warnings_are_printed(ws_path, fakes):
    fakes["result"] = ResurrectResult(
        report=_report(ws_path / "resurrected"), report_path=ws_path / "RESURRECTION.md",
        working_copy=ws_path / "resurrected",
        warnings=["registry unavailable for nose", "Summary unavailable: no key"])
    result = run(str(ws_path))
    assert result.exit_code == 0, result.output
    assert "Warning: registry unavailable for nose" in result.output
    assert "Warning: Summary unavailable: no key" in result.output


# ---------- notice ----------


def test_notice_is_printed(ws_path):
    result = run(str(ws_path))
    assert result.exit_code == 0, result.output
    assert "best-effort sandbox" in result.output
    assert "README.md#security-and-sandbox-limits" in result.output
    assert result.output.index("best-effort") < result.output.index("Result:")


# ---------- flags passed through ----------


def test_flags_are_passed_to_core(ws_path, fakes, settings):
    result = run(str(ws_path), "--max-attempts", "3", "--max-llm-calls", "2", "--force")
    assert result.exit_code == 0, result.output
    (call,) = fakes["calls"]
    assert Path(call["workspace"]) == ws_path
    assert call["max_attempts"] == 3
    assert call["max_llm_calls"] == 2
    assert call["use_llm"] is True
    assert call["force"] is True
    assert call["settings"] is settings
    assert isinstance(call["provider"], FakeProvider)
    assert fakes["provider_built"] == [True]


def test_defaults_are_passed_to_core(ws_path, fakes):
    assert run(str(ws_path)).exit_code == 0
    (call,) = fakes["calls"]
    assert call["max_attempts"] is None
    assert call["max_llm_calls"] is None
    assert call["force"] is False
    assert call["use_llm"] is True


def test_no_llm_builds_no_provider(ws_path, fakes, monkeypatch):
    def must_not_build(s):
        pytest.fail("get_provider was called for --no-llm")

    monkeypatch.setattr(main, "get_provider", must_not_build)
    result = run(str(ws_path), "--no-llm")
    assert result.exit_code == 0, result.output
    (call,) = fakes["calls"]
    assert call["use_llm"] is False
    assert call["provider"] is None


# ---------- expected failures (exit 1, no traceback) ----------


@pytest.mark.parametrize(
    ("args", "flag"),
    [
        (["--max-attempts", "0"], "--max-attempts"),
        (["--max-attempts", "-1"], "--max-attempts"),
        (["--max-llm-calls", "-1"], "--max-llm-calls"),
    ],
)
def test_invalid_flag_values(ws_path, fakes, args, flag):
    result = run(str(ws_path), *args)
    assert_clean_failure(result)
    assert flag in result.output
    assert fakes["calls"] == []
    assert fakes["provider_built"] == []


def test_invalid_setting_names_its_variable(ws_path, fakes, monkeypatch):
    monkeypatch.setattr(
        main, "get_settings",
        lambda: Settings.from_env({"NECROMANCER_SANDBOX_TEST_TIMEOUT": "-7.25"}),
    )
    result = run(str(ws_path))
    assert_clean_failure(result)
    assert "NECROMANCER_SANDBOX_TEST_TIMEOUT" in result.output
    assert "-7.25" not in result.output
    assert fakes["calls"] == []


def test_missing_workspace(tmp_path, real_core):
    result = run(str(tmp_path / "nowhere"), "--no-llm")
    assert_clean_failure(result)
    assert "not a Necromancer workspace" in result.output
    assert "necromancer exhume" in result.output
    assert not (tmp_path / "nowhere").exists()


def test_workspace_without_repo(tmp_path, real_core):
    ws = Workspace(tmp_path / "workspaces" / "ghost__graveyard")
    ws.path.mkdir(parents=True)
    ws.save_meta(WorkspaceMeta(name="ghost/graveyard", source_type="github",
                               reference="https://github.com/ghost/graveyard", file_count=0))
    assert ws.exists() and not ws.repo_dir.exists()
    result = run(str(ws.path), "--no-llm")
    assert_clean_failure(result)
    assert "has no repo/ folder" in result.output
    assert "necromancer exhume" in result.output


def test_existing_resurrected_needs_force(tmp_path, real_core):
    ws = make_indexed_workspace(tmp_path / "workspaces", index=False)
    (ws.path / "resurrected").mkdir()
    (ws.path / "resurrected" / "keep.txt").write_text("earlier run", encoding="utf-8")
    before = _tree(ws.path)
    result = run(str(ws.path), "--no-llm")
    assert_clean_failure(result)
    assert "--force" in result.output
    assert "already exists" in result.output
    assert _tree(ws.path) == before
    assert sorted(p.name for p in ws.path.iterdir()) == sorted(
        ["repo", "resurrected", ws.meta_path.name])
