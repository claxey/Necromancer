import shutil

from necromancer.core.autopsy.deps import (
    parse_dependencies,
    parse_package_json,
    parse_pyproject,
    parse_requirements_txt,
    parse_setup_py,
)
from tests.helpers import FIXTURE_DIR


def as_dict(deps):
    """{name: declared} for one manifest's parsed deps."""
    return {name: declared for name, declared in deps}


# ---------- requirements.txt ----------


def test_requirements_txt():
    text = (FIXTURE_DIR / "requirements.txt").read_text(encoding="utf-8")
    assert as_dict(parse_requirements_txt(text)) == {
        "Django": "==1.4.22",
        "nose": "==1.3.7",
        "requests": None,
    }


def test_requirements_txt_skips_options_and_comments():
    text = "# comment\n-r base.txt\n-e .\n--hash=abc\nflask>=2.0  # inline\n\n"
    assert as_dict(parse_requirements_txt(text)) == {"flask": ">=2.0"}


# ---------- setup.py (regex fallback for Python 2 files) ----------


def test_setup_py_fixture_uses_regex_fallback():
    # The fixture setup.py is Python 2 (print statement), so ast.parse fails.
    text = (FIXTURE_DIR / "setup.py").read_text(encoding="utf-8")
    assert as_dict(parse_setup_py(text)) == {"Django": ">=1.4", "nose": None, "PIL": None}


PY2_SETUP_WITH_EXTRAS = (
    "from setuptools import setup\n"
    'print "building"\n'
    "setup(\n"
    "    name='old',\n"
    "    install_requires=[\n"
    "        'requests[security]==2.9.1',  # pinned [for now]\n"
    "        \"six==1.10.0\",\n"
    "    ],\n"
    ")\n"
)


def test_setup_py_regex_fallback_reads_past_extras_brackets():
    # A `]` inside an extras spec or a comment must not end the install_requires list.
    assert as_dict(parse_setup_py(PY2_SETUP_WITH_EXTRAS)) == {
        "requests": "==2.9.1",
        "six": "==1.10.0",
    }


def test_setup_py_regex_fallback_unclosed_list_finds_nothing():
    assert parse_setup_py("print 'x'\nsetup(install_requires=['six==1.0',\n") == []


def test_setup_py_via_ast_when_parseable():
    text = (
        "from setuptools import setup\n"
        "setup(name='x', install_requires=['click==8.0', 'rich'])\n"
    )
    assert as_dict(parse_setup_py(text)) == {"click": "==8.0", "rich": None}


def test_setup_py_without_install_requires():
    assert parse_setup_py("from setuptools import setup\nsetup(name='x')\n") == []


# ---------- pyproject.toml ----------


def test_pyproject_pep621():
    text = '[project]\nname = "x"\ndependencies = ["httpx>=0.27", "click"]\n'
    assert as_dict(parse_pyproject(text)) == {"httpx": ">=0.27", "click": None}


def test_pyproject_poetry_excludes_python():
    text = (
        "[tool.poetry.dependencies]\n"
        'python = "^3.11"\n'
        'requests = "^2.0"\n'
        'django = "*"\n'
    )
    parsed = as_dict(parse_pyproject(text))
    assert parsed == {"requests": "^2.0", "django": None}
    assert "python" not in parsed


# ---------- package.json ----------


def test_package_json():
    text = (FIXTURE_DIR / "package.json").read_text(encoding="utf-8")
    assert as_dict(parse_package_json(text)) == {"left-pad": "^1.0.0", "grunt": "~0.4.5"}


# ---------- parse_dependencies over the whole repo ----------


def test_parse_dependencies_covers_every_manifest():
    deps = parse_dependencies(FIXTURE_DIR)
    by_manifest: dict[str, set[str]] = {}
    for dep in deps:
        by_manifest.setdefault(dep.manifest, set()).add(dep.name)
    assert by_manifest == {
        "requirements.txt": {"Django", "nose", "requests"},
        "setup.py": {"Django", "nose", "PIL"},
        "package.json": {"left-pad", "grunt"},
    }


def test_ecosystem_is_tagged_per_manifest():
    deps = parse_dependencies(FIXTURE_DIR)
    eco = {dep.manifest: dep.ecosystem for dep in deps}
    assert eco == {"requirements.txt": "pypi", "setup.py": "pypi", "package.json": "npm"}


def test_fixture_has_cross_manifest_duplicates():
    # This is the evidence that risk scoring must de-duplicate by package: Django and
    # nose each appear in two Python manifests. If this set were empty, de-duplication
    # would be unnecessary.
    deps = parse_dependencies(FIXTURE_DIR)
    counts: dict[str, set[str]] = {}
    for dep in deps:
        if dep.ecosystem == "pypi":
            counts.setdefault(dep.name.lower(), set()).add(dep.manifest)
    duplicated = {name for name, manifests in counts.items() if len(manifests) > 1}
    assert duplicated == {"django", "nose"}


def test_duplicate_within_one_manifest_is_merged(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements.txt").write_text("flask==1.0\nFlask==2.0\nclick\n", encoding="utf-8")
    deps = parse_dependencies(repo)
    assert [d.name for d in deps] == ["flask", "click"]


def test_manifests_found_at_any_depth_and_skip_dirs_ignored(tmp_path):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "pkg" / "requirements.txt").write_text("flask\n", encoding="utf-8")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "package.json").write_text(
        '{"dependencies":{"x":"1"}}', encoding="utf-8"
    )
    deps = parse_dependencies(repo)
    assert [(d.name, d.manifest) for d in deps] == [("flask", "pkg/requirements.txt")]


def test_requirements_glob_variants(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "requirements-dev.txt").write_text("pytest\n", encoding="utf-8")
    shutil.copy(FIXTURE_DIR / "requirements.txt", repo / "requirements.txt")
    manifests = {d.manifest for d in parse_dependencies(repo)}
    assert manifests == {"requirements-dev.txt", "requirements.txt"}
