"""Copy `repo/` into the staging folder that fixes are applied to.

The copy reads `src` and never writes to it. It leaves out version control,
dependency, virtual environment, cache, and build folders, every symbolic
link, and every `.env*` file, so exhumed code never finds secrets in its
working directory.

This module also holds the `repo/` self-check (`hash_tree`,
`verify_tree_unchanged`) and the end-of-run swap that moves the staging copy
into `resurrected/` (`check_resurrected_target`, `swap_into_place`,
`discard_staging`).
"""

import hashlib
import os
import shutil
import stat
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal, TypeVar

from necromancer.core.errors import (
    ResurrectExistsError,
    ResurrectInternalError,
    StagingWriteError,
)

# Same folder names as the indexer's SKIP_DIRS. Kept here so this module does
# not import `necromancer.core.index` (which loads chromadb). Matched exactly,
# like the indexer, so a project's own `Build` package is still copied.
SKIP_DIRS = frozenset({".git", "node_modules", "venv", ".venv", "__pycache__", "dist", "build"})

# Matched case-insensitively: Windows and macOS treat `.ENV` and `.env` as the
# same file, and a secret must stay out of the copy under any spelling.
ENV_FILE_PREFIX = ".env"

SkipReason = Literal["symlink", "env_file"]
OnSkip = Callable[[str, SkipReason], None]


def is_env_file(name: str) -> bool:
    """True if a file name starts with `.env`, ignoring case."""
    return name.casefold().startswith(ENV_FILE_PREFIX)


def is_junction(path: str | os.PathLike[str]) -> bool:
    """True if `path` is a Windows junction (a mount-point reparse point).

    Uses `os.path.isjunction` on Python 3.12+. On 3.11 it checks the reparse tag
    from `os.lstat` on Windows, and returns False elsewhere (junctions are
    Windows-only).
    """
    if sys.version_info >= (3, 12):
        return os.path.isjunction(path)
    if sys.platform != "win32":
        return False
    return _lstat_is_junction(path)


def _lstat_is_junction(path: str | os.PathLike[str]) -> bool:
    """The Python 3.11 junction check on Windows: a mount-point reparse tag."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    attributes = getattr(st, "st_file_attributes", 0)
    if not attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    return getattr(st, "st_reparse_tag", None) == stat.IO_REPARSE_TAG_MOUNT_POINT


def _is_link(path: Path) -> bool:
    """True for a symbolic link, or a Windows junction (also a link to elsewhere)."""
    return path.is_symlink() or is_junction(path)


def _ignore_skip(path: str, reason: SkipReason) -> None:
    return None


def copy_working_tree(src: Path, dst: Path, *, on_skip: OnSkip = _ignore_skip) -> None:
    """Copy the tree at `src` into a new folder `dst`.

    Skips the folders in `SKIP_DIRS`, symbolic links (to files or folders),
    and files whose name starts with `.env`. Each skipped link and `.env*` file
    is passed to `on_skip` as a path relative to `src` in forward-slash form,
    with the reason `"symlink"` or `"env_file"`. Skipped folders are not
    reported. Files keep their timestamps (`shutil.copy2`).

    `dst` must not exist yet and must not be inside `src`; both raise before
    anything is written. `src` is only read.
    """
    src = Path(src)
    dst = Path(dst)
    src_resolved = src.resolve(strict=True)
    if not src_resolved.is_dir():
        raise NotADirectoryError(f"Not a folder: {src}")
    dst_resolved = dst.resolve()
    if dst_resolved == src_resolved or dst_resolved.is_relative_to(src_resolved):
        raise ValueError(f"Copy target {dst} is inside the source folder {src}")
    dst.mkdir(parents=True, exist_ok=False)

    for current, dirs, files in os.walk(src, followlinks=False):
        here = Path(current)
        rel_dir = here.relative_to(src)
        target_dir = dst / rel_dir

        kept_dirs = []
        for name in sorted(dirs):
            if name in SKIP_DIRS:
                continue
            if _is_link(here / name):
                on_skip((rel_dir / name).as_posix(), "symlink")
                continue
            kept_dirs.append(name)
            (target_dir / name).mkdir()
        dirs[:] = kept_dirs

        for name in sorted(files):
            path = here / name
            rel = (rel_dir / name).as_posix()
            if _is_link(path):
                on_skip(rel, "symlink")
                continue
            if is_env_file(name):
                on_skip(rel, "env_file")
                continue
            shutil.copy2(path, target_dir / name, follow_symlinks=False)


# ---------------------------------------------------------------------------
# repo/ self-check
# ---------------------------------------------------------------------------

_HASH_CHUNK = 1 << 20


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_link(path: Path) -> str:
    """Hash a link's target text, never what it points to (that may be outside `root`)."""
    try:
        target = os.readlink(path)
    except OSError:
        target = ""
    return hashlib.sha256(b"link\0" + os.fsencode(target)).hexdigest()


def hash_tree(root: Path) -> dict[str, str]:
    """Map every file under `root` (relative, forward-slash path) to its sha256 hex digest.

    Skips nothing: `.git`, caches, and `.env*` files are all included, so any
    change to `repo/` shows up. Links (symbolic links and Windows junctions) are
    not followed; each one is recorded by the hash of its target text, so
    adding, removing, or repointing a link is also a change.
    """
    root = Path(root)
    out: dict[str, str] = {}
    for current, dirs, files in os.walk(root, followlinks=False):
        here = Path(current)
        kept_dirs = []
        for name in dirs:
            path = here / name
            if _is_link(path):
                out[path.relative_to(root).as_posix()] = _hash_link(path)
            else:
                kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in files:
            path = here / name
            rel = path.relative_to(root).as_posix()
            out[rel] = _hash_link(path) if _is_link(path) else _hash_file(path)
    return out


_MAX_LISTED_PATHS = 5


def _describe(label: str, paths: list[str]) -> str:
    shown = ", ".join(paths[:_MAX_LISTED_PATHS])
    more = len(paths) - _MAX_LISTED_PATHS
    return f"{label}: {shown}" + (f" and {more} more" if more > 0 else "")


def verify_tree_unchanged(root: Path, before: dict[str, str]) -> None:
    """Raise `ResurrectInternalError` if `hash_tree(root)` differs from `before`."""
    after = hash_tree(root)
    if after == before:
        return
    changed = sorted(p for p in before.keys() & after.keys() if before[p] != after[p])
    added = sorted(after.keys() - before.keys())
    removed = sorted(before.keys() - after.keys())
    parts = [
        _describe(label, paths)
        for label, paths in (("changed", changed), ("added", added), ("removed", removed))
        if paths
    ]
    raise ResurrectInternalError(
        f"{root} changed during the resurrect run ({'; '.join(parts)}). "
        "Resurrect must never write there, so this is a bug in Necromancer; please report it. "
        "The original download may now differ from GitHub: run "
        "`necromancer exhume <url> --force` to download it again."
    )


# ---------------------------------------------------------------------------
# Staging and the swap into resurrected/
# ---------------------------------------------------------------------------

RESURRECTED_DIR_NAME = "resurrected"
STAGING_DIR_NAME = "resurrected.tmp"
# The previous resurrected/ is renamed to this during a swap, then deleted.
BACKUP_SUFFIX = ".old"

# OneDrive, antivirus scanners, and indexers can hold a file open for a moment
# after it is written, which makes a rename or delete fail with
# PermissionError on Windows. Such errors are retried a few times with a short,
# growing pause (at most about 2 seconds in total). Other errors are not retried.
RETRY_ATTEMPTS = 5
RETRY_DELAY_SECONDS = 0.2

_T = TypeVar("_T")


def staging_path(workspace: Path) -> Path:
    """`<workspace>/resurrected.tmp`, next to `resurrected/` so the swap is a same-volume rename."""
    return Path(workspace) / STAGING_DIR_NAME


def resurrected_path(workspace: Path) -> Path:
    return Path(workspace) / RESURRECTED_DIR_NAME


def _with_retry(action: Callable[[], _T]) -> _T:
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        try:
            return action()
        except PermissionError:
            if attempt == RETRY_ATTEMPTS:
                raise
            time.sleep(RETRY_DELAY_SECONDS * attempt)
    raise AssertionError("unreachable")


def _clear_readonly_and_retry(func: Callable[[str], object], path: str, exc: object) -> None:
    """`shutil.rmtree` error handler: clear the read-only bit and retry once.

    Git marks pack files read-only, and Windows refuses to delete read-only
    files. Accepts both the `onexc` (exception) and `onerror` (exc_info) forms.
    """
    error = exc if isinstance(exc, BaseException) else exc[1]  # type: ignore[index]
    if isinstance(error, FileNotFoundError):
        return
    if not isinstance(error, PermissionError):
        raise error
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    func(path)


def _rmtree(path: Path) -> None:
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_clear_readonly_and_retry)
    else:
        shutil.rmtree(path, onerror=_clear_readonly_and_retry)


def remove_tree(path: Path) -> None:
    """Delete a folder, file, or link at `path`; do nothing if it is missing.

    Read-only files are made writable first. A link is removed without
    touching what it points to. PermissionError is retried (see `RETRY_ATTEMPTS`).
    """
    path = Path(path)

    def _remove() -> None:
        if not os.path.lexists(path):
            return
        if _is_link(path):
            try:
                os.unlink(path)
            except OSError:
                os.rmdir(path)  # a Windows junction
        elif path.is_dir():
            _rmtree(path)
        else:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            os.unlink(path)

    _with_retry(_remove)


def discard_staging(staging: Path) -> None:
    """Best-effort removal of the staging copy after a failed or interrupted run.

    Never raises an `OSError`: it runs while another error is already being
    reported, and a leftover `resurrected.tmp/` is deleted by the next run.
    """
    try:
        remove_tree(staging)
    except OSError:
        pass


def _exists_message(final: Path) -> str:
    return (
        f"{final} already exists. Run resurrect again with --force to replace it "
        "(it is only replaced if the run finishes), or move it somewhere else first."
    )


def check_resurrected_target(final: Path, *, force: bool) -> None:
    """Raise `ResurrectExistsError` if `final` exists and `force` is false.

    Call this before creating anything, so a refused run writes nothing.
    """
    if os.path.lexists(final) and not force:
        raise ResurrectExistsError(_exists_message(Path(final)))


def swap_into_place(staging: Path, final: Path, *, force: bool) -> Path | None:
    """Move the finished staging copy to `final` (normally `resurrected/`).

    `os.replace` cannot replace a non-empty folder on Windows, so an existing
    `final` is first renamed to `<final>.old`, then the staging copy is renamed
    to `final`, then the old copy is deleted. Every step is a rename inside one
    parent folder, so each one is atomic.

    On failure, the previous `final` is put back (renamed from `<final>.old` if
    it had been moved), the staging copy is removed, and `StagingWriteError` is
    raised. Without `force`, an existing `final` raises `ResurrectExistsError`
    and nothing is touched.

    Returns the `<final>.old` path if the swap succeeded but the old copy could
    not be deleted (for example a file in it is still open), otherwise `None`.
    A leftover `<final>.old` is deleted by the next forced swap.
    """
    staging = Path(staging)
    final = Path(final)
    if staging.parent.resolve() != final.parent.resolve():
        raise ValueError(f"{staging} and {final} must be in the same folder for an atomic rename")
    if not staging.is_dir() or _is_link(staging):
        raise ValueError(f"Staging copy {staging} is missing or not a folder")

    had_previous = os.path.lexists(final)
    if had_previous and not force:
        raise ResurrectExistsError(_exists_message(final))
    backup = final.with_name(final.name + BACKUP_SUFFIX)

    try:
        if had_previous:
            # Only removed when the user agreed (--force) to replace an even newer copy.
            remove_tree(backup)
            _with_retry(lambda: os.replace(final, backup))
        _with_retry(lambda: os.replace(staging, final))
    except OSError as exc:
        restore_note = ""
        if had_previous and not os.path.lexists(final) and os.path.lexists(backup):
            try:
                _with_retry(lambda: os.replace(backup, final))
            except OSError:
                restore_note = (
                    f" The previous copy could not be moved back and is at {backup}; "
                    f"rename it to {final.name} to restore it."
                )
        discard_staging(staging)
        kept = f" The previous {final.name}/ was kept." if had_previous and not restore_note else ""
        raise StagingWriteError(
            f"Could not move the finished copy into {final}: {exc}.{kept}{restore_note} "
            f"Close any program that has files open in {final.parent} (OneDrive sync can "
            "lock files for a moment), then run resurrect again."
        ) from exc

    if had_previous:
        try:
            remove_tree(backup)
        except OSError:
            return backup
    return None
