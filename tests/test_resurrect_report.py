"""Rendering `RESURRECTION.md` from a `ResurrectionReport`."""

import re
from pathlib import Path

from necromancer.core.autopsy.models import RiskAssessment
from necromancer.core.config import load_settings
from necromancer.core.resurrect.llm_edit import AppliedChange, RejectedEdit, secret_values
from necromancer.core.resurrect.loop import AttemptRecord
from necromancer.core.resurrect.plan import FixItem, FixPlan
from necromancer.core.resurrect.render import (
    AFTER_MAY_BE_AFFECTED,
    WORSE_RATING,
    render_resurrection_md,
)
from necromancer.core.resurrect.report_model import (
    ResurrectionReport,
    RiskDelta,
    TestResultSummary,
)

FULL_SECTIONS = [
    "Result", "Risk Before and After", "Fix Plan", "Changes", "Test Results", "Attempts",
    "Test File Changes", "Not Fixed", "Skipped", "Security Notice",
]
SHORT_SECTIONS = ["Result", "Risk Before and After", "Test Results", "Security Notice"]
WORKING_COPY = Path("workspaces/demo/resurrected")


def _risk(level: str, score: int) -> RiskAssessment:
    return RiskAssessment(level=level, score=score, reasons=[f"score {score}"])


def _summary(outcome: str, passed: int, failed: int, errored: int,
             smoke: bool = False) -> TestResultSummary:
    return TestResultSummary(outcome=outcome, passed=passed, failed=failed, errored=errored,
                             smoke_test_only=smoke)


def _report(**overrides) -> ResurrectionReport:
    rule = AppliedChange(file="app.py", source="rule:py2-print", lines_added=2, lines_removed=2)
    rule2 = AppliedChange(file="requirements.txt", source="rule:bump-requests",
                          lines_added=1, lines_removed=1)
    llm = AppliedChange(file="lib/util.py", source="llm", lines_added=4, lines_removed=3)
    fields = dict(
        project="demo",
        source="https://github.com/example/demo",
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
        changes=[rule, rule2, llm],
        baseline=_summary("failed", 1, 4, 2),
        final=_summary("passed", 7, 0, 0),
        attempts=[
            AttemptRecord(number=1, kind="rule-based", changes=[rule, rule2], rejected_edits=[],
                          install_result="passed", test_result="failed", failed_count=1,
                          passed_count=6, errored_count=0, duration_seconds=1.5,
                          test_output="FAILED tests/test_util.py::test_x"),
            AttemptRecord(number=2, kind="llm", changes=[llm], rejected_edits=[
                RejectedEdit(file="tests/test_util.py", reason="edits a test file",
                             old_excerpt="assert")],
                install_result="skipped", test_result="passed", passed_count=7,
                failed_count=0, errored_count=0, duration_seconds=2.0,
                estimated_input_tokens=1234, provider_reported_tokens=None,
                test_output="7 passed"),
        ],
        test_file_changes=[AppliedChange(file="tests/test_app.py", source="rule:py2-print",
                                         lines_added=1, lines_removed=1)],
        smoke_test_generated=False,
        not_fixed=["lib/old.py:3: uses asyncore (needs-review)"],
        skipped=["LLM fix skipped (--no-llm)"],
        skipped_env_files=[".env", ".env.local"],
        working_copy=WORKING_COPY,
    )
    fields.update(overrides)
    return ResurrectionReport(**fields)


def _headings(text: str, level: str = "##") -> list[str]:
    return re.findall(rf"^{level} (.+)$", text, flags=re.MULTILINE)


def _section(text: str, name: str) -> str:
    start = text.index(f"\n## {name}\n")
    end = text.find("\n## ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def test_full_report_has_every_section_in_order():
    text = render_resurrection_md(_report())
    assert _headings(text) == FULL_SECTIONS
    assert text.startswith("# 🧟 Resurrection Report: demo\n")
    for header in ("https://github.com/example/demo", "3.12.4", "groq"):
        assert header in text.split("\n## ")[0]


def test_render_is_deterministic():
    report = _report()
    assert render_resurrection_md(report) == render_resurrection_md(report)


def test_changes_label_rule_and_llm_separately_with_totals():
    changes = _section(render_resurrection_md(_report()), "Changes")
    rule_part, llm_part = changes.split("### LLM changes")
    assert "### Rule-based changes" in rule_part
    assert "app.py" in rule_part and "rule:py2-print" in rule_part
    assert "lib/util.py" not in rule_part
    assert "lib/util.py" in llm_part and "| llm |" in llm_part
    assert "**Total:** 3 files, +7 / -6 lines" in changes
    assert "rule-based: 2 files, +3 / -3 lines" in changes
    assert "LLM: 1 file, +4 / -3 lines" in changes


def test_test_results_side_by_side():
    results = _section(render_resurrection_md(_report()), "Test Results")
    assert "| | Baseline (before) | Final (after) |" in results
    assert "| Outcome | failed | passed |" in results
    assert "| Passed | 1 | 7 |" in results
    assert "| Failed | 4 | 0 |" in results
    assert "| Errored | 2 | 0 |" in results


def test_attempts_list_every_attempt_with_tokens():
    attempts = _section(render_resurrection_md(_report()), "Attempts")
    assert _headings(attempts, "###") == ["Attempt 1: rule-based", "Attempt 2: llm"]
    assert "estimated input 1234, provider reported not reported" in attempts
    assert "tests/test_util.py: edits a test file" in attempts


def test_smoke_test_shown_as_added_and_smoke_test_only():
    report = _report(smoke_test_generated=True, test_file_changes=[],
                     baseline=_summary("failed", 0, 1, 0, smoke=True),
                     final=_summary("passed", 1, 0, 0, smoke=True))
    text = render_resurrection_md(report)
    section = _section(text, "Test File Changes")
    assert "| test_necromancer_smoke.py | added | generated (smoke test only) |" in section
    assert "smoke test only" in _section(text, "Test Results").lower()
    assert "not evidence" in _section(text, "Test Results")
    assert "test_necromancer_smoke.py" not in _section(text, "Changes")


def test_test_file_edits_are_separate_from_changes():
    text = render_resurrection_md(_report())
    assert "tests/test_app.py" in _section(text, "Test File Changes")
    assert "tests/test_app.py" not in _section(text, "Changes")


def test_healthy_short_form():
    report = _report(result="no fixes needed", healthy_short_form=True, changes=[],
                     attempts=[], fix_plan=FixPlan(items=[]), test_file_changes=[])
    text = render_resurrection_md(report)
    assert _headings(text) == SHORT_SECTIONS
    assert "no fixes needed" in _section(text, "Result")


def test_worse_rating_is_stated():
    worse = RiskDelta(before=_risk("Low", 10), after=_risk("High", 60), finding_count_delta=3,
                      dependency_status_delta={"alive": -1, "outdated": 0, "dead": 0,
                                               "unknown": 1},
                      after_may_be_affected=True)
    text = render_resurrection_md(_report(risk=worse))
    assert WORSE_RATING in _section(text, "Result")
    assert WORSE_RATING in _section(text, "Risk Before and After")
    assert AFTER_MAY_BE_AFFECTED in text
    better = render_resurrection_md(_report())
    assert WORSE_RATING not in better
    assert AFTER_MAY_BE_AFFECTED not in better


def test_security_notice_wording():
    text = render_resurrection_md(_report())
    notice = _section(text, "Security Notice")
    assert "third-party code" in notice
    assert "best-effort" in notice
    assert "not a full sandbox" in notice
    assert "sockets directly" in notice
    assert "setup.py" in notice and "network access" in notice
    assert "read and write any file" in notice
    assert "container or a virtual machine" in notice
    assert str(WORKING_COPY) in notice
    lowered = text.lower()
    for banned in ("secure", "isolated", "safe for untrusted"):
        assert banned not in lowered


def test_untrusted_text_cannot_break_tables_or_add_headings():
    evil = "evil|path\n## Fake heading"
    report = _report(
        changes=[AppliedChange(file=evil, source="llm", lines_added=1, lines_removed=0)],
        not_fixed=[evil, "## Fake heading"],
        skipped=["---"],
        attempts=[AttemptRecord(number=1, kind="llm", changes=[], rejected_edits=[
            RejectedEdit(file=evil, reason=evil, old_excerpt="x")],
            install_result="skipped", test_result="failed", duration_seconds=0.1,
            test_output="```\n## Fake heading\n| a | b |")],
    )
    text = render_resurrection_md(report)
    # The test output stays inside a fence longer than the backticks it contains.
    assert "````text\n```\n## Fake heading\n| a | b |\n````" in text
    outside_fences = re.sub(r"^````text\n.*?^````$", "", text, flags=re.MULTILINE | re.DOTALL)
    assert not re.search(r"^\s{0,3}#+ Fake heading", outside_fences, flags=re.MULTILINE)
    assert not re.search(r"^\s*[-*] #", outside_fences, flags=re.MULTILINE)
    assert not re.search(r"^\s*- ---", outside_fences, flags=re.MULTILINE)
    assert "| evil\\|path ## Fake heading | llm |" in _section(text, "Changes")
    assert _headings(outside_fences) == FULL_SECTIONS


def test_report_never_contains_the_api_key(tmp_path, monkeypatch):
    fake_key = "gsk_FAKE_test_key_1234567890abcdef"
    monkeypatch.chdir(tmp_path)  # no real .env in the working directory
    monkeypatch.setenv("GROQ_API_KEY", fake_key)
    settings = load_settings(dotenv_path=tmp_path / ".env")
    assert settings.groq_api_key.get_secret_value() == fake_key
    leak = f"Authorization: Bearer {fake_key}"
    report = _report(
        warnings=[f"provider error: {leak}"],
        skipped=[f"LLM unavailable: GROQ_API_KEY={fake_key}"],
        not_fixed=[f"tests still failing: {leak}"],
        attempts=[AttemptRecord(number=1, kind="llm", changes=[], rejected_edits=[
            RejectedEdit(file="app.py", reason=f"bad edit {fake_key}", old_excerpt=fake_key)],
            install_result="failed", test_result="install-failed", duration_seconds=0.1,
            test_output=f"error: {leak}", integrity_violation=leak)],
    )
    text = render_resurrection_md(report, secrets=secret_values(settings))
    assert fake_key not in text
    assert "[redacted]" in text
    # Without any leak in the fields, the key never appears either.
    assert fake_key not in render_resurrection_md(_report(), secrets=secret_values(settings))


def test_environmental_only_stop_wording():
    report = _report(
        result="stopped early", stop_reason="environmental_only",
        final=_summary("failed", 2, 1, 0),
        skipped=["environmental failure (needs network or a credential): E   ConnectionError"],
    )
    text = render_resurrection_md(report)
    result = _section(text, "Result")
    assert "**stopped early**: only environmental failures remain." in result
    assert "(stop reason: `environmental_only`)" in result
    assert "environmental failure (needs network or a credential)" in _section(text, "Skipped")


def test_test_count_drop_is_visible_side_by_side():
    report = _report(baseline=_summary("passed", 10, 0, 0), final=_summary("passed", 8, 0, 0))
    results = _section(render_resurrection_md(report), "Test Results")
    assert "| Passed | 10 | 8 |" in results
    assert "| Failed | 0 | 0 |" in results
    assert "| Errored | 0 | 0 |" in results
