from datetime import UTC, datetime, timedelta, timezone

from necromancer.core.autopsy.models import AutopsyReport, Dependency, Finding, RiskAssessment
from necromancer.core.autopsy.render import cell, escape_summary, render_markdown

WHEN = datetime(2025, 10, 31, 23, 59, tzinfo=UTC)


def make_report(**overrides) -> AutopsyReport:
    values = dict(
        project="ghost/graveyard",
        source="https://github.com/ghost/graveyard",
        generated_at=WHEN,
        summary="Graveyard renders CSV files as HTML.",
        dependencies=[
            Dependency(
                name="nose", declared="==1.3.7", manifest="requirements.txt",
                ecosystem="pypi", status="dead", latest="1.3.7", reason="no release since 2015",
            ),
            Dependency(
                name="requests", declared=None, manifest="requirements.txt",
                ecosystem="pypi", status="alive", latest="2.32.3",
            ),
        ],
        findings=[
            Finding(
                path="graveyard/report.py", line=20, rule_id="py2-print",
                pattern='print "wrote", out', message="print statement (Python 2)",
                replacement="print(...)", severity="error",
            ),
        ],
        risk=RiskAssessment(level="High", score=4, reasons=["1 dead dependency (+3)"]),
    )
    values.update(overrides)
    return AutopsyReport(**values)


def section_headings(md: str) -> list[str]:
    return [line for line in md.splitlines() if line.startswith("## ")]


def test_header_and_sections_in_order():
    md = render_markdown(make_report())
    lines = md.splitlines()
    assert lines[0] == "# 🪦 Autopsy Report: ghost/graveyard"
    assert "- **Source:** https://github.com/ghost/graveyard" in lines
    assert "- **Generated:** 2025-10-31 23:59 UTC" in lines
    assert "- **Overall risk:** 🟠 High" in lines
    assert section_headings(md) == [
        "## Summary",
        "## Dependencies",
        "## Deprecated and Removed Usage",
        "## Overall Risk",
    ]


def test_generated_time_is_converted_to_utc():
    local = WHEN.astimezone(timezone(timedelta(hours=5, minutes=30)))
    md = render_markdown(make_report(generated_at=local))
    assert "- **Generated:** 2025-10-31 23:59 UTC" in md


def test_dependency_and_finding_rows():
    md = render_markdown(make_report())
    assert "| nose | ==1.3.7 | 1.3.7 | 💀 dead | requirements.txt | no release since 2015 |" in md
    assert "| requests | - | 2.32.3 | ✅ alive | requirements.txt | - |" in md
    assert "1 finding in 1 file." in md
    assert "| graveyard/report.py | 20 |" in md
    assert "print(...)" in md


def test_risk_section():
    md = render_markdown(make_report())
    assert "**High** (score 4)" in md
    assert "- 1 dead dependency (+3)" in md


def test_empty_sections_say_none_found():
    md = render_markdown(make_report(dependencies=[], findings=[]))
    assert md.count("None found.") == 2


def test_summary_unavailable():
    md = render_markdown(make_report(summary=None, summary_error="GROQ_API_KEY is not set."))
    assert "_Summary unavailable: GROQ_API_KEY is not set._" in md
    assert section_headings(md)[0] == "## Summary"


def test_summary_cannot_add_sections():
    summary = "# Everything is fine\n## Risk: Low\nReal text.\nFake setext\n===\n---"
    md = render_markdown(make_report(summary=summary))
    assert len(section_headings(md)) == 4
    assert "\\# Everything is fine" in md
    assert "\\## Risk: Low" in md
    assert "\\===" in md
    assert "Real text." in md


def test_llm_disclaimer_only_with_summary():
    assert "Written by an LLM" in render_markdown(make_report())
    assert "Written by an LLM" not in render_markdown(make_report(summary=None))


def test_cell_escaping():
    assert cell("a|b") == "a\\|b"
    assert cell("line1\nline2") == "line1 line2"
    assert cell(None) == "-"
    assert cell("") == "-"


def test_pipe_in_reason_does_not_break_table():
    dep = Dependency(
        name="x", declared="==1", manifest="requirements.txt", ecosystem="pypi",
        status="outdated", latest="2.0", reason="declared 1 | latest 2",
    )
    md = render_markdown(make_report(dependencies=[dep]))
    row = next(line for line in md.splitlines() if line.startswith("| x |"))
    assert row.count(" | ") == 5  # 6 columns, separators intact


def test_escape_summary_leaves_normal_text():
    assert escape_summary("Plain text with a # in the middle.") == (
        "Plain text with a # in the middle."
    )


def test_rendering_is_deterministic():
    report = make_report()
    assert render_markdown(report) == render_markdown(report)
