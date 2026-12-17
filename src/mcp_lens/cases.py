"""Test cases for tool selection.

A case is a prompt and what a good model should do with it: which tool to call (or
none) and which arguments to pass. Cases live in a YAML or JSON suite file::

    cases:
      - id: save-groceries
        prompt: "Save a note called groceries: milk, eggs and bread"
        expect:
          tool: add_note
          args:
            title: groceries
            body: {$contains: milk}

Expected argument values are either literals, compared for equality, or a matcher:
``{$contains: text}`` (case-insensitive substring), ``{$regex: pattern}``,
``{$one_of: [a, b]}`` or ``{$any: true}`` (present, any value). By default a call may
pass extra arguments; ``strict: true`` forbids them.

This module loads suites, checks them against a server's catalog before any model is
called, and scores a single tool call against a case.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from mcp_lens.lint import Severity
from mcp_lens.models import ToolCatalog

MATCHERS = ("$any", "$contains", "$one_of", "$regex")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class SuiteError(ValueError):
    """Raised when a suite file cannot be parsed."""


@dataclass(frozen=True)
class Case:
    id: str
    prompt: str
    tool: str | None
    args: Mapping[str, Any] = field(default_factory=dict)
    strict: bool = False
    tags: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: Any, index: int) -> Case:
        where = f"case {index + 1}"
        if not isinstance(data, Mapping):
            raise SuiteError(f"{where}: must be a mapping")
        cid = data.get("id")
        if not isinstance(cid, str) or not ID_RE.match(cid):
            raise SuiteError(f"{where}: 'id' must be a short slug like 'save-note'")
        where = f"case {cid!r}"
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise SuiteError(f"{where}: 'prompt' must be a non-empty string")
        expect = data.get("expect")
        if not isinstance(expect, Mapping) or "tool" not in expect:
            raise SuiteError(f"{where}: 'expect' must have a 'tool' (use null for no tool)")
        tool = expect["tool"]
        if tool is not None and not (isinstance(tool, str) and tool):
            raise SuiteError(f"{where}: 'expect.tool' must be a tool name or null")
        args = expect.get("args") or {}
        if not isinstance(args, Mapping):
            raise SuiteError(f"{where}: 'expect.args' must be a mapping")
        if tool is None and args:
            raise SuiteError(f"{where}: 'expect.args' given but no tool is expected")
        for name, value in args.items():
            _check_matcher(value, f"{where}, argument {name!r}")
        strict = expect.get("strict", False)
        if not isinstance(strict, bool):
            raise SuiteError(f"{where}: 'expect.strict' must be true or false")
        tags = data.get("tags") or []
        if not isinstance(tags, list) or not all(isinstance(t, str) for t in tags):
            raise SuiteError(f"{where}: 'tags' must be a list of strings")
        return cls(cid, prompt, tool, dict(args), strict, tuple(tags))


@dataclass(frozen=True)
class Suite:
    cases: tuple[Case, ...]
    name: str | None = None

    def __iter__(self) -> Iterator[Case]:
        return iter(self.cases)

    def __len__(self) -> int:
        return len(self.cases)

    @classmethod
    def from_obj(cls, data: Any, name: str | None = None) -> Suite:
        if not isinstance(data, Mapping) or not isinstance(data.get("cases"), list):
            raise SuiteError("suite must be a mapping with a 'cases' list")
        if not data["cases"]:
            raise SuiteError("suite has no cases")
        cases = tuple(Case.from_dict(c, i) for i, c in enumerate(data["cases"]))
        seen: set[str] = set()
        for c in cases:
            if c.id in seen:
                raise SuiteError(f"duplicate case id {c.id!r}")
            seen.add(c.id)
        return cls(cases, name)


def load_suite(path: str | Path) -> Suite:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise SuiteError(f"{path}: not valid {path.suffix.lstrip('.') or 'YAML'}: {exc}") from exc
    name = path.name.removesuffix(path.suffix).removesuffix(".cases")
    return Suite.from_obj(data, name=name)


def _matcher(value: Any) -> tuple[str, Any] | None:
    """Return (operator, operand) if ``value`` is a matcher, else None."""
    if isinstance(value, Mapping) and len(value) == 1:
        ((key, operand),) = value.items()
        if isinstance(key, str) and key.startswith("$"):
            return key, operand
    return None


def _check_matcher(value: Any, where: str) -> None:
    m = _matcher(value)
    if m is None:
        if isinstance(value, Mapping) and any(str(k).startswith("$") for k in value):
            raise SuiteError(f"{where}: a matcher must have exactly one $ key")
        return
    op, operand = m
    if op not in MATCHERS:
        raise SuiteError(f"{where}: unknown matcher {op!r}; use one of {', '.join(MATCHERS)}")
    if op == "$any" and operand is not True:
        raise SuiteError(f"{where}: write $any as {{$any: true}}")
    if op == "$contains" and not isinstance(operand, str):
        raise SuiteError(f"{where}: $contains takes a string")
    if op == "$one_of" and not (isinstance(operand, list) and operand):
        raise SuiteError(f"{where}: $one_of takes a non-empty list")
    if op == "$regex":
        if not isinstance(operand, str):
            raise SuiteError(f"{where}: $regex takes a string")
        try:
            re.compile(operand)
        except re.error as exc:
            raise SuiteError(f"{where}: bad $regex {operand!r}: {exc}") from exc


def _equal(expected: Any, actual: Any) -> bool:
    # JSON has one number type, so 3 and 3.0 are the same value. bool is not a number here.
    if isinstance(expected, bool) or isinstance(actual, bool):
        return type(expected) is type(actual) and expected == actual
    if isinstance(expected, int | float) and isinstance(actual, int | float):
        return float(expected) == float(actual)
    return bool(expected == actual)


def value_matches(expected: Any, actual: Any) -> bool:
    m = _matcher(expected)
    if m is None:
        return _equal(expected, actual)
    op, operand = m
    if op == "$any":
        return True
    if op == "$contains":
        return isinstance(actual, str) and operand.casefold() in actual.casefold()
    if op == "$regex":
        return isinstance(actual, str) and re.search(operand, actual) is not None
    return any(_equal(option, actual) for option in operand)  # $one_of


# --- scoring -----------------------------------------------------------------------


@dataclass(frozen=True)
class ToolCall:
    """What a model did: the tool it called and its arguments."""

    name: str
    args: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    tool_ok: bool
    args_ok: bool
    problems: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        return self.tool_ok and self.args_ok


def score(case: Case, call: ToolCall | None) -> CaseResult:
    """Score one model response (its first tool call, or None) against a case."""
    if case.tool is None:
        if call is None:
            return CaseResult(case.id, True, True)
        return CaseResult(case.id, False, False, (f"called {call.name!r}; expected no tool",))
    if call is None:
        return CaseResult(case.id, False, False, (f"no tool called; expected {case.tool!r}",))
    if call.name != case.tool:
        return CaseResult(case.id, False, False, (f"called {call.name!r}; expected {case.tool!r}",))

    problems: list[str] = []
    for name, expected in case.args.items():
        if name not in call.args:
            problems.append(f"missing argument {name!r}")
        elif not value_matches(expected, call.args[name]):
            problems.append(
                f"argument {name!r} is {call.args[name]!r}; expected {_describe(expected)}"
            )
    if case.strict:
        problems += [f"unexpected argument {n!r}" for n in call.args if n not in case.args]
    return CaseResult(case.id, True, not problems, tuple(problems))


def _describe(expected: Any) -> str:
    m = _matcher(expected)
    if m is None:
        return repr(expected)
    op, operand = m
    return {
        "$any": "any value",
        "$contains": f"text containing {operand!r}",
        "$regex": f"text matching /{operand}/",
        "$one_of": f"one of {operand!r}",
    }[op]


# --- checking a suite against a catalog ---------------------------------------------


@dataclass(frozen=True)
class Issue:
    code: str
    severity: Severity
    message: str
    case: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": str(self.severity),
            "message": self.message,
            "case": self.case,
        }


def check_suite(suite: Suite, catalog: ToolCatalog) -> list[Issue]:
    """Find cases that can never pass against this catalog, before paying for a model run.

    CS001 the expected tool doesn't exist; CS002 an expected argument isn't in the tool's
    schema; CS003 a literal expected value breaks the argument's schema; CS004 a strict
    case leaves out a required argument; CS010 a tool has no case at all.
    """
    issues: list[Issue] = []
    for case in suite:
        if case.tool is None:
            continue
        tool = catalog.get(case.tool)
        if tool is None:
            issues.append(
                Issue("CS001", Severity.ERROR, f"tool {case.tool!r} is not on the server", case.id)
            )
            continue
        props: Mapping[str, Any] = tool.input_schema.get("properties") or {}
        for name, expected in case.args.items():
            if name not in props:
                issues.append(
                    Issue(
                        "CS002",
                        Severity.ERROR,
                        f"{case.tool!r} has no argument {name!r}",
                        case.id,
                    )
                )
            elif _matcher(expected) is None and isinstance(props[name], Mapping):
                error = _schema_error(expected, props[name])
                if error:
                    issues.append(
                        Issue(
                            "CS003",
                            Severity.ERROR,
                            f"expected {name}={expected!r} breaks its schema: {error}",
                            case.id,
                        )
                    )
        if case.strict:
            for name in tool.input_schema.get("required") or []:
                if name not in case.args:
                    issues.append(
                        Issue(
                            "CS004",
                            Severity.ERROR,
                            f"strict case omits required argument {name!r}, so a correct "
                            "call always fails; add it (use {$any: true} if any value is fine)",
                            case.id,
                        )
                    )
    covered = {c.tool for c in suite}
    for t in catalog:
        if t.name not in covered:
            issues.append(Issue("CS010", Severity.INFO, f"no case calls {t.name!r}"))
    return issues


def _schema_error(value: Any, prop_schema: Mapping[str, Any]) -> str | None:
    schema = dict(prop_schema)
    cls = jsonschema.validators.validator_for(schema)
    try:
        cls.check_schema(schema)
    except jsonschema.exceptions.SchemaError:
        return None  # a broken schema is the linter's job, not ours
    error = jsonschema.exceptions.best_match(cls(schema).iter_errors(value))
    return error.message if error else None


def coverage(suite: Suite, catalog: ToolCatalog) -> tuple[int, int]:
    """(tools with at least one case, tools on the server)."""
    names = {t.name for t in catalog}
    return len(names & {c.tool for c in suite if c.tool}), len(names)


__all__ = [
    "Case",
    "CaseResult",
    "Issue",
    "Suite",
    "SuiteError",
    "ToolCall",
    "check_suite",
    "coverage",
    "load_suite",
    "score",
    "value_matches",
]
