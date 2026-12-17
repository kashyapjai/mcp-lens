"""GitHub Actions output: inline annotations and a job summary.

With ``--github``, ``lint`` and ``cases`` also print workflow commands such as
``::error title=ML010 delete_note::...``, which GitHub turns into annotations on the
run (and on the file, when there is one), and append a Markdown report to the file
named by ``$GITHUB_STEP_SUMMARY``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from mcp_lens.lint import Severity

LEVELS: Mapping[Severity, str] = {
    Severity.ERROR: "error",
    Severity.WARNING: "warning",
    Severity.INFO: "notice",
}
# Matches `- id: x` (YAML) and `{"id": "x"` (JSON) at the start of a line.
ID_LINE_RE = re.compile(r"""^[\s\-\[{,]*["']?id["']?\s*:\s*["']?([A-Za-z0-9][A-Za-z0-9._-]*)""")


def _escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(text: str) -> str:
    return _escape_data(text).replace(":", "%3A").replace(",", "%2C")


def annotation(
    severity: Severity,
    title: str,
    message: str,
    file: str | None = None,
    line: int | None = None,
) -> str:
    """One workflow command line, escaped as GitHub's docs require."""
    props = []
    if file:
        props.append(f"file={_escape_property(file)}")
        if line:
            props.append(f"line={line}")
    props.append(f"title={_escape_property(title)}")
    return f"::{LEVELS[severity]} {','.join(props)}::{_escape_data(message)}"


def case_lines(path: str | Path) -> dict[str, int]:
    """Map each case id in a suite file to its 1-based line, for annotations."""
    lines: dict[str, int] = {}
    text = Path(path).read_text(encoding="utf-8")
    for number, line in enumerate(text.splitlines(), start=1):
        m = ID_LINE_RE.match(line)
        if m:
            lines.setdefault(m.group(1), number)
    return lines


def _cell(text: str) -> str:
    return text.replace("|", r"\|").replace("\n", " ")


def markdown_table(
    title: str, headline: str, headers: Sequence[str], rows: Iterable[Sequence[str]]
) -> str:
    out = [f"### {title}", "", headline, ""]
    body = [list(r) for r in rows]
    if body:
        out.append("| " + " | ".join(headers) + " |")
        out.append("|" + " --- |" * len(headers))
        out += ["| " + " | ".join(_cell(c) for c in r) + " |" for r in body]
        out.append("")
    return "\n".join(out) + "\n"


def write_summary(markdown: str) -> bool:
    """Append to the job summary. Returns False when not running in GitHub Actions."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return False
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(markdown + "\n")
    return True
