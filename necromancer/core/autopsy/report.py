"""Autopsy orchestration: run every stage, then write the Markdown report.

Only the Summary uses the LLM. If the provider can't be used (no key, unreachable,
out of retries) or the embedder can't load, the report is still written with the
rule-based sections and the Summary marked unavailable.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from necromancer.core.autopsy.deps import parse_dependencies
from necromancer.core.autopsy.legacy import scan_repo
from necromancer.core.autopsy.models import AutopsyEnvelope, AutopsyReport
from necromancer.core.autopsy.registry import FetchJson, check_dependencies, default_fetch_json
from necromancer.core.autopsy.render import render_markdown
from necromancer.core.autopsy.risk import score_risk
from necromancer.core.autopsy.summary import summarize
from necromancer.core.config import Settings, load_settings
from necromancer.core.errors import (
    EmbeddingUnavailableError,
    LLMUnavailableError,
    WorkspaceNotIndexedError,
)
from necromancer.core.index.store import is_indexed
from necromancer.core.llm import Embedder, LLMProvider, get_embedder, get_provider
from necromancer.core.workspace import META_FILENAME, REPORT_FILENAME, Workspace

Progress = Callable[[str], None]


class AutopsyResult(BaseModel):
    report: AutopsyReport
    output_path: Path
    json_path: Path
    warnings: list[str] = []


def _no_progress(_: str) -> None:
    pass


def _check_workspace(ws: Workspace) -> None:
    if not ws.exists():
        raise WorkspaceNotIndexedError(
            f"{ws.path} is not a Necromancer workspace (no {META_FILENAME}). "
            "Run `necromancer exhume <url>` first."
        )
    if not is_indexed(ws):
        raise WorkspaceNotIndexedError(
            f"{ws.path} has not been indexed. "
            "Run `necromancer exhume <url> --force` to download and index it."
        )


def _output_path(ws: Workspace, output: Path | None) -> Path:
    if output is None:
        return ws.report_path
    path = Path(output)
    return path / REPORT_FILENAME if path.is_dir() else path


def run_autopsy(
    workspace: Path,
    output: Path | None = None,
    *,
    provider: LLMProvider | None = None,
    embedder: Embedder | None = None,
    fetch_json: FetchJson | None = None,
    settings: Settings | None = None,
    now: datetime | None = None,
    on_progress: Progress = _no_progress,
) -> AutopsyResult:
    """Analyze an indexed workspace and write `AUTOPSY.md` (or `output`).

    `provider`, `embedder`, and `fetch_json` default to the configured LLM, the local
    embedder, and live PyPI/npm lookups. `now` fixes the date for the status rules.
    """
    ws = Workspace(Path(workspace))
    _check_workspace(ws)
    settings = settings or load_settings()
    meta = ws.load_meta()
    now = now or datetime.now(UTC)
    warnings: list[str] = []

    on_progress("Reading dependency manifests")
    deps = parse_dependencies(ws.repo_dir)
    on_progress(f"Checking {len(deps)} dependencies on PyPI and npm")
    deps = check_dependencies(deps, fetch_json or default_fetch_json, now=now)
    unknown = sum(1 for d in deps if d.status == "unknown")
    if unknown:
        warnings.append(
            f"{unknown} dependency lookups failed (registry unavailable), so their status "
            "is unknown and the risk rating may be too low."
        )

    on_progress("Scanning for Python 2 and removed APIs")
    findings = scan_repo(ws.repo_dir)
    risk = score_risk(deps, findings)

    on_progress("Writing the summary")
    summary: str | None = None
    summary_error: str | None = None
    owned_provider: LLMProvider | None = None
    try:
        if provider is None:
            provider = owned_provider = get_provider(settings)
        summary = summarize(
            ws,
            provider,
            embedder or get_embedder(settings),
            max_input_tokens=settings.llm_max_input_tokens,
            max_batches=settings.llm_max_batches,
        )
    except (LLMUnavailableError, EmbeddingUnavailableError) as exc:
        summary_error = str(exc)
        warnings.append(f"Summary unavailable: {exc}")
    finally:
        if owned_provider is not None:
            owned_provider.close()

    report = AutopsyReport(
        project=meta.name,
        source=meta.reference,
        generated_at=now,
        summary=summary,
        summary_error=summary_error,
        dependencies=deps,
        findings=findings,
        risk=risk,
    )
    path = _output_path(ws, output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_markdown(report), encoding="utf-8")
    # The structured copy always goes in the workspace (even with --output), since
    # that is where `resurrect` looks for it.
    json_path = ws.autopsy_json_path
    json_path.write_text(
        AutopsyEnvelope(schema_version=1, report=report).model_dump_json(indent=2),
        encoding="utf-8",
    )
    on_progress(f"Wrote {path}")
    return AutopsyResult(report=report, output_path=path, json_path=json_path, warnings=warnings)
