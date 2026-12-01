"""The after-autopsy: re-run the rule-based autopsy sections on the working copy.

Only `parse_dependencies`, `check_dependencies`, `scan_repo`, and `score_risk` run
(Requirement 12.1-12.3). There is no LLM call, no index, no embedder, and nothing is
written: `AUTOPSY.md` and `autopsy.json` stay as they were (Requirement 12.2). The
after rating comes from the same `score_risk` that produced the before rating.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from necromancer.core.autopsy.deps import parse_dependencies
from necromancer.core.autopsy.legacy import scan_repo
from necromancer.core.autopsy.models import AutopsyReport
from necromancer.core.autopsy.registry import FetchJson, check_dependencies, default_fetch_json
from necromancer.core.autopsy.risk import score_risk
from necromancer.core.resurrect.report_model import RiskDelta

__all__ = ["AfterAutopsy", "run_after_autopsy"]

Progress = Callable[[str], None]


def _no_progress(_: str) -> None:
    pass


class AfterAutopsy(BaseModel):
    """The in-memory after result and its comparison with the before result."""

    report: AutopsyReport  # never written to disk
    risk: RiskDelta
    failed_lookups: int  # dependencies whose registry lookup failed (status unknown)


def run_after_autopsy(
    staging_dir: Path,
    before: AutopsyReport,
    *,
    fetch_json: FetchJson | None = None,
    now: datetime | None = None,
    on_progress: Progress = _no_progress,
) -> AfterAutopsy:
    """Score the working copy at `staging_dir` and compare it with `before`.

    A failed registry lookup leaves that dependency `unknown` (as in the autopsy),
    the run still finishes, and `risk.after_may_be_affected` is set (Requirement 12.5).
    """
    staging_dir = Path(staging_dir)
    now = now or datetime.now(UTC)
    on_progress("Re-running the autopsy on the working copy")
    deps = parse_dependencies(staging_dir)
    deps = check_dependencies(deps, fetch_json or default_fetch_json, now=now)
    findings = scan_repo(staging_dir)
    risk = score_risk(deps, findings)
    failed = sum(1 for dep in deps if dep.status == "unknown")

    after = AutopsyReport(
        project=before.project,
        source=before.source,
        generated_at=now,
        dependencies=deps,
        findings=findings,
        risk=risk,
    )
    delta = RiskDelta.from_reports(before, after, after_may_be_affected=failed > 0)
    on_progress(f"Re-autopsy done: risk {before.risk.level} -> {risk.level}")
    return AfterAutopsy(report=after, risk=delta, failed_lookups=failed)
