"""Static checks for MCP tool definitions.

A model chooses a tool from three things only: its name, its description and its input
schema. Each rule here flags something in those three that is known to make the
choice harder or the arguments wrong. Rules are pure functions over a
:class:`~mcp_lens.models.ToolCatalog`, so the linter needs no network and no model.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from enum import IntEnum
from itertools import combinations
from typing import Any

from mcp_lens.models import ToolCatalog

# SEP-986: names SHOULD be 1-128 chars from this set.
NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
SNAKE_RE = re.compile(r"^[a-z0-9]+(_[a-z0-9]+)*$")
CAMEL_RE = re.compile(r"^[a-z]+[a-z0-9]*([A-Z][a-z0-9]*)+$")
KEBAB_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)+$")
WORD_RE = re.compile(r"[a-z0-9]+")

MIN_DESCRIPTION_CHARS = 20
MAX_DESCRIPTION_CHARS = 1024
MAX_TOOLS = 40
SIMILAR_NAME_RATIO = 0.85
SIMILAR_DESCRIPTION_JACCARD = 0.8
STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
        "into", "is", "it", "of", "on", "or", "that", "the", "this", "to", "with",
    }
)  # fmt: skip


class Severity(IntEnum):
    INFO = 1
    WARNING = 2
    ERROR = 3

    def __str__(self) -> str:
        return self.name.lower()


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: Severity
    message: str
    tool: str | None = None
    param: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = str(self.severity)
        return d


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    severity: Severity
    summary: str
    check: Callable[[ToolCatalog], Iterator[Finding]]


RULES: dict[str, Rule] = {}


def rule(
    id: str, name: str, severity: Severity, summary: str
) -> Callable[
    [Callable[[ToolCatalog], Iterator[Finding]]], Callable[[ToolCatalog], Iterator[Finding]]
]:
    def register(
        fn: Callable[[ToolCatalog], Iterator[Finding]],
    ) -> Callable[[ToolCatalog], Iterator[Finding]]:
        RULES[id] = Rule(id, name, severity, summary, fn)
        return fn

    return register


def _f(rule_id: str, message: str, tool: str | None = None, param: str | None = None) -> Finding:
    return Finding(rule_id, RULES[rule_id].severity, message, tool, param)


def _words(text: str | None) -> set[str]:
    return {w for w in WORD_RE.findall((text or "").lower()) if w not in STOPWORDS}


def _name_style(name: str) -> str | None:
    if SNAKE_RE.match(name):
        return "snake_case" if "_" in name else None  # one word fits every style
    if KEBAB_RE.match(name):
        return "kebab-case"
    if CAMEL_RE.match(name):
        return "camelCase"
    return "other"


# --- names -------------------------------------------------------------------------


@rule("ML001", "invalid-name", Severity.ERROR, "Name breaks the MCP naming rule (SEP-986).")
def _invalid_name(catalog: ToolCatalog) -> Iterator[Finding]:
    for t in catalog:
        if not NAME_RE.match(t.name):
            yield _f(
                "ML001",
                f"name {t.name!r} must be 1-128 characters of A-Z, a-z, 0-9, '.', '-' or '_'",
                t.name,
            )


@rule("ML002", "duplicate-name", Severity.ERROR, "Two tools share a name.")
def _duplicate_name(catalog: ToolCatalog) -> Iterator[Finding]:
    for name in catalog.duplicate_names():
        yield _f("ML002", f"{name!r} is defined more than once; only one can be called", name)


@rule("ML003", "mixed-name-style", Severity.INFO, "Tool names mix casing styles.")
def _mixed_style(catalog: ToolCatalog) -> Iterator[Finding]:
    styles: dict[str, list[str]] = {}
    for t in catalog:
        style = _name_style(t.name)
        if style:
            styles.setdefault(style, []).append(t.name)
    if len(styles) > 1:
        main = max(styles, key=lambda s: len(styles[s]))
        for style, names in sorted(styles.items()):
            if style != main:
                for n in names:
                    yield _f("ML003", f"{n!r} is {style}; most tools here are {main}", n)


@rule("ML004", "similar-names", Severity.WARNING, "Two tool names are nearly identical.")
def _similar_names(catalog: ToolCatalog) -> Iterator[Finding]:
    for a, b in combinations(catalog.tools, 2):
        if a.name == b.name:
            continue
        ratio = SequenceMatcher(None, a.name.lower(), b.name.lower()).ratio()
        if ratio >= SIMILAR_NAME_RATIO:
            yield _f(
                "ML004",
                f"{a.name!r} and {b.name!r} are {ratio:.0%} similar; models may mix them up",
                a.name,
            )


# --- descriptions ------------------------------------------------------------------


@rule("ML010", "missing-description", Severity.ERROR, "Tool has no description.")
def _missing_description(catalog: ToolCatalog) -> Iterator[Finding]:
    for t in catalog:
        if not (t.description or "").strip():
            yield _f("ML010", "no description; the model only has the name to go on", t.name)


@rule("ML011", "short-description", Severity.WARNING, "Description is too short to guide a model.")
def _short_description(catalog: ToolCatalog) -> Iterator[Finding]:
    for t in catalog:
        text = (t.description or "").strip()
        if text and len(text) < MIN_DESCRIPTION_CHARS:
            yield _f(
                "ML011",
                f"description is {len(text)} characters; say what it does and when to use it",
                t.name,
            )


@rule(
    "ML012", "long-description", Severity.INFO, "Description is long; it is sent on every request."
)
def _long_description(catalog: ToolCatalog) -> Iterator[Finding]:
    for t in catalog:
        n = len(t.description or "")
        if n > MAX_DESCRIPTION_CHARS:
            yield _f(
                "ML012",
                f"description is {n} characters; every tool description is sent with every request",
                t.name,
            )


@rule(
    "ML013",
    "similar-descriptions",
    Severity.WARNING,
    "Two descriptions use almost the same words.",
)
def _similar_descriptions(catalog: ToolCatalog) -> Iterator[Finding]:
    for a, b in combinations(catalog.tools, 2):
        if a.name == b.name:
            continue  # already an ML002 error
        wa, wb = _words(a.description), _words(b.description)
        if len(wa) < 3 or len(wb) < 3:
            continue
        jaccard = len(wa & wb) / len(wa | wb)
        if jaccard >= SIMILAR_DESCRIPTION_JACCARD:
            yield _f(
                "ML013",
                f"descriptions of {a.name!r} and {b.name!r} overlap {jaccard:.0%}; "
                "say how they differ",
                a.name,
            )


# --- input schemas -----------------------------------------------------------------


@rule("ML020", "schema-not-object", Severity.ERROR, "inputSchema is not a JSON Schema object.")
def _schema_not_object(catalog: ToolCatalog) -> Iterator[Finding]:
    for t in catalog:
        if not t.input_schema:
            yield _f("ML020", "no inputSchema; MCP requires one, even if it is empty", t.name)
        elif t.input_schema.get("type") != "object":
            got = t.input_schema.get("type")
            yield _f("ML020", f'inputSchema "type" must be "object" (got {got!r})', t.name)


@rule(
    "ML021",
    "required-not-defined",
    Severity.ERROR,
    "A required argument is missing from properties.",
)
def _required_not_defined(catalog: ToolCatalog) -> Iterator[Finding]:
    for t in catalog:
        props = t.input_schema.get("properties") or {}
        for name in t.input_schema.get("required") or []:
            if name not in props:
                yield _f(
                    "ML021",
                    f"{name!r} is required but not defined in properties",
                    t.name,
                    str(name),
                )


@rule("ML022", "param-missing-type", Severity.WARNING, "An argument has no type.")
def _param_missing_type(catalog: ToolCatalog) -> Iterator[Finding]:
    for t in catalog:
        props: Mapping[str, Any] = t.input_schema.get("properties") or {}
        for p in t.parameters:
            spec = props.get(p.name) or {}
            combinator = any(
                k in spec for k in ("anyOf", "oneOf", "allOf", "$ref", "enum", "const")
            )
            if p.type is None and not combinator:
                yield _f("ML022", "no type; the model has to guess the format", t.name, p.name)


@rule(
    "ML023",
    "param-missing-description",
    Severity.WARNING,
    "An argument has no description.",
)
def _param_missing_description(catalog: ToolCatalog) -> Iterator[Finding]:
    for t in catalog:
        for p in t.parameters:
            if not (p.description or "").strip():
                yield _f(
                    "ML023",
                    "no description; say what goes here and in what format",
                    t.name,
                    p.name,
                )


# --- catalog -----------------------------------------------------------------------


@rule("ML030", "large-catalog", Severity.INFO, "The server exposes many tools.")
def _large_catalog(catalog: ToolCatalog) -> Iterator[Finding]:
    if len(catalog) > MAX_TOOLS:
        yield _f(
            "ML030",
            f"{len(catalog)} tools; every definition is sent with every request, "
            "and more choices mean more chances to pick wrong",
        )


def lint(catalog: ToolCatalog, ignore: Iterable[str] = ()) -> list[Finding]:
    """Run every rule not in ``ignore`` and return findings, most severe first."""
    skip = {i.upper() for i in ignore}
    findings = [f for r in RULES.values() if r.id not in skip for f in r.check(catalog)]
    return sorted(findings, key=lambda f: (-f.severity, f.tool or "", f.rule, f.param or ""))


__all__ = ["RULES", "Finding", "Rule", "Severity", "lint"]
