import json
from pathlib import Path

import pytest

from mcp_lens.models import CatalogError, Tool, ToolCatalog, load_catalog

FIXTURE = Path(__file__).parent / "fixtures" / "weather_server.json"


def test_load_jsonrpc_response() -> None:
    catalog = load_catalog(FIXTURE)
    assert catalog.server == "weather_server"
    assert [t.name for t in catalog] == ["get_forecast", "get_alerts", "ping"]


def test_parameters_and_required_flags() -> None:
    tool = load_catalog(FIXTURE).get("get_forecast")
    assert tool is not None
    params = {p.name: p for p in tool.parameters}
    assert params["city"].required is True
    assert params["days"].required is False
    assert params["days"].type == "integer"


def test_union_type_is_joined() -> None:
    tool = load_catalog(FIXTURE).get("get_alerts")
    assert tool is not None
    assert tool.parameters[0].type == "string|null"


def test_missing_description_is_none() -> None:
    tool = load_catalog(FIXTURE).get("ping")
    assert tool is not None
    assert tool.description is None
    assert tool.parameters == []


@pytest.mark.parametrize(
    "obj",
    [
        [{"name": "a"}],
        {"tools": [{"name": "a"}]},
        {"result": {"tools": [{"name": "a"}]}},
    ],
)
def test_accepts_three_shapes(obj: object) -> None:
    assert len(ToolCatalog.from_obj(obj)) == 1


def test_duplicate_names() -> None:
    catalog = ToolCatalog.from_obj([{"name": "a"}, {"name": "b"}, {"name": "a"}, {"name": "a"}])
    assert catalog.duplicate_names() == ["a"]


@pytest.mark.parametrize(
    ("obj", "message"),
    [
        ({"nope": []}, "expected a list"),
        (["x"], "must be an object"),
        ([{"description": "no name"}], "missing a string 'name'"),
        ([{"name": "a", "description": 3}], "must be a string"),
        ([{"name": "a", "inputSchema": []}], "must be an object"),
    ],
)
def test_bad_catalogs_raise(obj: object, message: str) -> None:
    with pytest.raises(CatalogError, match=message):
        ToolCatalog.from_obj(obj)


def test_invalid_json_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(CatalogError, match="invalid JSON"):
        load_catalog(bad)


def test_snake_case_schema_key() -> None:
    tool = Tool.from_dict({"name": "a", "input_schema": {"properties": {"x": {}}}})
    assert [p.name for p in tool.parameters] == ["x"]
    assert tool.parameters[0].type is None


def test_fixture_is_valid_json() -> None:
    json.loads(FIXTURE.read_text(encoding="utf-8"))
