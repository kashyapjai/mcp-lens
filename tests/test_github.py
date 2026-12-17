import sys
from pathlib import Path

import pytest

from mcp_lens import github as gh
from mcp_lens.cli import main
from mcp_lens.lint import Severity

TESTS = Path(__file__).parent
WEATHER = str(TESTS / "fixtures" / "weather_server.json")
EXAMPLE = str(TESTS.parent / "examples" / "notes.cases.yaml")
SERVER = str(TESTS / "servers" / "notes_server.py")


def test_annotation_levels_and_escaping() -> None:
    line = gh.annotation(Severity.ERROR, "ML010 a,b:c", "50% done\nnext", file="x.json", line=3)
    assert line == "::error file=x.json,line=3,title=ML010 a%2Cb%3Ac::50%25 done%0Anext"
    assert gh.annotation(Severity.WARNING, "t", "m").startswith("::warning title=t::")
    assert gh.annotation(Severity.INFO, "t", "m").startswith("::notice ")


def test_line_is_ignored_without_file() -> None:
    assert gh.annotation(Severity.ERROR, "t", "m", line=4) == "::error title=t::m"


def test_case_lines(tmp_path: Path) -> None:
    lines = gh.case_lines(EXAMPLE)
    assert lines["save-groceries"] < lines["no-tool-for-thanks"]
    text = Path(EXAMPLE).read_text().splitlines()
    assert "save-groceries" in text[lines["save-groceries"] - 1]
    js = tmp_path / "s.json"
    js.write_text('{"cases": [\n  {"id": "first", "prompt": "p"},\n  {"id": "second"}]}')
    assert gh.case_lines(js) == {"first": 2, "second": 3}


def test_markdown_table_escapes_pipes() -> None:
    md = gh.markdown_table("T", "head", ["A", "B"], [("x|y", "z")])
    assert "| x\\|y | z |" in md
    assert gh.markdown_table("T", "nothing found", ["A"], []) == "### T\n\nnothing found\n\n"


def test_write_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert gh.write_summary("x") is False
    out = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out))
    assert gh.write_summary("one") and gh.write_summary("two")
    assert out.read_text() == "one\ntwo\n"


def test_cli_lint_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert main(["lint", WEATHER, "--github"]) == 1
    out = capsys.readouterr().out
    assert f"::error file={WEATHER},title=ML010 ping::" in out
    assert f"::warning file={WEATHER},title=ML023 get_alerts.region::" in out
    md = summary.read_text()
    assert "### mcp-lens lint" in md
    assert "**weather_server**: 3 tools checked, 1 error, 1 warning, 0 info." in md
    assert "| error | ML010 | `ping` |  |" in md


def test_cli_cases_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert main(["cases", EXAMPLE, WEATHER, "--github"]) == 1
    out = capsys.readouterr().out
    line = gh.case_lines(EXAMPLE)["save-groceries"]
    assert f"::error file={EXAMPLE},line={line},title=CS001 save-groceries::" in out
    assert f"::notice file={EXAMPLE},title=CS010::no case calls 'ping'" in out
    assert "**notes**: 6 cases cover 0 of 3 tools, 5 errors, 0 warnings, 3 info." in (
        summary.read_text()
    )


def test_cli_cases_github_clean_live_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    cmd = f'"{sys.executable}" "{SERVER}"'
    assert main(["cases", EXAMPLE, "--cmd", cmd, "--github"]) == 0
    assert "::" not in capsys.readouterr().out
    assert "6 cases cover 3 of 3 tools, 0 errors, 0 warnings, 0 info." in summary.read_text()


def test_github_flag_without_actions_env(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert main(["lint", WEATHER, "--github", "--fail-on", "never"]) == 0
    assert "::error" in capsys.readouterr().out
