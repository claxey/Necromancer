import copy

import pytest

from necromancer.core.autopsy.deps import parse_dependencies
from necromancer.core.autopsy.legacy import RULES, scan_repo
from necromancer.core.autopsy.models import (
    AutopsyReport,
    Dependency,
    Finding,
    RiskAssessment,
)
from necromancer.core.autopsy.registry import check_dependencies
from necromancer.core.autopsy.risk import score_risk
from necromancer.core.resurrect.manifests import BumpChoice, choose_bumps
from necromancer.core.resurrect.plan import _FINDING_TIER, FixPlan, build_fix_plan
from necromancer.core.resurrect.rules import RULE_FIXES, fixable_module
from tests.helpers import FIXTURE_DIR, REGISTRY_NOW, FakeRegistry

TIERS = ["syntax", "removed-module", "dead-dependency", "runtime", "outdated-dependency"]


def _finding(path: str, line: int, rule_id: str, pattern: str = "x") -> Finding:
    return Finding(
        path=path,
        line=line,
        rule_id=rule_id,
        pattern=pattern,
        message="m",
        replacement="r",
        severity="error",
    )


def _dep(name: str, status: str, manifest: str = "requirements.txt", **kw) -> Dependency:
    kw.setdefault("declared", "==1.0")
    return Dependency(name=name, manifest=manifest, ecosystem="pypi", status=status, **kw)


def _report(findings=(), dependencies=()) -> AutopsyReport:
    return AutopsyReport(
        project="p",
        source="s",
        findings=list(findings),
        dependencies=list(dependencies),
        risk=RiskAssessment(level="Low", score=0, reasons=[]),
    )


def _bump(name: str, outcome: str = "bump", manifest: str = "requirements.txt", **kw):
    return BumpChoice(
        name=name,
        ecosystem=kw.pop("ecosystem", "pypi"),
        manifest=manifest,
        outcome=outcome,
        new_version="2.0" if outcome == "bump" else None,
        **kw,
    )


@pytest.fixture
def dead_repo_report() -> AutopsyReport:
    deps = check_dependencies(parse_dependencies(FIXTURE_DIR), FakeRegistry(), now=REGISTRY_NOW)
    findings = scan_repo(FIXTURE_DIR)
    return AutopsyReport(
        project="ghost/graveyard",
        source="fixture",
        dependencies=deps,
        findings=findings,
        risk=score_risk(deps, findings),
    )


def test_tier_table_covers_every_autopsy_rule():
    assert set(_FINDING_TIER) == {rule.id for rule in RULES}


@pytest.mark.parametrize(
    ("rule_id", "tier"),
    [
        ("py2-print", "syntax"),
        ("py2-except-comma", "syntax"),
        ("py2-octal", "syntax"),
        ("py2-ur-literal", "syntax"),
        ("py2-removed-module", "removed-module"),
        ("py-removed-asyncore", "removed-module"),
        ("py2-raw-input", "runtime"),
        ("py2-xrange", "runtime"),
        ("py2-unicode", "runtime"),
        ("py2-basestring", "runtime"),
        ("py2-iteritems", "runtime"),
        ("py2-has-key", "runtime"),
    ],
)
def test_each_rule_id_gets_its_documented_tier(rule_id, tier):
    pattern = "import urllib2" if rule_id == "py2-removed-module" else "x"
    (item,) = build_fix_plan(_report([_finding("a.py", 1, rule_id, pattern)])).items
    assert item.tier == tier
    assert item.source == "finding"
    assert item.rule_id == rule_id
    assert (item.path, item.line) == ("a.py", 1)


def test_tiers_follow_the_documented_order():
    report = _report(
        findings=[
            _finding("a.py", 1, "py2-xrange"),
            _finding("a.py", 2, "py-removed-asyncore", "import imp"),
            _finding("a.py", 3, "py2-print"),
        ],
        dependencies=[_dep("old", "outdated"), _dep("gone", "dead")],
    )
    plan = build_fix_plan(report)
    assert [i.tier for i in plan.items] == TIERS


def test_items_inside_a_tier_sort_by_path_then_line():
    report = _report(
        [
            _finding("b.py", 2, "py2-print"),
            _finding("a.py", 10, "py2-octal"),
            _finding("b.py", 1, "py2-except-comma"),
            _finding("a.py", 9, "py2-print"),
        ]
    )
    plan = build_fix_plan(report)
    assert [(i.path, i.line) for i in plan.items] == [
        ("a.py", 9),
        ("a.py", 10),
        ("b.py", 1),
        ("b.py", 2),
    ]


def test_dependencies_sort_by_manifest_and_keep_manifest_order():
    report = _report(
        dependencies=[
            _dep("z", "dead", "setup.py"),
            _dep("b", "dead", "requirements.txt"),
            _dep("a", "dead", "requirements.txt"),
        ]
    )
    plan = build_fix_plan(report)
    assert [i.dependency_name for i in plan.items] == ["b", "a", "z"]


def test_kind_comes_from_rule_fixes():
    findings = [_finding("a.py", n, rule.id, "import urllib2") for n, rule in enumerate(RULES)]
    plan = build_fix_plan(_report(findings))
    kinds = {i.rule_id: i.kind for i in plan.items}
    for rule_id, kind in kinds.items():
        assert kind == ("rule-fixable" if rule_id in RULE_FIXES else "needs-review")
    assert kinds["py-removed-asyncore"] == "needs-review"


@pytest.mark.parametrize(
    ("pattern", "kind"),
    [
        ("import urllib2", "rule-fixable"),
        ("import ConfigParser", "rule-fixable"),
        ("from cPickle", "rule-fixable"),
        ("import Queue", "rule-fixable"),
        ("from StringIO", "rule-fixable"),
        ("import cStringIO", "rule-fixable"),
        ("import HTMLParser", "needs-review"),
        ("import httplib", "needs-review"),
        ("from urlparse", "needs-review"),
        ("garbled", "needs-review"),
    ],
)
def test_removed_module_kind_depends_on_the_module(pattern, kind):
    (item,) = build_fix_plan(_report([_finding("a.py", 1, "py2-removed-module", pattern)])).items
    assert item.kind == kind


def test_fixable_module_matches_the_rewrite_table():
    assert fixable_module("urllib2")
    assert not fixable_module("httplib")
    assert not fixable_module("asyncore")


def test_dead_dependency_always_needs_review():
    dep = _dep("nose", "dead", reason="no release since 2015")
    (item,) = build_fix_plan(_report(dependencies=[dep]), [_bump("nose")]).items
    assert (item.tier, item.kind, item.source) == ("dead-dependency", "needs-review", "dependency")
    assert item.dependency_name == "nose"
    assert item.manifest == "requirements.txt"
    assert "no release since 2015" in item.description


def test_outdated_dependency_is_rule_fixable_only_with_a_bump():
    deps = [
        _dep("Django", "outdated"),
        _dep("stuck", "outdated"),
        _dep("nochoice", "outdated"),
        _dep("frompyproject", "outdated", "sub/pyproject.toml"),
        _dep("fromsetup", "outdated", "setup.py"),
    ]
    bumps = [
        _bump("django"),  # canonical-name match
        _bump("stuck", "needs-review", reason="registry lookup failed"),
        _bump("frompyproject", manifest="sub/pyproject.toml"),
        _bump("fromsetup", manifest="setup.py"),
    ]
    kinds = {i.dependency_name: i for i in build_fix_plan(_report(dependencies=deps), bumps).items}
    assert kinds["Django"].kind == "rule-fixable"
    assert "==2.0" in kinds["Django"].description
    assert kinds["stuck"].kind == "needs-review"
    assert "registry lookup failed" in kinds["stuck"].description
    assert kinds["nochoice"].kind == "needs-review"
    assert kinds["frompyproject"].kind == "rule-fixable"
    assert kinds["fromsetup"].kind == "rule-fixable"


def test_bump_for_another_manifest_does_not_count():
    dep = _dep("django", "outdated", "requirements.txt")
    bump = _bump("django", manifest="setup.py")
    (item,) = build_fix_plan(_report(dependencies=[dep]), [bump]).items
    assert item.kind == "needs-review"


def test_npm_bump_needs_review():
    dep = Dependency(
        name="grunt",
        declared="0.4.5",
        manifest="package.json",
        ecosystem="npm",
        status="outdated",
        latest="1.6.1",
    )
    bump = _bump("grunt", manifest="package.json", ecosystem="npm")
    (item,) = build_fix_plan(_report(dependencies=[dep]), [bump]).items
    assert item.kind == "needs-review"


def test_outdated_without_bumps_argument_needs_review():
    (item,) = build_fix_plan(_report(dependencies=[_dep("django", "outdated")])).items
    assert item.kind == "needs-review"


def test_alive_and_unknown_dependencies_are_not_planned():
    deps = [_dep("a", "alive"), _dep("b", "unknown")]
    assert build_fix_plan(_report(dependencies=deps)).items == []


def test_empty_report_gives_an_empty_plan():
    plan = build_fix_plan(_report())
    assert plan == FixPlan(items=[])
    assert FixPlan.model_validate_json(plan.model_dump_json()) == plan


def test_dead_repo_plan(dead_repo_report):
    bumps = choose_bumps(dead_repo_report.dependencies, FakeRegistry())
    plan = build_fix_plan(dead_repo_report, bumps)

    order = [TIERS.index(i.tier) for i in plan.items]
    assert order == sorted(order)
    findings = [i for i in plan.items if i.source == "finding"]
    assert len(findings) == len(dead_repo_report.findings)

    deps = {(i.dependency_name, i.manifest): i for i in plan.items if i.source == "dependency"}
    for key in [("nose", "requirements.txt"), ("left-pad", "package.json")]:
        assert (deps[key].tier, deps[key].kind) == ("dead-dependency", "needs-review")
    # Pinned in requirements.txt and bumpable; unpinned (`>=1.4`) in setup.py.
    assert deps[("Django", "requirements.txt")].tier == "outdated-dependency"
    assert deps[("Django", "requirements.txt")].kind == "rule-fixable"
    assert deps[("Django", "setup.py")].kind == "needs-review"
    assert deps[("grunt", "package.json")].kind == "needs-review"
    assert all(name != "requests" for name, _ in deps)

    removed = {i.line: i.kind for i in findings if i.rule_id == "py-removed-asyncore"}
    assert set(removed.values()) == {"needs-review"}


def test_build_fix_plan_does_not_modify_the_report(dead_repo_report):
    bumps = choose_bumps(dead_repo_report.dependencies, FakeRegistry())
    before = copy.deepcopy(dead_repo_report)
    dumped = dead_repo_report.model_dump()
    bumps_before = [b.model_dump() for b in bumps]

    build_fix_plan(dead_repo_report, bumps)

    assert dead_repo_report == before
    assert dead_repo_report.model_dump() == dumped
    assert [b.model_dump() for b in bumps] == bumps_before
