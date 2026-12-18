"""Compare two tool catalogs and classify each change by how it affects callers.

A model (or any MCP client) that worked against the old catalog can break when a
tool disappears, a new argument becomes required, or an argument's type
narrows. Other changes are safe for callers but still change behaviour: a new
tool description can move which tool a model picks, so it is worth re-running
the test cases. Each change gets a code, a severity and a plain message:

* error (breaking): callers that worked before can now fail.
* warning (risky): calls still work, but model behaviour may shift.
* info (safe): additions and widenings.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from mcp_lens.lint import Severity
from mcp_lens.models import Tool, ToolCatalog

BREAKING, RISKY, SAFE = Severity.ERROR, Severity.WARNING, Severity.INFO
LABELS = {BREAKING: "breaking", RISKY: "risky", SAFE: "safe"}

# code: (severity, short name)
CODES: Mapping[str, tuple[Severity, str]] = {
    "MD001": (BREAKING, "tool-removed"),
    "MD002": (SAFE, "tool-added"),
    "MD003": (BREAKING, "tool-renamed"),
    "MD010": (BREAKING, "param-removed"),
    "MD011": (BREAKING, "required-param-added"),
    "MD012": (SAFE, "optional-param-added"),
    "MD013": (BREAKING, "param-now-required"),
    "MD014": (SAFE, "param-now-optional"),
    "MD015": (BREAKING, "param-type-narrowed"),
    "MD016": (SAFE, "param-type-widened"),
    "MD017": (BREAKING, "enum-narrowed"),
    "MD018": (SAFE, "enum-widened"),
    "MD019": (BREAKING, "extra-args-now-rejected"),
    "MD020": (RISKY, "tool-description-changed"),
    "MD021": (RISKY, "param-description-changed"),
}


@dataclass(frozen=True)
class Change:
    code: str
    tool: str
    message: str
    param: str | None = None

    @property
    def severity(self) -> Severity:
        return CODES[self.code][0]

    @property
    def name(self) -> str:
        return CODES[self.code][1]

    @property
    def label(self) -> str:
        return LABELS[self.severity]

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "severity": self.label,
            "tool": self.tool,
            "param": self.param,
            "message": self.message,
        }


def _key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _shape(tool: Tool) -> str:
    """The input schema without its title, which SDKs often derive from the tool name."""
    return _key({k: v for k, v in tool.input_schema.items() if k != "title"})


def _props(tool: Tool) -> dict[str, Mapping[str, Any]]:
    props = tool.input_schema.get("properties") or {}
    if not isinstance(props, Mapping):
        return {}
    return {str(k): (v if isinstance(v, Mapping) else {}) for k, v in props.items()}


def _required(tool: Tool) -> set[str]:
    req = tool.input_schema.get("required") or []
    return {str(r) for r in req} if isinstance(req, list) else set()


def _types(spec: Mapping[str, Any]) -> set[str] | None:
    """The JSON types a schema accepts, or None when it does not say (any type)."""
    t = spec.get("type")
    if isinstance(t, str):
        return {t}
    if isinstance(t, list) and all(isinstance(x, str) for x in t):
        return set(t)
    return None


def _accepts(new: set[str] | None, old: set[str] | None) -> bool:
    """True when every value the old types allowed is still allowed."""
    if new is None:
        return True
    if old is None:
        return False
    return all(t in new or (t == "integer" and "number" in new) for t in old)


def _fmt(types: set[str] | None) -> str:
    return "any" if types is None else "|".join(sorted(types))


def _enum(spec: Mapping[str, Any]) -> dict[str, Any] | None:
    values = spec.get("enum")
    return {_key(v): v for v in values} if isinstance(values, list) else None


def _values(keys: set[str], table: Mapping[str, Any]) -> str:
    return ", ".join(json.dumps(table[k], default=str) for k in sorted(keys))


def diff_tool(old: Tool, new: Tool) -> list[Change]:
    name = new.name
    out: list[Change] = []
    if (old.description or "").strip() != (new.description or "").strip():
        out.append(
            Change(
                "MD020",
                name,
                "description changed; models may pick this tool differently, "
                "so re-run your test cases",
            )
        )
    if (
        old.input_schema.get("additionalProperties") is not False
        and new.input_schema.get("additionalProperties") is False
    ):
        out.append(
            Change("MD019", name, "now sets additionalProperties: false; extra arguments fail")
        )

    old_props, new_props = _props(old), _props(new)
    old_req, new_req = _required(old), _required(new)
    for param in sorted(old_props.keys() - new_props.keys()):
        out.append(Change("MD010", name, "argument removed; calls that send it may fail", param))
    for param in sorted(new_props.keys() - old_props.keys()):
        if param in new_req:
            out.append(
                Change("MD011", name, "new required argument; existing calls lack it", param)
            )
        else:
            out.append(Change("MD012", name, "new optional argument", param))

    for param in sorted(old_props.keys() & new_props.keys()):
        o, n = old_props[param], new_props[param]
        if param in new_req and param not in old_req:
            out.append(Change("MD013", name, "now required; calls that leave it out fail", param))
        elif param in old_req and param not in new_req:
            out.append(Change("MD014", name, "now optional", param))

        ot, nt = _types(o), _types(n)
        if ot != nt:
            change = f"type {_fmt(ot)} -> {_fmt(nt)}"
            if _accepts(nt, ot):
                out.append(Change("MD016", name, f"{change}; old values still accepted", param))
            else:
                out.append(Change("MD015", name, f"{change}; some old values now fail", param))

        oe, ne = _enum(o), _enum(n)
        if oe is None and ne is not None:
            out.append(
                Change(
                    "MD017", name, f"now limited to {_values(set(ne), ne)}; other values fail",
                    param,
                )
            )  # fmt: skip
        elif oe is not None and ne is None:
            out.append(Change("MD018", name, "enum removed; any value accepted", param))
        elif oe is not None and ne is not None:
            removed, added = oe.keys() - ne.keys(), ne.keys() - oe.keys()
            if removed:
                out.append(Change("MD017", name, f"values removed: {_values(removed, oe)}", param))
            if added:
                out.append(Change("MD018", name, f"values added: {_values(added, ne)}", param))

        if (o.get("description") or "").strip() != (n.get("description") or "").strip():
            out.append(
                Change("MD021", name, "description changed; models may fill it differently", param)
            )
    return out


def _by_name(catalog: ToolCatalog) -> dict[str, Tool]:
    tools: dict[str, Tool] = {}
    for tool in catalog:
        tools.setdefault(tool.name, tool)  # first wins, like ToolCatalog.get
    return tools


def diff_catalogs(old: ToolCatalog, new: ToolCatalog) -> list[Change]:
    """Every change from ``old`` to ``new``, most severe first."""
    old_tools, new_tools = _by_name(old), _by_name(new)
    old_names, new_names = set(old_tools), set(new_tools)
    removed = sorted(old_names - new_names)
    added = sorted(new_names - old_names)

    changes: list[Change] = []
    # A removed tool whose schema matches exactly one added tool was most likely renamed.
    renamed: dict[str, str] = {}
    for gone in removed:
        schema = _shape(old_tools[gone])
        matches = [a for a in added if _shape(new_tools[a]) == schema]
        free = [a for a in matches if a not in renamed.values()]
        if len(free) == 1 and schema != _key({}):
            renamed[gone] = free[0]
    for gone in removed:
        if gone in renamed:
            changes.append(
                Change(
                    "MD003", gone,
                    f"looks renamed to '{renamed[gone]}' (same input schema); "
                    "callers using the old name fail",
                )
            )  # fmt: skip
        else:
            changes.append(Change("MD001", gone, "tool removed; calls to it fail"))
    for name in added:
        if name not in renamed.values():
            changes.append(Change("MD002", name, "new tool"))
    for name in sorted(old_names & new_names):
        changes.extend(diff_tool(old_tools[name], new_tools[name]))
    changes.sort(key=lambda c: (-c.severity, c.tool, c.param or "", c.code))
    return changes
