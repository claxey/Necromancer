"""Tests for the sandbox environment allowlist (`resurrect/sandbox/env.py`)."""

import json
import os
import secrets
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from necromancer.core.config import load_settings
from necromancer.core.errors import SandboxCreationError
from necromancer.core.resurrect.sandbox.env import UNREACHABLE_PROXY, allowlist, build_env
from necromancer.core.resurrect.sandbox.proc import run_sandboxed
from necromancer.core.resurrect.sandbox.venv import create_venv, remove_venv

PLATFORMS = ("win32", "linux")
STEPS = (False, True)

COMMON = {
    "PATH",
    "PYTHONIOENCODING",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONNOUSERSITE",
    "PIP_DISABLE_PIP_VERSION_CHECK",
    "PIP_NO_INPUT",
}
WINDOWS_KEYS = COMMON | {
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "HOME",
    "APPDATA",
    "LOCALAPPDATA",
}
POSIX_KEYS = COMMON | {"HOME", "TMPDIR", "LANG", "LC_ALL"}
TEST_STEP_KEYS = {
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
    "PIP_NO_INDEX",
}
PROXY_KEYS = TEST_STEP_KEYS - {"NO_PROXY", "no_proxy", "PIP_NO_INDEX"}


def _expected_keys(platform: str, test_step: bool) -> set[str]:
    base = WINDOWS_KEYS if platform == "win32" else POSIX_KEYS
    return base | TEST_STEP_KEYS if test_step else base


def _build(tmp_path: Path, platform: str, test_step: bool) -> dict[str, str]:
    return build_env(
        venv_scripts_dir=tmp_path / "venv" / "bin",
        tmp_home=tmp_path / "home",
        test_step=test_step,
        platform=platform,
    )


@pytest.fixture
def planted(monkeypatch) -> dict[str, str]:
    """Plant secrets and parent settings that must never reach a child."""
    values = {
        "GROQ_API_KEY": "gsk-canary-groq-" + secrets.token_hex(8),
        "GEMINI_API_KEY": "canary-gemini-" + secrets.token_hex(8),
        "NECROMANCER_GROQ_MODEL": "canary-model-" + secrets.token_hex(8),
        "NECROMANCER_TEST_SECRET": secrets.token_hex(16),
        "AWS_SECRET_ACCESS_KEY": "canary-aws-" + secrets.token_hex(8),
        "GITHUB_TOKEN": "ghp_canary" + secrets.token_hex(8),
        "HTTP_PROXY": "http://canary-proxy.invalid:3128",
        "https_proxy": "http://canary-proxy-lower.invalid:3128",
        "NO_PROXY": "canary-no-proxy.invalid",
        "PIP_INDEX_URL": "https://canary-index.invalid/simple",
        "PIP_EXTRA_INDEX_URL": "https://user:canary-pass@index.invalid/simple",
        "PYTHONPATH": "/canary/pythonpath",
        "PYTHONSTARTUP": "/canary/startup.py",
        "CANARY_RANDOM_" + secrets.token_hex(4).upper(): secrets.token_hex(16),
    }
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    return values


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("test_step", STEPS)
def test_key_set_is_exactly_the_allowlist(tmp_path, platform, test_step):
    env = _build(tmp_path, platform, test_step)
    assert set(env) == _expected_keys(platform, test_step)
    assert set(env) == allowlist(test_step=test_step, platform=platform)
    assert all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())


@pytest.mark.parametrize("platform", PLATFORMS)
@pytest.mark.parametrize("test_step", STEPS)
def test_planted_names_and_values_never_appear(tmp_path, planted, platform, test_step):
    env = _build(tmp_path, platform, test_step)
    assert set(env) == _expected_keys(platform, test_step)
    assert not any(k.startswith("NECROMANCER_") for k in env)
    for name in ("GROQ_API_KEY", "GEMINI_API_KEY", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN",
                 "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PYTHONPATH", "PYTHONSTARTUP"):
        assert name not in env
    for value in planted.values():
        assert not any(value in v for v in env.values()), value


@pytest.mark.parametrize("platform", PLATFORMS)
def test_install_step_has_no_proxy_or_index_settings(tmp_path, planted, platform):
    env = _build(tmp_path, platform, test_step=False)
    assert not (set(env) & TEST_STEP_KEYS)
    assert not any(k.upper().endswith("_PROXY") for k in env)
    assert {k for k in env if k.startswith("PIP_")} == {
        "PIP_DISABLE_PIP_VERSION_CHECK",
        "PIP_NO_INPUT",
    }


@pytest.mark.parametrize("platform", PLATFORMS)
def test_test_step_points_proxies_at_closed_port(tmp_path, planted, platform):
    env = _build(tmp_path, platform, test_step=True)
    assert UNREACHABLE_PROXY == "http://127.0.0.1:9"
    for name in PROXY_KEYS:
        assert env[name] == UNREACHABLE_PROXY
    assert env["NO_PROXY"] == "" and env["no_proxy"] == ""
    assert env["PIP_NO_INDEX"] == "1"


@pytest.mark.parametrize("test_step", STEPS)
def test_python_and_pip_values(tmp_path, test_step):
    for platform in PLATFORMS:
        env = _build(tmp_path, platform, test_step)
        assert env["PYTHONIOENCODING"] == "utf-8"
        assert env["PYTHONDONTWRITEBYTECODE"] == "1"
        assert env["PYTHONNOUSERSITE"] == "1"
        assert env["PIP_DISABLE_PIP_VERSION_CHECK"] == "1"
        assert env["PIP_NO_INPUT"] == "1"


def test_windows_path_home_and_system_vars(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", r"C:\canary\poisoned")
    monkeypatch.setenv("SYSTEMROOT", r"D:\WinRoot")
    monkeypatch.delenv("COMSPEC", raising=False)
    env = _build(tmp_path, "win32", test_step=False)
    scripts = str(tmp_path / "venv" / "bin")
    assert env["PATH"] == scripts + r";C:\Windows\System32;C:\Windows;C:\Windows\System32\Wbem"
    assert "canary" not in env["PATH"]
    home = str(tmp_path / "home")
    for name in ("TEMP", "TMP", "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        assert env[name] == home
    # Named system variables are copied from the parent, with a fixed fallback.
    assert env["SYSTEMROOT"] == r"D:\WinRoot"
    assert env["COMSPEC"] == r"C:\Windows\System32\cmd.exe"


def test_windows_system_vars_fall_back_when_unset(tmp_path, monkeypatch):
    for name in ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT"):
        monkeypatch.delenv(name, raising=False)
    env = _build(tmp_path, "win32", test_step=True)
    assert env["SYSTEMROOT"] == r"C:\Windows"
    assert env["SYSTEMDRIVE"] == "C:"
    assert env["WINDIR"] == r"C:\Windows"
    assert env["COMSPEC"] == r"C:\Windows\System32\cmd.exe"
    assert ".EXE" in env["PATHEXT"].split(";")


def test_posix_path_home_and_locale(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "/canary/poisoned")
    monkeypatch.setenv("LANG", "xx_CANARY.UTF-8")
    monkeypatch.setenv("SYSTEMROOT", r"C:\Windows")
    env = _build(tmp_path, "linux", test_step=False)
    assert env["PATH"] == str(tmp_path / "venv" / "bin") + ":/usr/bin:/bin"
    assert env["HOME"] == env["TMPDIR"] == str(tmp_path / "home")
    assert env["LANG"] == env["LC_ALL"] == "C.UTF-8"
    assert "SYSTEMROOT" not in env


def test_build_env_does_not_touch_disk(tmp_path):
    _build(tmp_path, "win32", test_step=True)
    _build(tmp_path, "linux", test_step=True)
    assert list(tmp_path.iterdir()) == []


def test_default_platform_matches_running_os(tmp_path):
    env = build_env(venv_scripts_dir=tmp_path, tmp_home=tmp_path, test_step=False)
    expected = "win32" if os.name == "nt" else "linux"
    assert set(env) == _expected_keys(expected, False)


# --- Property 5 -------------------------------------------------------------

# Every name build_env can emit on either platform or step, upper-cased. Planted
# names that match one of these case-insensitively are excluded: build_env sets
# those names itself, and on Windows it forwards the parent's SYSTEMROOT,
# SYSTEMDRIVE, WINDIR, COMSPEC, and PATHEXT by design.
_ALLOWLISTED_UPPER = frozenset(
    name.upper()
    for platform in PLATFORMS
    for step in STEPS
    for name in allowlist(test_step=step, platform=platform)
)
_NAME_CHARS = st.characters(codec="utf-8", exclude_characters="=\x00")
_IDENT_CHARS = st.sampled_from("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_")
# The marker keeps a planted value from being a substring of a fixed value
# (a bare "1" would match PYTHONNOUSERSITE=1) or of the fixed paths below.
_SECRET_MARKER = "SECRET-"
_SCRIPTS_DIR = Path("sandbox-venv") / "Scripts"
_TMP_HOME = Path("sandbox-home")


@st.composite
def _mixed_case(draw, names: st.SearchStrategy[str]) -> str:
    name = draw(names)
    flips = draw(st.lists(st.booleans(), min_size=len(name), max_size=len(name)))
    return "".join(c.swapcase() if flip else c for c, flip in zip(name, flips, strict=True))


_planted_name = st.one_of(
    st.text(_NAME_CHARS, min_size=1, max_size=20),
    st.text(_IDENT_CHARS, max_size=12).map(lambda s: "NECROMANCER_" + s),
    st.sampled_from(["GROQ_API_KEY", "GEMINI_API_KEY"]),
)
_planted_names = _mixed_case(_planted_name).filter(lambda n: n.upper() not in _ALLOWLISTED_UPPER)
_secret_value = st.text(
    st.characters(codec="utf-8", exclude_characters="\x00"), max_size=30
).map(lambda s: _SECRET_MARKER + s)


# Feature: resurrect, Property 5: The sandbox environment never contains a planted secret
@settings(max_examples=100)
@given(
    extra=st.dictionaries(_planted_names, _secret_value, max_size=8),
    groq=_secret_value,
    gemini=_secret_value,
    platform=st.sampled_from(PLATFORMS),
    test_step=st.sampled_from(STEPS),
)
def test_property_planted_secrets_never_reach_the_sandbox_env(
    extra, groq, gemini, platform, test_step
):
    """No planted name or value appears in build_env output.

    Planted names are arbitrary text (no '=' or NUL), `NECROMANCER_*` names,
    and the two API key names, in mixed case. Names equal to an allowlisted
    name, compared case-insensitively, are excluded because build_env emits or
    (for the five Windows system variables) forwards them by design. Names are
    compared case-insensitively on the win32 branch, as Windows does.

    **Validates: Requirements 7.1, 7.2, 7.3**
    """
    planted = {"GROQ_API_KEY": groq, "GEMINI_API_KEY": gemini, **extra}
    with pytest.MonkeyPatch.context() as mp:
        for name, value in planted.items():
            mp.setenv(name, value)
        env = build_env(
            venv_scripts_dir=_SCRIPTS_DIR,
            tmp_home=_TMP_HOME,
            test_step=test_step,
            platform=platform,
        )

    assert set(env) == allowlist(test_step=test_step, platform=platform)
    if platform == "win32":
        assert not {k.upper() for k in env} & {n.upper() for n in planted}
        assert not any(k.upper().startswith("NECROMANCER_") for k in env)
    else:
        assert not set(env) & set(planted)
        assert not any(k.startswith("NECROMANCER_") for k in env)
    for value in planted.values():
        assert not any(value in v for v in env.values()), value


# --- Canary test: real venv, real build_env, real run_sandboxed --------------

# Three lines, stdlib only, no network: write the child's environment to the
# file named on the command line and print it too.
CANARY_SCRIPT = """\
import json, os, sys
json.dump(dict(os.environ), open(sys.argv[1], "w", encoding="utf-8"))
print(json.dumps(dict(os.environ)))
"""
# Added by the Windows venv launcher; its value is the base interpreter path.
VENV_LAUNCHER_VAR = "__PYVENV_LAUNCHER__"


def _canary(label: str) -> str:
    return f"canary-{label}-{secrets.token_hex(16)}"


@pytest.mark.subprocess
def test_canary_secrets_never_reach_a_real_sandbox_child(
    require_subprocess, tmp_path, monkeypatch
):
    """Plant secrets in the parent's environment and in a parent-folder `.env`,
    run a real child through `run_sandboxed`, and check the child saw none.

    **Validates: Requirements 7.3, 7.4, 7.5, 7.7, 7.8, 18.7**
    """
    extra_name = "CANARY_EXTRA_" + secrets.token_hex(4).upper()
    env_canaries = {
        "GROQ_API_KEY": _canary("groq"),
        "GEMINI_API_KEY": _canary("gemini"),
        "NECROMANCER_GROQ_MODEL": _canary("model"),
        "NECROMANCER_TEST_SECRET": _canary("necro"),
        extra_name: _canary("extra"),
    }
    dotenv_canaries = {
        "GROQ_API_KEY": _canary("dotenv-groq"),
        "GEMINI_API_KEY": _canary("dotenv-gemini"),
        "CANARY_DOTENV": _canary("dotenv"),
        "NECROMANCER_OLLAMA_MODEL": _canary("dotenv-ollama"),
    }
    for name, value in env_canaries.items():
        monkeypatch.setenv(name, value)
    parent = tmp_path / "parent"
    parent.mkdir()
    (parent / ".env").write_text(
        "".join(f"{k}={v}\n" for k, v in dotenv_canaries.items()), encoding="utf-8"
    )
    # The parent's working directory holds the planted .env, so the real
    # project .env is never read.
    monkeypatch.chdir(parent)

    # The parent really does see the planted secrets, so the checks below are
    # not vacuous: real environment values win, and the .env file is read.
    parent_settings = load_settings()
    assert parent_settings.groq_api_key is not None
    assert parent_settings.groq_api_key.get_secret_value() == env_canaries["GROQ_API_KEY"]
    assert parent_settings.groq_model == env_canaries["NECROMANCER_GROQ_MODEL"]
    assert parent_settings.ollama_model == dotenv_canaries["NECROMANCER_OLLAMA_MODEL"]
    assert os.environ["GEMINI_API_KEY"] == env_canaries["GEMINI_API_KEY"]

    planted_names = set(env_canaries) | set(dotenv_canaries)
    planted_values = set(env_canaries.values()) | set(dotenv_canaries.values())

    staging = tmp_path / "staging"
    staging.mkdir()
    script = staging / "dump_env.py"
    script.write_text(CANARY_SCRIPT, encoding="utf-8")
    assert not any(p.name.casefold().startswith(".env") for p in staging.iterdir())

    try:
        sandbox = create_venv(with_pip=False)
    except SandboxCreationError as exc:
        if isinstance(exc.__cause__, OSError):
            pytest.skip(f"cannot create a virtual environment: {exc}")
        raise

    try:
        for test_step in (False, True):
            env = build_env(
                venv_scripts_dir=sandbox.scripts_dir, tmp_home=sandbox.home, test_step=test_step
            )
            out_file = tmp_path / f"child-env-{test_step}.json"
            result = run_sandboxed(
                [str(sandbox.python), str(script), str(out_file)],
                env=env,
                cwd=staging,
                timeout=60,
                max_output_bytes=200_000,
            )
            assert result.returncode == 0, result.output
            assert not (result.timed_out or result.output_limit_hit or result.truncated)

            child_env = json.loads(out_file.read_text(encoding="utf-8"))
            # Proves the dump is the child's environment, built by build_env.
            assert child_env["PYTHONNOUSERSITE"] == "1"
            assert ("PIP_NO_INDEX" in child_env) is test_step

            # Windows environment names are case-insensitive.
            child_names = {k.upper() for k in child_env}
            allowed = {k.upper() for k in allowlist(test_step=test_step)} | {VENV_LAUNCHER_VAR}
            assert child_names <= allowed, child_names - allowed
            assert not child_names & {n.upper() for n in planted_names}
            assert not any(n.startswith("NECROMANCER_") for n in child_names)

            for value in planted_values:
                assert not any(value in v for v in child_env.values()), value
                assert value not in result.output, value
            for name in planted_names:
                assert name not in result.output, name
            launcher = child_env.get(VENV_LAUNCHER_VAR, "")
            assert "canary" not in launcher.casefold()
    finally:
        remove_venv(sandbox)
