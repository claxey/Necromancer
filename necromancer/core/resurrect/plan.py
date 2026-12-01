"""Turn an `AutopsyReport` into an ordered fix plan.

`build_fix_plan` is pure and offline: it reads the report (and, optionally, the bump
choices the caller got from `manifests.choose_bumps`) and never modifies either.

The plan predicts from the report only. A finding marked `rule-fixable` can still be
there after the rule pass, because the fix skips forms it can't rewrite safely
(`obj.unicode(`, `get().has_key(k)`, nested parentheses, multi-line statements). The fix
loop re-scans the working copy after the rule pass, so the plan doesn't try to guess
those cases.
"""

import re
from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import PurePosixPath
from typing import Literal

from packaging.utils import canonicalize_name
from pydantic import BaseModel

from necromancer.core.autopsy.models import AutopsyReport, Dependency, Finding
from necromancer.core.resurrect.manifests import BumpChoice
from necromancer.core.resurrect.rules import RULE_FIXES, fixable_module

Tier = Literal["syntax", "removed-module", "dead-dependency", "runtime", "outdated-dependency"]
FixKind = Literal["rule-fixable", "needs-review"]

# Requirement 2.5, most severe first.
_TIER_ORDER: dict[Tier, int] = {
    "syntax": 0,
    "removed-module": 1,
    "dead-dependency": 2,
    "runtime": 3,
    "outdated-dependency": 4,
}

# Every rule id `autopsy/legacy.py` can report. A rule id missing here (a rule added to
# the autopsy later) goes to the `runtime` tier as `needs-review` instead of failing.
_FINDING_TIER: dict[str, Tier] = {
    "py2-print": "syntax",
    "py2-except-comma": "syntax",
    "py2-octal": "syntax",
    "py2-ur-literal": "syntax",
    "py2-removed-module": "removed-module",
    "py-removed-asyncore": "removed-module",
    "py2-raw-input": "runtime",
    "py2-xrange": "runtime",
    "py2-unicode": "runtime",
    "py2-basestring": "runtime",
    "py2-iteritems": "runtime",
    "py2-has-key": "runtime",
}

# The module name in a removed-module finding's pattern (`import urllib2`, `from Queue`).
_IMPORTED_MODULE = re.compile(r"^\s*(?:import|from)\s+(?P<mod>\w+)")


class FixItem(BaseModel):
    tier: Tier
    kind: FixKind
    source: Literal["finding", "dependency"]
    rule_id: str | None = None  # set when source == "finding"
    dependency_name: str | None = None  # set when source == "dependency"
    path: str | None = None  # finding path, for ordering and the report
    line: int | None = None
    manifest: str | None = None  # dependency manifest, for ordering
    description: str  # human-readable, for the report


class FixPlan(BaseModel):
    items: list[FixItem]


def _finding_kind(finding: Finding) -> FixKind:
    if finding.rule_id not in RULE_FIXES:
        return "needs-review"
    if finding.rule_id == "py2-removed-module":
        match = _IMPORTED_MODULE.match(finding.pattern)
        if match is None or not fixable_module(match["mod"]):
            return "needs-review"
    return "rule-fixable"


def _finding_item(finding: Finding) -> FixItem:
    kind = _finding_kind(finding)
    description = finding.message
    if finding.replacement:
        description += f"; use {finding.replacement}"
    return FixItem(
        tier=_FINDING_TIER.get(finding.rule_id, "runtime"),
        kind=kind,
        source="finding",
        rule_id=finding.rule_id,
        path=finding.path,
        line=finding.line,
        description=f"{description} (`{finding.pattern}`)",
    )


def _has_bump_function(manifest: str) -> bool:
    """True for the manifest kinds `manifests.py` can edit (not package.json)."""
    name = PurePosixPath(manifest).name
    return name in ("setup.py", "pyproject.toml") or fnmatch(name, "requirements*.txt")


def _bump_key(ecosystem: str, name: str, manifest: str) -> tuple[str, str, str]:
    return (ecosystem, canonicalize_name(name), manifest)


def _dependency_item(dep: Dependency, bumps: dict[tuple[str, str, str], BumpChoice]) -> FixItem:
    common = {
        "source": "dependency",
        "dependency_name": dep.name,
        "manifest": dep.manifest,
    }
    declared = f" {dep.declared}" if dep.declared else ""
    if dep.status == "dead":
        reason = f": {dep.reason}" if dep.reason else ""
        return FixItem(
            tier="dead-dependency",
            kind="needs-review",
            description=f"{dep.name}{declared} is dead{reason}; replace it by hand",
            **common,
        )
    choice = bumps.get(_bump_key(dep.ecosystem, dep.name, dep.manifest))
    if (
        choice is not None
        and choice.outcome == "bump"
        and choice.new_version
        and dep.ecosystem == "pypi"
        and _has_bump_function(dep.manifest)
    ):
        return FixItem(
            tier="outdated-dependency",
            kind="rule-fixable",
            description=f"{dep.name}{declared} is outdated; bump to =={choice.new_version}",
            **common,
        )
    why = choice.reason if choice is not None and choice.outcome != "bump" else None
    if why is None:
        why = "no automatic bump available"
    latest = f" (latest {dep.latest})" if dep.latest else ""
    return FixItem(
        tier="outdated-dependency",
        kind="needs-review",
        description=f"{dep.name}{declared} is outdated{latest}; {why}",
        **common,
    )


def build_fix_plan(report: AutopsyReport, bumps: Iterable[BumpChoice] | None = None) -> FixPlan:
    """The ordered fix plan for `report`'s findings and `dead`/`outdated` dependencies.

    Items are sorted by tier (Requirement 2.5), then by path (the manifest for a
    dependency), then by line. A finding is `rule-fixable` when its rule id is in
    `RULE_FIXES`; a removed-module finding also needs a rewrite template for its module.
    `dead` dependencies are always `needs-review`. An `outdated` dependency is
    `rule-fixable` only when `bumps` holds a `"bump"` choice for it and its manifest is
    one `manifests.py` can edit; npm bumps have no package.json editor, so they need
    review. With `bumps=None`, every outdated dependency needs review.
    """
    by_key = {_bump_key(b.ecosystem, b.name, b.manifest): b for b in bumps or ()}
    items = [_finding_item(f) for f in report.findings]
    items += [
        _dependency_item(d, by_key) for d in report.dependencies if d.status in ("dead", "outdated")
    ]
    items.sort(key=lambda i: (_TIER_ORDER[i.tier], i.path or i.manifest or "", i.line or 0))
    return FixPlan(items=items)
