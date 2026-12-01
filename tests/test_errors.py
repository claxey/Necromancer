import pytest

from necromancer.core import errors

SUBCLASSES = [
    errors.InvalidReferenceError,
    errors.SourceNotFoundError,
    errors.NetworkError,
    errors.WorkspaceExistsError,
    errors.UnsafeArchiveError,
    errors.WorkspaceNotIndexedError,
    errors.LLMUnavailableError,
    errors.EmbeddingUnavailableError,
    errors.ResurrectExistsError,
    errors.SandboxCreationError,
    errors.StagingWriteError,
    errors.ResurrectInternalError,
]


@pytest.mark.parametrize("cls", SUBCLASSES)
def test_all_errors_share_base_and_keep_message(cls):
    err = cls("something went wrong")
    assert isinstance(err, errors.NecromancerError)
    assert str(err) == "something went wrong"
