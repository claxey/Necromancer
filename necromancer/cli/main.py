"""Typer entry point. Commands only parse arguments, call core, and print results."""

import sys
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError

from necromancer.cli.banner import print_banner
from necromancer.core.autopsy import run_autopsy
from necromancer.core.autopsy.registry import FetchJson, default_fetch_json
from necromancer.core.config import Settings, load_settings
from necromancer.core.errors import LLMUnavailableError, NecromancerError
from necromancer.core.exhume import exhume as core_exhume
from necromancer.core.llm import Embedder, LLMProvider, UnavailableProvider
from necromancer.core.llm import get_embedder as core_get_embedder
from necromancer.core.llm import get_provider as core_get_provider
from necromancer.core.resurrect.loop import TestResultSummary
from necromancer.core.resurrect.orchestrate import resurrect as core_resurrect
from necromancer.core.resurrect.render import STOP_REASON_TEXT, WORSE_RATING

app = typer.Typer(help="Necromancer: exhume, autopsy, and resurrect dead code.")

# Requirement 14.2. The README heading is "Security and sandbox limits".
RESURRECT_NOTICE = (
    "Running resurrect: this executes the project's own code and tests in a best-effort "
    "sandbox (not a full sandbox). See README.md#security-and-sandbox-limits for what this "
    "does and does not protect against."
)


# Factories, kept at module level so tests can replace them with fakes.
def get_settings() -> Settings:
    return load_settings()


def get_embedder(settings: Settings) -> Embedder:
    return core_get_embedder(settings)


def get_provider(settings: Settings) -> LLMProvider:
    return core_get_provider(settings)


def get_fetch_json() -> FetchJson:
    return default_fetch_json


RISK_COLORS = {
    "Low": typer.colors.GREEN,
    "Medium": typer.colors.YELLOW,
    "High": typer.colors.RED,
    "Critical": typer.colors.BRIGHT_RED,
}


def banner_enabled() -> bool:
    """Show the banner only in a real terminal, unless NECROMANCER_NO_BANNER is set."""
    if not sys.stderr.isatty():
        return False  # piped output, logs, and tests stay clean
    try:
        return not get_settings().no_banner
    except ValueError:
        return True  # a bad setting is reported by the command itself


@app.callback(invoke_without_command=True)
def main(ctx: typer.Context) -> None:
    if banner_enabled():
        print_banner()
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())
        raise typer.Exit(0)


def _progress(message: str) -> None:
    # Plain ASCII prefix: emoji can fail to encode when output is redirected on Windows.
    typer.echo(f"> {message}")


def _fail(error: NecromancerError | str) -> typer.Exit:
    typer.secho(f"Error: {error}", fg=typer.colors.RED, err=True)
    return typer.Exit(1)


def _settings() -> Settings:
    """`get_settings()`, with an invalid value reported by its variable name (exit 1)."""
    try:
        return get_settings()
    except ValidationError as error:
        # The rejected value is not echoed: it could be a key.
        problems = "; ".join(
            f"{Settings.env_name(str(item['loc'][0])) if item['loc'] else 'a setting'}: "
            f"{item['msg']}"
            for item in error.errors()
        )
        raise _fail(
            f"Invalid setting. {problems}. Fix the value in .env or the environment."
        ) from None


@app.command()
def exhume(
    url: Annotated[
        str, typer.Argument(help="GitHub repository URL, e.g. https://github.com/owner/repo")
    ],
    dest: Annotated[Path | None, typer.Option(help="Workspace folder to create.")] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Replace an existing workspace.")
    ] = False,
    no_index: Annotated[
        bool, typer.Option("--no-index", help="Download only; skip indexing.")
    ] = False,
) -> None:
    """Download a repository into a local workspace and index it."""
    try:
        settings = _settings()
        result = core_exhume(
            url,
            dest,
            force=force,
            index=not no_index,
            settings=settings,
            embedder=None if no_index else get_embedder(settings),
            on_progress=_progress,
        )
    except NecromancerError as error:
        raise _fail(error) from None

    meta = result.meta
    typer.secho(f"Exhumed {meta.name} into {result.workspace}", fg=typer.colors.GREEN)
    typer.echo(f"  {meta.file_count} files")
    if result.skipped:
        typer.echo(f"  {len(result.skipped)} entries skipped:")
        for entry in result.skipped[:10]:
            typer.echo(f"    {entry.path} ({entry.reason})")
        if len(result.skipped) > 10:
            typer.echo(f"    ... and {len(result.skipped) - 10} more")

    if result.index_error:
        typer.secho(
            f"Warning: the files were downloaded, but indexing failed: {result.index_error}",
            fg=typer.colors.YELLOW,
            err=True,
        )
        typer.secho(
            f"Fix the problem above, then run: necromancer exhume {url.strip()} --force",
            fg=typer.colors.YELLOW,
            err=True,
        )
        return
    if no_index:
        typer.echo("  Indexing skipped (--no-index). `autopsy` needs an index.")
        return
    typer.echo(f"  {meta.chunk_count} chunks indexed")
    typer.echo(f"Next: necromancer autopsy {result.workspace}")


@app.command()
def autopsy(
    workspace: Annotated[Path, typer.Argument(help="Workspace folder created by `exhume`.")],
    output: Annotated[Path | None, typer.Option(help="Where to write the report.")] = None,
) -> None:
    """Analyze a workspace and write a Markdown autopsy report."""
    try:
        settings = _settings()
        try:
            provider = get_provider(settings)
        except LLMUnavailableError as error:
            # Still write the rule-based report; the Summary will say why it's missing.
            provider = UnavailableProvider(str(error))
        try:
            result = run_autopsy(
                workspace,
                output,
                provider=provider,
                embedder=get_embedder(settings),
                fetch_json=get_fetch_json(),
                settings=settings,
                on_progress=_progress,
            )
        finally:
            provider.close()
    except NecromancerError as error:
        raise _fail(error) from None

    risk = result.report.risk
    typer.secho(f"Autopsy report: {result.output_path}", fg=typer.colors.GREEN)
    typer.secho(
        f"Overall risk: {risk.level} (score {risk.score})", fg=RISK_COLORS[risk.level], bold=True
    )
    for reason in risk.reasons:
        typer.echo(f"  - {reason}")
    for warning in result.warnings:
        typer.secho(f"Warning: {warning}", fg=typer.colors.YELLOW, err=True)


def _tests_text(summary: TestResultSummary) -> str:
    counts = ", ".join(
        f"{value} {label}"
        for value, label in (
            (summary.passed, "passed"),
            (summary.failed, "failed"),
            (summary.errored, "errored"),
        )
        if value is not None
    )
    text = f"{summary.outcome} ({counts})" if counts else summary.outcome
    return f"{text}, smoke test only" if summary.smoke_test_only else text


def _warn(message: str) -> None:
    typer.secho(f"Warning: {message}", fg=typer.colors.YELLOW, err=True)


@app.command()
def resurrect(
    workspace: Annotated[Path, typer.Argument(help="Workspace folder created by `exhume`.")],
    max_attempts: Annotated[
        int | None,
        typer.Option("--max-attempts", help="Maximum fix attempts (at least 1)."),
    ] = None,
    max_llm_calls: Annotated[
        int | None,
        typer.Option("--max-llm-calls", help="Maximum LLM requests (0 turns the LLM off)."),
    ] = None,
    no_llm: Annotated[
        bool, typer.Option("--no-llm", help="Use only the rule-based fixes.")
    ] = False,
    force: Annotated[
        bool, typer.Option("--force", help="Replace an existing resurrected/ folder.")
    ] = False,
) -> None:
    """Attempt to fix a dead project's code and run its tests in a best-effort sandbox."""
    # Same bounds as the settings; checked before anything is read or written.
    if max_attempts is not None and max_attempts < 1:
        raise _fail(f"--max-attempts must be at least 1 (got {max_attempts}).")
    if max_llm_calls is not None and max_llm_calls < 0:
        raise _fail(f"--max-llm-calls must be 0 or more (got {max_llm_calls}).")

    typer.secho(RESURRECT_NOTICE, fg=typer.colors.YELLOW)
    try:
        settings = _settings()
        llm_cap = settings.resurrect_max_llm_calls if max_llm_calls is None else max_llm_calls
        llm_skipped = no_llm or llm_cap == 0
        provider: LLMProvider | None = None
        if not llm_skipped:
            try:
                provider = get_provider(settings)
            except LLMUnavailableError as error:
                # Still run the rule-based fixes; the report says why the LLM was missing.
                provider = UnavailableProvider(str(error))
        try:
            result = core_resurrect(
                workspace,
                settings=settings,
                provider=provider,
                use_llm=not no_llm,
                max_attempts=max_attempts,
                max_llm_calls=max_llm_calls,
                force=force,
                on_progress=_progress,
                fetch_json=get_fetch_json(),
            )
        finally:
            if provider is not None:
                provider.close()
    except NecromancerError as error:
        raise _fail(error) from None

    report = result.report
    before, after = report.risk.before, report.risk.after
    healthy = result.working_copy is None
    if healthy:
        typer.secho("Already healthy: the fix plan was empty and the tests pass.",
                    fg=typer.colors.GREEN)
    reason = STOP_REASON_TEXT.get(report.stop_reason) if report.stop_reason else None
    typer.secho(
        f"Result: {report.result}" + (f" ({reason})" if reason else ""),
        fg=typer.colors.GREEN if report.result in ("tests pass", "no fixes needed")
        else typer.colors.YELLOW,
        bold=True,
    )
    typer.echo(f"  Risk before: {before.level} (score {before.score})")
    typer.secho(f"  Risk after:  {after.level} (score {after.score})",
                fg=RISK_COLORS[after.level])
    typer.echo(f"  Tests before: {_tests_text(report.baseline)}")
    typer.echo(f"  Tests after:  {_tests_text(report.final)}")
    typer.echo(f"  Attempts used: {len(report.attempts)}")
    typer.echo(f"  LLM calls used: {report.llm_calls}")
    typer.echo(
        f"  Working copy: {result.working_copy or 'not created (already healthy)'}"
    )
    typer.secho(f"Resurrection report: {result.report_path}", fg=typer.colors.GREEN)

    if not healthy and report.result != "tests pass":
        _warn(f"The tests still fail (result: {report.result}). See the report for details.")
    if not healthy and llm_skipped:
        _warn("The LLM was not used (--no-llm or an LLM call limit of 0); "
              "only rule-based fixes were tried.")
    if report.risk.worse:
        _warn(WORSE_RATING)
    for warning in result.warnings:
        _warn(warning)


if __name__ == "__main__":
    app()
