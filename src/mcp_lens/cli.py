"""Command-line interface."""

from __future__ import annotations

import argparse
import asyncio
import json
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path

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


def _pairs(items: Sequence[str] | None, sep: str, what: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in items or []:
        key, found, value = item.partition(sep)
        if not found or not key.strip():
            raise ValueError(f"bad {what} {item!r}: expected KEY{sep}VALUE")
        out[key.strip()] = value.strip() if sep == ":" else value
    return out


def cmd_list(args: argparse.Namespace) -> int:
    # Imported here so `inspect` keeps working without the MCP SDK's import cost.
    from mcp_lens.client import ConnectionFailed, ServerTarget, fetch_snapshot

    try:
        if args.url:
            target = ServerTarget.http(args.url, headers=_pairs(args.header, ":", "header"))
        else:
            argv = shlex.split(args.cmd)
            if not argv:
                raise ValueError("--cmd is empty")
            target = ServerTarget.stdio(argv[0], argv[1:], env=_pairs(args.env, "=", "env") or None)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        snapshot = asyncio.run(fetch_snapshot(target, timeout=args.timeout))
    except ConnectionFailed as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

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
    lst.add_argument("--env", action="append", metavar="KEY=VALUE", help="env var for --cmd")
    lst.add_argument(
        "--header", action="append", metavar="NAME:VALUE", help="HTTP header for --url"
    )
    lst.add_argument("--save", metavar="PATH", help="save the catalog as JSON for `inspect`")
    lst.add_argument("--json", action="store_true", help="print machine-readable JSON")
    lst.add_argument("--timeout", type=float, default=30.0, help="seconds per request")
    lst.set_defaults(func=cmd_list)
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
