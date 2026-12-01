"""The resurrection report model: validation, helpers, and the JSON round trip."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from necromancer.core.autopsy.models import AutopsyReport, Dependency, Finding, RiskAssessment
from necromancer.core.resurrect import loop
from necromancer.core.resurrect.llm_edit import AppliedChange, RejectedEdit
from necromancer.core.resurrect.loop import AttemptRecord
from necromancer.core.resurrect.plan import FixItem, FixPlan
from necromancer.core.resurrect.report_model import (
    ResurrectionReport,
    RiskDelta,
    TestResultSummary,
    report_stop_reason,
)


def _risk(level: str, score: int) -> RiskAssessment:
    return RiskAssessment(level=level, score=score, reasons=[f"score {score}"])


def _dep(name: str, status: str) -> Dependency:
    return Dependency(name=name, declared="==1.0", manifest="requirements.txt",
                      ecosystem="pypi", status=status)


def _finding(path: str) -> Finding:
    return Finding(path=path, line=1, rule_id="py2-print", pattern="print 'x'",
                   message="print statement", replacement="print('x')", severity="error")


def _summary(outcome: str = "passed", smoke: bool = False) -> TestResultSummary:
    return TestResultSummary(outcome=outcome, passed=3, failed=0, errored=0, smoke_test_only=smoke)


def _report(**overrides) -> ResurrectionReport:
    rule = AppliedChange(file="app.py", source="rule:py2-print", lines_added=1, lines_removed=1)
    llm = AppliedChange(file="lib/util.py", source="llm", lines_added=4, lines_removed=2)
    test_change = AppliedChange(file="tests/test_app.py", source="rule:py2-print",
                                lines_added=1, lines_removed=1)
    fields = dict(
        project="demo",
        source="https://github.com/example/demo",
        interpreter_version="3.12.4",
        provider_name="none",
        result="tests pass",
        stop_reason=None,
        risk=RiskDelta(before=_risk("High", 60), after=_risk("Low", 10), finding_count_delta=-2,
                       dependency_status_delta={"alive": 1, "outdated": -1, "dead": 0,
                                                "unknown": 0}),
        fix_plan=FixPlan(items=[FixItem(tier="syntax", kind="rule-fixable", source="finding",
                                        rule_id="py2-print", path="app.py", line=1,
                                        description="print statement")]),
        changes=[rule, llm],
        baseline=_summary("failed"),
        final=_summary("passed"),
        attempts=[AttemptRecord(number=1, kind="rule-based", changes=[rule], rejected_edits=[
            RejectedEdit(file="setup.py", reason="outside the tree",
                         old_excerpt="setup(")],
            install_result="passed", test_result="passed", duration_seconds=1.5,
            test_output="3 passed")],
        test_file_changes=[test_change],
        smoke_test_generated=False,
        not_fixed=["lib/old.py:3: uses asyncore (needs-review)"],
        skipped=["LLM fix skipped (--no-llm): tests still failed"],
        skipped_env_files=[".env", ".env.local"],
        warnings=["the LLM call cap (3) was reached"],
        llm_calls=2,
        working_copy=Path("workspaces/demo/resurrected"),
    )
    fields.update(overrides)
    return ResurrectionReport(**fields)


def test_test_result_summary_is_the_loop_class():
    assert TestResultSummary is loop.TestResultSummary


def test_report_stop_reason_maps_tests_passed_to_none():
    assert report_stop_reason("tests_passed") is None
    for code in ("max_attempts", "llm_unavailable_or_capped", "no_edits_applied_twice",
                 "environmental_only"):
        assert report_stop_reason(code) == code


def test_report_normalizes_tests_passed_stop_reason():
    assert _report(stop_reason="tests_passed").stop_reason is None
    assert _report(result="tests fail", stop_reason="max_attempts").stop_reason == "max_attempts"


@pytest.mark.parametrize("field,value", [
    ("result", "partly fixed"),
    ("stop_reason", "gave_up"),
    ("llm_calls", -1),
])
def test_report_rejects_invalid_values(field, value):
    with pytest.raises(ValidationError):
        _report(**{field: value})


def test_report_requires_working_copy():
    fields = _report().model_dump()
    del fields["working_copy"]
    with pytest.raises(ValidationError):
        ResurrectionReport.model_validate(fields)


def test_risk_delta_rejects_unknown_status_key():
    with pytest.raises(ValidationError):
        RiskDelta(before=_risk("Low", 0), after=_risk("Low", 0), finding_count_delta=0,
                  dependency_status_delta={"broken": 1})


def test_json_round_trip_keeps_every_field():
    report = _report(healthy_short_form=True, smoke_test_generated=True,
                     final=_summary("passed", smoke=True))
    restored = ResurrectionReport.model_validate_json(report.model_dump_json())
    assert restored == report
    assert restored.working_copy == Path("workspaces/demo/resurrected")
    assert restored.skipped_env_files == [".env", ".env.local"]
    assert restored.healthy_short_form is True
    assert restored.test_file_changes[0].file == "tests/test_app.py"


def test_defaults():
    fields = _report().model_dump(exclude={"warnings", "llm_calls", "healthy_short_form",
                                           "generated_at"})
    report = ResurrectionReport.model_validate(fields)
    assert report.healthy_short_form is False
    assert report.warnings == []
    assert report.llm_calls == 0
    assert report.generated_at.tzinfo is not None


def test_rule_and_llm_changes_are_split():
    report = _report()
    assert [c.file for c in report.rule_changes] == ["app.py"]
    assert [c.file for c in report.llm_changes] == ["lib/util.py"]


def test_risk_delta_from_reports():
    before = AutopsyReport(project="demo", source="s", risk=_risk("Medium", 30),
                           dependencies=[_dep("a", "dead"), _dep("b", "outdated")],
                           findings=[_finding("x.py"), _finding("y.py")])
    after = AutopsyReport(project="demo", source="s", risk=_risk("High", 50),
                          dependencies=[_dep("a", "alive"), _dep("b", "unknown")],
                          findings=[_finding("x.py")])
    delta = RiskDelta.from_reports(before, after, after_may_be_affected=True)
    assert delta.before.level == "Medium"
    assert delta.after.score == 50
    assert delta.finding_count_delta == -1
    assert delta.dependency_status_delta == {"alive": 1, "outdated": -1, "dead": -1, "unknown": 1}
    assert delta.after_may_be_affected is True
    assert delta.worse is True


def test_risk_delta_not_worse_when_equal_or_better():
    same = RiskDelta(before=_risk("High", 60), after=_risk("High", 55), finding_count_delta=0,
                     dependency_status_delta={})
    better = RiskDelta(before=_risk("High", 60), after=_risk("Low", 5), finding_count_delta=0,
                       dependency_status_delta={})
    assert same.worse is False
    assert better.worse is False
