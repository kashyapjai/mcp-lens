import json
from pathlib import Path

import pytest

from mcp_lens import __version__
from mcp_lens.cli import main

FIXTURE = str(Path(__file__).parent / "fixtures" / "weather_server.json")


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_no_command_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert "inspect" in capsys.readouterr().out


def test_inspect_table(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", FIXTURE]) == 0
    out = capsys.readouterr().out
    assert "get_forecast" in out
    assert "3 tools" in out


def test_inspect_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", FIXTURE, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["tool_count"] == 3
    forecast = data["tools"][0]
    assert forecast == {
        "name": "get_forecast",
        "params": 2,
        "required": 1,
        "description_chars": len("Get the weather forecast for a city for the next 1 to 7 days."),
    }


def test_inspect_reports_duplicates(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "dupes.json"
    f.write_text(json.dumps([{"name": "a"}, {"name": "a"}]), encoding="utf-8")
    assert main(["inspect", str(f)]) == 0
    assert "duplicate tool names: a" in capsys.readouterr().out


def test_inspect_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", "does-not-exist.json"]) == 2
    assert "error:" in capsys.readouterr().err
