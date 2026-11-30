"""Turn dependency statuses and code findings into one risk rating.

The rating is fully determined by this function. The LLM never sets it.
"""

from packaging.utils import canonicalize_name

from necromancer.core.autopsy.models import Dependency, Finding, RiskAssessment, RiskLevel

DEAD_WEIGHT = 3
OUTDATED_WEIGHT = 1
MAX_ERROR_POINTS = 10
MAX_WARNING_POINTS = 5  # halved after capping
_STATUS_RANK = {"alive": 0, "unknown": 1, "outdated": 2, "dead": 3}
_LEVEL_RANK = {"Low": 0, "Medium": 1, "High": 2, "Critical": 3}


def _dep_key(dep: Dependency) -> tuple[str, str]:
    name = canonicalize_name(dep.name) if dep.ecosystem == "pypi" else dep.name.lower()
    return dep.ecosystem, name


def _worst_status_per_package(deps: list[Dependency]) -> dict[tuple[str, str], str]:
    worst: dict[tuple[str, str], str] = {}
    for dep in deps:
        key = _dep_key(dep)
        if key not in worst or _STATUS_RANK[dep.status] > _STATUS_RANK[worst[key]]:
            worst[key] = dep.status
    return worst


def _plural(n: int, singular: str, plural: str) -> str:
    return singular if n == 1 else plural


def _level_from_score(score: int) -> RiskLevel:
    if score <= 2:
        return "Low"
    if score <= 7:
        return "Medium"
    if score <= 14:
        return "High"
    return "Critical"


def score_risk(dependencies: list[Dependency], findings: list[Finding]) -> RiskAssessment:
    """Score = 3*dead + outdated + min(errors,10) + min(warnings,5)//2.

    Dependencies are counted once per package, so a package in two manifests isn't
    double-counted. Any `error` finding (code that won't run on Python 3) forces the
    level to at least High.
    """
    statuses = _worst_status_per_package(dependencies)
    dead = sum(1 for s in statuses.values() if s == "dead")
    outdated = sum(1 for s in statuses.values() if s == "outdated")
    unknown = sum(1 for s in statuses.values() if s == "unknown")
    errors = sum(1 for f in findings if f.severity == "error")
    warnings = sum(1 for f in findings if f.severity == "warning")

    error_points = min(errors, MAX_ERROR_POINTS)
    warning_points = min(warnings, MAX_WARNING_POINTS) // 2
    score = DEAD_WEIGHT * dead + OUTDATED_WEIGHT * outdated + error_points + warning_points

    reasons: list[str] = []
    if dead:
        noun = _plural(dead, "dependency", "dependencies")
        reasons.append(f"{dead} dead {noun} (+{DEAD_WEIGHT * dead})")
    if outdated:
        noun = _plural(outdated, "dependency", "dependencies")
        reasons.append(f"{outdated} outdated {noun} (+{outdated})")
    if errors:
        cap = ", capped" if errors > MAX_ERROR_POINTS else ""
        noun = _plural(errors, "error", "errors")
        reasons.append(f"{errors} Python 2 / removed-API {noun} (+{error_points}{cap})")
    if warnings:
        cap = ", capped" if warnings > MAX_WARNING_POINTS else ""
        noun = _plural(warnings, "warning", "warnings")
        reasons.append(f"{warnings} deprecation {noun} (+{warning_points}{cap})")
    if unknown:
        noun = _plural(unknown, "dependency", "dependencies")
        reasons.append(f"{unknown} {noun} could not be checked (+0)")
    if not reasons:
        reasons.append("No dependency or code issues detected")

    level = _level_from_score(score)
    if errors and _LEVEL_RANK[level] < _LEVEL_RANK["High"]:
        level = "High"
        reasons.append("Python 2 syntax present: raised to High (won't run on Python 3)")

    return RiskAssessment(level=level, score=score, reasons=reasons)
