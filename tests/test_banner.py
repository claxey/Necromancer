import io
from pathlib import Path

import pytest
from typer.testing import CliRunner

from necromancer.cli import banner, main
from necromancer.core.config import Settings

LOGO_FILE = Path(__file__).resolve().parent.parent / "logo.txt"
runner = CliRunner()


# ---------- the art and the frame ----------


def test_art_matches_logo_file():
    lines = LOGO_FILE.read_text(encoding="utf-8").splitlines()
    art_in_file = [line.rstrip() for line in lines if "#" in line]
    assert [line.rstrip() for line in banner.LOGO_ART] == art_in_file


@pytest.mark.parametrize("unicode", [True, False])
def test_frame_edges_line_up(unicode):
    lines = banner.frame_lines(unicode=unicode)
    assert len({len(line) for line in lines}) == 1


def test_unicode_frame_content():
    text = banner.render_banner(unicode=True)
    assert "╔" in text and "╝" in text
    assert "N E C R O M A N C E R" in text
    assert "— MAKE THE DEAD RISE —" in text
    assert banner.LOGO_ART[0].rstrip() in text


def test_ascii_frame_is_pure_ascii():
    text = banner.render_banner(unicode=False)
    text.encode("ascii")  # raises if anything non-ASCII slipped in
    assert "N E C R O M A N C E R" in text
    assert "-- MAKE THE DEAD RISE --" in text


def test_frame_is_centred_under_the_art():
    text = banner.render_banner()
    frame_top = next(line for line in text.splitlines() if "╔" in line)
    art_width = max(len(line.rstrip()) for line in banner.LOGO_ART)
    left = len(frame_top) - len(frame_top.lstrip())
    right = art_width - len(frame_top)
    assert abs(left - right) <= 1


# ---------- picking the frame for the stream ----------


class Stream(io.StringIO):
    def __init__(self, encoding):
        super().__init__()
        self._encoding = encoding

    @property
    def encoding(self):
        return self._encoding


def test_cp1252_stream_gets_ascii_frame():
    # Redirected output on Windows commonly uses cp1252, which has no box characters.
    stream = Stream("cp1252")
    banner.print_banner(stream)
    out = stream.getvalue()
    assert "+====" in out and "╔" not in out
    out.encode("cp1252")


def test_utf8_stream_gets_unicode_frame():
    stream = Stream("utf-8")
    banner.print_banner(stream)
    assert "╔" in stream.getvalue()


def test_unknown_encoding_falls_back_to_ascii():
    assert banner.can_encode("╔", Stream("not-a-real-codec")) is False


# ---------- colour ----------


def test_gradient_runs_green_to_purple():
    colours = banner.gradient(len(banner.LOGO_ART))
    assert len(colours) == len(banner.LOGO_ART)
    assert colours[0] == "#39ff14"  # ectoplasm green
    assert colours[-1] == "#8a2be2"  # purple
    assert len(set(colours)) > 10  # an actual gradient, not two blocks


def test_gradient_edge_cases():
    assert banner.gradient(1) == ["#39ff14"]
    assert banner.gradient(2) == ["#39ff14", "#8a2be2"]


def test_styled_banner_has_same_text_as_plain():
    for unicode in (True, False):
        styled = banner.styled_banner(unicode=unicode).plain
        assert styled.strip("\n") == banner.render_banner(unicode=unicode).strip("\n")


def test_each_art_line_gets_its_gradient_colour():
    text = banner.styled_banner()
    colours = banner.gradient(len(banner.LOGO_ART))
    art_spans = [str(s.style) for s in text.spans][: len(banner.LOGO_ART)]
    assert art_spans == [f"bold {c}" for c in colours]


def test_colour_codes_written_for_a_colour_terminal():
    stream = Stream("utf-8")
    banner.print_banner(stream, force_terminal=True, color_system="truecolor")
    out = stream.getvalue()
    assert "\x1b[1;38;2;57;255;20m" in out  # first art line, bold green
    assert "\x1b[1;38;2;138;43;226m" in out  # purple (last art line and border)
    assert "N E C R O M A N C E R" in out


def test_no_colour_codes_when_not_a_terminal():
    stream = Stream("utf-8")
    banner.print_banner(stream)
    assert "\x1b[" not in stream.getvalue()


def test_no_color_env_is_respected(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    stream = Stream("utf-8")
    banner.print_banner(stream, force_terminal=True, color_system="truecolor")
    out = stream.getvalue()
    assert "38;2;" not in out  # no colours
    assert "N E C R O M A N C E R" in out


# ---------- when the CLI shows it ----------


@pytest.fixture
def banner_on(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "banner_enabled", lambda: True)
    monkeypatch.setattr(main, "get_settings", lambda: Settings(workspaces_dir=tmp_path))


def test_bare_command_shows_banner_then_help(banner_on):
    result = runner.invoke(main.app, [])
    assert result.exit_code == 0
    assert "N E C R O M A N C E R" in result.output
    assert "exhume" in result.output and "autopsy" in result.output
    assert result.output.index("N E C R O M A N C E R") < result.output.index("exhume")


def test_commands_show_banner_first(banner_on):
    result = runner.invoke(main.app, ["autopsy", "nowhere"])
    assert result.exit_code == 1
    assert result.output.index("N E C R O M A N C E R") < result.output.index("Error:")


def test_no_banner_when_not_a_terminal(tmp_path, monkeypatch):
    # CliRunner output is not a terminal, so the real check turns the banner off.
    monkeypatch.setattr(main, "get_settings", lambda: Settings(workspaces_dir=tmp_path))
    result = runner.invoke(main.app, [])
    assert result.exit_code == 0
    assert "N E C R O M A N C E R" not in result.output
    assert "exhume" in result.output


class Tty:
    def isatty(self):
        return True


def test_banner_enabled_rules(monkeypatch):
    monkeypatch.setattr(main.sys, "stderr", Tty())
    monkeypatch.setattr(main, "get_settings", lambda: Settings())
    assert main.banner_enabled() is True

    monkeypatch.setattr(main, "get_settings", lambda: Settings(no_banner=True))
    assert main.banner_enabled() is False


def test_no_banner_setting_from_env():
    assert Settings.from_env({"NECROMANCER_NO_BANNER": "1"}).no_banner is True
    assert Settings.from_env({}).no_banner is False
