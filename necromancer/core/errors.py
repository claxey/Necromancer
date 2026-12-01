"""Expected errors. Their messages are shown to the user as-is, without a stack trace."""


class NecromancerError(Exception):
    """Base class for all expected Necromancer failures."""


class InvalidReferenceError(NecromancerError):
    """The reference (for example a URL) is malformed or no source can handle it."""


class SourceNotFoundError(NecromancerError):
    """The source reported that the repository does not exist or is not public."""


class NetworkError(NecromancerError):
    """A connection or timeout failure while talking to a remote service."""


class WorkspaceExistsError(NecromancerError):
    """The target workspace folder is not empty and --force was not given."""


class UnsafeArchiveError(NecromancerError):
    """An archive entry would be written outside the workspace."""


class WorkspaceNotIndexedError(NecromancerError):
    """Autopsy was run on a workspace that is missing or has no index."""


class LLMUnavailableError(NecromancerError):
    """The LLM provider is misconfigured, unreachable, or out of retries. Names the fix."""


class EmbeddingUnavailableError(NecromancerError):
    """The local embedding model can't be loaded (for example, the first download failed)."""


class ResurrectExistsError(NecromancerError):
    """resurrected/ already exists and --force was not given. The message names --force."""


class SandboxCreationError(NecromancerError):
    """The sandbox virtual environment could not be created."""


class StagingWriteError(NecromancerError):
    """The staging copy could not be written (disk full, permission error)."""


class ResurrectInternalError(NecromancerError):
    """An internal invariant was violated, e.g. repo/ changed during a run."""
