"""Run one sandbox child process with a timeout, an output cap, and a tree kill.

Every sandbox child process (venv creation, `pip install`, the test run) goes
through `run_sandboxed`, so the environment allowlist, the timeout, and the
output cap apply the same way to all of them.

The child gets exactly the `env` mapping it is given (the caller builds it with
`sandbox/env.py`; `os.environ` is never merged in), closed standard input, and
no shell. Standard output and standard error share one pipe. A daemon thread
reads that pipe in chunks into a buffer that keeps at most `max_output_bytes`
bytes (the first bytes; anything after the cap is read and discarded so the
child never blocks on a full pipe).

When the timeout passes or the output goes over the cap, the whole process
tree is ended: `taskkill /T /F` on Windows (the child is started in a new
process group), `os.killpg` on other platforms (the child is started in its
own session, so its process group id equals its pid). The child is then
reaped. This is a best-effort limit on runaway processes, not an isolation
boundary.
"""

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from pydantic import BaseModel

CHUNK_SIZE = 64 * 1024
# How long to wait for a killed child to be reaped before a direct kill.
REAP_TIMEOUT = 5.0
# How long `taskkill` itself may run.
TASKKILL_TIMEOUT = 10.0
# After the child exits on its own, how long to wait for the pipe to close.
# A descendant that inherited the pipe can keep it open after the child dies.
EXIT_DRAIN_GRACE = 2.0
# How long to wait for the reader thread after the tree is ended.
READER_JOIN_TIMEOUT = 2.0
# How often the main thread checks whether the child has exited.
POLL_INTERVAL = 0.05

_WINDOWS = sys.platform == "win32"


class SandboxResult(BaseModel):
    returncode: int | None  # None if the child was killed before it exited
    output: str  # combined stdout and stderr, at most max_output_bytes bytes before decoding
    truncated: bool  # output past the cap was discarded
    timed_out: bool  # the timeout ended the run
    output_limit_hit: bool  # the output cap ended the run
    duration_seconds: float


class _Capture:
    """Pipe reader state shared between the reader thread and the main thread."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self.buffer = bytearray()
        self.lock = threading.Lock()
        self.limit_hit = threading.Event()
        self.eof = threading.Event()

    def read_all(self, fd: int) -> None:
        try:
            while True:
                try:
                    chunk = os.read(fd, CHUNK_SIZE)
                except OSError:
                    break
                if not chunk:
                    break
                with self.lock:
                    room = self.max_bytes - len(self.buffer)
                    if room > 0:
                        self.buffer += chunk[:room]
                    if len(chunk) > room:
                        self.limit_hit.set()
        finally:
            self.eof.set()

    def text(self) -> str:
        with self.lock:
            data = bytes(self.buffer)
        return data.decode("utf-8", errors="replace")


def _taskkill_path() -> str:
    # Taken from the parent's environment, never the child's PATH.
    root = os.environ.get("SYSTEMROOT") or r"C:\Windows"
    return str(Path(root) / "System32" / "taskkill.exe")


def _kill_tree(proc: subprocess.Popen) -> None:
    """End the child and its descendants. Call only while the child is unreaped."""
    if _WINDOWS:
        # Only while unreaped: a reaped pid may already belong to another process.
        if proc.poll() is not None:
            return
        try:
            result = subprocess.run(
                [_taskkill_path(), "/T", "/F", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=TASKKILL_TIMEOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
            ok = result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if not ok:
            _kill_direct(proc)
    else:
        _killpg(proc.pid)
        _kill_direct(proc)


def _killpg(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except OSError:  # group already gone, or not ours
        pass


def _kill_direct(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
    except OSError:
        pass


def _reap(proc: subprocess.Popen) -> None:
    try:
        proc.wait(timeout=REAP_TIMEOUT)
    except subprocess.TimeoutExpired:
        _kill_direct(proc)
        try:
            proc.wait(timeout=REAP_TIMEOUT)
        except subprocess.TimeoutExpired:
            pass


def run_sandboxed(
    argv: list[str],
    *,
    env: dict[str, str],
    cwd: Path,
    timeout: float,
    max_output_bytes: int,
) -> SandboxResult:
    """Run `argv` once and return its exit code and capped combined output.

    Raises ValueError for an empty `argv`, a missing `cwd`, a non-positive
    `timeout`, or a `max_output_bytes` below 1. An OSError from starting the
    process (for example, a missing executable) propagates. On
    KeyboardInterrupt (or any other exception) the process tree is ended
    before the exception is re-raised.
    """
    if not argv:
        raise ValueError("run_sandboxed needs a non-empty argv")
    cwd = Path(cwd)
    if not cwd.is_dir():
        raise ValueError(f"sandbox working directory does not exist: {cwd}")
    if timeout <= 0:
        raise ValueError(f"timeout must be positive, got {timeout}")
    if max_output_bytes < 1:
        raise ValueError(f"max_output_bytes must be at least 1, got {max_output_bytes}")

    if _WINDOWS:
        platform_kwargs: dict = {
            "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        }
    else:
        platform_kwargs = {"start_new_session": True}

    capture = _Capture(max_output_bytes)
    start = time.monotonic()
    proc = subprocess.Popen(
        list(argv),
        env=dict(env),
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        shell=False,
        **platform_kwargs,
    )
    reader = threading.Thread(
        target=capture.read_all, args=(proc.stdout.fileno(),), daemon=True
    )
    timed_out = False
    limit_hit = False
    killed = False
    try:
        reader.start()
        deadline = start + timeout
        exited_at: float | None = None
        while True:
            if capture.limit_hit.is_set():
                limit_hit = True
                break
            now = time.monotonic()
            if proc.poll() is not None:
                if capture.eof.is_set():
                    break
                exited_at = now if exited_at is None else exited_at
                if now - exited_at >= EXIT_DRAIN_GRACE:
                    # The child is gone but a descendant still holds the pipe.
                    if not _WINDOWS:
                        _killpg(proc.pid)
                    break
            if now >= deadline:
                timed_out = True
                break
            capture.limit_hit.wait(min(POLL_INTERVAL, max(deadline - now, 0.0)))

        if (timed_out or limit_hit) and proc.poll() is None:
            killed = True
            _kill_tree(proc)
        _reap(proc)
    except BaseException:
        _kill_tree(proc)
        _reap(proc)
        raise
    finally:
        reader.join(timeout=READER_JOIN_TIMEOUT)
        if not reader.is_alive():
            proc.stdout.close()

    duration = time.monotonic() - start
    with capture.lock:
        truncated = capture.limit_hit.is_set()
    return SandboxResult(
        returncode=None if killed else proc.returncode,
        output=capture.text(),
        truncated=truncated,
        timed_out=timed_out,
        output_limit_hit=limit_hit,
        duration_seconds=duration,
    )
