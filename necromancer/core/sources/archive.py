"""Safe extraction of untrusted zip archives.

Every entry is checked before anything is written:
- Entries that would land outside the destination (absolute paths, `..`, another
  drive) abort the extraction.
- Symlinks are skipped.
- On Windows, entries whose names Windows can't store (`:`, `<>"|?*`, device names
  such as `CON`, trailing dots or spaces) are skipped and reported, so one odd file
  doesn't stop the whole repository from being exhumed.

Nothing in the archive is executed.
"""

import io
import os
import re
import stat
import zipfile
from pathlib import Path

from necromancer.core.errors import UnsafeArchiveError
from necromancer.core.sources.base import ExtractResult, SkippedEntry

DEFAULT_MAX_TOTAL_BYTES = 1024**3  # 1 GiB uncompressed
_CHUNK_SIZE = 1024 * 1024
_SEPARATORS = re.compile(r"[\\/]+")
_WINDOWS_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_WINDOWS_DEVICE_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
ON_WINDOWS = os.name == "nt"


def _entry_parts(name: str) -> list[str]:
    """Split an entry name into path parts, rejecting anything that climbs out."""
    if name.startswith(("/", "\\")):
        raise UnsafeArchiveError(f"Archive entry has an absolute path: {name!r}")
    parts = [part for part in _SEPARATORS.split(name) if part not in ("", ".")]
    if ".." in parts:
        raise UnsafeArchiveError(f"Archive entry points outside the workspace: {name!r}")
    return parts


def windows_name_problem(parts: list[str]) -> str | None:
    """Why Windows can't store this path, or None if it can."""
    for part in parts:
        if _WINDOWS_BAD_CHARS.search(part):
            return "name contains a character Windows doesn't allow in file names"
        if part.endswith((" ", ".")):
            return "name ends with a space or dot, which Windows drops"
        if part.split(".", 1)[0].upper().rstrip(" ") in _WINDOWS_DEVICE_NAMES:
            return "name is reserved for a device on Windows"
    return None


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def safe_extract(
    data: bytes,
    dest: Path,
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
    *,
    windows: bool = ON_WINDOWS,
) -> ExtractResult:
    """Extract zip `data` into `dest`.

    If every entry sits under one top-level folder (as in GitHub archives, which use
    `<repo>-<sha>/`), that folder is stripped. `dest` is created only after all entries
    pass validation, so an unsafe archive writes nothing. `windows` selects the
    file-name rules; it defaults to the current system.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise UnsafeArchiveError("The downloaded archive is not a valid zip file.") from None

    with archive:
        planned: list[tuple[zipfile.ZipInfo, list[str]]] = []
        for info in archive.infolist():
            parts = _entry_parts(info.filename)
            if parts:
                planned.append((info, parts))

        roots = {parts[0] for _, parts in planned}
        strip_top = len(roots) == 1 and all(
            len(parts) > 1 or info.is_dir() for info, parts in planned
        )

        root = Path(dest).resolve()
        entries: list[tuple[zipfile.ZipInfo, Path]] = []
        skipped: list[SkippedEntry] = []
        declared_total = 0
        for info, parts in planned:
            if strip_top:
                parts = parts[1:]
            if not parts:
                continue
            shown = "/".join(parts)
            if _is_symlink(info):
                skipped.append(SkippedEntry(path=shown, reason="symbolic link"))
                continue
            problem = windows_name_problem(parts) if windows else None
            if problem:
                skipped.append(SkippedEntry(path=shown, reason=problem))
                continue
            target = root.joinpath(*parts)
            # The real guard: whatever the name means on this system, it must
            # resolve to somewhere inside the destination.
            if not target.resolve().is_relative_to(root):
                raise UnsafeArchiveError(
                    f"Archive entry points outside the workspace: {info.filename!r}"
                )
            if not info.is_dir():
                declared_total += info.file_size
            entries.append((info, target))

        if declared_total > max_total_bytes:
            raise UnsafeArchiveError(_too_large(max_total_bytes))

        root.mkdir(parents=True, exist_ok=True)
        written_bytes = 0
        file_count = 0
        for info, target in entries:
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(info) as src, open(target, "wb") as out:
                    while chunk := src.read(_CHUNK_SIZE):
                        # Second line of defence: count the bytes actually written.
                        written_bytes += len(chunk)
                        if written_bytes > max_total_bytes:
                            raise UnsafeArchiveError(_too_large(max_total_bytes))
                        out.write(chunk)
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as exc:
                raise UnsafeArchiveError(
                    f"Could not extract {info.filename!r}: {exc}"
                ) from exc
            file_count += 1
    return ExtractResult(file_count=file_count, skipped=skipped)


def _too_large(limit: int) -> str:
    megabytes = limit // (1024 * 1024)
    return f"The archive expands to more than {megabytes} MB. Refusing to extract it."
