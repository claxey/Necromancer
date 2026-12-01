"""The fix loop: attempt records and the baseline step.

The baseline (Requirement 10.1) runs the install step and the test step on a
scratch copy of the original tree with no fixes applied. The scratch copy is
`<workspace>/resurrected.baseline.tmp/`, made with `copy_working_tree` (so the
same `.env*`, link, and folder exclusions apply), and it is deleted in a
`finally` together with the sandbox venv the install step created, however the
baseline ends: pass, failure, error, or Ctrl-C. When the original tree has no
usable tests, the generated smoke test is written into the scratch copy first
(Requirement 9.7), so the baseline and the final run use the same smoke test.

The baseline never calls the LLM, and it only reads `repo/`.

Attempt 1 (Requirement 10.2) runs on the staging copy: the rule-based fixes on
every `.py` file (test files included, Requirement 4.11), the dependency bumps
in their manifests, the integrity check, the smoke test when it applies, the
install step, and the test step. It never calls the LLM. The venv it creates
is kept for later attempts; the caller removes it with `RuleAttemptResult.close`.

Later attempts (Requirement 10.3) each make one LLM request with
`run_llm_attempt`: build the prompt from the latest failure, call the provider,
validate and apply the edits, run the integrity check, run the install step
again only when a manifest changed, and run the test step. The state carried
between attempts (records, LLM calls used, rejections for the next prompt, the
venv) lives in `LoopState`. `run_llm_attempt` does not check the stop conditions.

`run_loop` composes the three: the baseline, attempt 1, then LLM attempts until
a stop condition holds (Requirement 10.4), checked before each next attempt in
this order: tests passed, `max_attempts` reached, LLM disabled / unavailable /
capped, the last two LLM attempts applied no edit, only environmental failures
remain. The re-autopsy runs later, in orchestration (`resurrect/__init__.py`),
which emits `REAUTOPSY_START` and `REAUTOPSY_END` through the same callback.

The install and test functions are injectable (`InstallFn`, `RunTestsFn`) so
tests can replace the real sandbox with fakes.
"""

import os
import time
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel

from necromancer.core.config import Settings
from necromancer.core.errors import SandboxCreationError, StagingWriteError
from necromancer.core.index.files import decode_text
from necromancer.core.llm.base import LLMProvider, UnavailableProvider
from necromancer.core.resurrect.copytree import (
    SKIP_DIRS,
    OnSkip,
    copy_working_tree,
    discard_staging,
    is_env_file,
    is_junction,
    remove_tree,
)
from necromancer.core.resurrect.discovery import has_usable_tests, is_test_file
from necromancer.core.resurrect.integrity import check_integrity, is_pytest_config_file
from necromancer.core.resurrect.llm_edit import (
    AppliedChange,
    Edit,
    EditApplication,
    RejectedEdit,
    _encoding_of,
    _redact,
    _write,
    apply_edits,
    build_edit_prompt,
    parse_response,
    provider_reported_tokens,
    resolve_edit_path,
    secret_values,
)
from necromancer.core.resurrect.manifests import (
    BumpChoice,
    bump_pyproject_dependency,
    bump_requirements_txt,
    bump_setup_py_install_requires,
)
from necromancer.core.resurrect.plan import FixPlan
from necromancer.core.resurrect.rules import _count_changed_lines, apply_rule_fixes
from necromancer.core.resurrect.runner import (
    InstallFn,
    InstallResult,
    InstallStatus,
    RunTestsFn,
    TestOutcome,
    run_install,
    run_tests,
)
from necromancer.core.resurrect.sandbox.classify import is_environmental_failure, split_failures
from necromancer.core.resurrect.sandbox.venv import remove_venv
from necromancer.core.resurrect.smoke import SMOKE_TEST_FILENAME, generate_smoke_test

__all__ = [
    "BASELINE_DIR_NAME",
    "BUMP_RULE_ID",
    "INTEGRITY_REASON",
    "INVALID_RESPONSE_REASON",
    "AppliedChange",
    "AttemptKind",
    "AttemptRecord",
    "BaselineResult",
    "REAUTOPSY_END",
    "REAUTOPSY_START",
    "LoopResult",
    "LoopState",
    "Progress",
    "RuleAttemptResult",
    "StopReason",
    "TestResultSummary",
    "apply_bumps",
    "apply_rules_to_tree",
    "changes_to_test_files",
    "baseline_path",
    "failure_for_prompt",
    "is_manifest_file",
    "run_baseline",
    "run_llm_attempt",
    "run_loop",
    "run_rule_attempt",
    "stop_reason",
    "unresolved_items",
    "smoke_test_for",
    "snapshot_tests",
]

Progress = Callable[[str], None]

BASELINE_DIR_NAME = "resurrected.baseline.tmp"

AttemptKind = Literal["rule-based", "llm"]


def _no_progress(_: str) -> None:
    pass


def _ignore_skip(path: str, reason: str) -> None:
    pass


class AttemptRecord(BaseModel):
    """One attempt of the fix loop (Requirement 10.6). The baseline is not an attempt."""

    number: int  # 1-based
    kind: AttemptKind
    changes: list[AppliedChange]
    rejected_edits: list[RejectedEdit]
    install_result: Literal["skipped", "passed", "failed", "timeout", "output-limit"]
    test_result: TestOutcome
    passed_count: int | None = None
    failed_count: int | None = None
    errored_count: int | None = None
    duration_seconds: float
    estimated_input_tokens: int | None = None
    provider_reported_tokens: int | None = None
    test_output: str  # truncated to sandbox_max_output_bytes
    truncated: bool = False  # the test output was cut at the output limit
    reverted_files: list[str] = []
    integrity_violation: str | None = None
    # LLM attempts: the prompt was cut to fit `resurrect_max_context_tokens` (Requirement 6.3).
    prompt_truncated: bool = False


class TestResultSummary(BaseModel):
    """The outcome and counts of one test run, as shown in the report."""

    __test__: ClassVar[bool] = False  # not a pytest test class

    outcome: TestOutcome
    passed: int | None
    failed: int | None
    errored: int | None
    smoke_test_only: bool


class BaselineResult(BaseModel):
    """What the baseline run did. `summary` becomes `ResurrectionReport.baseline`."""

    summary: TestResultSummary
    install_result: InstallStatus
    interpreter_version: str
    smoke_test_generated: bool
    output: str  # the test output, or the install output when the install failed
    truncated: bool
    duration_seconds: float


def baseline_path(workspace: Path) -> Path:
    """`<workspace>/resurrected.baseline.tmp`, the baseline's scratch copy."""
    return Path(workspace) / BASELINE_DIR_NAME


def smoke_test_for(repo_dir: Path) -> str | None:
    """The smoke test text when `repo_dir` has no usable tests (Requirement 9), else None."""
    if has_usable_tests(repo_dir):
        return None
    return generate_smoke_test(repo_dir)


def _remove_venv_quietly(install: InstallResult | None) -> None:
    if install is None:
        return
    try:
        remove_venv(install.venv)
    except OSError:
        pass


def _check_separate(repo_dir: Path, scratch_dir: Path) -> None:
    """Refuse a scratch folder that overlaps `repo_dir`, before anything is deleted."""
    repo = repo_dir.resolve()
    scratch = scratch_dir.resolve()
    if scratch == repo or scratch.is_relative_to(repo) or repo.is_relative_to(scratch):
        raise ValueError(f"Baseline scratch folder {scratch_dir} overlaps {repo_dir}")


def run_baseline(
    repo_dir: Path,
    scratch_dir: Path,
    *,
    settings: Settings,
    install: InstallFn = run_install,
    run_tests_fn: RunTestsFn = run_tests,
    on_progress: Progress = _no_progress,
    on_skip: OnSkip = _ignore_skip,
) -> BaselineResult:
    """Run the install and test steps on an unfixed scratch copy of `repo_dir`.

    `scratch_dir` (normally `baseline_path(workspace)`) is replaced if a
    previous run left it behind, and is always deleted before this returns or
    raises, as is the venv the install step created. When the install step
    does not pass, the test step is skipped and the outcome is
    `install-failed`. `SandboxCreationError` from the install step propagates.
    A failure to write the scratch copy raises `StagingWriteError`.
    """
    repo_dir = Path(repo_dir)
    scratch_dir = Path(scratch_dir)
    _check_separate(repo_dir, scratch_dir)
    start = time.monotonic()
    on_progress("Baseline: running the original tests in a scratch copy")
    installed: InstallResult | None = None
    try:
        smoke_text = smoke_test_for(repo_dir)
        try:
            remove_tree(scratch_dir)  # left over from an interrupted run
            copy_working_tree(repo_dir, scratch_dir, on_skip=on_skip)
            if smoke_text is not None:
                (scratch_dir / SMOKE_TEST_FILENAME).write_text(
                    smoke_text, encoding="utf-8", newline="\n"
                )
        except OSError as exc:
            raise StagingWriteError(
                f"Could not make the baseline scratch copy at {scratch_dir}: {exc}. "
                "Free disk space, or close programs that have files open in the "
                "workspace (OneDrive sync can lock files for a moment), then run resurrect again."
            ) from exc

        on_progress("Baseline: install step")
        installed = install(scratch_dir, settings, outside_of=[repo_dir, scratch_dir.parent])
        on_progress(f"Baseline: install step {installed.status}")

        if not installed.ok:
            summary = TestResultSummary(
                outcome="install-failed",
                passed=None,
                failed=None,
                errored=None,
                smoke_test_only=smoke_text is not None,
            )
            output, truncated = installed.output, installed.truncated
        else:
            on_progress("Baseline: test step")
            tested = run_tests_fn(scratch_dir, installed.venv, settings)
            on_progress(f"Baseline: test step {tested.outcome}")
            summary = TestResultSummary(
                outcome=tested.outcome,
                passed=tested.passed_count,
                failed=tested.failed_count,
                errored=tested.errored_count,
                smoke_test_only=smoke_text is not None,
            )
            output, truncated = tested.output, tested.truncated

        return BaselineResult(
            summary=summary,
            install_result=installed.status,
            interpreter_version=installed.interpreter_version,
            smoke_test_generated=smoke_text is not None,
            output=output,
            truncated=truncated,
            duration_seconds=time.monotonic() - start,
        )
    finally:
        # Best effort: a cleanup error must not hide the real one, and the next
        # run removes a leftover scratch copy before copying.
        _remove_venv_quietly(installed)
        discard_staging(scratch_dir)


# --- Attempt 1: the rule-based attempt ----------------------------------------

# The rule id recorded for a dependency version bump (`source="rule:dependency-bump"`).
BUMP_RULE_ID = "dependency-bump"

_BumpFn = Callable[[str, str, str], str]


def _bump_function(manifest: str) -> _BumpFn | None:
    """The `manifests.py` editor for a manifest path, or None for other kinds."""
    name = manifest.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name == "setup.py":
        return bump_setup_py_install_requires
    if name == "pyproject.toml":
        return bump_pyproject_dependency
    if fnmatchcase(name, "requirements*.txt"):
        return bump_requirements_txt
    return None


def is_manifest_file(path: str) -> bool:
    """True for `requirements*.txt`, `pyproject.toml`, and `setup.py`, by file name.

    A change to one of these means the install step must run again (Requirement 10.3).
    """
    return _bump_function(path) is not None


def changes_to_test_files(changes: Iterable[AppliedChange]) -> list[AppliedChange]:
    """The changes to test files, which the report lists separately (Requirement 11.9)."""
    return [change for change in changes if is_test_file(change.file)]



def _is_link(path: Path) -> bool:
    return path.is_symlink() or is_junction(path)


def _tree_files(root: Path) -> Iterator[tuple[Path, str]]:
    """(path, relative posix path) for each regular file under `root`, sorted.

    Skips the `SKIP_DIRS` folders, links, junctions, and `.env*` files.
    """
    for dirpath, dirnames, filenames in os.walk(root):
        base = Path(dirpath)
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_DIRS and not _is_link(base / d)
        )
        for name in sorted(filenames):
            path = base / name
            if is_env_file(name) or _is_link(path) or not path.is_file():
                continue
            yield path, path.relative_to(root).as_posix()


def _read_source(path: Path) -> tuple[bytes, str, str] | None:
    """(raw bytes, codec, text) for a text file, or None if unreadable or binary."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if decode_text(data) is None:
        return None
    encoding = _encoding_of(data)
    return data, encoding, data.decode(encoding)


def snapshot_tests(root: Path) -> dict[str, str]:
    """{relative path: text} of every test file and pytest config file under `root`.

    This is the `original` (or `working`) side of `check_integrity`.
    """
    snapshot: dict[str, str] = {}
    for path, relative in _tree_files(Path(root)):
        if not (is_test_file(relative) or is_pytest_config_file(relative)):
            continue
        source = _read_source(path)
        if source is not None:
            snapshot[relative] = source[2]
    return snapshot


def _rewrite(path: Path, text: str, encoding: str, before: dict[Path, bytes], data: bytes) -> bool:
    """Write `text` back in `encoding`, remembering the first pre-attempt bytes."""
    try:
        encoded = text.encode(encoding)
    except UnicodeEncodeError:
        return False
    before.setdefault(path.resolve(), data)  # one key per file, however it was reached
    _write(path, encoded)
    return True


def apply_rules_to_tree(staging: Path, before: dict[Path, bytes]) -> list[AppliedChange]:
    """Run `apply_rule_fixes` on every `.py` file in `staging`, test files included.

    Each file is decoded and re-encoded with its own codec (UTF-8, UTF-8 with a
    BOM, or Latin-1); the fixes keep each line's ending. One `AppliedChange` is
    recorded per file and rule id, with the rule's changed-line count as both
    lines added and lines removed. `before` receives each changed file's bytes
    from before the attempt, for a revert. Raises `StagingWriteError` if a file
    cannot be written.
    """
    staging = Path(staging)
    changes: list[AppliedChange] = []
    for path, relative in _tree_files(staging):
        if path.suffix.lower() != ".py":
            continue
        source = _read_source(path)
        if source is None:
            continue
        data, encoding, text = source
        result = apply_rule_fixes(text)
        if not result.rule_ids or not _rewrite(path, result.text, encoding, before, data):
            continue
        changes += [
            AppliedChange(
                file=relative,
                source=f"rule:{rule_id}",
                lines_added=result.lines_changed[rule_id],
                lines_removed=result.lines_changed[rule_id],
            )
            for rule_id in result.rule_ids
        ]
    return changes


def apply_bumps(
    staging: Path, bumps: Sequence[BumpChoice], before: dict[Path, bytes]
) -> list[AppliedChange]:
    """Apply each PyPI `bump` choice to its manifest in `staging` (Requirement 4.7).

    Choices that are not `bump`, have no new version, are not PyPI, or name a
    manifest kind with no editor (such as `package.json`) are skipped, as is a
    manifest path that resolves outside the staging copy or through a link. A
    bump that leaves the text unchanged records nothing. Each applied bump is
    one `AppliedChange` with `source="rule:dependency-bump"`.
    """
    staging = Path(staging)
    changes: list[AppliedChange] = []
    for choice in bumps:
        bump = _bump_function(choice.manifest)
        if (
            bump is None
            or choice.outcome != "bump"
            or not choice.new_version
            or choice.ecosystem != "pypi"
        ):
            continue
        path, problem = resolve_edit_path(staging, choice.manifest)
        if problem is not None or path is None or not path.is_file():
            continue
        source = _read_source(path)
        if source is None:
            continue
        data, encoding, text = source
        updated = bump(text, choice.name, choice.new_version)
        if updated == text or not _rewrite(path, updated, encoding, before, data):
            continue
        lines = _count_changed_lines(text, updated)
        changes.append(
            AppliedChange(
                file=path.relative_to(staging.resolve()).as_posix(),
                source=f"rule:{BUMP_RULE_ID}",
                lines_added=lines,
                lines_removed=lines,
            )
        )
    return changes


def _revert(staging: Path, before: dict[Path, bytes]) -> list[str]:
    """Restore every file in `before` (keys are resolved paths); return their names."""
    root = Path(staging).resolve()
    for path, data in before.items():
        _write(path, data)
    return sorted(path.relative_to(root).as_posix() for path in before)


@dataclass
class RuleAttemptResult:
    """Attempt 1 and what later attempts need from it.

    `record.changes` holds every change, test files included; `test_file_changes`
    is the subset the report lists in its own section (Requirement 11.9). The
    smoke test is not a change and is reported through `smoke_test_generated`.
    `original_tests` is the integrity snapshot taken before any fix, for the
    checks after later attempts. `installed` holds the sandbox venv, which later
    attempts reuse; call `close` to remove it when the loop ends.
    """

    record: AttemptRecord
    summary: TestResultSummary
    test_file_changes: list[AppliedChange]
    smoke_test_generated: bool
    original_tests: dict[str, str]
    installed: InstallResult | None = None
    integrity_violations: list[str] = field(default_factory=list)

    def close(self) -> None:
        """Remove the sandbox venv, if any. Safe to call more than once."""
        _remove_venv_quietly(self.installed)
        self.installed = None


def run_rule_attempt(
    staging: Path,
    *,
    bumps: Sequence[BumpChoice],
    smoke_text: str | None,
    settings: Settings,
    install: InstallFn = run_install,
    run_tests_fn: RunTestsFn = run_tests,
    on_progress: Progress = _no_progress,
    outside_of: Iterable[Path] = (),
) -> RuleAttemptResult:
    """Run attempt 1 on the staging copy (Requirements 4.5, 4.10, 4.11, 9.1, 10.2).

    Runs whatever the fix plan holds, including when it is empty (Requirement
    15.11). Steps, in order:

    1. Snapshot the test files and pytest config for the integrity check.
    2. Apply the rule-based fixes to every `.py` file and the `bump` choices to
       their manifests.
    3. Run `check_integrity`. The rules preserve test names, assertions, and
       markers, so a violation is a bug in a rule: every changed file is
       reverted, the violation is recorded, and the install and test steps are
       skipped (`not-run`).
    4. Write `smoke_text` (from `smoke_test_for(repo_dir)`, the same text as the
       baseline's) as `test_necromancer_smoke.py`, when given.
    5. Run the install step; when it does not pass, skip the test step and record
       `install-failed`. Otherwise run the test step.

    No LLM is used. `SandboxCreationError` and `StagingWriteError` propagate; on
    any exception the venv this attempt created is removed first.
    """
    staging = Path(staging)
    start = time.monotonic()
    on_progress("Attempt 1: applying rule-based fixes")
    original_tests = snapshot_tests(staging)
    before: dict[Path, bytes] = {}
    changes = apply_rules_to_tree(staging, before)
    changes += apply_bumps(staging, bumps, before)

    violations = check_integrity(original_tests, snapshot_tests(staging)) if before else []
    reverted: list[str] = []
    if violations:
        reverted = _revert(staging, before)
        changes = []

    smoke_generated = False
    if smoke_text is not None:
        try:
            (staging / SMOKE_TEST_FILENAME).write_text(smoke_text, encoding="utf-8", newline="\n")
        except OSError as exc:
            raise StagingWriteError(
                f"Could not write the smoke test into {staging}: {exc}"
            ) from exc
        smoke_generated = True

    installed: InstallResult | None = None
    install_result: Literal["skipped", "passed", "failed", "timeout", "output-limit"] = "skipped"
    outcome: TestOutcome = "not-run"
    counts: tuple[int | None, int | None, int | None] = (None, None, None)
    output, truncated = "", False
    try:
        if violations:
            output = "Integrity check failed after the rule-based fixes:\n" + "\n".join(violations)
        else:
            on_progress("Attempt 1: install step")
            installed = install(staging, settings, outside_of=list(outside_of))
            install_result = installed.status
            on_progress(f"Attempt 1: install step {installed.status}")
            if not installed.ok:
                outcome = "install-failed"
                output, truncated = installed.output, installed.truncated
            else:
                on_progress("Attempt 1: test step")
                tested = run_tests_fn(staging, installed.venv, settings)
                on_progress(f"Attempt 1: test step {tested.outcome}")
                outcome = tested.outcome
                counts = (tested.passed_count, tested.failed_count, tested.errored_count)
                output, truncated = tested.output, tested.truncated
    except BaseException:
        _remove_venv_quietly(installed)
        raise

    record = AttemptRecord(
        number=1,
        kind="rule-based",
        changes=changes,
        rejected_edits=[],
        install_result=install_result,
        test_result=outcome,
        passed_count=counts[0],
        failed_count=counts[1],
        errored_count=counts[2],
        duration_seconds=time.monotonic() - start,
        test_output=output,
        truncated=truncated,
        reverted_files=reverted,
        integrity_violation="; ".join(violations) or None,
    )
    summary = TestResultSummary(
        outcome=outcome,
        passed=counts[0],
        failed=counts[1],
        errored=counts[2],
        smoke_test_only=smoke_generated,
    )
    return RuleAttemptResult(
        record=record,
        summary=summary,
        test_file_changes=changes_to_test_files(changes),
        smoke_test_generated=smoke_generated,
        original_tests=original_tests,
        installed=installed,
        integrity_violations=violations,
    )


# --- Later attempts: LLM edits ------------------------------------------------

# `RejectedEdit.reason` codes the loop records itself (messages in `REJECTION_MESSAGES`).
INVALID_RESPONSE_REASON = "invalid_response"
INTEGRITY_REASON = "integrity_violation"
# The `RejectedEdit.file` recorded for an invalid response, which names no file.
RESPONSE_PLACEHOLDER = "(response)"

# How much of a timed-out or capped run's output the LLM is shown (Requirement 10.8).
FAILURE_TAIL_CHARS = 4000


@dataclass
class LoopState:
    """What the fix loop carries from one attempt to the next.

    `records` only grows (Requirement 10.10). `llm_calls` counts `generate`
    calls, one per LLM attempt whatever the provider retries inside it
    (Requirement 6.2). `previous` is the last response's rejected and reverted
    edits, listed in the next prompt (Requirement 15.6). `llm_error` is set when
    a `generate` call raised (for example `LLMUnavailableError` once the retries
    are used up); the loop should make no further LLM requests (Requirement 6.6).
    `installed` is the sandbox venv in use; the state owns it, so call `close`.
    """

    original_tests: dict[str, str]
    records: list[AttemptRecord] = field(default_factory=list)
    installed: InstallResult | None = None
    previous: EditApplication | None = None
    unresolved: list[str] = field(default_factory=list)
    llm_calls: int = 0
    llm_error: str | None = None

    @classmethod
    def after_rule_attempt(
        cls, rule: RuleAttemptResult, *, unresolved: Iterable[str] = ()
    ) -> "LoopState":
        """The state after attempt 1. Takes over the attempt's venv from `rule`.

        `unresolved` holds one line per fix item still open, for the prompt.
        """
        state = cls(
            original_tests=rule.original_tests,
            records=[rule.record],
            installed=rule.installed,
            unresolved=list(unresolved),
        )
        rule.installed = None  # the state removes it now
        return state

    @property
    def next_number(self) -> int:
        return len(self.records) + 1

    @property
    def llm_available(self) -> bool:
        return self.llm_error is None

    def failure_record(self) -> AttemptRecord | None:
        """The latest attempt whose install or test step ran, else the latest attempt.

        Attempts that applied nothing, or were reverted, leave the tree as that
        attempt found it, so its failure is still the one to fix.
        """
        for record in reversed(self.records):
            if record.test_result != "not-run":
                return record
        return self.records[-1] if self.records else None

    def close(self) -> None:
        """Remove the sandbox venv, if any. Safe to call more than once."""
        _remove_venv_quietly(self.installed)
        self.installed = None


def _tail(text: str, chars: int = FAILURE_TAIL_CHARS) -> str:
    return text if len(text) <= chars else text[-chars:]


def failure_for_prompt(record: AttemptRecord | None, settings: Settings) -> str:
    """The failure text the LLM is asked to fix, from an attempt record.

    A timeout or output-limit run is described as such, with only the last part
    of its output (Requirement 10.8). A failed install is passed on as the pip
    output (Requirement 15.5). When some failing tests are environmental and
    others are not, only the others are sent, with a note that the rest need
    the network or a credential (Requirement 15.2). Output whose failures are
    all environmental is returned whole; the loop stops before asking about it.
    """
    if record is None:
        return "(no test output yet)"
    output = record.test_output
    if record.test_result == "timeout":
        return (
            f"The test run did not finish within {settings.sandbox_test_timeout:g} seconds "
            "and was stopped. The last part of its output:\n" + _tail(output)
        )
    if record.test_result == "output-limit":
        return (
            f"The test run printed more than {settings.sandbox_max_output_bytes} bytes "
            "and was stopped. The last part of its output:\n" + _tail(output)
        )
    if record.test_result == "install-failed":
        return (
            "The install step (pip install of pytest and the project's dependencies) "
            "failed, so the tests did not run. The pip output:\n" + _tail(output)
        )
    if record.test_result == "failed":
        blocks = split_failures(output)
        code = [block for block in blocks if not is_environmental_failure(block)]
        if code and len(code) < len(blocks):
            left_out = len(blocks) - len(code)
            return "\n\n".join(code) + (
                f"\n\n({left_out} other failing test(s) need network access or a credential "
                "that the test environment does not provide. They are not code defects and "
                "are left out.)"
            )
    return output


@dataclass
class _Draft:
    """The fields of an LLM attempt's record, filled in as the attempt goes."""

    changes: list[AppliedChange] = field(default_factory=list)
    rejected: list[RejectedEdit] = field(default_factory=list)
    install_result: Literal["skipped", "passed", "failed", "timeout", "output-limit"] = "skipped"
    test_result: TestOutcome = "not-run"
    counts: tuple[int | None, int | None, int | None] = (None, None, None)
    estimated_input_tokens: int | None = None
    provider_reported_tokens: int | None = None
    prompt_truncated: bool = False
    output: str = ""
    truncated: bool = False
    reverted_files: list[str] = field(default_factory=list)
    integrity_violation: str | None = None

    def record(self, number: int, duration: float) -> AttemptRecord:
        return AttemptRecord(
            number=number,
            kind="llm",
            changes=self.changes,
            rejected_edits=self.rejected,
            install_result=self.install_result,
            test_result=self.test_result,
            passed_count=self.counts[0],
            failed_count=self.counts[1],
            errored_count=self.counts[2],
            duration_seconds=duration,
            estimated_input_tokens=self.estimated_input_tokens,
            provider_reported_tokens=self.provider_reported_tokens,
            test_output=self.output,
            truncated=self.truncated,
            reverted_files=self.reverted_files,
            integrity_violation=self.integrity_violation,
            prompt_truncated=self.prompt_truncated,
        )


def _edit_targets(staging: Path, edits: Iterable[Edit]) -> dict[Path, bytes]:
    """{resolved path: bytes} of every existing file the edits name, before any is applied."""
    before: dict[Path, bytes] = {}
    for edit in edits:
        path, problem = resolve_edit_path(staging, edit.file)
        if problem is not None or path is None or path in before or not path.is_file():
            continue
        try:
            before[path] = path.read_bytes()
        except OSError:
            continue  # unreadable: apply_edits rejects it and writes nothing
    return before


def _touched(before: dict[Path, bytes]) -> dict[Path, bytes]:
    """The entries of `before` whose file no longer has those bytes."""
    changed: dict[Path, bytes] = {}
    for path, data in before.items():
        try:
            if path.read_bytes() == data:
                continue
        except OSError:
            pass
        changed[path] = data
    return changed


def _applied_edits(edits: Sequence[Edit], application: EditApplication) -> list[RejectedEdit]:
    """The edits `apply_edits` kept, as `RejectedEdit` entries for an integrity revert."""
    left = Counter(
        (r.file, r.old_excerpt) for r in application.rejected_edits + application.reverted_edits
    )
    kept: list[RejectedEdit] = []
    for edit in edits:
        key = (edit.file, edit.old[:200])
        if left[key]:
            left[key] -= 1
            continue
        kept.append(RejectedEdit(file=key[0], reason=INTEGRITY_REASON, old_excerpt=key[1]))
    return kept


def run_llm_attempt(
    staging: Path,
    provider: LLMProvider,
    state: LoopState,
    *,
    settings: Settings,
    install: InstallFn = run_install,
    run_tests_fn: RunTestsFn = run_tests,
    on_progress: Progress = _no_progress,
    outside_of: Iterable[Path] = (),
    secrets: Sequence[str] | None = None,
) -> AttemptRecord:
    """Run one LLM attempt (Requirement 10.3) and append its record to `state.records`.

    The caller checks the stop conditions first (call cap, `state.llm_available`,
    attempt limit). Steps, in order:

    1. Build the prompt from `failure_for_prompt(state.failure_record())`, the
       excerpts of the files it names, `state.unresolved`, and `state.previous`,
       with `secrets` (default `secret_values(settings)`) redacted.
    2. Call `provider.generate` once; `state.llm_calls` goes up by one whatever
       happens. If it raises, the error is recorded, `state.llm_error` is set,
       and the attempt ends.
    3. Parse the reply. An invalid reply is recorded as `invalid_response` and
       noted in the next prompt. Otherwise `apply_edits` validates and applies
       the edits; rejected and syntax-reverted edits are recorded and fed into
       the next prompt. When no edit is left applied, the attempt ends without
       a test step (Requirement 5.10).
    4. Run `check_integrity` against the snapshot taken before attempt 1. It runs
       before the test step, as in the design's state machine: on a violation,
       every file this attempt changed is restored to its exact bytes from
       before the attempt, the violation is recorded, each applied edit is
       recorded as `integrity_violation`, and the test step is skipped
       (`not-run`), so the attempt counts as failed (Requirement 11.8).
    5. Run the install step again when a manifest changed, or when there is no
       venv from a passing install to reuse; when it does not pass, the test
       step is skipped (`install-failed`).
    6. Run the test step.

    Every attempt produces one record (Requirement 10.10). An unexpected error
    reverts this attempt's edits and is recorded with `not-run`.
    `StagingWriteError`, `SandboxCreationError`, and interrupts are recorded and
    then re-raised.
    """
    staging = Path(staging)
    number = state.next_number
    start = time.monotonic()
    secrets = secret_values(settings) if secrets is None else list(secrets)
    draft = _Draft()
    before: dict[Path, bytes] = {}

    def finish() -> AttemptRecord:
        record = draft.record(number, time.monotonic() - start)
        state.records.append(record)
        return record

    def error_text(exc: BaseException) -> str:
        detail = _redact(str(exc), secrets).strip()
        return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__

    on_progress(f"Attempt {number}: asking the LLM for edits")
    try:
        prompt = build_edit_prompt(
            failure_for_prompt(state.failure_record(), settings),
            staging,
            max_context_tokens=settings.resurrect_max_context_tokens,
            unresolved=state.unresolved,
            previous=state.previous,
            secrets=secrets,
        )
        draft.estimated_input_tokens = prompt.estimated_input_tokens
        draft.prompt_truncated = prompt.truncated

        state.llm_calls += 1
        try:
            raw = provider.generate(prompt.prompt, system=prompt.system)
        except Exception as exc:  # unavailable, rate-limited after retries, or a bug
            state.llm_error = error_text(exc)
            draft.output = f"The LLM request failed: {state.llm_error}"
            on_progress(f"Attempt {number}: the LLM request failed")
            return finish()
        draft.provider_reported_tokens = provider_reported_tokens(provider)

        response = parse_response(raw)
        if response is None:
            draft.rejected = [
                RejectedEdit(file=RESPONSE_PLACEHOLDER, reason=INVALID_RESPONSE_REASON,
                             old_excerpt="")
            ]
            state.previous = EditApplication(rejected_edits=draft.rejected)
            draft.output = "Invalid response: the reply was not JSON in the required shape."
            on_progress(f"Attempt {number}: invalid response, nothing applied")
            return finish()

        before = _edit_targets(staging, response.edits)
        application = apply_edits(response.edits, staging)
        state.previous = application
        draft.changes = application.changes
        draft.rejected = application.rejected_edits + application.reverted_edits
        draft.reverted_files = list(application.reverted_files)
        if not application.changes:
            draft.output = (
                "No applicable edit: "
                + (f"all {len(response.edits)} edit(s) were rejected or reverted."
                   if response.edits else "the reply contained no edits.")
            )
            on_progress(f"Attempt {number}: no applicable edit")
            return finish()

        violations = check_integrity(state.original_tests, snapshot_tests(staging))
        if violations:
            reverted = _revert(staging, _touched(before))
            integrity = _applied_edits(response.edits, application)
            draft.changes = []
            draft.rejected = draft.rejected + integrity
            draft.reverted_files = sorted(set(draft.reverted_files) | set(reverted))
            draft.integrity_violation = "; ".join(violations)
            draft.output = (
                "Integrity check failed after the LLM edits, so they were reverted:\n"
                + "\n".join(violations)
            )
            state.previous = EditApplication(
                rejected_edits=application.rejected_edits + integrity,
                reverted_edits=application.reverted_edits,
            )
            on_progress(f"Attempt {number}: integrity check failed, edits reverted")
            return finish()

        manifest_changed = any(is_manifest_file(change.file) for change in draft.changes)
        if manifest_changed or state.installed is None or not state.installed.ok:
            on_progress(f"Attempt {number}: install step")
            _remove_venv_quietly(state.installed)
            state.installed = None
            state.installed = install(staging, settings, outside_of=list(outside_of))
            draft.install_result = state.installed.status
            on_progress(f"Attempt {number}: install step {state.installed.status}")
            if not state.installed.ok:
                draft.test_result = "install-failed"
                draft.output, draft.truncated = state.installed.output, state.installed.truncated
                return finish()

        on_progress(f"Attempt {number}: test step")
        tested = run_tests_fn(staging, state.installed.venv, settings)
        on_progress(f"Attempt {number}: test step {tested.outcome}")
        draft.test_result = tested.outcome
        draft.counts = (tested.passed_count, tested.failed_count, tested.errored_count)
        draft.output, draft.truncated = tested.output, tested.truncated
        return finish()
    except (StagingWriteError, SandboxCreationError) as exc:
        draft.test_result = "not-run"
        draft.output = f"Attempt ended with an error: {error_text(exc)}"
        finish()
        raise
    except Exception as exc:  # recorded, not re-raised (Requirement 10.10)
        touched = _touched(before)
        draft.reverted_files = sorted(set(draft.reverted_files) | set(_revert(staging, touched)))
        draft.changes = []
        draft.test_result = "not-run"
        draft.counts = (None, None, None)
        draft.output = f"Attempt ended with an error, its edits were reverted: {error_text(exc)}"
        return finish()
    except BaseException:
        draft.test_result = "not-run"
        draft.output = "Attempt interrupted."
        finish()
        raise


# --- The outer loop -----------------------------------------------------------

# Stable stop-reason codes (Requirement 10.4), as in the design's `StopReason`.
StopReason = Literal[
    "tests_passed", "max_attempts", "llm_unavailable_or_capped",
    "no_edits_applied_twice", "environmental_only",
]

# Progress messages for the re-autopsy (Requirement 10.9). The re-autopsy runs
# in orchestration, after `run_loop` returns; it emits these, not `run_loop`.
REAUTOPSY_START = "Re-autopsy: scanning the working copy"
REAUTOPSY_END = "Re-autopsy: done"


class LoopResult(BaseModel):
    """Everything the report needs from the fix loop.

    `records` holds every attempt, in order, never dropped (Requirement 10.10).
    `final` is the test result of the latest attempt whose install or test step
    ran (`LoopState.failure_record`): attempts that applied nothing or were
    reverted leave the tree as it was. `warnings` and `skipped` explain LLM work
    that did not happen (Requirements 6.5 to 6.7, 13.9).
    """

    baseline: BaselineResult
    records: list[AttemptRecord]
    stop_reason: StopReason
    final: TestResultSummary
    test_file_changes: list[AppliedChange]
    smoke_test_generated: bool
    llm_calls: int
    warnings: list[str] = []
    skipped: list[str] = []
    integrity_violations: list[str] = []


def unresolved_items(plan: FixPlan) -> list[str]:
    """One line per fix item attempt 1 cannot fix (`needs-review`), for the prompt."""
    lines: list[str] = []
    for item in plan.items:
        if item.kind != "needs-review":
            continue
        where = item.path or item.manifest
        if where and item.line is not None:
            where = f"{where}:{item.line}"
        lines.append(f"{where}: {item.description} (needs-review)" if where
                     else f"{item.description} (needs-review)")
    return lines


def _llm_block(
    provider: LLMProvider | None, state: LoopState, *, use_llm: bool, max_llm_calls: int
) -> str | None:
    """Why no further LLM call can be made, or None when one can."""
    if not use_llm:
        return "LLM edits are turned off (--no-llm)"
    if max_llm_calls <= 0:
        return "the LLM call cap is 0"
    if provider is None:
        return "no LLM provider is configured"
    if isinstance(provider, UnavailableProvider):
        return f"the LLM provider is unavailable: {provider.reason}"
    if not state.llm_available:
        return f"the LLM became unavailable: {state.llm_error}"
    if state.llm_calls >= max_llm_calls:
        return f"the LLM call cap ({max_llm_calls}) was reached"
    return None


def _no_edits_twice(records: Sequence[AttemptRecord]) -> bool:
    llm = [record for record in records if record.kind == "llm"]
    return len(llm) >= 2 and not llm[-1].changes and not llm[-2].changes


def _environmental_only(record: AttemptRecord | None) -> bool:
    return (
        record is not None
        and record.test_result == "failed"
        and is_environmental_failure(record.test_output)
    )


def stop_reason(
    state: LoopState,
    *,
    provider: LLMProvider | None,
    use_llm: bool,
    max_attempts: int,
    max_llm_calls: int,
) -> StopReason | None:
    """The first stop condition that holds before the next attempt, or None.

    Order (Requirement 10.4): the latest attempt passed; `max_attempts` attempts
    were made (attempt 1 counts); no LLM call can be made; the last two LLM
    attempts applied no edit; only environmental failures remain.
    """
    latest = state.records[-1] if state.records else None
    if latest is not None and latest.test_result == "passed":
        return "tests_passed"
    if len(state.records) >= max_attempts:
        return "max_attempts"
    if _llm_block(provider, state, use_llm=use_llm, max_llm_calls=max_llm_calls):
        return "llm_unavailable_or_capped"
    if _no_edits_twice(state.records):
        return "no_edits_applied_twice"
    if _environmental_only(state.failure_record()):
        return "environmental_only"
    return None


def _summary(record: AttemptRecord | None, smoke_test_only: bool) -> TestResultSummary:
    if record is None:
        return TestResultSummary(outcome="not-run", passed=None, failed=None, errored=None,
                                 smoke_test_only=smoke_test_only)
    return TestResultSummary(
        outcome=record.test_result,
        passed=record.passed_count,
        failed=record.failed_count,
        errored=record.errored_count,
        smoke_test_only=smoke_test_only,
    )


def _skipped_work(state: LoopState, reason: str) -> list[str]:
    """The work the LLM would have done, for the report's Skipped section."""
    lines = [f"LLM fix skipped ({reason}): {item}" for item in state.unresolved]
    failure = state.failure_record()
    if failure is not None and failure.test_result != "passed":
        lines.append(f"LLM fix skipped ({reason}): tests still {failure.test_result}")
    return lines


def run_loop(
    staging: Path,
    plan: FixPlan,
    *,
    repo_dir: Path,
    baseline_dir: Path,
    provider: LLMProvider | None,
    settings: Settings,
    bumps: Sequence[BumpChoice] = (),
    use_llm: bool = True,
    max_attempts: int | None = None,
    max_llm_calls: int | None = None,
    on_progress: Progress = _no_progress,
    on_skip: OnSkip = _ignore_skip,
    install: InstallFn = run_install,
    run_tests_fn: RunTestsFn = run_tests,
    secrets: Sequence[str] | None = None,
    baseline: BaselineResult | None = None,
) -> LoopResult:
    """Run the baseline, attempt 1, and LLM attempts until a stop condition holds.

    `staging` is the working copy (already copied from `repo_dir`); `baseline_dir`
    is the baseline's scratch folder (normally `baseline_path(workspace)`).
    Pass `baseline` when the caller already ran `run_baseline` (the orchestration
    does, to check for a healthy project first); it is then not run again.
    `max_attempts` and `max_llm_calls` default to the settings; attempt 1 always
    runs, so a limit of 1 runs only the rule-based attempt. `use_llm=False`
    (`--no-llm`), a cap of 0, no provider, an `UnavailableProvider`, or a provider
    error during the run stop the loop before any further `generate` call, with
    a warning and the skipped work recorded. Only environmental failures are
    never sent to the LLM. The attempt-1 venv is removed before this returns or
    raises, Ctrl-C included. `StagingWriteError`, `SandboxCreationError`, and
    interrupts propagate.
    """
    staging = Path(staging)
    repo_dir = Path(repo_dir)
    attempts = settings.resurrect_max_attempts if max_attempts is None else max_attempts
    llm_cap = settings.resurrect_max_llm_calls if max_llm_calls is None else max_llm_calls
    outside_of = [repo_dir]

    if baseline is None:
        baseline = run_baseline(
            repo_dir, baseline_dir, settings=settings, install=install,
            run_tests_fn=run_tests_fn, on_progress=on_progress, on_skip=on_skip,
        )
        on_progress(f"Baseline: finished, tests {baseline.summary.outcome}")

    rule: RuleAttemptResult | None = None
    state: LoopState | None = None
    try:
        rule = run_rule_attempt(
            staging, bumps=bumps, smoke_text=smoke_test_for(repo_dir), settings=settings,
            install=install, run_tests_fn=run_tests_fn, on_progress=on_progress,
            outside_of=outside_of,
        )
        on_progress(f"Attempt 1: finished, tests {rule.record.test_result}")
        state = LoopState.after_rule_attempt(rule, unresolved=unresolved_items(plan))

        warnings: list[str] = []
        skipped: list[str] = []
        while True:
            reason = stop_reason(
                state, provider=provider, use_llm=use_llm,
                max_attempts=attempts, max_llm_calls=llm_cap,
            )
            if reason is not None:
                break
            assert provider is not None  # _llm_block returned None
            record = run_llm_attempt(
                staging, provider, state, settings=settings, install=install,
                run_tests_fn=run_tests_fn, on_progress=on_progress,
                outside_of=outside_of, secrets=secrets,
            )
            on_progress(f"Attempt {record.number}: finished, tests {record.test_result}")

        if reason == "llm_unavailable_or_capped":
            block = _llm_block(provider, state, use_llm=use_llm, max_llm_calls=llm_cap)
            assert block is not None
            warnings.append(f"Stopped before attempt {state.next_number}: {block}.")
            skipped = _skipped_work(state, block)

        records = list(state.records)
        return LoopResult(
            baseline=baseline,
            records=records,
            stop_reason=reason,
            final=_summary(state.failure_record(), rule.smoke_test_generated),
            test_file_changes=changes_to_test_files(
                change for record in records for change in record.changes
            ),
            smoke_test_generated=rule.smoke_test_generated,
            llm_calls=state.llm_calls,
            warnings=warnings,
            skipped=skipped,
            integrity_violations=list(rule.integrity_violations),
        )
    finally:
        if state is not None:
            state.close()
        if rule is not None:
            rule.close()
