"""Loading the stored autopsy for resurrect, and re-running it when stale."""

import os
from datetime import timedelta

import pytest

from necromancer.core.autopsy import AutopsyEnvelope, run_autopsy
from necromancer.core.config import Settings
from necromancer.core.errors import WorkspaceNotIndexedError
from necromancer.core.llm import FakeEmbedder, FakeProvider
from necromancer.core.resurrect import load_autopsy
from necromancer.core.resurrect.copytree import hash_tree
from tests.helpers import REGISTRY_NOW, FakeRegistry, make_indexed_workspace

SUMMARY = "Graveyard is a small Python 2 tool."


def _ns(moment) -> int:
    return int(moment.timestamp()) * 1_000_000_000


GENERATED_NS = _ns(REGISTRY_NOW)


def _set_repo_mtimes(ws, ns: int) -> None:
    for current, _dirs, files in os.walk(ws.repo_dir):
        for name in files:
            os.utime(os.path.join(current, name), ns=(ns, ns))


class CountingAutopsy:
    """The real run_autopsy, counting its calls."""

    def __init__(self):
        self.calls = 0

    def __call__(self, workspace, **kwargs):
        self.calls += 1
        return run_autopsy(workspace, **kwargs)


def _load(ws, runner):
    return load_autopsy(
        ws,
        provider=FakeProvider(reply=SUMMARY),
        embedder=FakeEmbedder(),
        fetch_json=FakeRegistry(),
        settings=Settings(),
        now=REGISTRY_NOW,
        run_autopsy=runner,
    )


@pytest.fixture
def ws(tmp_path):
    ws = make_indexed_workspace(tmp_path)
    # Repo files older than the autopsy's generated_at (REGISTRY_NOW).
    _set_repo_mtimes(ws, _ns(REGISTRY_NOW - timedelta(days=1)))
    return ws


def _never_called(*_args, **_kwargs):
    raise AssertionError("run_autopsy should not be called for a fresh result")


def test_missing_result_runs_autopsy_and_writes_both_files(ws):
    runner = CountingAutopsy()
    loaded = _load(ws, runner)

    assert runner.calls == 1
    assert loaded.ran_autopsy is True
    assert loaded.report.project == "ghost/graveyard"
    assert ws.report_path.is_file()
    envelope = AutopsyEnvelope.model_validate_json(ws.autopsy_json_path.read_bytes())
    assert envelope.report == loaded.report


def test_fresh_result_is_reused_without_running_autopsy(ws):
    first = _load(ws, CountingAutopsy())
    before = hash_tree(ws.path)

    second = _load(ws, _never_called)

    assert second.ran_autopsy is False
    assert second.report == first.report
    assert hash_tree(ws.path) == before  # reading changes nothing (Requirement 2.9)


def test_tie_with_newest_file_counts_as_fresh(ws):
    _load(ws, CountingAutopsy())
    _set_repo_mtimes(ws, GENERATED_NS)

    assert _load(ws, _never_called).ran_autopsy is False


@pytest.mark.parametrize(
    "content",
    [b"{not json", b'{"schema_version": 1}', b"\xff\xfe garbage"],
    ids=["bad-json", "missing-report", "not-utf8"],
)
def test_unparsable_result_is_stale(ws, content):
    ws.autopsy_json_path.write_bytes(content)
    runner = CountingAutopsy()

    assert _load(ws, runner).ran_autopsy is True
    assert runner.calls == 1


def test_unknown_schema_version_is_stale(ws):
    report = _load(ws, CountingAutopsy()).report
    ws.autopsy_json_path.write_text(
        AutopsyEnvelope(schema_version=2, report=report).model_dump_json(), encoding="utf-8"
    )
    runner = CountingAutopsy()

    assert _load(ws, runner).ran_autopsy is True
    assert runner.calls == 1
    rewritten = AutopsyEnvelope.model_validate_json(ws.autopsy_json_path.read_bytes())
    assert rewritten.schema_version == 1


def test_result_older_than_newest_repo_file_is_stale(ws):
    _load(ws, CountingAutopsy())
    newer = GENERATED_NS + 1_000_000_000
    os.utime(ws.repo_dir / "setup.py", ns=(newer, newer))
    runner = CountingAutopsy()

    assert _load(ws, runner).ran_autopsy is True
    assert runner.calls == 1


def test_autopsy_failure_gives_autopsy_error_and_changes_nothing(tmp_path):
    ws = make_indexed_workspace(tmp_path, index=False)
    ws.autopsy_json_path.write_bytes(b"stale")
    with pytest.raises(WorkspaceNotIndexedError) as direct:
        run_autopsy(ws.path, settings=Settings())
    before = hash_tree(ws.path)

    with pytest.raises(WorkspaceNotIndexedError) as via_load:
        _load(ws, None)  # the default, lazily imported run_autopsy

    assert str(via_load.value) == str(direct.value)
    assert hash_tree(ws.path) == before


def test_injected_autopsy_error_propagates_unchanged(ws):
    error = WorkspaceNotIndexedError("not indexed")

    def failing(*_args, **_kwargs):
        raise error

    before = hash_tree(ws.path)
    with pytest.raises(WorkspaceNotIndexedError) as caught:
        _load(ws, failing)

    assert caught.value is error
    assert hash_tree(ws.path) == before
