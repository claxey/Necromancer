import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from necromancer.core.autopsy.deps import (
    parse_pyproject,
    parse_requirements_txt,
    parse_setup_py,
)
from necromancer.core.autopsy.models import Dependency
from necromancer.core.autopsy.registry import check_dependencies
from necromancer.core.resurrect.manifests import (
    bump_pyproject_dependency,
    bump_requirements_txt,
    bump_setup_py_install_requires,
    choose_bumps,
)
from tests.helpers import REGISTRY_NOW, FakeRegistry
from tests.test_deps import PY2_SETUP_WITH_EXTRAS


def test_requirements_txt_bumps_only_the_version_token():
    text = (
        "# pinned for production\n"
        "django==1.11.29  # LTS at the time\n"
        "django-extensions==1.0.0\n"
        "-r base.txt\n"
        "requests [security] == 2.9.1 ; python_version < '3.12'\n"
    )
    out = bump_requirements_txt(text, "django", "4.2.7")
    assert out == text.replace("django==1.11.29", "django==4.2.7")

    out = bump_requirements_txt(out, "requests", "2.32.3")
    assert "requests [security] == 2.32.3 ; python_version < '3.12'\n" in out
    assert ("django", "==4.2.7") in parse_requirements_txt(out)
    assert ("django-extensions", "==1.0.0") in parse_requirements_txt(out)


def test_pyproject_bumps_project_and_poetry_dependencies():
    text = (
        "[project]\n"
        'name = "demo"\n'
        "dependencies = [\n"
        '    "click==7.0",  # cli\n'
        "    \"requests[socks]==2.9.1; python_version >= '3'\",\n"
        "]\n"
        "\n"
        "[project.optional-dependencies]\n"
        'dev = ["click==7.0"]\n'
        "\n"
        "[tool.poetry.dependencies]\n"
        'python = "^3.8"\n'
        'flask = "==1.0.2"\n'
        'jinja2 = { version = "==2.10", optional = true }\n'
    )
    out = bump_pyproject_dependency(text, "click", "8.1.7")
    assert '    "click==8.1.7",  # cli\n' in out
    assert 'dev = ["click==7.0"]\n' in out  # optional deps aren't read by the autopsy
    out = bump_pyproject_dependency(out, "requests", "2.32.3")
    out = bump_pyproject_dependency(out, "flask", "3.0.3")
    out = bump_pyproject_dependency(out, "jinja2", "3.1.4")

    assert "\"requests[socks]==2.32.3; python_version >= '3'\"" in out
    assert 'flask = "==3.0.3"\n' in out
    assert 'jinja2 = { version = "==3.1.4", optional = true }\n' in out
    parsed = dict(parse_pyproject(out))
    assert parsed["click"] == "==8.1.7"
    assert parsed["flask"] == "==3.0.3"


def test_setup_py_bumps_install_requires_literal():
    text = (
        "from setuptools import setup\n"
        "\n"
        "setup(\n"
        "    name='demo',  # café\n"
        "    install_requires=[\n"
        "        'six==1.10.0',\n"
        '        "PyYAML == 3.12",\n'
        "    ],\n"
        "    tests_require=['six==1.10.0'],\n"
        ")\n"
    )
    out = bump_setup_py_install_requires(text, "six", "1.16.0")
    out = bump_setup_py_install_requires(out, "pyyaml", "6.0.1")
    assert out == (
        text.replace("'six==1.10.0',\n", "'six==1.16.0',\n").replace("3.12", "6.0.1")
    )
    assert "tests_require=['six==1.10.0']" in out
    assert dict(parse_setup_py(out)) == {"six": "==1.16.0", "PyYAML": "==6.0.1"}


def test_python2_setup_py_uses_text_fallback():
    text = (
        "from setuptools import setup\n"
        "print 'building'\n"
        "setup(name='old', install_requires=['simplejson==2.1.0', 'six'])\n"
    )
    out = bump_setup_py_install_requires(text, "simplejson", "3.19.2")
    assert out == text.replace("2.1.0", "3.19.2")


def test_python2_setup_py_fallback_reads_past_extras_brackets():
    text = PY2_SETUP_WITH_EXTRAS
    out = bump_setup_py_install_requires(text, "six", "1.16.0")
    assert out == text.replace('"six==1.10.0"', '"six==1.16.0"')
    out = bump_setup_py_install_requires(out, "requests", "2.32.3")
    assert "'requests[security]==2.32.3',  # pinned [for now]\n" in out
    assert dict(parse_setup_py(out)) == {"requests": "==2.32.3", "six": "==1.16.0"}


def test_property7_setup_py_counterexample_extras_with_null_byte_comment():
    # Regression: the null byte makes ast.parse fail, and the old fallback regex stopped
    # at the `]` of `[security]`, so the pin was never reached.
    text = (
        "from setuptools import setup\nsetup(\n"
        "    install_requires=['', '0[security]==0',  #\x00\n"
        "        'unrelated-pkg==0.1'],\n)\n"
    )
    out = bump_setup_py_install_requires(text, "0", "0.0")
    assert out == text.replace("'0[security]==0'", "'0[security]==0.0'")


@pytest.mark.parametrize(
    ("bump", "text"),
    [
        (bump_requirements_txt, "requests>=2.0\nrequests\nrequests==2.*\nrequests===2.0\n"),
        (bump_pyproject_dependency, '[project]\ndependencies = ["requests>=2.0", "requests"]\n'),
        (bump_setup_py_install_requires, "setup(install_requires=['requests~=2.0'])\n"),
    ],
)
def test_unpinned_dependency_is_left_unchanged(bump, text):
    assert bump(text, "requests", "2.32.3") == text


@pytest.mark.parametrize(
    ("bump", "text", "expected"),
    [
        (bump_requirements_txt, "Zope.Interface==4.0.5\n", "Zope.Interface==6.4\n"),
        (
            bump_pyproject_dependency,
            '[project]\ndependencies = ["Zope_Interface==4.0.5"]\n',
            '[project]\ndependencies = ["Zope_Interface==6.4"]\n',
        ),
        (
            bump_setup_py_install_requires,
            "setup(install_requires=['ZOPE-INTERFACE==4.0.5'])\n",
            "setup(install_requires=['ZOPE-INTERFACE==6.4'])\n",
        ),
    ],
)
def test_name_match_ignores_case_and_separators(bump, text, expected):
    assert bump(text, "zope-interface", "6.4") == expected


def test_rejects_a_new_version_that_is_not_a_version():
    with pytest.raises(ValueError):
        bump_requirements_txt("six==1.0\n", "six", "1.0 # injected")


# ---------------------------------------------------------------- Property 7

_names = st.from_regex(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,12}[A-Za-z0-9])?", fullmatch=True)
_versions = st.builds(
    lambda epoch, release, pre, post, dev, local: (
        f"{epoch}{'.'.join(map(str, release))}{pre}{post}{dev}{local}"
    ),
    st.sampled_from(["", "1!"]),
    st.lists(st.integers(0, 999), min_size=1, max_size=4),
    st.sampled_from(["", "a1", "b2", "rc3"]),
    st.sampled_from(["", ".post1"]),
    st.sampled_from(["", ".dev0"]),
    st.sampled_from(["", "+local.7"]),
)
_spaces = st.sampled_from(["", " ", "  ", "\t"])
_extras = st.sampled_from(["", "[security]", " [a,b] "])
# Free text for comments and markers: no line breaks, no lone surrogates.
_line_text = st.text(st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n"))
_markers = st.sampled_from(["", " ; python_version < '3.12'", ";sys_platform=='win32'"])
_comments = st.one_of(st.just(""), _line_text.map(lambda s: "  #" + s))


@st.composite
def _pinned_requirement(draw):
    """(name, head-before-version, old version, new version) for one `==` pin."""
    name = draw(_names)
    head = name + draw(_extras) + draw(_spaces) + "==" + draw(_spaces)
    return name, head, draw(_versions), draw(_versions)


def _assert_only_version_changed(out, before, head, new_version, after):
    # Name and operator (the head), and everything after the token, byte-for-byte equal.
    assert out.startswith(before + head)
    assert out.endswith(after)
    assert out == before + head + new_version + after


# Feature: resurrect, Property 7: Manifest version bumps touch only the version token
@settings(max_examples=100)
@given(req=_pinned_requirement(), marker=_markers, comment=_comments)
def test_property7_requirements_txt_bump_touches_only_version(req, marker, comment):
    """**Validates: Requirements 4.7, 4.9**"""
    name, head, old, new = req
    before = "# header\n-r base.txt\n"
    after = marker + comment + "\nunrelated-pkg==0.1\n"
    out = bump_requirements_txt(before + head + old + after, name, new)
    _assert_only_version_changed(out, before, head, new, after)


# Feature: resurrect, Property 7: Manifest version bumps touch only the version token
@settings(max_examples=100)
@given(req=_pinned_requirement(), marker=_markers, comment=_comments)
def test_property7_pyproject_bump_touches_only_version(req, marker, comment):
    """**Validates: Requirements 4.7, 4.9**"""
    name, head, old, new = req
    before = '[project]\nname = "demo"\ndependencies = [\n    "'
    after = f'{marker}",{comment}\n    "unrelated-pkg==0.1",\n]\n'
    out = bump_pyproject_dependency(before + head + old + after, name, new)
    _assert_only_version_changed(out, before, head, new, after)


# Feature: resurrect, Property 7: Manifest version bumps touch only the version token
@settings(max_examples=100)
@given(
    req=_pinned_requirement(),
    marker=_markers,
    comment=_comments,
    # A literal earlier on the same line shifts byte columns when it holds non-ASCII.
    lead=_line_text.filter(lambda s: "=" not in s),
)
def test_property7_setup_py_bump_touches_only_version(req, marker, comment, lead):
    """**Validates: Requirements 4.7, 4.9**"""
    name, head, old, new = req
    before = f"from setuptools import setup\nsetup(\n    install_requires=[{lead!r}, '"
    after = f"{marker.replace(chr(39), chr(34))}',{comment}\n        'unrelated-pkg==0.1'],\n)\n"
    out = bump_setup_py_install_requires(before + head + old + after, name, new)
    _assert_only_version_changed(out, before, head, new, after)


# ---------------------------------------------------------------- compatible release


def _release(requires_python: str | None = None, yanked: bool = False) -> list[dict]:
    return [
        {
            "upload_time_iso_8601": "2024-01-01T00:00:00Z",
            "requires_python": requires_python,
            "yanked": yanked,
        }
    ]


# Django-shaped PyPI data where newer releases drop older interpreters.
_DJANGO_WITH_PYTHON_DATA = {
    ("pypi", "django"): {
        "info": {"version": "6.0", "requires_python": ">=3.12"},
        "releases": {
            "1.11.29": _release(">=3.4"),
            "4.2.7": _release(">=3.8"),
            "5.0.9": _release(">=3.10"),
            "5.1.2": _release(">=3.10", yanked=True),
            "6.0": _release(None),  # falls back to info.requires_python
            "6.1rc1": _release(">=3.10"),
        },
    }
}


def _dep(name="django", declared="==1.11.29", status="outdated", latest="6.0", **kw):
    return Dependency(
        name=name,
        declared=declared,
        manifest=kw.pop("manifest", "requirements.txt"),
        ecosystem=kw.pop("ecosystem", "pypi"),
        status=status,
        latest=latest,
        **kw,
    )


def test_bump_picks_newest_release_the_interpreter_supports():
    registry = FakeRegistry(_DJANGO_WITH_PYTHON_DATA)
    [choice] = choose_bumps([_dep()], registry, python_version="3.11.4")
    # 6.0 needs 3.12 (from info), 5.1.2 is yanked, 6.1rc1 is a prerelease above latest.
    assert (choice.outcome, choice.new_version) == ("bump", "5.0.9")
    [choice] = choose_bumps([_dep()], registry, python_version="3.12.1")
    assert (choice.outcome, choice.new_version) == ("bump", "6.0")


def test_bump_without_requires_python_data_uses_latest():
    [choice] = choose_bumps([_dep(latest="5.1.2")], FakeRegistry(), python_version="3.8.0")
    assert (choice.outcome, choice.new_version) == ("bump", "5.1.2")


def test_bump_lookup_failure_marks_needs_review_and_leaves_pin_unchanged():
    for registry in (FakeRegistry(offline=True), FakeRegistry(data={})):  # error, then 404
        deps = [_dep(), _dep(name="requests", declared="==2.0.0", latest="2.32.3")]
        choices = choose_bumps(deps, registry)
        assert [c.outcome for c in choices] == ["needs-review", "needs-review"]
        assert all(c.new_version is None for c in choices)
        assert choices[0].reason == "registry lookup failed"
        assert len(registry.calls) == 2  # the run continued past the first failure


def test_bump_needs_review_when_nothing_newer_is_compatible():
    registry = FakeRegistry(_DJANGO_WITH_PYTHON_DATA)
    [choice] = choose_bumps([_dep(declared="==5.0.9")], registry, python_version="3.11")
    assert choice.outcome == "needs-review"
    assert choice.new_version is None
    [choice] = choose_bumps([_dep()], registry, python_version="3.3")
    assert choice.outcome == "needs-review"
    assert choice.reason == "no release compatible with Python 3.3"


@pytest.mark.parametrize(
    "dep",
    [
        _dep(status="dead"),
        _dep(status="unknown"),
        _dep(status="alive"),
        _dep(declared=None),
        _dep(declared=">=1.11"),
        _dep(declared="==1.*"),
    ],
    ids=["dead", "unknown", "alive", "unpinned", "range", "wildcard"],
)
def test_bump_skips_without_a_lookup(dep):
    registry = FakeRegistry()
    [choice] = choose_bumps([dep], registry)
    assert choice.outcome == "skip"
    assert choice.new_version is None
    assert registry.calls == []


def test_bump_lookups_are_cached_per_run():
    registry = FakeRegistry(_DJANGO_WITH_PYTHON_DATA)
    deps = [_dep(name="Django"), _dep(name="django", manifest="setup.py", declared="==4.2.7")]
    choices = choose_bumps(deps, registry, python_version="3.11")
    assert [c.new_version for c in choices] == ["5.0.9", "5.0.9"]
    assert [c.manifest for c in choices] == ["requirements.txt", "setup.py"]
    assert len(registry.calls) == 1


def test_npm_bump_uses_latest_without_a_lookup():
    registry = FakeRegistry(offline=True)
    dep = _dep(name="grunt", declared="0.4.5", latest="1.6.1", ecosystem="npm")
    [choice] = choose_bumps([dep], registry)
    assert (choice.outcome, choice.new_version) == ("bump", "1.6.1")
    [choice] = choose_bumps([dep.model_copy(update={"declared": "~0.4.5"})], registry)
    assert choice.outcome == "skip"
    assert registry.calls == []


def test_bump_choice_feeds_the_manifest_edit():
    text = "django==1.4.22  # old\nnose==1.3.7\nrequests\n"
    parsed = parse_requirements_txt(text)
    deps = [
        Dependency(name=n, declared=d, manifest="requirements.txt", ecosystem="pypi")
        for n, d in parsed
    ]
    registry = FakeRegistry()
    checked = check_dependencies(deps, registry, now=REGISTRY_NOW)
    choices = choose_bumps(checked, registry)
    assert [c.outcome for c in choices] == ["bump", "skip", "skip"]  # outdated, dead, alive
    for c in choices:
        if c.outcome == "bump":
            text = bump_requirements_txt(text, c.name, c.new_version)
    assert text == "django==5.1.2  # old\nnose==1.3.7\nrequests\n"
