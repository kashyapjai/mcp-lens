import json
import sys
from pathlib import Path
from typing import Any

import pytest

from mcp_lens.cli import main
from mcp_lens.lint import RULES, Finding, Severity, lint
from mcp_lens.models import ToolCatalog

FIXTURE = str(Path(__file__).parent / "fixtures" / "weather_server.json")
SERVER = str(Path(__file__).parent / "servers" / "notes_server.py")

GOOD_DESC = "Return the current stock price for a ticker symbol on the NSE."


def tool(name: str = "get_price", description: str | None = GOOD_DESC, **schema: Any) -> dict:
    s: dict[str, Any] = {
        "type": "object",
        "properties": {"ticker": {"type": "string", "description": "NSE ticker, e.g. INFY"}},
    }
    s.update(schema)
    return {"name": name, "description": description, "inputSchema": s}


def rules_hit(*tools: dict) -> list[str]:
    return [f.rule for f in lint(ToolCatalog.from_obj(list(tools)))]


def test_clean_tool_has_no_findings() -> None:
    assert rules_hit(tool()) == []


def test_every_rule_is_registered_once_with_a_summary() -> None:
    assert len(RULES) == 13
    for rid, r in RULES.items():
        assert rid == r.id and rid.startswith("ML") and r.summary


@pytest.mark.parametrize(
    "name",
    ["get price", "get,price", "get/price", "x" * 129, "प्राइस"],
)
def test_invalid_names(name: str) -> None:
    assert "ML001" in rules_hit(tool(name))


@pytest.mark.parametrize(
    "name", ["get_price", "admin.tools.list", "DELETE_PRODUCT", "a-b", "x" * 128]
)
def test_valid_names(name: str) -> None:
    assert "ML001" not in rules_hit(tool(name))


def test_duplicate_name_is_an_error() -> None:
    findings = lint(ToolCatalog.from_obj([tool(), tool()]))
    assert [f.rule for f in findings] == ["ML002"]
    assert findings[0].severity is Severity.ERROR


def test_mixed_name_style_flags_the_odd_one_out() -> None:
    findings = lint(
        ToolCatalog.from_obj(
            [
                tool("get_price", "Fetch one price for a ticker symbol today."),
                tool("list_orders", "List open orders in the trading account."),
                tool("cancelOrder", "Cancel an open order by its order identifier."),
            ]
        )
    )
    mixed = [f for f in findings if f.rule == "ML003"]
    assert [f.tool for f in mixed] == ["cancelOrder"]
    assert "snake_case" in mixed[0].message


def test_single_word_names_do_not_count_as_a_style() -> None:
    assert "ML003" not in rules_hit(
        tool("search", "Search products by name and category."),
        tool("getOrder", "Look up one order by its order identifier."),
    )


def test_similar_names() -> None:
    hits = rules_hit(
        tool("get_user", "Fetch a single user profile by user id."),
        tool("get_users", "Return every user who signed up this month."),
    )
    assert "ML004" in hits


def test_missing_and_blank_description() -> None:
    assert "ML010" in rules_hit(tool(description=None))
    assert "ML010" in rules_hit(tool(description="   "))


def test_short_description() -> None:
    assert rules_hit(tool(description="Gets price.")) == ["ML011"]


def test_long_description_is_info() -> None:
    findings = lint(ToolCatalog.from_obj([tool(description="word " * 300)]))
    assert [(f.rule, f.severity) for f in findings] == [("ML012", Severity.INFO)]


def test_similar_descriptions() -> None:
    hits = rules_hit(
        tool("search_docs", "Search the knowledge base documents for a query string."),
        tool("find_docs", "Search the knowledge base for documents matching a query string."),
    )
    assert "ML013" in hits


def test_short_descriptions_are_not_compared() -> None:
    assert "ML013" not in rules_hit(tool("a_b", "Get it."), tool("c_d", "Get it."))


def test_schema_must_be_an_object() -> None:
    assert "ML020" in rules_hit(tool(type="array"))
    bare = {"name": "ping", "description": "Check that the server is up and answering."}
    findings = lint(ToolCatalog.from_obj([bare]))
    assert [f.rule for f in findings] == ["ML020"]
    assert "no inputSchema" in findings[0].message


def test_required_must_be_defined() -> None:
    findings = lint(ToolCatalog.from_obj([tool(required=["ticker", "exchange"])]))
    assert [(f.rule, f.param) for f in findings] == [("ML021", "exchange")]


def test_param_missing_type_and_description() -> None:
    findings = lint(ToolCatalog.from_obj([tool(properties={"q": {}})]))
    assert sorted((f.rule, f.param) for f in findings) == [("ML022", "q"), ("ML023", "q")]


@pytest.mark.parametrize(
    "spec",
    [
        {"enum": ["NSE", "BSE"]},
        {"anyOf": [{"type": "string"}, {"type": "null"}]},
        {"$ref": "#/$defs/Exchange"},
    ],
)
def test_schema_combinators_count_as_a_type(spec: dict) -> None:
    spec = {**spec, "description": "Which exchange to quote from."}
    assert rules_hit(tool(properties={"exchange": spec})) == []


def test_large_catalog() -> None:
    tools = [
        tool(f"tool_{i:02d}", f"Tool number {i} does a distinct job number {i * 7}.")
        for i in range(41)
    ]
    findings = lint(ToolCatalog.from_obj(tools), ignore=["ML004", "ML013"])
    assert [f.rule for f in findings] == ["ML030"]
    assert findings[0].tool is None


def test_ignore_and_ordering() -> None:
    cat = ToolCatalog.from_obj([tool(description=None, properties={"q": {}})])
    findings = lint(cat)
    assert [f.severity for f in findings] == sorted((f.severity for f in findings), reverse=True)
    assert "ML010" not in [f.rule for f in lint(cat, ignore=["ml010"])]


def test_finding_to_dict() -> None:
    f = Finding("ML011", Severity.WARNING, "too short", "get_price")
    assert f.to_dict() == {
        "rule": "ML011",
        "severity": "warning",
        "message": "too short",
        "tool": "get_price",
        "param": None,
    }


# --- CLI ---------------------------------------------------------------------------


def test_cli_lint_fixture(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lint", FIXTURE]) == 1  # ping has no description
    out = capsys.readouterr().out
    assert "ML010  ping" in out
    assert "ML023  get_alerts.region" in out
    assert "3 tools checked: 1 error, 1 warning, 0 info" in out


def test_cli_lint_fail_on(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lint", FIXTURE, "--ignore", "ML010"]) == 0
    assert main(["lint", FIXTURE, "--ignore", "ML010", "--fail-on", "warning"]) == 1
    assert main(["lint", FIXTURE, "--fail-on", "never"]) == 0


def test_cli_lint_json(capsys: pytest.CaptureFixture[str]) -> None:
    main(["lint", FIXTURE, "--json"])
    data = json.loads(capsys.readouterr().out)
    assert data["server"] == "weather_server"
    assert data["tool_count"] == 3
    assert {f["rule"] for f in data["findings"]} == {"ML010", "ML023"}


def test_cli_lint_clean_catalog(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "ok.json"
    path.write_text(json.dumps([tool()]))
    assert main(["lint", str(path)]) == 0
    assert capsys.readouterr().out.strip() == "1 tool checked: 0 errors, 0 warnings, 0 info"


def test_cli_lint_rules(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lint", "--rules"]) == 0
    out = capsys.readouterr().out
    assert out.count("\n") == len(RULES)
    assert "ML001  invalid-name" in out


@pytest.mark.parametrize(
    "argv",
    [["lint"], ["lint", FIXTURE, "--url", "http://x"], ["lint", FIXTURE, "--ignore", "ML999"]],
)
def test_cli_lint_bad_input(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(argv) == 2
    assert "error:" in capsys.readouterr().err


def test_cli_lint_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["lint", "nope.json"]) == 2


def test_cli_lint_live_server(capsys: pytest.CaptureFixture[str]) -> None:
    cmd = f'"{sys.executable}" "{SERVER}"'
    assert main(["lint", "--cmd", cmd]) == 1
    out = capsys.readouterr().out
    assert "ML010  delete_note" in out  # the test server leaves its docstring off


def test_cli_lint_connection_error(capsys: pytest.CaptureFixture[str]) -> None:
    cmd = f'"{sys.executable}" -c "import sys; sys.exit(3)"'
    assert main(["lint", "--cmd", cmd, "--timeout", "5"]) == 1
    assert "error:" in capsys.readouterr().err
