"""Command-line interface."""

from __future__ import annotations

import argparse
import asyncio
import json
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from mcp_lens import __version__
from mcp_lens import github as gh
from mcp_lens.cases import Issue, Suite, SuiteError, check_suite, coverage, load_suite
from mcp_lens.diff import Change, diff_catalogs
from mcp_lens.lint import RULES, Finding, Severity, lint
from mcp_lens.models import CatalogError, ToolCatalog, load_catalog

if TYPE_CHECKING:
    from mcp_lens.client import ServerTarget, Snapshot
    from mcp_lens.report import ModelReport


def _summary(catalog: ToolCatalog) -> dict[str, object]:
    return {
        "server": catalog.server,
        "tool_count": len(catalog),
        "tools": [
            {
                "name": t.name,
                "params": len(t.parameters),
                "required": sum(p.required for p in t.parameters),
                "description_chars": len(t.description or ""),
            }
            for t in catalog
        ],
        "duplicate_names": catalog.duplicate_names(),
    }


def _print_table(catalog: ToolCatalog) -> None:
    rows = [("TOOL", "PARAMS", "REQUIRED", "DESC CHARS")]
    for t in catalog:
        rows.append(
            (
                t.name,
                str(len(t.parameters)),
                str(sum(p.required for p in t.parameters)),
                str(len(t.description or "")),
            )
        )
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    print(f"\n{len(catalog)} tools")
    dupes = catalog.duplicate_names()
    if dupes:
        print(f"duplicate tool names: {', '.join(dupes)}")


def cmd_inspect(args: argparse.Namespace) -> int:
    try:
        catalog = load_catalog(args.catalog)
    except (OSError, CatalogError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(_summary(catalog), indent=2))
    else:
        _print_table(catalog)
    return 0


def _pairs(items: Sequence[str] | None, sep: str, what: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        key, found, value = item.partition(sep)
        if not found or not key.strip():
            raise ValueError(f"bad {what} {item!r}: expected KEY{sep}VALUE")
        out[key.strip()] = value.strip() if sep == ":" else value
    return out


def _target(args: argparse.Namespace) -> ServerTarget:
    from mcp_lens.client import ServerTarget

    if args.url:
        return ServerTarget.http(args.url, headers=_pairs(args.header, ":", "header"))
    argv = shlex.split(args.cmd)
    if not argv:
        raise ValueError("--cmd is empty")
    return ServerTarget.stdio(argv[0], argv[1:], env=_pairs(args.env, "=", "env") or None)


def _fetch(args: argparse.Namespace) -> Snapshot | int:
    """Connect to the server the args name. Returns an exit code on failure."""
    # Imported here so offline commands work without the MCP SDK's import cost.
    from mcp_lens.client import ConnectionFailed, fetch_snapshot

    try:
        target = _target(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    try:
        return asyncio.run(fetch_snapshot(target, timeout=args.timeout))
    except ConnectionFailed as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def cmd_list(args: argparse.Namespace) -> int:
    snapshot = _fetch(args)
    if isinstance(snapshot, int):
        return snapshot

    data = snapshot.to_dict()
    if args.save:
        Path(args.save).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if args.json:
        print(json.dumps(data, indent=2))
        return 0

    name = snapshot.server_name or "unknown server"
    version = f" {snapshot.server_version}" if snapshot.server_version else ""
    print(f"{name}{version} (protocol {snapshot.protocol_version or 'unknown'})")
    print(
        f"connected in {snapshot.connect_ms:.0f} ms, listed {len(snapshot.catalog)} tools "
        f"in {snapshot.list_ms:.0f} ms over {snapshot.pages} page(s)\n"
    )
    _print_table(snapshot.catalog)
    if args.save:
        print(f"\nsaved to {args.save}")
    return 0


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _print_findings(findings: Sequence[Finding], tool_count: int) -> None:
    for f in findings:
        where = f.tool or "(catalog)"
        if f.param:
            where += f".{f.param}"
        print(f"{f.severity!s:<7}  {f.rule}  {where}: {f.message}")
    counts = {s: sum(f.severity == s for f in findings) for s in Severity}
    if findings:
        print()
    errors, warnings, info = (counts[s] for s in (Severity.ERROR, Severity.WARNING, Severity.INFO))
    print(
        f"{_plural(tool_count, 'tool')} checked: {_plural(errors, 'error')}, "
        f"{_plural(warnings, 'warning')}, {info} info"
    )


def _counts(severities: Sequence[Severity]) -> str:
    n = {s: severities.count(s) for s in Severity}
    return (
        f"{_plural(n[Severity.ERROR], 'error')}, {_plural(n[Severity.WARNING], 'warning')}, "
        f"{n[Severity.INFO]} info"
    )


def _github_lint(findings: Sequence[Finding], catalog: ToolCatalog, path: str | None) -> None:
    for f in findings:
        where = f.tool or "catalog"
        if f.param:
            where += f".{f.param}"
        print(gh.annotation(f.severity, f"{f.rule} {where}", f.message, file=path))
    headline = (
        f"**{catalog.server or 'server'}**: {_plural(len(catalog), 'tool')} checked, "
        f"{_counts([f.severity for f in findings])}."
    )
    rows = [
        (
            str(f.severity),
            f.rule,
            f"`{f.tool or '(catalog)'}`",
            f"`{f.param}`" if f.param else "",
            f.message,
        )
        for f in findings
    ]
    gh.write_summary(
        gh.markdown_table(
            "mcp-lens lint", headline, ["Severity", "Rule", "Tool", "Argument", "Finding"], rows
        )
    )


def _github_cases(
    issues: Sequence[Issue], suite: Suite, path: str, covered: int, total: int
) -> None:
    lines = gh.case_lines(path)
    for i in issues:
        title = f"{i.code} {i.case}" if i.case else i.code
        line = lines.get(i.case) if i.case else None
        print(gh.annotation(i.severity, title, i.message, file=path, line=line))
    headline = (
        f"**{suite.name}**: {_plural(len(suite), 'case')} cover {covered} of "
        f"{_plural(total, 'tool')}, {_counts([i.severity for i in issues])}."
    )
    rows = [(str(i.severity), i.code, f"`{i.case}`" if i.case else "", i.message) for i in issues]
    gh.write_summary(
        gh.markdown_table("mcp-lens cases", headline, ["Severity", "Code", "Case", "Issue"], rows)
    )


def _catalog_from(args: argparse.Namespace) -> ToolCatalog | int:
    """Load the catalog from a file, --cmd or --url. Returns an exit code on failure."""
    sources = [s for s in (args.catalog, args.cmd, args.url) if s]
    if len(sources) != 1:
        print("error: give exactly one of CATALOG, --cmd or --url", file=sys.stderr)
        return 2
    if args.catalog:
        try:
            return load_catalog(args.catalog)
        except (OSError, CatalogError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    snapshot = _fetch(args)
    return snapshot if isinstance(snapshot, int) else snapshot.catalog


def cmd_cases(args: argparse.Namespace) -> int:
    try:
        suite = load_suite(args.suite)
    except (OSError, SuiteError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    catalog = _catalog_from(args)
    if isinstance(catalog, int):
        return catalog
    issues = check_suite(suite, catalog)
    covered, total = coverage(suite, catalog)
    if args.json:
        print(
            json.dumps(
                {
                    "suite": suite.name,
                    "server": catalog.server,
                    "case_count": len(suite),
                    "tools_covered": covered,
                    "tool_count": total,
                    "issues": [i.to_dict() for i in issues],
                },
                indent=2,
            )
        )
    else:
        for i in issues:
            where = f"{i.case}: " if i.case else ""
            print(f"{i.severity!s:<7}  {i.code}  {where}{i.message}")
        if issues:
            print()
        errors = sum(i.severity is Severity.ERROR for i in issues)
        print(
            f"{_plural(len(suite), 'case')} cover {covered} of {_plural(total, 'tool')}: "
            f"{_plural(errors, 'error')}"
        )
    if args.github:
        _github_cases(issues, suite, args.suite, covered, total)
    return 1 if any(i.severity is Severity.ERROR for i in issues) else 0


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
    all_rows = [tuple(headers), *rows]
    widths = [max(len(r[i]) for r in all_rows) for i in range(len(headers))]
    for row in all_rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())


def _confusion(expected: str, called: str, n: int) -> str:
    from mcp_lens.report import NO_TOOL

    if expected == NO_TOOL:
        return f"{_plural(n, 'prompt')} that needed no tool went to {called}"
    if called == NO_TOOL:
        return f"{_plural(n, 'prompt')} for {expected} got no tool call"
    return f"{_plural(n, 'prompt')} for {expected} went to {called}"


def cmd_score(args: argparse.Namespace) -> int:
    from mcp_lens import report as rp

    try:
        suite = load_suite(args.suite)
        prices = rp.load_prices(args.prices) if args.prices else None
        reports = rp.build_report(suite, rp.load_results(args.results), prices)
    except (OSError, SuiteError, rp.ResultsError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    cost = prices is not None
    headers = rp.SUMMARY_HEADERS + (rp.COST_HEADERS if cost else ())

    if args.json:
        print(json.dumps({"suite": suite.name, "models": [m.to_dict() for m in reports]}, indent=2))
    else:
        _table(headers, rp.summary_rows(reports, cost))
        if cost:
            for m in reports:
                if m.price is None:
                    print(f"note: no price for {m.model}, so its cost is not shown")
                elif m.cost_usd is None:
                    print(f"note: {m.model} has results without token counts, so no cost")
        for m in reports:
            if not (m.failures or m.missing):
                continue
            print(f"\n{m.model}")
            for g in m.failures:
                print(f"  FAIL  {g.record.case}: {'; '.join(g.result.problems)}")
            for case_id in m.missing:
                print(f"  MISS  {case_id}: no result")
            for expected, called, n in m.confusions:
                print(f"  wrong tool: {_confusion(expected, called, n)}")
    if args.github:
        _github_score(suite, reports, args.results, cost)

    if args.min_accuracy is None:
        return 0
    low = [m for m in reports if m.accuracy < args.min_accuracy]
    for m in low:
        print(
            f"error: {m.model} accuracy {rp.percent(m.accuracy)} is below "
            f"{rp.percent(args.min_accuracy)}",
            file=sys.stderr,
        )
    return 1 if low else 0


def _github_score(
    suite: Suite, reports: Sequence[ModelReport], path: str, cost: bool = False
) -> None:
    from mcp_lens import report as rp

    for m in reports:
        for g in m.failures:
            print(
                gh.annotation(
                    Severity.ERROR,
                    f"{m.model} {g.record.case}",
                    "; ".join(g.result.problems),
                    file=path,
                )
            )
    headline = f"**{suite.name}**: {_plural(len(suite), 'case')}, {_plural(len(reports), 'model')}."
    md = gh.markdown_table(
        "mcp-lens score",
        headline,
        [h.title() for h in rp.SUMMARY_HEADERS + (rp.COST_HEADERS if cost else ())],
        rp.summary_rows(reports, cost),
    )
    confusion_rows = [
        (m.model, f"`{e}`", f"`{c}`", str(n)) for m in reports for e, c, n in m.confusions
    ]
    if confusion_rows:
        md += "\n" + gh.markdown_table(
            "Wrong-tool picks",
            "Prompts meant for one tool that went to another.",
            ["Model", "Expected", "Called", "Prompts"],
            confusion_rows,
        )
    gh.write_summary(md)


def _add_catalog_source(p: argparse.ArgumentParser) -> None:
    p.add_argument("catalog", nargs="?", help="saved tools/list JSON (or use --cmd / --url)")
    p.add_argument("--cmd", help="command that starts a stdio server")
    p.add_argument("--url", help="URL of a Streamable HTTP server")
    _add_server_args(p)


def cmd_lint(args: argparse.Namespace) -> int:
    if args.rules:
        for r in RULES.values():
            print(f"{r.id}  {r.name:<27} {r.severity!s:<7}  {r.summary}")
        return 0
    catalog = _catalog_from(args)
    if isinstance(catalog, int):
        return catalog

    unknown = {i.upper() for i in args.ignore or []} - RULES.keys()
    if unknown:
        print(f"error: unknown rule(s): {', '.join(sorted(unknown))}", file=sys.stderr)
        return 2
    findings = lint(catalog, ignore=args.ignore or [])
    if args.json:
        print(
            json.dumps(
                {
                    "server": catalog.server,
                    "tool_count": len(catalog),
                    "findings": [f.to_dict() for f in findings],
                },
                indent=2,
            )
        )
    else:
        _print_findings(findings, len(catalog))
    if args.github:
        _github_lint(findings, catalog, args.catalog)
    if args.fail_on == "never":
        return 0
    threshold = Severity[args.fail_on.upper()]
    return 1 if any(f.severity >= threshold for f in findings) else 0


def _github_diff(changes: Sequence[Change], baseline: str, path: str | None) -> None:
    for c in changes:
        where = c.tool + (f".{c.param}" if c.param else "")
        print(gh.annotation(c.severity, f"{c.code} {where}", c.message, file=path))
    n = {label: sum(1 for c in changes if c.label == label) for label in ("breaking", "risky")}
    headline = (
        f"**{baseline}** -> **{path or 'live server'}**: {_plural(len(changes), 'change')}, "
        f"{n['breaking']} breaking, {n['risky']} risky."
    )
    rows = [
        (c.label, c.code, f"`{c.tool}`", f"`{c.param}`" if c.param else "", c.message)
        for c in changes
    ]
    gh.write_summary(
        gh.markdown_table(
            "mcp-lens diff", headline, ["Impact", "Code", "Tool", "Argument", "Change"], rows
        )
    )


DIFF_FAIL = {"breaking": Severity.ERROR, "risky": Severity.WARNING}


def cmd_diff(args: argparse.Namespace) -> int:
    try:
        old = load_catalog(args.baseline)
    except (OSError, CatalogError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    new = _catalog_from(args)
    if isinstance(new, int):
        return new
    changes = diff_catalogs(old, new)
    if args.json:
        print(json.dumps({"changes": [c.to_dict() for c in changes]}, indent=2))
    elif not changes:
        print("No changes to the tool catalog.")
    else:
        width = max(len(c.tool + (f".{c.param}" if c.param else "")) for c in changes)
        for c in changes:
            where = c.tool + (f".{c.param}" if c.param else "")
            print(f"{c.label:<8}  {c.code}  {where:<{width}}  {c.message}")
        counts = {label: sum(1 for c in changes if c.label == label) for label in LABEL_ORDER}
        print(
            f"\n{_plural(len(changes), 'change')}: "
            + ", ".join(f"{counts[k]} {k}" for k in LABEL_ORDER)
            + "."
        )
    if args.github:
        _github_diff(changes, args.baseline, args.catalog)
    if args.fail_on == "never":
        return 0
    threshold = DIFF_FAIL[args.fail_on]
    return 1 if any(c.severity >= threshold for c in changes) else 0


LABEL_ORDER = ("breaking", "risky", "safe")


def _add_server_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--env", action="append", metavar="KEY=VALUE", help="env var for --cmd")
    p.add_argument("--header", action="append", metavar="NAME:VALUE", help="HTTP header for --url")
    p.add_argument("--timeout", type=float, default=30.0, help="seconds per request")


def _fraction(text: str) -> float:
    value = float(text)
    if not 0 <= value <= 1:
        raise argparse.ArgumentTypeError("must be between 0 and 1")
    return value


GITHUB_HELP = "also print GitHub Actions annotations and write the job summary"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp-lens",
        description="Test and benchmark MCP servers.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    inspect = sub.add_parser("inspect", help="summarise a saved tools/list catalog")
    inspect.add_argument("catalog", help="path to a JSON file saved from tools/list")
    inspect.add_argument("--json", action="store_true", help="print machine-readable JSON")
    inspect.set_defaults(func=cmd_inspect)

    lst = sub.add_parser("list", help="connect to a live MCP server and list its tools")
    where = lst.add_mutually_exclusive_group(required=True)
    where.add_argument("--cmd", help='command that starts a stdio server, e.g. "python server.py"')
    where.add_argument(
        "--url", help="URL of a Streamable HTTP server, e.g. http://localhost:8000/mcp"
    )
    _add_server_args(lst)
    lst.add_argument("--save", metavar="PATH", help="save the catalog as JSON for `inspect`")
    lst.add_argument("--json", action="store_true", help="print machine-readable JSON")
    lst.set_defaults(func=cmd_list)

    lnt = sub.add_parser("lint", help="check tool names, descriptions and input schemas")
    _add_catalog_source(lnt)
    lnt.add_argument(
        "--ignore", action="append", metavar="RULE", help="skip a rule, e.g. ML011 (repeatable)"
    )
    lnt.add_argument(
        "--fail-on",
        choices=["error", "warning", "info", "never"],
        default="error",
        help="exit 1 if any finding is this severe or worse (default: error)",
    )
    lnt.add_argument("--json", action="store_true", help="print machine-readable JSON")
    lnt.add_argument("--rules", action="store_true", help="list every rule and exit")
    lnt.add_argument("--github", action="store_true", help=GITHUB_HELP)
    lnt.set_defaults(func=cmd_lint)

    cas = sub.add_parser(
        "cases", help="check a test-case suite against a server's tools before a model run"
    )
    cas.add_argument("suite", help="YAML or JSON file of test cases")
    _add_catalog_source(cas)
    cas.add_argument("--json", action="store_true", help="print machine-readable JSON")
    cas.add_argument("--github", action="store_true", help=GITHUB_HELP)
    cas.set_defaults(func=cmd_cases)

    dif = sub.add_parser(
        "diff", help="compare a saved catalog with the current one and flag breaking changes"
    )
    dif.add_argument("baseline", help="saved tools/list JSON to compare against")
    _add_catalog_source(dif)
    dif.add_argument(
        "--fail-on",
        choices=["breaking", "risky", "never"],
        default="breaking",
        help="exit 1 if any change is this severe or worse (default: breaking)",
    )
    dif.add_argument("--json", action="store_true", help="print machine-readable JSON")
    dif.add_argument("--github", action="store_true", help=GITHUB_HELP)
    dif.set_defaults(func=cmd_diff)

    sco = sub.add_parser("score", help="grade recorded tool calls against a test-case suite")
    sco.add_argument("suite", help="YAML or JSON file of test cases")
    sco.add_argument("results", help="JSON Lines file of recorded calls, one per case and model")
    sco.add_argument("--json", action="store_true", help="print machine-readable JSON")
    sco.add_argument("--github", action="store_true", help=GITHUB_HELP)
    sco.add_argument(
        "--prices",
        metavar="FILE",
        help="YAML or JSON of USD per million tokens per model, adds cost and cost per pass",
    )
    sco.add_argument(
        "--min-accuracy",
        type=_fraction,
        metavar="0-1",
        help="exit 1 if any model's accuracy is below this, e.g. 0.9",
    )
    sco.set_defaults(func=cmd_score)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
