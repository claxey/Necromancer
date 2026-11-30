import pytest

from necromancer.core.autopsy.models import Dependency, Finding
from necromancer.core.autopsy.risk import score_risk


def dep(name, status, ecosystem="pypi", manifest="requirements.txt") -> Dependency:
    return Dependency(
        name=name, declared=None, manifest=manifest, ecosystem=ecosystem, status=status
    )


def finding(severity="error", rule_id="py2-print", line=1) -> Finding:
    return Finding(
        path="a.py", line=line, rule_id=rule_id, pattern="print x",
        message="m", replacement="r", severity=severity,
    )


def outdated_deps(n):
    return [dep(f"pkg{i}", "outdated") for i in range(n)]


# ---------- the scoring formula ----------


def test_empty_is_low():
    risk = score_risk([], [])
    assert risk.level == "Low"
    assert risk.score == 0
    assert risk.reasons == ["No dependency or code issues detected"]


def test_dead_and_outdated_weights():
    risk = score_risk([dep("a", "dead"), dep("b", "outdated"), dep("c", "alive")], [])
    assert risk.score == 3 + 1  # 3*dead + outdated


def test_error_and_warning_points():
    risk = score_risk(
        [], [finding("error"), finding("warning", line=2), finding("warning", line=3)]
    )
    # errors: 1 -> +1; warnings: 2 -> min(2,5)//2 = 1
    assert risk.score == 1 + 1


# ---------- level boundaries ----------


@pytest.mark.parametrize(
    ("n_outdated", "score", "level"),
    [
        (2, 2, "Low"), (3, 3, "Medium"), (7, 7, "Medium"),
        (8, 8, "High"), (14, 14, "High"), (15, 15, "Critical"),
    ],
)
def test_level_boundaries(n_outdated, score, level):
    risk = score_risk(outdated_deps(n_outdated), [])
    assert risk.score == score
    assert risk.level == level


# ---------- caps ----------


def test_error_points_capped_at_10():
    risk = score_risk([], [finding(line=i) for i in range(20)])
    assert risk.score == 10
    assert any("capped" in r for r in risk.reasons)


def test_warning_points_capped():
    risk = score_risk([], [finding("warning", line=i) for i in range(20)])
    assert risk.score == min(20, 5) // 2  # 2


# ---------- the Python 2 override ----------


def test_single_error_forces_at_least_high():
    risk = score_risk([], [finding("error")])
    assert risk.score == 1  # would be Low
    assert risk.level == "High"
    assert any("raised to High" in r for r in risk.reasons)


def test_override_does_not_lower_critical():
    risk = score_risk(outdated_deps(15), [finding("error")])
    assert risk.level == "Critical"


def test_warning_alone_does_not_trigger_override():
    risk = score_risk([], [finding("warning")])
    assert risk.level == "Low"


# ---------- per-package de-duplication ----------


def test_same_package_two_manifests_counts_once():
    deps = [
        dep("nose", "dead", manifest="requirements.txt"),
        dep("nose", "dead", manifest="setup.py"),
    ]
    assert score_risk(deps, []).score == 3  # not 6


def test_dedup_uses_canonical_name():
    deps = [
        dep("My.Pkg", "dead", manifest="requirements.txt"),
        dep("my-pkg", "dead", manifest="setup.py"),
    ]
    assert score_risk(deps, []).score == 3


def test_same_name_different_ecosystem_counts_twice():
    deps = [dep("foo", "dead", ecosystem="pypi"), dep("foo", "dead", ecosystem="npm")]
    assert score_risk(deps, []).score == 6


def test_worst_status_wins_on_conflict():
    deps = [
        dep("x", "outdated", manifest="requirements.txt"),
        dep("x", "dead", manifest="setup.py"),
    ]
    assert score_risk(deps, []).score == 3  # counted as dead, once


# ---------- reasons and unknown ----------


def test_unknown_adds_no_points_but_is_listed():
    risk = score_risk([dep("a", "unknown")], [])
    assert risk.score == 0
    assert any("could not be checked" in r for r in risk.reasons)


def test_reasons_mention_each_contribution():
    risk = score_risk([dep("a", "dead"), dep("b", "outdated")], [finding("error")])
    text = " ".join(risk.reasons)
    assert "1 dead dependency (+3)" in text
    assert "1 outdated dependency (+1)" in text
