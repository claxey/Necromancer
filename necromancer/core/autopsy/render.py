"""Render an `AutopsyReport` as Markdown. Pure function: same report, same text."""

import re
from datetime import UTC

from necromancer.core.autopsy.models import AutopsyReport, Dependency, Finding

STATUS_LABEL = {
    "alive": "✅ alive",
    "outdated": "⚠️ outdated",
    "dead": "💀 dead",
    "unknown": "❔ unknown",
}
LEVEL_ICON = {"Low": "🟢", "Medium": "🟡", "High": "🟠", "Critical": "🔴"}
EMPTY = "None found."

_HEADING = re.compile(r"^(\s{0,3})(#)")
_SETEXT_UNDERLINE = re.compile(r"^\s{0,3}(=+|-+)\s*$")


def cell(value: object) -> str:
    """A Markdown table cell: pipes escaped, line breaks flattened."""
    if value is None or value == "":
        return "-"
    text = str(value).replace("\r", " ").replace("\n", " ").replace("|", "\\|")
    return text.strip() or "-"


def escape_summary(text: str) -> str:
    """Keep LLM text from adding report sections: escape headings and setext underlines."""
    lines = []
    for line in text.splitlines():
        if _HEADING.match(line):
            line = _HEADING.sub(r"\1\\\2", line, count=1)
        elif _SETEXT_UNDERLINE.match(line):
            line = "\\" + line.lstrip()
        lines.append(line)
    return "\n".join(lines).strip()


def _plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def _dependencies(deps: list[Dependency]) -> list[str]:
    if not deps:
        return [EMPTY]
    rows = [
        "| Name | Declared | Latest | Status | Manifest | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for dep in sorted(deps, key=lambda d: (d.manifest, d.name.lower())):
        rows.append(
            f"| {cell(dep.name)} | {cell(dep.declared)} | {cell(dep.latest)} "
            f"| {STATUS_LABEL[dep.status]} | {cell(dep.manifest)} | {cell(dep.reason)} |"
        )
    return rows


def _findings(findings: list[Finding]) -> list[str]:
    if not findings:
        return [EMPTY]
    files = {f.path for f in findings}
    lines = [
        f"{_plural(len(findings), 'finding', 'findings')} in "
        f"{_plural(len(files), 'file', 'files')}.",
        "",
        "| File | Line | Pattern | Problem | Replacement | Severity |",
        "|---|---|---|---|---|---|",
    ]
    for f in sorted(findings, key=lambda f: (f.path, f.line, f.rule_id)):
        lines.append(
            f"| {cell(f.path)} | {f.line} | `{cell(f.pattern).replace('`', '')}` "
            f"| {cell(f.message)} | {cell(f.replacement)} | {f.severity} |"
        )
    return lines


def render_markdown(report: AutopsyReport) -> str:
    risk = report.risk
    generated = report.generated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    out = [
        f"# 🪦 Autopsy Report: {cell(report.project)}",
        "",
        f"- **Source:** {cell(report.source)}",
        f"- **Generated:** {generated}",
        f"- **Overall risk:** {LEVEL_ICON[risk.level]} {risk.level}",
        "",
        "## Summary",
        "",
    ]
    if report.summary:
        out += [
            escape_summary(report.summary),
            "",
            "_Written by an LLM from the repository's own files. Check it before relying on it._",
        ]
    else:
        reason = report.summary_error or "no LLM provider was available"
        out.append(f"_Summary unavailable: {cell(reason)}_")
    out += ["", "## Dependencies", "", *_dependencies(report.dependencies)]
    out += ["", "## Deprecated and Removed Usage", "", *_findings(report.findings)]
    out += ["", "## Overall Risk", "", f"**{risk.level}** (score {risk.score})", ""]
    out += [f"- {reason}" for reason in risk.reasons]
    return "\n".join(out) + "\n"
