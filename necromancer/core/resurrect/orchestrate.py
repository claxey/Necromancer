"""`resurrect()`: the whole run, from the stored autopsy to `RESURRECTION.md`.

Order of a run (design, "Orchestration"):

1. Check the workspace and that `resurrected/` may be written (before any write).
2. Hash `repo/`. The hash is checked again before the swap, and in a `finally`
   on every other exit, so a write into `repo/` is always caught.
3. Load (or re-run) the autopsy, choose the dependency bumps, build the plan.
4. Empty plan: run the baseline first. If it passes, the project is healthy:
   write the short report and return without creating `resurrected/`.
5. Otherwise copy `repo/` into `resurrected.tmp/`, run the fix loop, re-run the
   rule-based autopsy on the copy, build and render the report, check the
   `repo/` hash, swap the copy into `resurrected/`, and publish the report.

On any error or Ctrl-C the staging copy and the unpublished report are removed
and a previous `resurrected/` stays as it was. The loop removes its own scratch
copy and sandbox venvs; sandbox children are stopped by `run_sandboxed`.
"""

import os
import platform
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from necromancer.core.autopsy.models import AutopsyReport
from necromancer.core.autopsy.registry import FetchJson, default_fetch_json
from necromancer.core.config import Settings, load_settings
from necromancer.core.errors import LLMUnavailableError, StagingWriteError, WorkspaceNotIndexedError
from necromancer.core.llm.base import LLMProvider, UnavailableProvider
from necromancer.core.resurrect.after import run_after_autopsy
from necromancer.core.resurrect.copytree import (
    SkipReason,
    check_resurrected_target,
    copy_working_tree,
    discard_staging,
    hash_tree,
    remove_tree,
    resurrected_path,
    staging_path,
    swap_into_place,
    verify_tree_unchanged,
)
from necromancer.core.resurrect.discovery import is_test_file
from necromancer.core.resurrect.llm_edit import secret_values
from necromancer.core.resurrect.loop import (
    REAUTOPSY_END,
    REAUTOPSY_START,
    AttemptRecord,
    BaselineResult,
    LoopResult,
    baseline_path,
    run_baseline,
    run_loop,
)
from necromancer.core.resurrect.manifests import choose_bumps
from necromancer.core.resurrect.plan import FixPlan, build_fix_plan
from necromancer.core.resurrect.render import render_resurrection_md
from necromancer.core.resurrect.report_model import (
    ResultKind,
    ResurrectionReport,
    RiskDelta,
    report_stop_reason,
)
from necromancer.core.resurrect.runner import InstallFn, RunTestsFn, run_install, run_tests
from necromancer.core.resurrect.sandbox.classify import is_environmental_failure, split_failures
from necromancer.core.workspace import META_FILENAME, Workspace

if TYPE_CHECKING:
    from necromancer.core.llm import Embedder

__all__ = ["RESURRECTION_FILENAME", "ResurrectResult", "resurrect"]

RESURRECTION_FILENAME = "RESURRECTION.md"
# The report is written here first and renamed into place only after the swap,
# so a failed run leaves the previous RESURRECTION.md as it was.
_PENDING_SUFFIX = ".tmp"

ERROR_EXCERPT_CHARS = 500

Progress = Callable[[str], None]


def _no_progress(_: str) -> None:
    pass


class ResurrectResult(BaseModel):
    """What a finished run produced."""

    report: ResurrectionReport
    report_path: Path  # RESURRECTION.md in the workspace
    working_copy: Path | None  # None for a healthy project (nothing was created)
    warnings: list[str] = []


def _check_workspace(ws: Workspace) -> None:
    if not ws.exists():
        raise WorkspaceNotIndexedError(
            f"{ws.path} is not a Necromancer workspace (no {META_FILENAME}). "
            "Run `necromancer exhume <url>` first."
        )
    if not ws.repo_dir.is_dir():
        raise WorkspaceNotIndexedError(
            f"{ws.path} has no repo/ folder. "
            "Run `necromancer exhume <url> --force` to download it again."
        )


def _llm_usable(use_llm: bool, max_llm_calls: int) -> bool:
    return use_llm and max_llm_calls > 0


def _build_provider(settings: Settings) -> LLMProvider:
    # Lazy, like the autopsy: only a run that may use the LLM builds a provider.
    from necromancer.core.llm import get_provider

    try:
        return get_provider(settings)
    except LLMUnavailableError as exc:
        return UnavailableProvider(str(exc))


def _excerpt(text: str, limit: int = ERROR_EXCERPT_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= limit else "..." + text[len(text) - limit :]


def _result_kind(loop: LoopResult) -> ResultKind:
    if loop.stop_reason == "tests_passed":
        return "tests pass"
    if loop.stop_reason == "max_attempts":
        return "tests fail"
    return "stopped early"  # stopped before the attempt limit without passing


def _failure_record(records: Sequence[AttemptRecord]) -> AttemptRecord | None:
    for record in reversed(records):
        if record.test_result != "not-run":
            return record
    return records[-1] if records else None


def _not_fixed(after: AutopsyReport, loop: LoopResult) -> list[str]:
    """Requirement 13.8: findings and dependencies still open, and failing tests."""
    lines = [
        f"{finding.path}:{finding.line}: {finding.rule_id}: {finding.message}"
        for finding in after.findings
    ]
    lines += [
        f"dependency {dep.name} ({dep.manifest}) is still {dep.status}"
        + (f": {dep.reason}" if dep.reason else "")
        for dep in after.dependencies
        if dep.status in ("dead", "outdated")
    ]
    lines += [f"integrity check: {violation}" for violation in loop.integrity_violations]
    failure = _failure_record(loop.records)
    if loop.final.outcome != "passed":
        excerpt = _excerpt(failure.test_output) if failure is not None else ""
        lines.append(
            f"tests still {loop.final.outcome}" + (f"; last output: {excerpt}" if excerpt else "")
        )
    return lines


def _environmental_skips(loop: LoopResult) -> list[str]:
    """Requirement 15.2: environmental failures are listed under Skipped."""
    failure = _failure_record(loop.records)
    if failure is None or failure.test_result != "failed":
        return []
    lines = []
    for block in split_failures(failure.test_output):
        if is_environmental_failure(block):
            first = block.strip().splitlines()[0] if block.strip() else "(no output)"
            lines.append(f"environmental failure (needs network or a credential): {first}")
    if not lines and is_environmental_failure(failure.test_output):
        lines.append("environmental failure (needs network or a credential): see the attempts")
    return lines


class _Skips:
    """Collects the copy's skipped paths (`on_skip`), once each."""

    def __init__(self) -> None:
        self.env_files: dict[str, None] = {}
        self.links: dict[str, None] = {}

    def __call__(self, path: str, reason: SkipReason) -> None:
        (self.env_files if reason == "env_file" else self.links)[path] = None

    def skipped_lines(self) -> list[str]:
        return [f"not copied (symbolic link): {path}" for path in self.links]


def _write_pending(path: Path, text: str) -> None:
    try:
        path.write_text(text, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise StagingWriteError(f"Could not write the report {path}: {exc}") from exc


def _publish(pending: Path, final: Path) -> None:
    try:
        os.replace(pending, final)
    except OSError as exc:
        raise StagingWriteError(f"Could not write the report {final}: {exc}") from exc


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _healthy_report(
    before: AutopsyReport,
    baseline: BaselineResult,
    *,
    plan: FixPlan,
    working_dir: Path,
    skips: _Skips,
    warnings: list[str],
    generated_at: datetime,
) -> ResurrectionReport:
    return ResurrectionReport(
        project=before.project,
        source=before.source,
        generated_at=generated_at,
        interpreter_version=baseline.interpreter_version or platform.python_version(),
        provider_name="none",
        result="no fixes needed",
        stop_reason=None,
        risk=RiskDelta.from_reports(before, before),
        fix_plan=plan,
        changes=[],
        baseline=baseline.summary,
        final=baseline.summary,
        attempts=[],
        test_file_changes=[],
        smoke_test_generated=baseline.smoke_test_generated,
        not_fixed=[],
        skipped=skips.skipped_lines(),
        skipped_env_files=list(skips.env_files),
        warnings=warnings,
        llm_calls=0,
        working_copy=working_dir,
        healthy_short_form=True,
    )


def resurrect(
    workspace: Path,
    *,
    settings: Settings | None = None,
    provider: LLMProvider | None = None,
    use_llm: bool = True,
    max_attempts: int | None = None,
    max_llm_calls: int | None = None,
    force: bool = False,
    on_progress: Progress = _no_progress,
    install: InstallFn = run_install,
    run_tests_fn: RunTestsFn = run_tests,
    fetch_json: FetchJson | None = None,
    now: datetime | None = None,
    embedder: "Embedder | None" = None,
    run_autopsy: Callable[..., Any] | None = None,
) -> ResurrectResult:
    """Fix a copy of the workspace's `repo/`, run its tests, and write `RESURRECTION.md`.

    `provider` defaults to the configured one (`llm.get_provider`), built only
    when LLM use is possible; with `use_llm=False` or a call cap of 0 no provider
    is built or called. `install`, `run_tests_fn`, `fetch_json`, `embedder`, and
    `run_autopsy` can be replaced for tests.

    Raises `WorkspaceNotIndexedError` for a missing workspace or `repo/`,
    `ResurrectExistsError` when `resurrected/` exists without `force` (before
    any write), the autopsy's own error when it can't run,
    `SandboxCreationError`, `StagingWriteError`, and `ResurrectInternalError`
    when `repo/` changed during the run.
    """
    ws = Workspace(Path(workspace))
    _check_workspace(ws)
    final_dir = resurrected_path(ws.path)
    check_resurrected_target(final_dir, force=force)

    settings = settings or load_settings()
    attempts = settings.resurrect_max_attempts if max_attempts is None else max_attempts
    llm_cap = settings.resurrect_max_llm_calls if max_llm_calls is None else max_llm_calls
    llm_on = _llm_usable(use_llm, llm_cap)
    secrets = secret_values(settings)
    lookup = fetch_json or default_fetch_json
    generated_at = now or datetime.now(UTC)

    repo = ws.repo_dir
    staging = staging_path(ws.path)
    report_path = ws.path / RESURRECTION_FILENAME
    pending = report_path.with_name(report_path.name + _PENDING_SUFFIX)

    repo_hash = hash_tree(repo)
    repo_checked = False
    owned: LLMProvider | None = None
    try:
        if llm_on and provider is None:
            provider = owned = _build_provider(settings)
        # Without the LLM, an autopsy re-run writes its summary as unavailable
        # instead of building a provider.
        autopsy_provider = provider if llm_on else UnavailableProvider(
            "LLM use is turned off for this resurrect run"
        )
        from necromancer.core.resurrect import load_autopsy  # the package defines it

        loaded = load_autopsy(
            ws, provider=autopsy_provider, embedder=embedder, fetch_json=fetch_json,
            settings=settings, now=now, on_progress=on_progress, run_autopsy=run_autopsy,
        )
        before = loaded.report
        warnings = list(loaded.warnings)
        on_progress("Choosing dependency version bumps")
        bumps = choose_bumps(before.dependencies, lookup)
        plan = build_fix_plan(before, bumps)
        on_progress(f"Fix plan: {len(plan.items)} item(s)")

        skips = _Skips()
        baseline: BaselineResult | None = None
        if not plan.items:
            baseline = run_baseline(
                repo, baseline_path(ws.path), settings=settings, install=install,
                run_tests_fn=run_tests_fn, on_progress=on_progress, on_skip=skips,
            )
            on_progress(f"Baseline: finished, tests {baseline.summary.outcome}")
            if baseline.summary.outcome == "passed":
                on_progress("The fix plan is empty and the tests pass: already healthy")
                report = _healthy_report(
                    before, baseline, plan=plan, working_dir=baseline_path(ws.path),
                    skips=skips, warnings=warnings, generated_at=generated_at,
                )
                repo_checked = True
                verify_tree_unchanged(repo, repo_hash)
                _write_pending(pending, render_resurrection_md(report, secrets=secrets))
                _publish(pending, report_path)
                return ResurrectResult(
                    report=report, report_path=report_path, working_copy=None,
                    warnings=warnings,
                )

        on_progress(f"Copying {repo} to the working copy")
        try:
            remove_tree(staging)  # left over from an interrupted run
            copy_working_tree(repo, staging, on_skip=skips)
        except OSError as exc:
            raise StagingWriteError(
                f"Could not write the working copy at {staging}: {exc}. Free disk space, "
                "or close programs that have files open in the workspace, then run "
                "resurrect again."
            ) from exc

        loop = run_loop(
            staging, plan, repo_dir=repo, baseline_dir=baseline_path(ws.path),
            provider=provider if llm_on else None, settings=settings, bumps=bumps,
            use_llm=use_llm, max_attempts=attempts, max_llm_calls=llm_cap,
            on_progress=on_progress, on_skip=skips, install=install,
            run_tests_fn=run_tests_fn, secrets=secrets, baseline=baseline,
        )

        on_progress(REAUTOPSY_START)
        after = run_after_autopsy(staging, before, fetch_json=lookup, now=generated_at)
        on_progress(REAUTOPSY_END)

        all_changes = [change for record in loop.records for change in record.changes]
        report = ResurrectionReport(
            project=before.project,
            source=before.source,
            generated_at=generated_at,
            interpreter_version=loop.baseline.interpreter_version or platform.python_version(),
            provider_name=settings.provider if llm_on else "none",
            result=_result_kind(loop),
            stop_reason=report_stop_reason(loop.stop_reason),
            risk=after.risk,
            fix_plan=plan,
            changes=[change for change in all_changes if not is_test_file(change.file)],
            baseline=loop.baseline.summary,
            final=loop.final,
            attempts=loop.records,
            test_file_changes=loop.test_file_changes,
            smoke_test_generated=loop.smoke_test_generated,
            not_fixed=_not_fixed(after.report, loop),
            skipped=[*loop.skipped, *skips.skipped_lines(), *_environmental_skips(loop)],
            skipped_env_files=list(skips.env_files),
            warnings=[*warnings, *loop.warnings],
            llm_calls=loop.llm_calls,
            working_copy=final_dir,
        )
        _write_pending(pending, render_resurrection_md(report, secrets=secrets))

        repo_checked = True
        verify_tree_unchanged(repo, repo_hash)
        on_progress(f"Moving the working copy to {final_dir}")
        leftover = swap_into_place(staging, final_dir, force=force)
        _publish(pending, report_path)
        result_warnings = list(report.warnings)
        if leftover is not None:
            result_warnings.append(
                f"The previous copy was replaced but could not be deleted; remove {leftover} "
                "by hand."
            )
        return ResurrectResult(
            report=report, report_path=report_path, working_copy=final_dir,
            warnings=result_warnings,
        )
    except BaseException:
        # Errors and Ctrl-C alike: the previous resurrected/ and RESURRECTION.md stay.
        discard_staging(staging)
        _remove_quietly(pending)
        raise
    finally:
        if owned is not None:
            owned.close()
        if not repo_checked:
            verify_tree_unchanged(repo, repo_hash)
