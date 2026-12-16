"""Core data model for MCP tool definitions.

An MCP server advertises its tools through the ``tools/list`` method. Each tool has a
``name``, an optional ``description`` and an ``inputSchema`` (a JSON Schema object).
This module parses that shape into typed objects that the linter, test runner and
reports build on.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class CatalogError(ValueError):
    """Raised when a tool catalog cannot be parsed."""


@dataclass(frozen=True)
class Parameter:
    """One argument of a tool, taken from its input schema."""

    name: str
    type: str | None
    description: str | None
    required: bool


@dataclass(frozen=True)
class Tool:
    """A single MCP tool definition."""

    name: str
    description: str | None
    input_schema: Mapping[str, Any] = field(default_factory=dict)

    @property
    def parameters(self) -> list[Parameter]:
        props = self.input_schema.get("properties") or {}
        required = set(self.input_schema.get("required") or [])
        params: list[Parameter] = []
        for pname, spec in props.items():
            spec = spec if isinstance(spec, Mapping) else {}
            ptype = spec.get("type")
            if isinstance(ptype, list):
                ptype = "|".join(str(t) for t in ptype)
            params.append(
                Parameter(
                    name=str(pname),
                    type=str(ptype) if ptype is not None else None,
                    description=spec.get("description"),
                    required=pname in required,
                )
            )
        return params

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Tool:
        name = data.get("name")
        if not isinstance(name, str) or not name:
            raise CatalogError(f"tool is missing a string 'name': {dict(data)!r}")
        description = data.get("description")
        if description is not None and not isinstance(description, str):
            raise CatalogError(f"tool {name!r}: 'description' must be a string")
        schema = data.get("inputSchema", data.get("input_schema"))
        if schema is None:
            schema = {}
        if not isinstance(schema, Mapping):
            raise CatalogError(f"tool {name!r}: 'inputSchema' must be an object")
        return cls(name=name, description=description, input_schema=dict(schema))


@dataclass(frozen=True)
class ToolCatalog:
    """The full set of tools a server exposes."""

    tools: tuple[Tool, ...]
    server: str | None = None

    def __iter__(self) -> Iterator[Tool]:
        return iter(self.tools)

    def __len__(self) -> int:
        return len(self.tools)

    def get(self, name: str) -> Tool | None:
        return next((t for t in self.tools if t.name == name), None)

    def duplicate_names(self) -> list[str]:
        seen: set[str] = set()
        dupes: list[str] = []
        for tool in self.tools:
            if tool.name in seen and tool.name not in dupes:
                dupes.append(tool.name)
            seen.add(tool.name)
        return dupes

    @classmethod
    def from_obj(cls, obj: Any, server: str | None = None) -> ToolCatalog:
        """Accept a ``tools/list`` result, a JSON-RPC response wrapping one, or a bare list."""
        if isinstance(obj, Mapping) and "result" in obj:
            obj = obj["result"]
        if isinstance(obj, Mapping):
            obj = obj.get("tools")
        if not isinstance(obj, list):
            raise CatalogError("expected a list of tools or an object with a 'tools' list")
        tools = []
        for item in obj:
            if not isinstance(item, Mapping):
                raise CatalogError(f"each tool must be an object, got {type(item).__name__}")
            tools.append(Tool.from_dict(item))
        return cls(tools=tuple(tools), server=server)


def load_catalog(path: str | Path) -> ToolCatalog:
    """Load a tool catalog from a JSON file saved from ``tools/list``."""
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CatalogError(f"{p}: invalid JSON ({exc.msg} at line {exc.lineno})") from exc
    return ToolCatalog.from_obj(data, server=p.stem)
