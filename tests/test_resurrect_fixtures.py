"""The resurrect fixtures behave as their descriptions in tests/helpers.py claim."""

import ast
import os
import subprocess
import sys

import pytest

from necromancer.core.autopsy.deps import parse_dependencies
from necromancer.core.autopsy.legacy import scan_repo, scan_source
from necromancer.core.autopsy.models import AutopsyReport
from necromancer.core.autopsy.registry import check_dependencies
from necromancer.core.autopsy.risk import score_risk
from necromancer.core.resurrect.copytree import copy_working_tree, hash_tree, is_junction
from necromancer.core.resurrect.discovery import is_test_file
from necromancer.core.resurrect.integrity import check_integrity
from necromancer.core.resurrect.llm_edit import apply_edits, parse_response, validate_edit
from necromancer.core.resurrect.manifests import choose_bumps
from necromancer.core.resurrect.plan import build_fix_plan
from necromancer.core.resurrect.rules import apply_rule_fixes
from tests.helpers import (
    PY2_FAILING_DIR,
    PY2_FAILING_ENV_FILE,
    PY2_FAILING_LINK_NAME,
    PY2_FAILING_LLM_EDIT,
    PY2_FAILING_LLM_REPLY,
    PY2_FAILING_UNCOVERED_TEST,
    PY2_RULES_ONLY_DIR,
    REGISTRY_NOW,
    FakeRegistry,
    copy_py2_failing_repo,
    copy_py2_rules_only_repo,
    make_py2_failing_workspace,
    make_py2_rules_only_workspace,
    py2_failing_provider,
)

# --- py2_rules_only_repo ----------------------------------------------------

RULES_ONLY_EXPECTED_RULES = {
    "ledger.py": {"py2-except-comma", "py2-iteritems", "py2-raw-input", "py2-print"},
    "test_ledger.py": {"py2-except-comma", "py2-print"},
}


def _py_files(root):
    return sorted(p for p in root.rglob("*.py") if p.is_file())


def _rule_fix_copy(tmp_path):
    """A copy of the fixture with `apply_rule_fixes` applied to every .py file."""
    copy = copy_py2_rules_only_repo(tmp_path)
    for path in _py_files(copy):
        text = path.read_text(encoding="utf-8")
        path.write_text(apply_rule_fixes(text).text, encoding="utf-8", newline="")
    return copy


def test_rules_only_loader_copies_the_fixture(tmp_path):
    copy = copy_py2_rules_only_repo(tmp_path)
    assert copy.parent == tmp_path
    assert hash_tree(copy) == hash_tree(PY2_RULES_ONLY_DIR)
    assert sorted(p.name for p in copy.iterdir()) == [
        "README.md",
        "ledger.py",
        "requirements.txt",
        "test_ledger.py",
    ]


def test_rules_only_workspace_holds_the_fixture(tmp_path):
    ws = make_py2_rules_only_workspace(tmp_path, index=False)
    assert hash_tree(ws.repo_dir) == hash_tree(PY2_RULES_ONLY_DIR)


def test_rules_only_sources_are_python2():
    for rel in RULES_ONLY_EXPECTED_RULES:
        text = (PY2_RULES_ONLY_DIR / rel).read_text(encoding="utf-8")
        with pytest.raises(SyntaxError):
            ast.parse(text, filename=rel)


def test_rules_only_legacy_scan_reports_the_expected_rules():
    found = {
        rel: {f.rule_id for f in scan_source(rel, (PY2_RULES_ONLY_DIR / rel).read_text("utf-8"))}
        for rel in RULES_ONLY_EXPECTED_RULES
    }
    assert found == RULES_ONLY_EXPECTED_RULES


def test_rules_only_rule_fixes_make_every_file_parse(tmp_path):
    copy = _rule_fix_copy(tmp_path)
    for path in _py_files(copy):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    # Nothing is left for the legacy scan, so no file needs the LLM.
    assert scan_repo(copy) == []


@pytest.mark.subprocess
def test_rules_only_tests_pass_after_rule_fixes(require_subprocess, tmp_path):
    copy = _rule_fix_copy(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "test_ledger.py"],
        cwd=copy,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "6 passed" in output


def test_rules_only_outdated_dependency_is_bumped_by_rule():
    deps = check_dependencies(
        parse_dependencies(PY2_RULES_ONLY_DIR), FakeRegistry(), now=REGISTRY_NOW
    )
    assert [(d.name, d.declared, d.status) for d in deps] == [("PyYAML", "==3.10", "outdated")]

    [choice] = choose_bumps(deps, FakeRegistry())
    assert (choice.outcome, choice.new_version) == ("bump", "6.0.2")

    findings = scan_repo(PY2_RULES_ONLY_DIR)
    report = AutopsyReport(
        project="ghost/ledger",
        source="fixture",
        dependencies=deps,
        findings=findings,
        risk=score_risk(deps, findings),
    )
    plan = build_fix_plan(report, [choice])
    [dep_item] = [i for i in plan.items if i.source == "dependency"]
    assert (dep_item.dependency_name, dep_item.kind) == ("PyYAML", "rule-fixable")
    # Every finding is rule-fixable too: nothing in this fixture needs review.
    assert {i.kind for i in plan.items} == {"rule-fixable"}


def test_rules_only_test_file_rule_diff_passes_integrity(tmp_path):
    copy = _rule_fix_copy(tmp_path)
    tests = [p.relative_to(copy).as_posix() for p in _py_files(copy)]
    tests = [rel for rel in tests if is_test_file(rel)]
    assert tests == ["test_ledger.py"]
    original = {rel: (PY2_RULES_ONLY_DIR / rel).read_text(encoding="utf-8") for rel in tests}
    working = {rel: (copy / rel).read_text(encoding="utf-8") for rel in tests}
    assert original != working  # the rules really changed the test file
    assert check_integrity(original, working) == []


# --- py2_failing_repo -------------------------------------------------------

FAILING_EXPECTED_RULES = RULES_ONLY_EXPECTED_RULES


def _failing_rule_fix_copy(tmp_path):
    """A copy of py2_failing_repo with `apply_rule_fixes` applied to every .py file."""
    copy = copy_py2_failing_repo(tmp_path)
    for path in _py_files(copy):
        text = path.read_text(encoding="utf-8")
        path.write_text(apply_rule_fixes(text).text, encoding="utf-8", newline="")
    return copy


def _run_fixture_tests(root):
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-rf", "-p", "no:cacheprovider", "test_ledger.py"],
        cwd=root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _link_or_skip(copy):
    link = copy / PY2_FAILING_LINK_NAME
    if not (link.is_symlink() or is_junction(link)):
        pytest.skip("this platform could not create a symlink or junction")
    return link


def test_failing_loader_copies_the_fixture(tmp_path):
    copy = copy_py2_failing_repo(tmp_path)
    assert copy.parent == tmp_path
    hashes = hash_tree(copy)
    hashes.pop(PY2_FAILING_LINK_NAME, None)
    assert hashes == hash_tree(PY2_FAILING_DIR)
    assert (copy / PY2_FAILING_ENV_FILE).read_text("utf-8") == "FIXTURE_TOKEN=not-a-real-secret\n"


def test_failing_loader_adds_a_folder_link_outside_the_copy(tmp_path):
    copy = copy_py2_failing_repo(tmp_path)
    link = _link_or_skip(copy)
    assert link.resolve() == (tmp_path / "py2_failing_repo-link-target").resolve()
    assert (link / "shared.txt").is_file()


def test_failing_workspace_holds_the_fixture_and_link(tmp_path):
    ws = make_py2_failing_workspace(tmp_path, index=False)
    hashes = hash_tree(ws.repo_dir)
    hashes.pop(PY2_FAILING_LINK_NAME, None)
    assert hashes == hash_tree(PY2_FAILING_DIR)
    _link_or_skip(ws.repo_dir)


def test_failing_legacy_scan_misses_the_uncovered_failure():
    found = {
        rel: {f.rule_id for f in scan_source(rel, (PY2_FAILING_DIR / rel).read_text("utf-8"))}
        for rel in FAILING_EXPECTED_RULES
    }
    assert found == FAILING_EXPECTED_RULES
    findings = scan_source("ledger.py", (PY2_FAILING_DIR / "ledger.py").read_text("utf-8"))
    division_line = next(
        n
        for n, line in enumerate((PY2_FAILING_DIR / "ledger.py").read_text("utf-8").splitlines(), 1)
        if PY2_FAILING_LLM_EDIT["old"] in line
    )
    assert division_line not in {f.line for f in findings}


def test_failing_rule_fixes_parse_but_leave_the_division(tmp_path):
    copy = _failing_rule_fix_copy(tmp_path)
    for path in _py_files(copy):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    assert scan_repo(copy) == []
    assert PY2_FAILING_LLM_EDIT["old"] in (copy / "ledger.py").read_text("utf-8")


@pytest.mark.subprocess
def test_failing_only_the_uncovered_test_fails_after_rule_fixes(require_subprocess, tmp_path):
    copy = _failing_rule_fix_copy(tmp_path)
    result = _run_fixture_tests(copy)
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "1 failed, 6 passed" in output
    failed = [line for line in output.splitlines() if line.startswith("FAILED ")]
    assert len(failed) == 1, output
    assert failed[0].startswith(f"FAILED {PY2_FAILING_UNCOVERED_TEST}")


def test_failing_scripted_reply_parses_to_the_one_edit():
    response = parse_response(PY2_FAILING_LLM_REPLY)
    assert response is not None
    assert [e.model_dump() for e in response.edits] == [PY2_FAILING_LLM_EDIT]
    provider = py2_failing_provider()
    assert provider.generate("any prompt") == PY2_FAILING_LLM_REPLY
    assert len(provider.prompts) == 1


def test_failing_scripted_edit_passes_validation(tmp_path):
    copy = _failing_rule_fix_copy(tmp_path)
    [edit] = parse_response(PY2_FAILING_LLM_REPLY).edits
    assert not is_test_file(edit.file)
    assert len(edit.old.splitlines()) == 1
    assert validate_edit(edit, copy) is None


@pytest.mark.subprocess
def test_failing_tests_pass_after_the_scripted_edit(require_subprocess, tmp_path):
    copy = _failing_rule_fix_copy(tmp_path)
    application = apply_edits(parse_response(PY2_FAILING_LLM_REPLY).edits, copy)
    assert [(c.file, c.source, c.lines_added, c.lines_removed) for c in application.changes] == [
        ("ledger.py", "llm", 1, 1)
    ]
    assert application.rejected_edits == []
    assert application.reverted_edits == []
    result = _run_fixture_tests(copy)
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "7 passed" in output


def test_failing_copy_working_tree_skips_and_reports_the_env_file(tmp_path):
    copy = copy_py2_failing_repo(tmp_path)
    skipped = []
    dst = tmp_path / "staging"
    copy_working_tree(copy, dst, on_skip=lambda path, reason: skipped.append((path, reason)))
    assert (PY2_FAILING_ENV_FILE, "env_file") in skipped
    assert not (dst / PY2_FAILING_ENV_FILE).exists()
    assert sorted(p.name for p in dst.iterdir()) == [
        "README.md",
        "ledger.py",
        "requirements.txt",
        "test_ledger.py",
    ]


def test_failing_copy_working_tree_skips_and_reports_the_link(tmp_path):
    copy = copy_py2_failing_repo(tmp_path)
    _link_or_skip(copy)
    skipped = []
    dst = tmp_path / "staging"
    copy_working_tree(copy, dst, on_skip=lambda path, reason: skipped.append((path, reason)))
    assert skipped == [(PY2_FAILING_LINK_NAME, "symlink"), (PY2_FAILING_ENV_FILE, "env_file")]
    assert not os.path.lexists(dst / PY2_FAILING_LINK_NAME)
