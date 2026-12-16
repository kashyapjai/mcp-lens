"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from mcp_lens import __version__
from mcp_lens.models import CatalogError, ToolCatalog, load_catalog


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
