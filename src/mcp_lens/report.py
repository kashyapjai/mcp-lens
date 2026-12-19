"""Score recorded tool calls against a test suite.

The day 5 runner will send each case's prompt to a model and record what it called.
This module is the other half: given those records, from mcp-lens or from any agent
harness, it grades every case and builds a per-model report.

A results file is JSON Lines, one record per case and model::

    {"case": "save-groceries", "model": "gemini-2.5-flash",
     "tool": "add_note", "args": {"title": "groceries", "body": "milk, eggs"},
     "latency_ms": 840, "input_tokens": 512, "output_tokens": 31}

``tool`` is null when the model answered without calling a tool. ``latency_ms`` and
the token counts are optional.

A prices file turns token counts into dollars, so models can be compared on what a
correct answer costs, not only on accuracy. It maps each model to its price in USD
per million tokens::

    gemini-2.5-flash: {input: 0.30, output: 2.50}
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from mcp_lens.cases import CaseResult, Suite, ToolCall, score

NO_TOOL = "(no tool)"


class ResultsError(ValueError):
    """Raised when a results file cannot be parsed or doesn't match the suite."""


@dataclass(frozen=True)
class Record:
    case: str
    model: str
    tool: str | None
    args: Mapping[str, Any] = field(default_factory=dict)
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None

    @classmethod
    def from_dict(cls, data: Any, where: str) -> Record:
        if not isinstance(data, Mapping):
            raise ResultsError(f"{where}: must be a JSON object")
        case, model, tool = data.get("case"), data.get("model"), data.get("tool")
        if not isinstance(case, str) or not case:
            raise ResultsError(f"{where}: 'case' must be a case id")
        if not isinstance(model, str) or not model:
            raise ResultsError(f"{where}: 'model' must be a non-empty string")
        if tool is not None and not (isinstance(tool, str) and tool):
            raise ResultsError(f"{where}: 'tool' must be a tool name or null")
        args = data.get("args") or {}
        if not isinstance(args, Mapping):
            raise ResultsError(f"{where}: 'args' must be an object")
        latency = data.get("latency_ms")
        if latency is not None and (
            isinstance(latency, bool) or not isinstance(latency, int | float) or latency < 0
        ):
            raise ResultsError(f"{where}: 'latency_ms' must be a number >= 0")
        tokens = {}
        for key in ("input_tokens", "output_tokens"):
            value = data.get(key)
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ResultsError(f"{where}: '{key}' must be a whole number >= 0")
            tokens[key] = value
        return cls(case, model, tool, dict(args), latency, **tokens)


@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: float
    output: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input + output_tokens * self.output) / 1_000_000


def load_prices(path: str | Path) -> dict[str, Price]:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    try:
        data = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ResultsError(f"{path}: not valid {path.suffix.lstrip('.') or 'YAML'}: {exc}") from exc
    if not isinstance(data, Mapping) or not data:
        raise ResultsError(f"{path}: prices must map each model to {{input: ..., output: ...}}")
    prices = {}
    for model, entry in data.items():
        where = f"{path}: model {model!r}"
        if not isinstance(entry, Mapping) or set(entry) != {"input", "output"}:
            raise ResultsError(f"{where}: needs exactly 'input' and 'output'")
        for key in ("input", "output"):
            value = entry[key]
            if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
                raise ResultsError(f"{where}: '{key}' must be a number >= 0")
        prices[str(model)] = Price(float(entry["input"]), float(entry["output"]))
    return prices


def load_results(path: str | Path) -> list[Record]:
    records = []
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        where = f"{path}:{number}"
        try:
            data = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ResultsError(f"{where}: not valid JSON: {exc.msg}") from exc
        records.append(Record.from_dict(data, where))
    if not records:
        raise ResultsError(f"{path}: no results")
    return records


@dataclass(frozen=True)
class Graded:
    record: Record
    result: CaseResult


@dataclass(frozen=True)
class ModelReport:
    model: str
    graded: tuple[Graded, ...]
    missing: tuple[str, ...]
    price: Price | None = None

    @property
    def run(self) -> int:
        return len(self.graded)

    @property
    def passed(self) -> int:
        return sum(g.result.passed for g in self.graded)

    @property
    def right_tool(self) -> int:
        return sum(g.result.tool_ok for g in self.graded)

    @property
    def accuracy(self) -> float:
        """Share of the suite's cases that passed. A case with no result counts as failed."""
        total = self.run + len(self.missing)
        return self.passed / total if total else 0.0

    @property
    def tool_accuracy(self) -> float:
        total = self.run + len(self.missing)
        return self.right_tool / total if total else 0.0

    @property
    def arg_accuracy(self) -> float | None:
        """Of the cases where the right tool was called, how many had the right arguments."""
        return self.passed / self.right_tool if self.right_tool else None

    @property
    def failures(self) -> list[Graded]:
        return [g for g in self.graded if not g.result.passed]

    @property
    def confusions(self) -> list[tuple[str, str, int]]:
        """(expected, called, count) for every wrong-tool pick, most common first."""
        counts: Counter[tuple[str, str]] = Counter()
        for g in self.graded:
            if not g.result.tool_ok:
                expected = self._expected[g.record.case] or NO_TOOL
                counts[(expected, g.record.tool or NO_TOOL)] += 1
        return [(e, c, n) for (e, c), n in counts.most_common()]

    @property
    def median_latency_ms(self) -> float | None:
        values = sorted(g.record.latency_ms for g in self.graded if g.record.latency_ms is not None)
        if not values:
            return None
        mid = len(values) // 2
        return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2

    @property
    def p95_latency_ms(self) -> float | None:
        """Nearest-rank 95th percentile, so it is always a latency that was recorded."""
        values = sorted(g.record.latency_ms for g in self.graded if g.record.latency_ms is not None)
        if not values:
            return None
        return values[max(0, math.ceil(0.95 * len(values)) - 1)]

    @property
    def cost_usd(self) -> float | None:
        """Spend on the cases run, or None without a price or with any token count missing.

        A partial count would understate the cost, so it is not reported at all.
        """
        if self.price is None or not self.graded:
            return None
        recs = [g.record for g in self.graded]
        if any(r.input_tokens is None or r.output_tokens is None for r in recs):
            return None
        return sum(self.price.cost(r.input_tokens or 0, r.output_tokens or 0) for r in recs)

    @property
    def cost_per_pass_usd(self) -> float | None:
        """What one correct answer costs: total spend over passed cases."""
        cost = self.cost_usd
        if cost is None or not self.passed:
            return None
        return cost / self.passed

    @property
    def tokens(self) -> tuple[int, int] | None:
        """(input, output) token totals, or None if no record has token counts."""
        recs = [g.record for g in self.graded]
        if all(r.input_tokens is None and r.output_tokens is None for r in recs):
            return None
        return (
            sum(r.input_tokens or 0 for r in recs),
            sum(r.output_tokens or 0 for r in recs),
        )

    # Filled in by build_report so confusions can name the expected tool.
    _expected: Mapping[str, str | None] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        tokens = self.tokens
        return {
            "model": self.model,
            "cases_run": self.run,
            "cases_missing": list(self.missing),
            "passed": self.passed,
            "accuracy": round(self.accuracy, 4),
            "tool_accuracy": round(self.tool_accuracy, 4),
            "arg_accuracy": None if self.arg_accuracy is None else round(self.arg_accuracy, 4),
            "median_latency_ms": self.median_latency_ms,
            "p95_latency_ms": self.p95_latency_ms,
            "input_tokens": tokens[0] if tokens else None,
            "output_tokens": tokens[1] if tokens else None,
            "cost_usd": _round(self.cost_usd),
            "cost_per_pass_usd": _round(self.cost_per_pass_usd),
            "confusions": [{"expected": e, "called": c, "count": n} for e, c, n in self.confusions],
            "failures": [
                {
                    "case": g.record.case,
                    "tool": g.record.tool,
                    "args": dict(g.record.args),
                    "problems": list(g.result.problems),
                }
                for g in self.failures
            ],
        }


def _round(x: float | None) -> float | None:
    return None if x is None else round(x, 6)


def build_report(
    suite: Suite, records: Iterable[Record], prices: Mapping[str, Price] | None = None
) -> list[ModelReport]:
    """Grade every record and group by model, in the order models first appear."""
    cases = {c.id: c for c in suite}
    by_model: dict[str, dict[str, Record]] = {}
    for r in records:
        if r.case not in cases:
            raise ResultsError(f"result for unknown case {r.case!r} (model {r.model!r})")
        seen = by_model.setdefault(r.model, {})
        if r.case in seen:
            raise ResultsError(f"two results for case {r.case!r} from model {r.model!r}")
        seen[r.case] = r
    expected = {c.id: c.tool for c in suite}
    reports = []
    for model, recs in by_model.items():
        graded = tuple(
            Graded(recs[c.id], score(c, _call(recs[c.id]))) for c in suite if c.id in recs
        )
        missing = tuple(c.id for c in suite if c.id not in recs)
        price = (prices or {}).get(model)
        reports.append(ModelReport(model, graded, missing, price, _expected=expected))
    return reports


def _call(r: Record) -> ToolCall | None:
    return None if r.tool is None else ToolCall(r.tool, r.args)


def percent(x: float | None) -> str:
    return "-" if x is None else f"{x:.0%}"


def dollars(x: float | None) -> str:
    if x is None:
        return "-"
    return f"${x:.4f}" if x < 1 else f"${x:,.2f}"


def summary_rows(reports: Sequence[ModelReport], cost: bool = False) -> list[tuple[str, ...]]:
    """One row per model; ``cost`` adds the COST and PER PASS columns."""
    rows: list[tuple[str, ...]] = []
    for m in reports:
        tokens = m.tokens
        latency = m.median_latency_ms
        rows.append(
            (
                m.model,
                f"{m.passed}/{m.run + len(m.missing)}",
                percent(m.accuracy),
                percent(m.tool_accuracy),
                percent(m.arg_accuracy),
                "-" if latency is None else f"{latency:.0f} ms",
                "-" if tokens is None else f"{tokens[0]:,} / {tokens[1]:,}",
            )
            + ((dollars(m.cost_usd), dollars(m.cost_per_pass_usd)) if cost else ())
        )
    return rows


SUMMARY_HEADERS = (
    "MODEL",
    "PASSED",
    "ACCURACY",
    "RIGHT TOOL",
    "RIGHT ARGS",
    "MEDIAN",
    "TOKENS IN / OUT",
)
COST_HEADERS = ("COST", "PER PASS")
