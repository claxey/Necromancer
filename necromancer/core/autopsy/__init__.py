"""Codebase analysis and autopsy report generation."""

from necromancer.core.autopsy.deps import parse_dependencies
from necromancer.core.autopsy.legacy import scan_repo, scan_source
from necromancer.core.autopsy.models import (
    AutopsyEnvelope,
    AutopsyReport,
    Dependency,
    Finding,
    RiskAssessment,
)
from necromancer.core.autopsy.registry import check_dependencies
from necromancer.core.autopsy.render import render_markdown
from necromancer.core.autopsy.report import AutopsyResult, run_autopsy
from necromancer.core.autopsy.risk import score_risk
from necromancer.core.autopsy.summary import summarize

__all__ = [
    "AutopsyEnvelope",
    "AutopsyReport",
    "AutopsyResult",
    "Dependency",
    "Finding",
    "RiskAssessment",
    "check_dependencies",
    "parse_dependencies",
    "render_markdown",
    "run_autopsy",
    "scan_repo",
    "scan_source",
    "score_risk",
    "summarize",
]
