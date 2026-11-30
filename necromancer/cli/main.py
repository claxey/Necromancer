"""Typer entry point. Commands only parse arguments, call core, and print results."""

import sys
from pathlib import Path
from typing import Annotated

import typer

from necromancer.cli.banner import print_banner
from necromancer.core.autopsy import run_autopsy
from necromancer.core.autopsy.registry import FetchJson, default_fetch_json
from necromancer.core.config import Settings, load_settings
from necromancer.core.errors import LLMUnavailableError, NecromancerError
from necromancer.core.exhume import exhume as core_exhume
from necromancer.core.llm import Embedder, LLMProvider, UnavailableProvider
from necromancer.core.llm import get_embedder as core_get_embedder
from necromancer.core.llm import get_provider as core_get_provider

app = typer.Typer(help="Necromancer: exhume and autopsy dead code.")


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


def _fail(error: NecromancerError) -> typer.Exit:
    typer.secho(f"Error: {error}", fg=typer.colors.RED, err=True)
    return typer.Exit(1)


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
        settings = get_settings()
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
        settings = get_settings()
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


if __name__ == "__main__":
    app()
