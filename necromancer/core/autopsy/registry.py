"""Decide each dependency's status from PyPI and npm metadata.

The network call is injectable (`fetch_json`), so tests use canned data and the suite
never reaches a registry. A failed lookup becomes `unknown`, never a crash.
"""

import re
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from necromancer.core.autopsy.models import Dependency, DepStatus
from necromancer.core.errors import NetworkError

# fetch_json(url) -> parsed JSON dict, or None if the package does not exist (404).
# It raises NetworkError on any transport or server failure.
FetchJson = Callable[[str], dict | None]

DEFAULT_DEAD_AFTER_YEARS = 3
PYPI_INACTIVE_CLASSIFIER = "Development Status :: 7 - Inactive"
_VERSION_NUMBER = re.compile(r"\d+(?:\.\d+)*")

# One registry lookup, reduced to the few facts the rules need.
# `missing` means a 404; `unavailable` means the lookup failed (network/server).
_Facts = tuple[str | None, datetime | None, bool]  # latest, last release, deprecated


def registry_url(ecosystem: str, name: str) -> str:
    if ecosystem == "npm":
        return f"https://registry.npmjs.org/{name.lower()}"
    return f"https://pypi.org/pypi/{canonicalize_name(name)}/json"


def default_fetch_json(url: str, *, timeout: float = 15.0) -> dict | None:
    try:
        response = httpx.get(url, timeout=timeout, follow_redirects=True)
    except httpx.TransportError as exc:
        raise NetworkError(f"Could not reach the package registry: {exc}") from exc
    if response.status_code == 404:
        return None
    if response.status_code >= 400:
        raise NetworkError(f"Registry returned HTTP {response.status_code} for {url}")
    try:
        return response.json()
    except ValueError as exc:
        raise NetworkError(f"Registry sent invalid JSON for {url}") from exc


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _lowest_declared_version(declared: str | None, ecosystem: str) -> Version | None:
    if not declared:
        return None
    text = declared.lstrip("^~>=<! ") if ecosystem == "npm" else declared
    candidates = []
    for token in _VERSION_NUMBER.findall(text):
        try:
            candidates.append(Version(token))
        except InvalidVersion:
            continue
    return min(candidates) if candidates else None


def _pypi_facts(data: dict) -> _Facts:
    info = data.get("info", {})
    latest = info.get("version")
    classifiers = info.get("classifiers") or []
    releases = data.get("releases", {})
    all_yanked_latest = (
        latest
        and isinstance(releases.get(latest), list)
        and bool(releases[latest])
        and all(f.get("yanked") for f in releases[latest])
    )
    newest: datetime | None = None
    for files in releases.values():
        if not isinstance(files, list):
            continue
        for file_info in files:
            raw = file_info.get("upload_time_iso_8601") or file_info.get("upload_time")
            when = _parse_date(raw)
            if when and (newest is None or when > newest):
                newest = when
    deprecated = PYPI_INACTIVE_CLASSIFIER in classifiers or bool(all_yanked_latest)
    return latest, newest, deprecated


def _npm_facts(data: dict) -> _Facts:
    latest = data.get("dist-tags", {}).get("latest")
    released = _parse_date(data.get("time", {}).get(latest)) if latest else None
    version_info = data.get("versions", {}).get(latest, {}) if latest else {}
    return latest, released, bool(version_info.get("deprecated"))


def _classify(
    dep: Dependency, facts: _Facts, now: datetime, dead_after_years: int
) -> tuple[DepStatus, str | None, str | None]:
    latest, released, deprecated = facts
    if deprecated:
        return "dead", latest, "marked deprecated by its maintainers"
    if released is not None and (now - released).days / 365.25 >= dead_after_years:
        return "dead", latest, f"no release since {released.year}"
    declared_version = _lowest_declared_version(dep.declared, dep.ecosystem)
    try:
        latest_version = Version(latest) if latest else None
    except InvalidVersion:
        latest_version = None
    if declared_version and latest_version and declared_version.major < latest_version.major:
        return "outdated", latest, f"declared {declared_version}, latest {latest_version}"
    return "alive", latest, None


def check_dependencies(
    deps: list[Dependency],
    fetch_json: FetchJson = default_fetch_json,
    *,
    now: datetime | None = None,
    dead_after_years: int = DEFAULT_DEAD_AFTER_YEARS,
) -> list[Dependency]:
    """Return copies of `deps` with `status`, `latest`, and `reason` filled in.

    Registry lookups are cached per run by (ecosystem, canonical name), so a package
    listed in two manifests is fetched once. The version comparison still runs per
    dependency, so two manifests pinning different versions are judged separately.
    """
    now = now or datetime.now(UTC)
    # Cached lookup: "unavailable", "missing", or the facts tuple.
    cache: dict[tuple[str, str], str | _Facts] = {}
    out: list[Dependency] = []
    for dep in deps:
        name_key = canonicalize_name(dep.name) if dep.ecosystem == "pypi" else dep.name.lower()
        key = (dep.ecosystem, name_key)
        if key not in cache:
            cache[key] = _lookup(dep, fetch_json)
        result = cache[key]
        if result == "unavailable":
            status, latest, reason = "unknown", None, "registry unavailable"
        elif result == "missing":
            status, latest, reason = "dead", None, "not found on the registry"
        else:
            status, latest, reason = _classify(dep, result, now, dead_after_years)
        out.append(dep.model_copy(update={"status": status, "latest": latest, "reason": reason}))
    return out


def _lookup(dep: Dependency, fetch_json: FetchJson) -> str | _Facts:
    try:
        data = fetch_json(registry_url(dep.ecosystem, dep.name))
    except NetworkError:
        return "unavailable"
    if data is None:
        return "missing"
    return _npm_facts(data) if dep.ecosystem == "npm" else _pypi_facts(data)
