"""The resurrection report as data, built before it is rendered to `RESURRECTION.md`.

`TestResultSummary`, `AttemptRecord`, `AppliedChange`, and `StopReason` are defined
in `loop.py` (so `loop.py` does not import this module) and re-exported here.

The report keeps one representation for "the tests passed": `stop_reason` is None
and `result` is `"tests pass"` (design, loop stop conditions). `LoopResult` uses
the code `"tests_passed"` instead; `report_stop_reason` maps it, and the report's
validator applies the same mapping, so `"tests_passed"` never reaches the report.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, get_args

from pydantic import BaseModel, Field, field_validator

from necromancer.core.autopsy.models import AutopsyReport, DepStatus, RiskAssessment, RiskLevel
from necromancer.core.resurrect.llm_edit import AppliedChange
from necromancer.core.resurrect.loop import AttemptRecord, StopReason, TestResultSummary
from necromancer.core.resurrect.plan import FixPlan

__all__ = [
    "AppliedChange",
    "AttemptRecord",
    "ResultKind",
    "ResurrectionReport",
    "RiskDelta",
    "StopReason",
    "TestResultSummary",
    "report_stop_reason",
]

ResultKind = Literal["tests pass", "tests fail", "no fixes needed", "stopped early"]

_LEVEL_ORDER: dict[RiskLevel, int] = {"Low": 0, "Medium": 1, "High": 2, "Critical": 3}


def report_stop_reason(loop_stop: StopReason) -> StopReason | None:
    """The report's stop reason for a `LoopResult.stop_reason`: None when the tests passed."""
    return None if loop_stop == "tests_passed" else loop_stop


def _status_counts(report: AutopsyReport) -> dict[DepStatus, int]:
    counts: dict[DepStatus, int] = dict.fromkeys(get_args(DepStatus), 0)
    for dependency in report.dependencies:
        counts[dependency.status] += 1
    return counts


class RiskDelta(BaseModel):
    """The risk before and after the resurrection (Requirement 12.4)."""

    before: RiskAssessment
    after: RiskAssessment
    finding_count_delta: int  # after minus before
    dependency_status_delta: dict[DepStatus, int]  # after minus before, per status
    # A registry lookup failed during the re-autopsy (Requirement 12.5).
    after_may_be_affected: bool = False

    @property
    def worse(self) -> bool:
        """The after rating is worse than the before rating (Requirement 12.6)."""
        return _LEVEL_ORDER[self.after.level] > _LEVEL_ORDER[self.before.level]

    @classmethod
    def from_reports(
        cls, before: AutopsyReport, after: AutopsyReport, *, after_may_be_affected: bool = False
    ) -> "RiskDelta":
        before_counts = _status_counts(before)
        after_counts = _status_counts(after)
        return cls(
            before=before.risk,
            after=after.risk,
            finding_count_delta=len(after.findings) - len(before.findings),
            dependency_status_delta={
                status: after_counts[status] - before_counts[status] for status in before_counts
            },
            after_may_be_affected=after_may_be_affected,
        )


class ResurrectionReport(BaseModel):
    """Everything `RESURRECTION.md` shows (Requirement 13.2, 13.3)."""

    project: str
    source: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    interpreter_version: str
    provider_name: str  # "groq", "ollama", or "none"
    result: ResultKind
    stop_reason: StopReason | None  # None when the tests pass
    risk: RiskDelta
    fix_plan: FixPlan
    changes: list[AppliedChange]  # rule-based and LLM; `source` tells them apart
    baseline: TestResultSummary
    final: TestResultSummary
    attempts: list[AttemptRecord]
    test_file_changes: list[AppliedChange]  # listed separately (Requirement 11)
    smoke_test_generated: bool
    not_fixed: list[str]
    skipped: list[str]
    skipped_env_files: list[str]
    warnings: list[str] = []
    llm_calls: int = 0
    working_copy: Path
    healthy_short_form: bool = False  # Requirement 13.12

    @field_validator("stop_reason")
    @classmethod
    def _passed_is_none(cls, value: StopReason | None) -> StopReason | None:
        return None if value is None else report_stop_reason(value)

    @field_validator("llm_calls")
    @classmethod
    def _non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("llm_calls must not be negative")
        return value

    @property
    def rule_changes(self) -> list[AppliedChange]:
        return [change for change in self.changes if change.source.startswith("rule:")]

    @property
    def llm_changes(self) -> list[AppliedChange]:
        return [change for change in self.changes if change.source == "llm"]
