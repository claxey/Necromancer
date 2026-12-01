"""The autopsy report, built as data first so a future GUI can reuse it."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

DepStatus = Literal["alive", "outdated", "dead", "unknown"]
Ecosystem = Literal["pypi", "npm"]
Severity = Literal["error", "warning"]
RiskLevel = Literal["Low", "Medium", "High", "Critical"]


class Dependency(BaseModel):
    name: str  # as written in the manifest
    declared: str | None  # version or constraint, e.g. "==1.4.22", "^1.0.0"; None if unpinned
    manifest: str  # relative path of the manifest it came from
    ecosystem: Ecosystem
    status: DepStatus = "unknown"
    latest: str | None = None  # latest version on the registry
    reason: str | None = None  # why this status, e.g. "no release since 2015"


class Finding(BaseModel):
    path: str  # relative path, forward slashes
    line: int  # 1-based
    rule_id: str  # e.g. "py2-print"
    pattern: str  # the matched text, trimmed
    message: str  # what is wrong
    replacement: str  # the modern equivalent
    severity: Severity  # error = will not run on Python 3; warning = removed later


class RiskAssessment(BaseModel):
    level: RiskLevel
    score: int
    reasons: list[str]


class AutopsyReport(BaseModel):
    project: str
    source: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    summary: str | None = None  # None when the LLM is unavailable
    summary_error: str | None = None
    dependencies: list[Dependency] = []
    findings: list[Finding] = []
    risk: RiskAssessment


class AutopsyEnvelope(BaseModel):
    """The structured autopsy result as stored in `autopsy.json`, with a format version."""

    schema_version: int
    report: AutopsyReport
