from datetime import UTC, datetime

import pytest

from necromancer.core.autopsy.deps import parse_dependencies
from necromancer.core.autopsy.models import Dependency
from necromancer.core.autopsy.registry import check_dependencies, registry_url
from necromancer.core.errors import NetworkError
from tests.helpers import FIXTURE_DIR, REGISTRY_NOW, FakeRegistry


def dep(name, declared=None, ecosystem="pypi", manifest="requirements.txt") -> Dependency:
    return Dependency(name=name, declared=declared, manifest=manifest, ecosystem=ecosystem)


def check_one(d, registry=None, **kwargs):
    registry = registry or FakeRegistry()
    kwargs.setdefault("now", REGISTRY_NOW)
    return check_dependencies([d], registry, **kwargs)[0]


# ---------- URLs ----------


def test_registry_urls():
    assert registry_url("pypi", "Django") == "https://pypi.org/pypi/django/json"
    assert registry_url("npm", "Left-Pad") == "https://registry.npmjs.org/left-pad"


# ---------- the status rules, in order ----------


def test_network_failure_is_unknown():
    result = check_one(dep("Django", "==1.4.22"), FakeRegistry(offline=True))
    assert result.status == "unknown"
    assert result.reason == "registry unavailable"


def test_missing_package_is_dead():
    result = check_one(dep("PIL"))  # not in the canned registry -> 404
    assert result.status == "dead"
    assert result.reason == "not found on the registry"


def test_npm_deprecated_is_dead():
    result = check_one(dep("left-pad", "^1.0.0", ecosystem="npm"))
    assert result.status == "dead"
    assert "deprecated" in result.reason


def test_no_release_in_years_is_dead():
    result = check_one(dep("nose", "==1.3.7"))
    assert result.status == "dead"
    assert result.reason == "no release since 2015"


def test_behind_latest_major_is_outdated():
    result = check_one(dep("Django", "==1.4.22"))
    assert result.status == "outdated"
    assert result.latest == "5.1.2"
    assert "declared 1.4.22" in result.reason


def test_npm_outdated():
    result = check_one(dep("grunt", "~0.4.5", ecosystem="npm"))
    assert result.status == "outdated"
    assert result.latest == "1.6.1"


def test_unpinned_recent_is_alive():
    result = check_one(dep("requests"))
    assert result.status == "alive"
    assert result.reason is None


def test_same_major_is_alive():
    result = check_one(dep("requests", "==2.0.0"))
    assert result.status == "alive"


# ---------- deprecation via PyPI classifier ----------


def test_pypi_inactive_classifier_is_dead():
    data = {
        "pypi": {
            "nipype-old": {
                "info": {"version": "1.0", "classifiers": ["Development Status :: 7 - Inactive"]},
                "releases": {
                    "1.0": [{"upload_time_iso_8601": "2024-01-01T00:00:00Z", "yanked": False}]
                },
            }
        }
    }
    registry = FakeRegistry(data={("pypi", "nipype-old"): data["pypi"]["nipype-old"]})
    result = check_one(dep("nipype-old", "==1.0"), registry)
    assert result.status == "dead"
    assert "deprecated" in result.reason


# ---------- caching and per-dependency version checks ----------


def test_lookup_is_cached_across_manifests():
    registry = FakeRegistry()
    deps = [dep("Django", "==1.4.22", manifest="requirements.txt"),
            dep("Django", ">=1.4", manifest="setup.py")]
    results = check_dependencies(deps, registry, now=REGISTRY_NOW)
    assert [r.status for r in results] == ["outdated", "outdated"]
    assert registry.calls.count("https://pypi.org/pypi/django/json") == 1


def test_network_failure_finishes_the_whole_list():
    deps = [dep("Django", "==1.4.22"), dep("requests")]
    results = check_dependencies(deps, FakeRegistry(offline=True), now=REGISTRY_NOW)
    assert [r.status for r in results] == ["unknown", "unknown"]


def test_dead_after_years_is_configurable():
    # With a 20-year window, nose's 2015 release is no longer "dead" by age; it then
    # falls through to the version check and is judged outdated-or-alive instead.
    result = check_one(dep("nose", "==1.3.7"), dead_after_years=20)
    assert result.status != "dead"


# ---------- the fixture end to end ----------


def test_fixture_statuses():
    deps = parse_dependencies(FIXTURE_DIR)
    results = check_dependencies(deps, FakeRegistry(), now=REGISTRY_NOW)
    status = {(r.ecosystem, r.name.lower(), r.manifest): r.status for r in results}
    assert status[("pypi", "django", "requirements.txt")] == "outdated"
    assert status[("pypi", "django", "setup.py")] == "outdated"
    assert status[("pypi", "nose", "requirements.txt")] == "dead"
    assert status[("pypi", "nose", "setup.py")] == "dead"
    assert status[("pypi", "requests", "requirements.txt")] == "alive"
    assert status[("pypi", "pil", "setup.py")] == "dead"
    assert status[("npm", "left-pad", "package.json")] == "dead"
    assert status[("npm", "grunt", "package.json")] == "outdated"


def test_default_now_is_timezone_aware():
    # Regression guard: subtracting an aware release date from a naive now would crash.
    result = check_dependencies([dep("requests")], FakeRegistry())[0]
    assert result.status in {"alive", "outdated", "dead", "unknown"}
    assert isinstance(datetime.now(UTC), datetime)


def test_unexpected_registry_url_is_rejected():
    with pytest.raises(AssertionError):
        FakeRegistry()("https://example.com/whatever")


def test_network_error_type_is_handled():
    def boom(url):
        raise NetworkError("down")

    assert check_dependencies([dep("x")], boom, now=REGISTRY_NOW)[0].status == "unknown"
