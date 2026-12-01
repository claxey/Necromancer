"""Render a `ResurrectionReport` as `RESURRECTION.md`. Pure function: same report, same text.

Follows the spec-1 conventions in `autopsy.render`: `cell()` for every untrusted value
(file paths, reasons, LLM text, messages), so a `|` or a line break cannot break a table
and a `#` cannot start a heading; test output goes in a fenced block whose fence is
longer than any backtick run inside it.

The report never needs a secret, but the strings it shows come from test output and
LLM replies, which can echo one. Pass `secrets` (from `llm_edit.secret_values(settings)`)
and every occurrence is replaced with `[redacted]` before and after rendering
(Requirement 13.11).
"""

import re
from collections.abc import Sequence
from datetime import UTC
from typing import Any

from necromancer.core.autopsy.render import EMPTY, LEVEL_ICON, cell, escape_summary
from necromancer.core.resurrect.report_model import (
    AppliedChange,
    AttemptRecord,
    ResurrectionReport,
    RiskDelta,
    TestResultSummary,
)
from necromancer.core.resurrect.smoke import SMOKE_TEST_FILENAME

__all__ = [
    "AFTER_MAY_BE_AFFECTED",
    "REDACTED",
    "SECURITY_LIMITS",
    "SMOKE_TEST_NOTE",
    "STOP_REASON_TEXT",
    "WORSE_RATING",
    "render_resurrection_md",
]

REDACTED = "[redacted]"  # same marker as `llm_edit.REDACTED`

# Requirement 12.6 and 12.5. The CLI's printed summary uses the same sentences.
WORSE_RATING = "The after rating is worse than the before rating."
AFTER_MAY_BE_AFFECTED = (
    "A registry lookup failed during the re-autopsy, so the after rating may be affected."
)

# Requirement 9.9.
SMOKE_TEST_NOTE = (
    "Smoke test only: these results show whether the project's modules import and its "
    "entry points start. They are not evidence that the project's own behavior is correct."
)

# Requirement 10.4, in words.
STOP_REASON_TEXT = {
    None: "the tests passed",
    "tests_passed": "the tests passed",
    "max_attempts": "the attempt limit was reached",
    "llm_unavailable_or_capped": (
        "no further fix was possible: LLM use was disabled, unavailable, or capped"
    ),
    "no_edits_applied_twice": "the last two LLM attempts applied no edit",
    "environmental_only": "the remaining failures are environmental, not code problems",
}

# Requirement 8.9, repeated in the Security Notice (Requirement 13.10).
SECURITY_LIMITS = (
    "The sandbox is best-effort and is not a full sandbox.",
    "The test step cannot be blocked from the network by the environment alone: the proxy "
    "settings affect only code that honors them, and code that opens sockets directly can "
    "still connect.",
    "The install step has network access and runs third-party build code (for example "
    "`setup.py`), so it can reach any host.",
    "The project's code can read and write any file your user account can access, "
    "including a `.env` file in another folder.",
    "If you run repositories you do not trust, use a container or a virtual machine.",
)

OUTPUT_EXCERPT_CHARS = 1500  # the last part of each attempt's test output
_BACKTICKS = re.compile(r"`+")


# ---------- small helpers ----------


def _redact_text(text: str, secrets: Sequence[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return text


def _redact_data(value: Any, secrets: Sequence[str]) -> Any:
    if isinstance(value, str):
        return _redact_text(value, secrets)
    if isinstance(value, dict):
        return {key: _redact_data(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_data(item, secrets) for item in value]
    return value


def _code(value: object) -> str:
    """An inline code span on one line; backticks inside are dropped."""
    text = cell(value).replace("\\|", "|")
    return f"`{text.replace('`', '')}`"


def _fenced(text: str) -> list[str]:
    """A fenced block that `text` cannot close."""
    longest = max((len(run) for run in _BACKTICKS.findall(text)), default=0)
    fence = "`" * max(3, longest + 1)
    return [fence + "text", text.rstrip("\n"), fence]


def _excerpt(text: str, limit: int = OUTPUT_EXCERPT_CHARS) -> str:
    text = text.strip("\n")
    if len(text) <= limit:
        return text
    return "[... earlier output omitted ...]\n" + text[len(text) - limit :]


def _num(value: int | None) -> str:
    return "-" if value is None else str(value)


def _signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def _inline(value: object) -> str:
    """`cell()` for text that starts a list item: a leading `#` or `---` is escaped too,
    since a list item can hold a heading or a rule."""
    return escape_summary(cell(value))


def _bullets(items: Sequence[str]) -> list[str]:
    return [f"- {_inline(item)}" for item in items] if items else [EMPTY]


# ---------- sections ----------


def _header(report: ResurrectionReport) -> list[str]:
    generated = report.generated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return [
        f"# 🧟 Resurrection Report: {cell(report.project)}",
        "",
        f"- **Source:** {cell(report.source)}",
        f"- **Generated:** {generated}",
        f"- **Interpreter:** {cell(report.interpreter_version)}",
        f"- **LLM provider:** {cell(report.provider_name or 'none')}",
        f"- **LLM calls:** {report.llm_calls}",
    ]


def _result(report: ResurrectionReport) -> list[str]:
    if report.result == "no fixes needed":
        line = f"**{report.result}**: the fix plan was empty and the baseline tests passed."
    elif report.stop_reason is not None:
        reason = STOP_REASON_TEXT.get(report.stop_reason, cell(report.stop_reason))
        line = f"**{report.result}**: {reason}. (stop reason: `{report.stop_reason}`)"
    elif report.result == "tests pass":
        line = f"**{report.result}**: {STOP_REASON_TEXT[None]}."
    else:
        line = f"**{report.result}**"
    out = ["## Result", "", line]
    if report.risk.worse:
        out += ["", f"**{WORSE_RATING}**"]
    if report.warnings:
        out += ["", "Warnings:", "", *_bullets(report.warnings)]
    return out


def _risk(delta: RiskDelta) -> list[str]:
    before, after = delta.before, delta.after
    out = [
        "## Risk Before and After",
        "",
        "| | Before | After |",
        "|---|---|---|",
        f"| Rating | {LEVEL_ICON[before.level]} {before.level} "
        f"| {LEVEL_ICON[after.level]} {after.level} |",
        f"| Score | {before.score} | {after.score} |",
        "",
        f"- **Finding count change:** {_signed(delta.finding_count_delta)}",
    ]
    statuses = ", ".join(
        f"{status} {_signed(change)}" for status, change in delta.dependency_status_delta.items()
    )
    out.append(f"- **Dependency status change:** {statuses or 'none'}")
    if delta.worse:
        out += ["", f"**{WORSE_RATING}**"]
    if delta.after_may_be_affected:
        out += ["", f"_{AFTER_MAY_BE_AFFECTED}_"]
    return out


def _fix_plan(report: ResurrectionReport) -> list[str]:
    out = ["## Fix Plan", ""]
    if not report.fix_plan.items:
        return [*out, EMPTY]
    out += ["| # | Tier | Kind | Item | Location |", "|---|---|---|---|---|"]
    for number, item in enumerate(report.fix_plan.items, start=1):
        where = item.path or item.manifest
        if where and item.line is not None:
            where = f"{where}:{item.line}"
        what = item.description
        name = item.rule_id or item.dependency_name
        if name:
            what = f"{what} ({name})"
        out.append(
            f"| {number} | {item.tier} | {item.kind} | {cell(what)} | {cell(where)} |"
        )
    return out


def _totals(changes: Sequence[AppliedChange]) -> tuple[int, int, int]:
    files = len({change.file for change in changes})
    return (
        files,
        sum(change.lines_added for change in changes),
        sum(change.lines_removed for change in changes),
    )


def _diffstat(changes: Sequence[AppliedChange]) -> str:
    files, added, removed = _totals(changes)
    noun = "file" if files == 1 else "files"
    return f"{files} {noun}, +{added} / -{removed} lines"


def _change_table(title: str, changes: Sequence[AppliedChange]) -> list[str]:
    out = [f"### {title}", ""]
    if not changes:
        return [*out, EMPTY]
    out += ["| File | Source | Lines added | Lines removed |", "|---|---|---|---|"]
    for change in changes:
        out.append(
            f"| {cell(change.file)} | {cell(change.source)} "
            f"| +{change.lines_added} | -{change.lines_removed} |"
        )
    return [*out, "", f"Subtotal: {_diffstat(changes)}."]


def _changes(report: ResurrectionReport) -> list[str]:
    rule, llm = report.rule_changes, report.llm_changes
    other = [c for c in report.changes if c not in rule and c not in llm]
    out = ["## Changes", ""]
    out += [
        f"**Total:** {_diffstat(report.changes)} "
        f"(rule-based: {_diffstat(rule)}; LLM: {_diffstat(llm)}).",
        "",
        *_change_table("Rule-based changes", rule),
        "",
        *_change_table("LLM changes", llm),
    ]
    if other:
        out += ["", *_change_table("Other changes", other)]
    out += ["", "Edits to test files are listed under Test File Changes."]
    return out


def _results_column(summary: TestResultSummary) -> str:
    return "smoke test only" if summary.smoke_test_only else "project tests"


def _test_results(report: ResurrectionReport) -> list[str]:
    base, final = report.baseline, report.final
    out = [
        "## Test Results",
        "",
        "| | Baseline (before) | Final (after) |",
        "|---|---|---|",
        f"| Outcome | {base.outcome} | {final.outcome} |",
        f"| Passed | {_num(base.passed)} | {_num(final.passed)} |",
        f"| Failed | {_num(base.failed)} | {_num(final.failed)} |",
        f"| Errored | {_num(base.errored)} | {_num(final.errored)} |",
        f"| Tests run | {_results_column(base)} | {_results_column(final)} |",
    ]
    if base.smoke_test_only or final.smoke_test_only:
        out += ["", f"_{SMOKE_TEST_NOTE}_"]
    return out


def _tokens(attempt: AttemptRecord) -> str:
    if attempt.estimated_input_tokens is None and attempt.provider_reported_tokens is None:
        return "-"
    estimated = _num(attempt.estimated_input_tokens)
    reported = (
        "not reported"
        if attempt.provider_reported_tokens is None
        else str(attempt.provider_reported_tokens)
    )
    return f"estimated input {estimated}, provider reported {reported}"


def _attempt(attempt: AttemptRecord) -> list[str]:
    if attempt.changes:
        tried = "; ".join(
            f"{cell(c.file)} ({cell(c.source)}, +{c.lines_added} / -{c.lines_removed})"
            for c in attempt.changes
        )
    elif attempt.kind == "rule-based":
        tried = "no rule-based change applied"
    else:
        tried = "no LLM edit applied"
    out = [
        f"### Attempt {attempt.number}: {attempt.kind}",
        "",
        f"- **Tried:** {tried}",
        f"- **Install:** {attempt.install_result}",
        f"- **Tests:** {attempt.test_result} (passed {_num(attempt.passed_count)}, "
        f"failed {_num(attempt.failed_count)}, errored {_num(attempt.errored_count)})",
        f"- **Duration:** {attempt.duration_seconds:.1f}s",
        f"- **Tokens:** {_tokens(attempt)}",
    ]
    if attempt.prompt_truncated:
        out.append("- **Prompt:** truncated to the context budget")
    if attempt.rejected_edits:
        out.append("- **Rejected edits:**")
        out += [
            f"  - {_inline(edit.file)}: {cell(edit.reason)}" for edit in attempt.rejected_edits
        ]
    if attempt.reverted_files:
        out.append(f"- **Reverted:** {', '.join(cell(f) for f in attempt.reverted_files)}")
    if attempt.integrity_violation:
        out.append(f"- **Integrity violation:** {cell(attempt.integrity_violation)}")
    if attempt.test_output.strip():
        label = "Test output (last part)"
        if attempt.truncated:
            label = "Test output (last part; the run hit the output limit)"
        out += ["", f"{label}:", "", *_fenced(_excerpt(attempt.test_output))]
    return out


def _attempts(report: ResurrectionReport) -> list[str]:
    out = ["## Attempts", ""]
    if not report.attempts:
        return [*out, EMPTY]
    for index, attempt in enumerate(report.attempts):
        if index:
            out.append("")
        out += _attempt(attempt)
    return out


def _test_file_changes(report: ResurrectionReport) -> list[str]:
    out = ["## Test File Changes", ""]
    if not report.test_file_changes and not report.smoke_test_generated:
        return [*out, EMPTY]
    out += ["| File | Change | Source | Lines added | Lines removed |", "|---|---|---|---|---|"]
    if report.smoke_test_generated:
        out.append(
            f"| {cell(SMOKE_TEST_FILENAME)} | added | generated (smoke test only) | - | - |"
        )
    for change in report.test_file_changes:
        out.append(
            f"| {cell(change.file)} | edited | {cell(change.source)} "
            f"| +{change.lines_added} | -{change.lines_removed} |"
        )
    if report.smoke_test_generated:
        out += ["", f"_{SMOKE_TEST_NOTE}_"]
    return out


def _skipped(report: ResurrectionReport) -> list[str]:
    items = list(report.skipped)
    for attempt in report.attempts:
        items += [
            f"attempt {attempt.number}: rejected edit to {edit.file}: {edit.reason}"
            for edit in attempt.rejected_edits
        ]
    items += [f"not copied to the working copy: {name}" for name in report.skipped_env_files]
    return ["## Skipped", "", *_bullets(items)]


def _security(report: ResurrectionReport) -> list[str]:
    return [
        "## Security Notice",
        "",
        "This run executed third-party code (the project's install step and its tests) "
        "under a best-effort sandbox. It is not a full sandbox. Its limits:",
        "",
        *[f"- {limit}" for limit in SECURITY_LIMITS],
        "",
        f"**Working directory:** {_code(report.working_copy)}",
    ]


# ---------- entry point ----------


def render_resurrection_md(
    report: ResurrectionReport, *, secrets: Sequence[str] = ()
) -> str:
    """`RESURRECTION.md` for `report` (Requirement 13.3, or 13.12 for a healthy project).

    `secrets` are values that must not appear in the output; each is replaced with
    `[redacted]`.
    """
    secrets = sorted({s for s in secrets if s}, key=len, reverse=True)
    if secrets:
        report = ResurrectionReport.model_validate(_redact_data(report.model_dump(), secrets))
    sections = [_header(report), _result(report), _risk(report.risk)]
    if report.healthy_short_form:
        sections += [_test_results(report), _security(report)]
    else:
        sections += [
            _fix_plan(report),
            _changes(report),
            _test_results(report),
            _attempts(report),
            _test_file_changes(report),
            ["## Not Fixed", "", *_bullets(report.not_fixed)],
            _skipped(report),
            _security(report),
        ]
    out: list[str] = []
    for section in sections:
        if out:
            out.append("")
        out += section
    return _redact_text("\n".join(out) + "\n", secrets)
