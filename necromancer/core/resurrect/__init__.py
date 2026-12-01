"""Repair a dead repository: apply fixes, run tests in a sandbox, and report.

Importing this package must not load Chroma or sentence-transformers (see
`tests/test_resurrect_imports.py`). `run_autopsy` needs the index and the
embedder, so it is imported inside the function that calls it, never at module
level.
"""

import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from necromancer.core.autopsy.models import AutopsyEnvelope, AutopsyReport
from necromancer.core.workspace import Workspace

if TYPE_CHECKING:
    from necromancer.core.autopsy.registry import FetchJson
    from necromancer.core.autopsy.report import AutopsyResult
    from necromancer.core.config import Settings
    from necromancer.core.llm import Embedder, LLMProvider

__all__ = [
    "AUTOPSY_SCHEMA_VERSION",
    "LoadedAutopsy",
    "ResurrectResult",
    "load_autopsy",
    "newest_mtime_ns",
    "read_fresh_autopsy",
    "resurrect",
]

# The only `autopsy.json` format resurrect understands.
AUTOPSY_SCHEMA_VERSION = 1

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

Progress = Callable[[str], None]
RunAutopsy = Callable[..., "AutopsyResult"]


class LoadedAutopsy(BaseModel):
    """The autopsy result resurrect plans from, and whether it had to be re-run."""

    report: AutopsyReport
    ran_autopsy: bool
    warnings: list[str] = []


def _no_progress(_: str) -> None:
    pass


def _default_run_autopsy(workspace: Path, **kwargs: Any) -> "AutopsyResult":
    # Lazy: report.py pulls in the index and the embedder.
    from necromancer.core.autopsy.report import run_autopsy

    return run_autopsy(workspace, **kwargs)


def newest_mtime_ns(root: Path) -> int | None:
    """The newest modification time (ns since the epoch) of any file under `root`.

    Walks everything, skipping nothing: a change anywhere in `repo/` can at worst
    cause one extra autopsy run, never the reuse of an out-of-date result. Links
    are not followed. Returns None when `root` has no readable files.
    """
    newest: int | None = None
    for current, _dirs, files in os.walk(root):
        for name in files:
            try:
                mtime = os.stat(os.path.join(current, name), follow_symlinks=False).st_mtime_ns
            except OSError:
                continue
            if newest is None or mtime > newest:
                newest = mtime
    return newest


def _to_ns(moment: datetime) -> int:
    # A naive time in autopsy.json is taken as UTC, the zone run_autopsy writes in.
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    # Integer arithmetic, so a tie with a file mtime stays an exact tie.
    return (moment - _EPOCH) // timedelta(microseconds=1) * 1000


def read_fresh_autopsy(workspace: Workspace) -> AutopsyReport | None:
    """The stored autopsy report, or None when it is stale.

    Stale means `autopsy.json` is missing, can't be read or parsed, has a
    `schema_version` other than AUTOPSY_SCHEMA_VERSION, or has a `generated_at`
    older than the newest file under `repo/`. A tie counts as fresh. Reads only;
    never writes (Requirement 2.9).
    """
    try:
        data = workspace.autopsy_json_path.read_bytes()
    except OSError:
        return None
    try:
        envelope = AutopsyEnvelope.model_validate_json(data)
    except ValidationError:
        return None
    if envelope.schema_version != AUTOPSY_SCHEMA_VERSION:
        return None
    newest = newest_mtime_ns(workspace.repo_dir)
    if newest is not None and _to_ns(envelope.report.generated_at) < newest:
        return None
    return envelope.report


def load_autopsy(
    workspace: Workspace | Path,
    *,
    provider: "LLMProvider | None" = None,
    embedder: "Embedder | None" = None,
    fetch_json: "FetchJson | None" = None,
    settings: "Settings | None" = None,
    now: datetime | None = None,
    on_progress: Progress = _no_progress,
    run_autopsy: RunAutopsy | None = None,
) -> LoadedAutopsy:
    """Reuse a fresh `autopsy.json`, or run the autopsy when it is stale or missing.

    Running the autopsy also writes `AUTOPSY.md` and `autopsy.json`, as
    `necromancer autopsy` does. The other keyword arguments are passed to
    `run_autopsy`; `run_autopsy` itself can be replaced for tests. If the autopsy
    can't run, its error (for example `WorkspaceNotIndexedError`) propagates
    unchanged, and nothing has been written.
    """
    ws = workspace if isinstance(workspace, Workspace) else Workspace(Path(workspace))
    stored = read_fresh_autopsy(ws)
    if stored is not None:
        on_progress(f"Using the stored autopsy in {ws.autopsy_json_path}")
        return LoadedAutopsy(report=stored, ran_autopsy=False)

    on_progress("No up-to-date autopsy found; running the autopsy")
    runner = run_autopsy or _default_run_autopsy
    result = runner(
        ws.path,
        provider=provider,
        embedder=embedder,
        fetch_json=fetch_json,
        settings=settings,
        now=now,
        on_progress=on_progress,
    )
    return LoadedAutopsy(report=result.report, ran_autopsy=True, warnings=list(result.warnings))


# Imported last: `orchestrate` loads the rest of the package (none of which loads
# Chroma or sentence-transformers) and calls `load_autopsy` from here.
from necromancer.core.resurrect.orchestrate import ResurrectResult, resurrect  # noqa: E402
