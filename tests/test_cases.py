import json
import sys
from pathlib import Path
from typing import Any

import pytest

from mcp_lens.cases import (
    Case,
    Suite,
    SuiteError,
    ToolCall,
    check_suite,
    coverage,
    load_suite,
    score,
    value_matches,
)
from mcp_lens.cli import main
from mcp_lens.models import ToolCatalog

ROOT = Path(__file__).parent.parent
EXAMPLE = str(ROOT / "examples" / "notes.cases.yaml")
SERVER = str(Path(__file__).parent / "servers" / "notes_server.py")
WEATHER = str(Path(__file__).parent / "fixtures" / "weather_server.json")

CATALOG = ToolCatalog.from_obj(
    [
        {
            "name": "get_forecast",
            "description": "Weather forecast for a city.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "city": {"type": "string"},
                    "days": {"type": "integer", "minimum": 1, "maximum": 7},
                    "units": {"type": "string", "enum": ["metric", "imperial"]},
                },
                "required": ["city"],
            },
        },
        {"name": "ping", "description": "Health check.", "inputSchema": {"type": "object"}},
    ]
)


def case(tool: str | None = "get_forecast", **expect: Any) -> dict[str, Any]:
    return {"id": "c1", "prompt": "Weather in Delhi?", "expect": {"tool": tool, **expect}}


def one(tool: str | None = "get_forecast", **expect: Any) -> Case:
    return Suite.from_obj({"cases": [case(tool, **expect)]}).cases[0]


# --- loading -----------------------------------------------------------------------


def test_example_suite_loads() -> None:
    suite = load_suite(EXAMPLE)
    assert suite.name == "notes"
    assert len(suite) == 6
    negative = [c for c in suite if c.tool is None]
    assert [c.id for c in negative] == ["no-tool-for-thanks"]
    assert negative[0].tags == ("negative",)


def test_json_suite(tmp_path: Path) -> None:
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"cases": [case(args={"city": "Delhi"})]}))
    assert load_suite(path).cases[0].args == {"city": "Delhi"}


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "'cases' list"),
        ({"cases": []}, "no cases"),
        ({"cases": ["x"]}, "must be a mapping"),
        ({"cases": [{"id": "has space", "prompt": "p", "expect": {"tool": "t"}}]}, "slug"),
        ({"cases": [{"id": "a", "prompt": " ", "expect": {"tool": "t"}}]}, "'prompt'"),
        ({"cases": [{"id": "a", "prompt": "p", "expect": {}}]}, "'tool'"),
        ({"cases": [{"id": "a", "prompt": "p", "expect": {"tool": 3}}]}, "tool name or null"),
        ({"cases": [case(args=["city"])]}, "'expect.args' must be a mapping"),
        ({"cases": [case(None, args={"city": "x"})]}, "no tool is expected"),
        ({"cases": [case(strict="yes")]}, "true or false"),
        ({"cases": [{**case(), "tags": "smoke"}]}, "'tags'"),
        ({"cases": [case(), case()]}, "duplicate case id"),
        ({"cases": [case(args={"city": {"$like": "x"}})]}, "unknown matcher"),
        ({"cases": [case(args={"city": {"$regex": "x", "$contains": "y"}})]}, "exactly one"),
        ({"cases": [case(args={"city": {"$regex": "("}})]}, "bad $regex"),
        ({"cases": [case(args={"city": {"$regex": 1}})]}, "$regex takes a string"),
        ({"cases": [case(args={"city": {"$contains": 1}})]}, "$contains takes"),
        ({"cases": [case(args={"city": {"$one_of": []}})]}, "$one_of takes"),
        ({"cases": [case(args={"city": {"$any": "yes"}})]}, "$any: true"),
    ],
)
def test_bad_suites(data: Any, message: str) -> None:
    with pytest.raises(SuiteError, match=message.replace("$", r"\$").replace("(", r"\(")):
        Suite.from_obj(data)


def test_bad_yaml(tmp_path: Path) -> None:
    path = tmp_path / "s.yaml"
    path.write_text("cases: [unclosed")
    with pytest.raises(SuiteError, match="not valid yaml"):
        load_suite(path)


# --- matching and scoring ----------------------------------------------------------


@pytest.mark.parametrize(
    ("expected", "actual", "ok"),
    [
        ("Delhi", "Delhi", True),
        ("Delhi", "delhi", False),
        (3, 3.0, True),
        (1, True, False),
        (True, True, True),
        ({"$contains": "DEL"}, "New Delhi", True),
        ({"$contains": "x"}, 5, False),
        ({"$regex": r"^\d{3}$"}, "110", True),
        ({"$regex": "a"}, None, False),
        ({"$one_of": ["metric", "imperial"]}, "imperial", True),
        ({"$one_of": [1, 2]}, 3, False),
        ({"$any": True}, None, True),
        ({"lat": 28.6, "lon": 77.2}, {"lat": 28.6, "lon": 77.2}, True),
    ],
)
def test_value_matches(expected: Any, actual: Any, ok: bool) -> None:
    assert value_matches(expected, actual) is ok


def test_score_pass_and_extra_args_allowed() -> None:
    c = one(args={"city": "Delhi"})
    result = score(c, ToolCall("get_forecast", {"city": "Delhi", "days": 3}))
    assert result.passed and result.problems == ()


def test_score_wrong_tool_and_no_tool() -> None:
    c = one()
    wrong = score(c, ToolCall("ping"))
    assert not wrong.tool_ok and "expected 'get_forecast'" in wrong.problems[0]
    assert score(c, None).problems == ("no tool called; expected 'get_forecast'",)


def test_score_negative_case() -> None:
    c = one(None)
    assert score(c, None).passed
    assert score(c, ToolCall("ping")).problems == ("called 'ping'; expected no tool",)


def test_score_argument_problems() -> None:
    c = one(args={"city": {"$contains": "delhi"}, "days": 3}, strict=True)
    result = score(c, ToolCall("get_forecast", {"city": "Mumbai", "units": "metric"}))
    assert result.tool_ok and not result.args_ok and not result.passed
    assert result.problems == (
        "argument 'city' is 'Mumbai'; expected text containing 'delhi'",
        "missing argument 'days'",
        "unexpected argument 'units'",
    )


@pytest.mark.parametrize(
    ("matcher", "text"),
    [
        ({"$any": True}, None),
        ({"$regex": "^D"}, "text matching /^D/"),
        ({"$one_of": ["a"]}, "one of ['a']"),
        ("Delhi", "expected 'Delhi'"),
    ],
)
def test_score_describes_matchers(matcher: Any, text: str | None) -> None:
    result = score(one(args={"city": matcher}), ToolCall("get_forecast", {"city": "x"}))
    if text is None:
        assert result.passed
    else:
        assert result.problems[0].endswith(text)


# --- checking against a catalog ----------------------------------------------------


def codes(c: Case) -> list[str]:
    return [i.code for i in check_suite(Suite((c,)), CATALOG) if i.code != "CS010"]


def test_check_clean() -> None:
    assert codes(one(args={"city": "Delhi", "days": 3, "units": {"$any": True}})) == []


def test_check_unknown_tool() -> None:
    assert codes(one("get_weather")) == ["CS001"]


def test_check_unknown_argument() -> None:
    assert codes(one(args={"town": "Delhi"})) == ["CS002"]


@pytest.mark.parametrize("args", [{"days": 10}, {"days": "3"}, {"units": "kelvin"}])
def test_check_literal_breaks_schema(args: dict[str, Any]) -> None:
    issues = check_suite(Suite((one(args=args),)), CATALOG)
    assert [i.code for i in issues if i.code != "CS010"] == ["CS003"]


def test_check_matchers_are_not_schema_checked() -> None:
    assert codes(one(args={"days": {"$one_of": [1, 2]}})) == []


def test_check_strict_needs_required_args() -> None:
    assert codes(one(args={"days": 2}, strict=True)) == ["CS004"]
    assert codes(one(args={"city": {"$any": True}}, strict=True)) == []


def test_check_broken_property_schema_is_left_to_lint() -> None:
    cat = ToolCatalog.from_obj(
        [{"name": "t", "inputSchema": {"type": "object", "properties": {"x": {"type": 5}}}}]
    )
    c = Suite.from_obj({"cases": [case("t", args={"x": 1})]})
    assert check_suite(c, cat) == []


def test_coverage_and_uncovered_tools() -> None:
    suite = Suite((one(), one(None)))
    assert coverage(suite, CATALOG) == (1, 2)
    issues = check_suite(suite, CATALOG)
    assert [(i.code, i.message) for i in issues] == [("CS010", "no case calls 'ping'")]
    assert issues[0].to_dict()["severity"] == "info"


# --- CLI ---------------------------------------------------------------------------


def test_cli_cases_live_server(capsys: pytest.CaptureFixture[str]) -> None:
    cmd = f'"{sys.executable}" "{SERVER}"'
    assert main(["cases", EXAMPLE, "--cmd", cmd]) == 0
    assert capsys.readouterr().out.strip() == "6 cases cover 3 of 3 tools: 0 errors"


def test_cli_cases_against_wrong_server(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["cases", EXAMPLE, WEATHER]) == 1
    out = capsys.readouterr().out
    assert "CS001  save-groceries: tool 'add_note' is not on the server" in out
    assert "CS010  no case calls 'ping'" in out
    assert out.strip().endswith("6 cases cover 0 of 3 tools: 5 errors")


def test_cli_cases_json(capsys: pytest.CaptureFixture[str]) -> None:
    main(["cases", EXAMPLE, WEATHER, "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["suite"] == "notes"
    assert (data["case_count"], data["tools_covered"], data["tool_count"]) == (6, 0, 3)
    assert data["issues"][0]["case"] == "save-groceries"


@pytest.mark.parametrize(
    "argv",
    [
        ["cases", "missing.yaml", WEATHER],
        ["cases", EXAMPLE],
        ["cases", EXAMPLE, "missing.json"],
    ],
)
def test_cli_cases_bad_input(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(argv) == 2
    assert "error:" in capsys.readouterr().err
