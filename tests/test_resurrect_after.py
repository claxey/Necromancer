"""The after-autopsy: rule-based re-scoring of the working copy, offline, writing nothing."""

import shutil
from collections import Counter

import pytest

from necromancer.core.autopsy.deps import parse_dependencies
from necromancer.core.autopsy.legacy import scan_repo
from necromancer.core.autopsy.models import AutopsyEnvelope, AutopsyReport
from necromancer.core.autopsy.registry import check_dependencies
from necromancer.core.autopsy.risk import score_risk
from necromancer.core.errors import NetworkError
from necromancer.core.resurrect.after import run_after_autopsy
from necromancer.core.resurrect.copytree import hash_tree
from necromancer.core.resurrect.render import AFTER_MAY_BE_AFFECTED, render_resurrection_md
from tests.helpers import FIXTURE_DIR, REGISTRY_NOW, FakeRegistry
from tests.test_resurrect_report import _report

CLEAN_UTIL = "def double(x):\n    return x * 2\n"


@pytest.fixture
def before() -> AutopsyReport:
    deps = check_dependencies(parse_dependencies(FIXTURE_DIR), FakeRegistry(), now=REGISTRY_NOW)
    findings = scan_repo(FIXTURE_DIR)
    return AutopsyReport(project="ghost/graveyard", source="https://github.com/ghost/graveyard",
                         generated_at=REGISTRY_NOW, summary="before summary",
                         dependencies=deps, findings=findings, risk=score_risk(deps, findings))


@pytest.fixture
def workspace(tmp_path, before):
    """A workspace with repo/, AUTOPSY.md, autopsy.json, and a staging copy to re-score."""
    ws = tmp_path / "ghost__graveyard"
    shutil.copytree(FIXTURE_DIR, ws / "repo")
    (ws / "AUTOPSY.md").write_text("# Autopsy: before\n", encoding="utf-8")
    (ws / "autopsy.json").write_text(
        AutopsyEnvelope(schema_version=1, report=before).model_dump_json(), encoding="utf-8")
    staging = ws / "resurrected.tmp"
    shutil.copytree(FIXTURE_DIR, staging)
    return ws, staging


def _fix_staging(staging):
    """Clean util.py and bump Django in requirements.txt to the alive latest."""
    (staging / "graveyard" / "util.py").write_text(CLEAN_UTIL, encoding="utf-8")
    req = staging / "requirements.txt"
    req.write_text(req.read_text(encoding="utf-8").replace("Django==1.4.22", "Django==5.1.2"),
                   encoding="utf-8")


def test_unchanged_copy_has_zero_delta(workspace, before):
    _, staging = workspace
    result = run_after_autopsy(staging, before, fetch_json=FakeRegistry(), now=REGISTRY_NOW)
    assert result.risk.after == before.risk
    assert result.risk.finding_count_delta == 0
    assert result.risk.dependency_status_delta == {"alive": 0, "outdated": 0, "dead": 0,
                                                   "unknown": 0}
    assert result.risk.after_may_be_affected is False
    assert result.failed_lookups == 0


def test_fixed_copy_reports_finding_and_status_deltas(workspace, before):
    _, staging = workspace
    _fix_staging(staging)
    util_findings = sum(1 for f in before.findings if f.path == "graveyard/util.py")
    assert util_findings > 0

    result = run_after_autopsy(staging, before, fetch_json=FakeRegistry(), now=REGISTRY_NOW)

    after = result.report
    assert result.risk.finding_count_delta == -util_findings
    assert result.risk.dependency_status_delta == {"alive": 1, "outdated": -1, "dead": 0,
                                                   "unknown": 0}
    # The same scoring function produced both ratings.
    assert result.risk.before == before.risk
    assert result.risk.after == score_risk(after.dependencies, after.findings)
    assert result.risk.after.score < before.risk.score
    # No LLM: the in-memory report has no summary.
    assert after.summary is None and after.summary_error is None
    assert (after.project, after.source) == (before.project, before.source)


def test_failed_lookup_marks_unknown_and_flags_after_rating(workspace, before):
    _, staging = workspace
    registry = FakeRegistry()

    def flaky(url):
        if url == "https://pypi.org/pypi/nose/json":
            raise NetworkError("registry unreachable")
        return registry(url)

    result = run_after_autopsy(staging, before, fetch_json=flaky, now=REGISTRY_NOW)

    statuses = {d.name.lower(): d.status for d in result.report.dependencies}
    assert statuses["nose"] == "unknown"
    assert statuses["requests"] == "alive"  # the other lookups still ran
    nose_count = sum(1 for d in before.dependencies if d.name.lower() == "nose")
    before_nose = Counter(d.status for d in before.dependencies if d.name.lower() == "nose")
    assert result.risk.dependency_status_delta["unknown"] == nose_count
    assert result.risk.dependency_status_delta["dead"] == -before_nose["dead"]
    assert result.failed_lookups == nose_count
    assert result.risk.after_may_be_affected is True
    assert AFTER_MAY_BE_AFFECTED in render_resurrection_md(_report(risk=result.risk))


def test_registry_offline_finishes_with_every_dependency_unknown(workspace, before):
    _, staging = workspace
    result = run_after_autopsy(staging, before, fetch_json=FakeRegistry(offline=True),
                               now=REGISTRY_NOW)
    assert {d.status for d in result.report.dependencies} == {"unknown"}
    assert result.failed_lookups == len(before.dependencies)
    assert result.risk.after_may_be_affected is True


def test_writes_nothing_and_leaves_repo_untouched(workspace, before):
    ws, staging = workspace
    _fix_staging(staging)
    (ws / "AUTOPSY.md").unlink()  # a missing AUTOPSY.md must not be created either
    snapshot = hash_tree(ws)
    repo_snapshot = hash_tree(ws / "repo")
    progress: list[str] = []

    run_after_autopsy(staging, before, fetch_json=FakeRegistry(), now=REGISTRY_NOW,
                      on_progress=progress.append)

    assert hash_tree(ws) == snapshot
    assert hash_tree(ws / "repo") == repo_snapshot
    assert not (ws / "AUTOPSY.md").exists()
    assert not (staging / "AUTOPSY.md").exists()
    assert not (staging / "autopsy.json").exists()
    assert len(progress) == 2  # start and end of the re-autopsy
