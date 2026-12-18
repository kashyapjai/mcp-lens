from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from mcp_lens.cli import main
from mcp_lens.diff import CODES, Change, diff_catalogs, diff_tool
from mcp_lens.lint import Severity
from mcp_lens.models import Tool, ToolCatalog

HERE = Path(__file__).parent
BASELINE = str(HERE.parent / "examples" / "notes.tools.json")
V2 = str(HERE / "fixtures" / "notes_v2.json")
SERVER = str(HERE / "servers" / "notes_server.py")


def tool(name: str = "t", description: str = "Does a thing.", **schema: Any) -> Tool:
    return Tool(name, description, {"type": "object", **schema})


def codes(changes: list[Change]) -> list[tuple[str, str | None]]:
    return [(c.code, c.param) for c in changes]


def test_identical_tools_have_no_changes() -> None:
    t = tool(properties={"q": {"type": "string"}}, required=["q"])
    assert diff_tool(t, t) == []


def test_description_changes() -> None:
    old = tool(properties={"q": {"type": "string", "description": "Query."}})
    new = tool(description="Other.", properties={"q": {"type": "string", "description": "Text."}})
    assert codes(diff_tool(old, new)) == [("MD020", None), ("MD021", "q")]
    # Whitespace-only edits and a missing vs empty description are not changes.
    assert diff_tool(Tool("t", None, {}), Tool("t", "  ", {})) == []


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ({"properties": {"a": {}}}, {"properties": {}}, [("MD010", "a")]),
        ({}, {"properties": {"a": {}}, "required": ["a"]}, [("MD011", "a")]),
        ({}, {"properties": {"a": {}}}, [("MD012", "a")]),
        ({"properties": {"a": {}}}, {"properties": {"a": {}}, "required": ["a"]}, [("MD013", "a")]),
        ({"properties": {"a": {}}, "required": ["a"]}, {"properties": {"a": {}}}, [("MD014", "a")]),
        ({}, {"additionalProperties": False}, [("MD019", None)]),
        ({"additionalProperties": False}, {"additionalProperties": False}, []),
    ],
)
def test_argument_changes(
    old: dict[str, Any], new: dict[str, Any], expected: list[tuple[str, str | None]]
) -> None:
    assert codes(diff_tool(tool(**old), tool(**new))) == expected


@pytest.mark.parametrize(
    ("old", "new", "code"),
    [
        ("string", "integer", "MD015"),
        ("number", "integer", "MD015"),
        ("integer", "number", "MD016"),
        ("string", ["string", "null"], "MD016"),
        (["string", "null"], "string", "MD015"),
        (None, "string", "MD015"),
        ("string", None, "MD016"),
    ],
)
def test_type_changes(old: Any, new: Any, code: str) -> None:
    def spec(t: Any) -> dict[str, Any]:
        return {"properties": {"a": {} if t is None else {"type": t}}}

    changes = diff_tool(tool(**spec(old)), tool(**spec(new)))
    assert codes(changes) == [(code, "a")]


def test_type_without_simple_type_is_any() -> None:
    old = tool(properties={"a": {"anyOf": [{"type": "string"}]}})
    new = tool(properties={"a": {"anyOf": [{"type": "string"}, {"type": "null"}]}})
    assert diff_tool(old, new) == []


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (None, ["a", "b"], [("MD017", 'now limited to "a", "b"; other values fail')]),
        (["a"], None, [("MD018", "enum removed; any value accepted")]),
        (["a", "b"], ["a"], [("MD017", 'values removed: "b"')]),
        (["a"], ["a", 2], [("MD018", "values added: 2")]),
        (["a", "b"], ["b", "a"], []),
    ],
)
def test_enum_changes(old: Any, new: Any, expected: list[tuple[str, str]]) -> None:
    def spec(values: Any) -> dict[str, Any]:
        a: dict[str, Any] = {"type": "string"} if values is None else {"enum": values}
        if values is not None and all(isinstance(v, str) for v in values):
            a["type"] = "string"
        return {"properties": {"a": a}}

    changes = [c for c in diff_tool(tool(**spec(old)), tool(**spec(new))) if c.code != "MD016"]
    assert [(c.code, c.message) for c in changes] == expected


def test_catalog_add_remove_and_rename() -> None:
    schema = {"properties": {"id": {"type": "string"}}, "required": ["id"]}
    old = ToolCatalog((tool("gone"), tool("delete", title="deleteArgs", **schema)))
    new = ToolCatalog(
        (tool("fresh", properties={"x": {}}), tool("remove", title="rmArgs", **schema))
    )
    changes = diff_catalogs(old, new)
    assert [(c.code, c.tool) for c in changes] == [
        ("MD003", "delete"),
        ("MD001", "gone"),
        ("MD002", "fresh"),
    ]
    assert "renamed to 'remove'" in changes[0].message


def test_rename_needs_a_unique_non_empty_match() -> None:
    schema = {"properties": {"id": {"type": "string"}}}
    old = ToolCatalog((tool("a", **schema),))
    two = ToolCatalog((tool("b", **schema), tool("c", **schema)))
    assert {c.code for c in diff_catalogs(old, two)} == {"MD001", "MD002"}
    empty = ToolCatalog((Tool("a", "x", {}),))
    assert {c.code for c in diff_catalogs(empty, ToolCatalog((Tool("b", "x", {}),)))} == {
        "MD001",
        "MD002",
    }


def test_sorted_most_severe_first_and_duplicate_names() -> None:
    old = ToolCatalog((tool("a"), tool("a", description="Second copy is ignored.")))
    new = ToolCatalog((tool("a", description="Changed."), tool("z")))
    changes = diff_catalogs(old, new)
    assert [c.severity for c in changes] == sorted((c.severity for c in changes), reverse=True)
    assert [c.code for c in changes] == ["MD020", "MD002"]


def test_change_fields() -> None:
    c = Change("MD011", "add_note", "msg", "folder")
    assert (
        c.severity is Severity.ERROR and c.label == "breaking" and c.name == "required-param-added"
    )
    assert c.to_dict() == {
        "code": "MD011",
        "name": "required-param-added",
        "severity": "breaking",
        "tool": "add_note",
        "param": "folder",
        "message": "msg",
    }
    assert {sev for sev, _ in CODES.values()} == {Severity.ERROR, Severity.WARNING, Severity.INFO}


def test_ignores_malformed_properties() -> None:
    old = Tool("t", "d", {"properties": ["not", "a", "map"], "required": "x"})
    new = Tool("t", "d", {"properties": {"a": "not a map"}})
    assert codes(diff_tool(old, new)) == [("MD012", "a")]


def test_cli_diff_text(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["diff", BASELINE, V2]) == 1
    out = capsys.readouterr().out
    assert "breaking  MD011  add_note.folder" in out
    assert "looks renamed to 'remove_note'" in out
    assert out.rstrip().endswith("5 changes: 2 breaking, 1 risky, 2 safe.")


def test_cli_diff_fail_on(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["diff", BASELINE, V2, "--fail-on", "never"]) == 0
    assert main(["diff", BASELINE, BASELINE, "--fail-on", "risky"]) == 0
    assert "No changes to the tool catalog." in capsys.readouterr().out


def test_cli_diff_risky_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = json.loads(Path(BASELINE).read_text(encoding="utf-8"))
    data["tools"][0]["description"] = "Save a note."
    changed = tmp_path / "changed.json"
    changed.write_text(json.dumps(data), encoding="utf-8")
    assert main(["diff", BASELINE, str(changed)]) == 0
    assert main(["diff", BASELINE, str(changed), "--fail-on", "risky"]) == 1


def test_cli_diff_json(capsys: pytest.CaptureFixture[str]) -> None:
    main(["diff", BASELINE, V2, "--json"])
    data = json.loads(capsys.readouterr().out)
    assert [c["code"] for c in data["changes"]][:2] == ["MD011", "MD003"]


def test_cli_diff_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    main(["diff", BASELINE, V2, "--github"])
    out = capsys.readouterr().out
    assert "::error file=" in out and "title=MD011 add_note.folder::" in out
    assert "::warning " in out and "::notice " in out
    md = summary.read_text(encoding="utf-8")
    assert "5 changes, 2 breaking, 1 risky." in md
    assert "| breaking | MD011 | `add_note` | `folder` |" in md


def test_cli_diff_live_server(capsys: pytest.CaptureFixture[str]) -> None:
    cmd = f'"{sys.executable}" "{SERVER}"'
    assert main(["diff", BASELINE, "--cmd", cmd, "--fail-on", "risky"]) == 0
    assert "No changes" in capsys.readouterr().out


def test_cli_diff_bad_inputs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["diff", str(tmp_path / "missing.json"), V2]) == 2
    assert main(["diff", BASELINE]) == 2
    assert "exactly one of" in capsys.readouterr().err
