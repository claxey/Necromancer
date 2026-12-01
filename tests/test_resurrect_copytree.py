"""Working copy: copy_working_tree exclusions, the repo/ hash check, and the swap."""

import os
import stat
from pathlib import Path

import pytest

from necromancer.core.errors import (
    ResurrectExistsError,
    ResurrectInternalError,
    StagingWriteError,
)
from necromancer.core.resurrect import copytree
from necromancer.core.resurrect.copytree import (
    SKIP_DIRS,
    check_resurrected_target,
    copy_working_tree,
    discard_staging,
    hash_tree,
    is_env_file,
    resurrected_path,
    staging_path,
    swap_into_place,
    verify_tree_unchanged,
)


def _write(path: Path, text: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _snapshot(root: Path) -> dict[str, bytes | None]:
    """Every entry under root (without following links) mapped to its bytes."""
    out: dict[str, bytes | None] = {}
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in dirs + files:
            path = Path(current) / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink() or path.is_dir():
                out[rel] = None
            else:
                out[rel] = path.read_bytes()
    return out


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def _copy(src: Path, dst: Path) -> list[tuple[str, str]]:
    skipped: list[tuple[str, str]] = []
    copy_working_tree(src, dst, on_skip=lambda p, reason: skipped.append((p, reason)))
    return skipped


def _symlink_or_skip(link: Path, target: Path, *, target_is_directory: bool = False) -> None:
    try:
        os.symlink(target, link, target_is_directory=target_is_directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"cannot create symlinks here: {exc}")


def test_copies_ordinary_files_and_keeps_src_unchanged(tmp_path: Path) -> None:
    src, dst = tmp_path / "repo", tmp_path / "resurrected.tmp"
    _write(src / "mod.py", "print 'hi'\n")
    _write(src / "pkg" / "__init__.py", "")
    _write(src / "tests" / "test_mod.py", "def test_x(): pass\n")
    (src / "empty").mkdir()
    before = _snapshot(src)

    assert _copy(src, dst) == []

    assert _files(dst) == {"mod.py", "pkg/__init__.py", "tests/test_mod.py"}
    assert (dst / "empty").is_dir()
    assert (dst / "mod.py").read_text(encoding="utf-8") == "print 'hi'\n"
    assert _snapshot(src) == before


def test_preserves_mtime(tmp_path: Path) -> None:
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / "a.py")
    os.utime(src / "a.py", (1_000_000_000, 1_000_000_000))
    _copy(src, dst)
    assert int((dst / "a.py").stat().st_mtime) == 1_000_000_000


@pytest.mark.parametrize("folder", sorted(SKIP_DIRS))
def test_skips_each_excluded_folder(tmp_path: Path, folder: str) -> None:
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / folder / "inner.py")
    _write(src / "sub" / folder / "nested.py")
    _write(src / "keep.py")
    before = _snapshot(src)

    assert _copy(src, dst) == []

    assert _files(dst) == {"keep.py"}
    assert not (dst / folder).exists()
    assert not (dst / "sub" / folder).exists()
    assert _snapshot(src) == before


def test_similar_folder_names_are_copied(tmp_path: Path) -> None:
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / "builder" / "a.py")
    _write(src / "gitlab" / "b.py")
    _copy(src, dst)
    assert _files(dst) == {"builder/a.py", "gitlab/b.py"}


@pytest.mark.parametrize("name", [".env", ".env.local", ".envrc", ".ENV", ".Env.Production"])
def test_env_files_skipped_and_reported(tmp_path: Path, name: str) -> None:
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / name, "GROQ_API_KEY=canary\n")
    _write(src / "config" / name, "SECRET=canary\n")
    _write(src / "app.py")
    before = _snapshot(src)

    skipped = _copy(src, dst)

    assert sorted(skipped) == sorted([(name, "env_file"), (f"config/{name}", "env_file")])
    assert _files(dst) == {"app.py"}
    assert not any(is_env_file(p.name) for p in dst.rglob("*"))
    assert _snapshot(src) == before


def test_files_merely_containing_env_are_copied(tmp_path: Path) -> None:
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / "env.py")
    _write(src / "example.env")
    _write(src / "dotenv.txt")
    assert _copy(src, dst) == []
    assert _files(dst) == {"env.py", "example.env", "dotenv.txt"}


def test_is_env_file_ignores_case() -> None:
    assert is_env_file(".env")
    assert is_env_file(".ENV.local")
    assert not is_env_file("env")
    assert not is_env_file("x.env")


def test_file_symlink_skipped_and_reported(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    _write(outside, "secret\n")
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / "real.py")
    _symlink_or_skip(src / "link.txt", outside)
    before = _snapshot(src)

    skipped = _copy(src, dst)

    assert skipped == [("link.txt", "symlink")]
    assert _files(dst) == {"real.py"}
    assert not os.path.lexists(dst / "link.txt")
    assert _snapshot(src) == before


def test_directory_symlink_skipped_and_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside_dir"
    _write(outside / "leak.py")
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / "real.py")
    _symlink_or_skip(src / "linked", outside, target_is_directory=True)

    skipped = _copy(src, dst)

    assert skipped == [("linked", "symlink")]
    assert _files(dst) == {"real.py"}
    assert not os.path.lexists(dst / "linked")


def test_refuses_existing_destination(tmp_path: Path) -> None:
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / "a.py")
    _write(dst / "stale.py")
    with pytest.raises(FileExistsError):
        copy_working_tree(src, dst)
    assert _files(dst) == {"stale.py"}


def test_refuses_destination_inside_source(tmp_path: Path) -> None:
    src = tmp_path / "repo"
    _write(src / "a.py")
    before = _snapshot(src)
    with pytest.raises(ValueError):
        copy_working_tree(src, src / "copy")
    assert _snapshot(src) == before


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are Windows-only")
def test_windows_junction_skipped_and_not_followed(tmp_path: Path) -> None:
    import _winapi

    outside = tmp_path / "outside_dir"
    _write(outside / "leak.py")
    src, dst = tmp_path / "repo", tmp_path / "out"
    _write(src / "real.py")
    try:
        _winapi.CreateJunction(str(outside), str(src / "junction"))
    except OSError as exc:
        pytest.skip(f"cannot create a junction here: {exc}")

    skipped = _copy(src, dst)

    assert skipped == [("junction", "symlink")]
    assert _files(dst) == {"real.py"}
    assert not os.path.lexists(dst / "junction")
    assert (outside / "leak.py").exists()


def test_is_junction_false_for_plain_entries(tmp_path: Path) -> None:
    _write(tmp_path / "file.py")
    assert not copytree.is_junction(tmp_path)
    assert not copytree.is_junction(tmp_path / "file.py")
    assert not copytree.is_junction(tmp_path / "missing")


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are Windows-only")
def test_lstat_junction_fallback_matches_is_junction(tmp_path: Path) -> None:
    # The Python 3.11 branch (reparse tag via os.lstat), checked on any version.
    import _winapi

    outside = tmp_path / "outside_dir"
    outside.mkdir()
    _write(tmp_path / "file.py")
    try:
        _winapi.CreateJunction(str(outside), str(tmp_path / "junction"))
    except OSError as exc:
        pytest.skip(f"cannot create a junction here: {exc}")

    cases = {"junction": True, "outside_dir": False, "file.py": False, "missing": False}
    for name, expected in cases.items():
        path = tmp_path / name
        assert copytree._lstat_is_junction(path) is expected, name
        assert copytree.is_junction(path) is expected, name


# --- hash_tree / verify_tree_unchanged -------------------------------------


def _repo_with_everything(root: Path) -> None:
    _write(root / "mod.py", "print 'hi'\n")
    _write(root / ".git" / "HEAD", "ref: refs/heads/main\n")
    _write(root / "__pycache__" / "mod.cpython-312.pyc", "bytecode")
    _write(root / ".env", "SECRET=1\n")
    _write(root / "node_modules" / "x" / "index.js", "1;\n")


def test_hash_tree_skips_nothing(tmp_path: Path) -> None:
    import hashlib

    _repo_with_everything(tmp_path)
    hashes = hash_tree(tmp_path)
    assert set(hashes) == {
        "mod.py",
        ".git/HEAD",
        "__pycache__/mod.cpython-312.pyc",
        ".env",
        "node_modules/x/index.js",
    }
    assert hashes["mod.py"] == hashlib.sha256((tmp_path / "mod.py").read_bytes()).hexdigest()


def test_hash_tree_records_links_without_following(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write(outside / "big.txt")
    root = tmp_path / "repo"
    _write(root / "a.py")
    _symlink_or_skip(root / "linked", outside, target_is_directory=True)
    assert set(hash_tree(root)) == {"a.py", "linked"}


@pytest.mark.skipif(os.name != "nt", reason="directory junctions are Windows-only")
def test_hash_tree_records_junction_without_following(tmp_path: Path) -> None:
    import _winapi

    outside = tmp_path / "outside"
    _write(outside / "big.txt")
    root = tmp_path / "repo"
    _write(root / "a.py")
    try:
        _winapi.CreateJunction(str(outside), str(root / "junction"))
    except OSError as exc:
        pytest.skip(f"cannot create a junction here: {exc}")
    assert set(hash_tree(root)) == {"a.py", "junction"}


@pytest.mark.parametrize("change", ["modify", "add", "remove", "modify_git"])
def test_verify_tree_unchanged_raises_on_any_change(tmp_path: Path, change: str) -> None:
    _repo_with_everything(tmp_path)
    before = hash_tree(tmp_path)
    verify_tree_unchanged(tmp_path, before)  # no change: no error

    if change == "modify":
        (tmp_path / "mod.py").write_text("print('hi')\n", encoding="utf-8")
    elif change == "add":
        _write(tmp_path / "__pycache__" / "new.pyc", "x")
    elif change == "remove":
        (tmp_path / ".env").unlink()
    else:
        (tmp_path / ".git" / "HEAD").write_text("changed\n", encoding="utf-8")

    with pytest.raises(ResurrectInternalError) as info:
        verify_tree_unchanged(tmp_path, before)
    assert "exhume" in str(info.value) and "--force" in str(info.value)


# --- check_resurrected_target / swap_into_place ------------------------------


def _workspace(tmp_path: Path) -> tuple[Path, Path]:
    ws = tmp_path / "ws"
    ws.mkdir()
    return staging_path(ws), resurrected_path(ws)


def test_staging_is_next_to_resurrected(tmp_path: Path) -> None:
    staging, final = _workspace(tmp_path)
    assert staging.parent == final.parent == tmp_path / "ws"
    assert (staging.name, final.name) == ("resurrected.tmp", "resurrected")


def test_existing_resurrected_without_force_refused_before_any_write(tmp_path: Path) -> None:
    staging, final = _workspace(tmp_path)
    _write(final / "old.py", "old\n")
    before_ws = _snapshot(final.parent)

    with pytest.raises(ResurrectExistsError) as info:
        check_resurrected_target(final, force=False)

    assert "--force" in str(info.value)
    assert _snapshot(final.parent) == before_ws
    assert not staging.exists()
    check_resurrected_target(final, force=True)  # allowed with --force


def test_swap_without_force_refuses_and_touches_nothing(tmp_path: Path) -> None:
    staging, final = _workspace(tmp_path)
    _write(final / "old.py", "old\n")
    _write(staging / "new.py", "new\n")
    before_ws = _snapshot(final.parent)

    with pytest.raises(ResurrectExistsError, match="--force"):
        swap_into_place(staging, final, force=False)
    assert _snapshot(final.parent) == before_ws


def test_swap_into_empty_workspace(tmp_path: Path) -> None:
    staging, final = _workspace(tmp_path)
    check_resurrected_target(final, force=False)
    _write(staging / "new.py", "new\n")

    assert swap_into_place(staging, final, force=False) is None

    assert _files(final) == {"new.py"}
    assert not staging.exists()


def test_force_replaces_existing_resurrected(tmp_path: Path) -> None:
    staging, final = _workspace(tmp_path)
    _write(final / "old.py", "old\n")
    _write(final / "sub" / "deep.py", "old\n")
    # Read-only files (git pack files, for example) must not block the delete.
    os.chmod(final / "sub" / "deep.py", stat.S_IREAD)
    _write(staging / "new.py", "new\n")

    assert swap_into_place(staging, final, force=True) is None

    assert _files(final) == {"new.py"}
    assert not staging.exists()
    assert sorted(p.name for p in final.parent.iterdir()) == ["resurrected"]


def test_force_removes_leftover_backup_from_earlier_crash(tmp_path: Path) -> None:
    staging, final = _workspace(tmp_path)
    _write(final / "old.py")
    _write(final.with_name("resurrected.old") / "older.py")
    _write(staging / "new.py")

    swap_into_place(staging, final, force=True)

    assert _files(final) == {"new.py"}
    assert sorted(p.name for p in final.parent.iterdir()) == ["resurrected"]


def test_run_failure_keeps_previous_and_removes_staging(tmp_path: Path) -> None:
    """The orchestration's failure path: discard staging, never touch resurrected/."""
    staging, final = _workspace(tmp_path)
    _write(final / "old.py", "old\n")
    before_final = _snapshot(final)
    _write(staging / "half_done.py", "partial\n")
    os.chmod(staging / "half_done.py", stat.S_IREAD)

    discard_staging(staging)
    discard_staging(staging)  # already gone: still no error

    assert not staging.exists()
    assert _snapshot(final) == before_final


def test_swap_failure_restores_previous_and_removes_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging, final = _workspace(tmp_path)
    _write(final / "old.py", "old\n")
    before_final = _snapshot(final)
    _write(staging / "new.py", "new\n")
    real_replace = os.replace

    def failing_replace(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> None:
        if Path(src) == staging:
            raise OSError(28, "No space left on device")
        real_replace(src, dst)

    monkeypatch.setattr(copytree.os, "replace", failing_replace)

    with pytest.raises(StagingWriteError) as info:
        swap_into_place(staging, final, force=True)

    monkeypatch.undo()
    assert "previous resurrected/ was kept" in str(info.value)
    assert _snapshot(final) == before_final
    assert not staging.exists()
    assert not final.with_name("resurrected.old").exists()


def test_swap_retries_briefly_locked_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging, final = _workspace(tmp_path)
    _write(final / "old.py")
    _write(staging / "new.py")
    real_replace = os.replace
    failures = {"left": 2}

    def flaky_replace(src: os.PathLike[str] | str, dst: os.PathLike[str] | str) -> None:
        if Path(src) == staging and failures["left"]:
            failures["left"] -= 1
            raise PermissionError(13, "The process cannot access the file")
        real_replace(src, dst)

    monkeypatch.setattr(copytree, "RETRY_DELAY_SECONDS", 0)
    monkeypatch.setattr(copytree.os, "replace", flaky_replace)

    swap_into_place(staging, final, force=True)

    monkeypatch.undo()
    assert failures["left"] == 0
    assert _files(final) == {"new.py"}
