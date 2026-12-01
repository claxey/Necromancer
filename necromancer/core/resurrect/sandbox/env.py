"""Build the environment for sandbox child processes from a fixed allowlist.

`build_env` never copies `os.environ` and never iterates it. Every variable in
the result is named below and given a fixed value, a value derived from the
caller's arguments, or (on Windows only) the parent's value for one of the
five named OS-location variables Python needs to start. Anything else the
parent holds, including API keys, `NECROMANCER_*` settings, proxy settings,
and `PIP_*` settings, is absent by construction.

This is an environment allowlist, not an isolation boundary: code running in
the child can still read any file the user can read.

`build_env` does not touch the disk. The caller creates `tmp_home` before
starting a child process.
"""

import os
import sys
from pathlib import Path

# The only parent values ever read, by name, on Windows. They name fixed OS
# install locations, not secrets. The fallback is used when the parent does
# not set the variable (or sets it empty), so the key set never varies.
WINDOWS_SYSTEM_VARS: dict[str, str] = {
    "SYSTEMROOT": r"C:\Windows",
    "SYSTEMDRIVE": "C:",
    "WINDIR": r"C:\Windows",
    "COMSPEC": r"C:\Windows\System32\cmd.exe",
    "PATHEXT": ".COM;.EXE;.BAT;.CMD;.VBS;.VBE;.JS;.JSE;.WSF;.WSH;.MSC",
}

# Fixed PATH tails, never copied from the parent PATH.
WINDOWS_PATH_TAIL = r"C:\Windows\System32;C:\Windows;C:\Windows\System32\Wbem"
POSIX_PATH_TAIL = "/usr/bin:/bin"

# Set the same way on every platform.
PYTHON_PIP_VARS: dict[str, str] = {
    "PYTHONIOENCODING": "utf-8",
    "PYTHONDONTWRITEBYTECODE": "1",
    "PYTHONNOUSERSITE": "1",
    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    "PIP_NO_INPUT": "1",
}

WINDOWS_HOME_VARS = ("TEMP", "TMP", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA")
POSIX_HOME_VARS = ("HOME", "TMPDIR")
POSIX_LOCALE = "C.UTF-8"

# A closed local port: connections are refused at once instead of hanging.
UNREACHABLE_PROXY = "http://127.0.0.1:9"

# Test step only. Both casings, because HTTP libraries differ in which they read.
TEST_STEP_VARS: dict[str, str] = {
    "HTTP_PROXY": UNREACHABLE_PROXY,
    "HTTPS_PROXY": UNREACHABLE_PROXY,
    "ALL_PROXY": UNREACHABLE_PROXY,
    "http_proxy": UNREACHABLE_PROXY,
    "https_proxy": UNREACHABLE_PROXY,
    "all_proxy": UNREACHABLE_PROXY,
    "NO_PROXY": "",
    "no_proxy": "",
    "PIP_NO_INDEX": "1",
}

WINDOWS_ALLOWLIST = frozenset(
    {"PATH", *WINDOWS_SYSTEM_VARS, *WINDOWS_HOME_VARS, *PYTHON_PIP_VARS}
)
POSIX_ALLOWLIST = frozenset(
    {"PATH", "LANG", "LC_ALL", *POSIX_HOME_VARS, *PYTHON_PIP_VARS}
)


def _is_windows(platform: str | None) -> bool:
    return (sys.platform if platform is None else platform) == "win32"


def allowlist(*, test_step: bool, platform: str | None = None) -> frozenset[str]:
    """Return the exact set of names `build_env` produces for this platform and step."""
    base = WINDOWS_ALLOWLIST if _is_windows(platform) else POSIX_ALLOWLIST
    return base | frozenset(TEST_STEP_VARS) if test_step else base


def _windows_system_value(name: str) -> str:
    # Read one named variable; os.environ is never iterated.
    value = os.environ.get(name)
    return value if value else WINDOWS_SYSTEM_VARS[name]


def build_env(
    *,
    venv_scripts_dir: Path,
    tmp_home: Path,
    test_step: bool,
    platform: str | None = None,
) -> dict[str, str]:
    """Return the full environment for one sandbox child process.

    `platform` defaults to `sys.platform`; tests pass `"win32"` or `"linux"`
    to cover both branches on any machine.
    """
    scripts = str(venv_scripts_dir)
    home = str(tmp_home)
    env: dict[str, str] = {}

    if _is_windows(platform):
        env["PATH"] = scripts + ";" + WINDOWS_PATH_TAIL
        for name in WINDOWS_SYSTEM_VARS:
            env[name] = _windows_system_value(name)
        for name in WINDOWS_HOME_VARS:
            env[name] = home
    else:
        env["PATH"] = scripts + ":" + POSIX_PATH_TAIL
        for name in POSIX_HOME_VARS:
            env[name] = home
        env["LANG"] = POSIX_LOCALE
        env["LC_ALL"] = POSIX_LOCALE

    env.update(PYTHON_PIP_VARS)
    if test_step:
        env.update(TEST_STEP_VARS)
    return env
