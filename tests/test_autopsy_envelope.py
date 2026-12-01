"""AutopsyEnvelope: the versioned JSON form of an autopsy report."""

import pytest
from pydantic import ValidationError

from necromancer.core.autopsy import AutopsyEnvelope, run_autopsy
from necromancer.core.config import Settings
from necromancer.core.llm import FakeEmbedder, FakeProvider
from tests.helpers import REGISTRY_NOW, FakeRegistry, make_indexed_workspace


def dead_repo_report(tmp_path):
    ws = make_indexed_workspace(tmp_path)
    return run_autopsy(
        ws.path,
        provider=FakeProvider(reply="A small Python 2 tool."),
        embedder=FakeEmbedder(),
        fetch_json=FakeRegistry(),
        settings=Settings(),
        now=REGISTRY_NOW,
    ).report


def test_envelope_json_round_trip(tmp_path):
    report = dead_repo_report(tmp_path)
    assert report.dependencies and report.findings  # the round trip covers real content

    envelope = AutopsyEnvelope(schema_version=1, report=report)
    restored = AutopsyEnvelope.model_validate_json(envelope.model_dump_json())

    assert restored == envelope
    assert restored.schema_version == 1
    assert restored.report.generated_at == report.generated_at


def test_envelope_requires_schema_version(tmp_path):
    report = dead_repo_report(tmp_path)
    with pytest.raises(ValidationError):
        AutopsyEnvelope.model_validate_json(
            '{"report": ' + report.model_dump_json() + "}"
        )
