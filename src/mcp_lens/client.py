"""Connect to a live MCP server and fetch its tool catalog.

Two transports are supported:

* **stdio**: mcp-lens starts the server as a subprocess and talks to it over
  stdin/stdout. This is how most local servers (and Claude Desktop) run them.
* **Streamable HTTP**: mcp-lens connects to a server that is already running at a URL.

Either way the result is the same :class:`~mcp_lens.models.ToolCatalog` the rest of
mcp-lens works with, plus a little metadata about the connection.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

from mcp_lens import __version__
from mcp_lens.models import ToolCatalog

MAX_PAGES = 100
"""Upper bound on tools/list pages, so a server that never stops paginating can't hang us."""


class ConnectionFailed(RuntimeError):
    """Raised when mcp-lens cannot connect to or talk to a server."""


@dataclass(frozen=True)
class ServerTarget:
    """Where a server lives: a command to run over stdio, or an HTTP URL."""

    command: str | None = None
    args: tuple[str, ...] = ()
    env: Mapping[str, str] | None = None
    url: str | None = None
    headers: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        if (self.command is None) == (self.url is None):
            raise ValueError("give exactly one of a stdio command or an HTTP url")

    @property
    def label(self) -> str:
        if self.url is not None:
            return self.url
        return " ".join([self.command or "", *self.args]).strip()

    @classmethod
    def stdio(
        cls, command: str, args: Sequence[str] = (), env: Mapping[str, str] | None = None
    ) -> ServerTarget:
        return cls(command=command, args=tuple(args), env=env)

    @classmethod
    def http(cls, url: str, headers: Mapping[str, str] | None = None) -> ServerTarget:
        return cls(url=url, headers=headers)


@dataclass(frozen=True)
class Snapshot:
    """A tool catalog fetched from a live server, with connection details."""

    catalog: ToolCatalog
    server_name: str | None
    server_version: str | None
    protocol_version: str | None
    connect_ms: float
    list_ms: float
    pages: int

    def to_dict(self) -> dict[str, Any]:
        """The shape ``mcp-lens inspect`` reads back: a ``tools`` list plus metadata."""
        return {
            "server": {
                "name": self.server_name,
                "version": self.server_version,
                "protocolVersion": self.protocol_version,
            },
            "timing_ms": {"connect": round(self.connect_ms, 1), "list": round(self.list_ms, 1)},
            "pages": self.pages,
            "tools": [
                {
                    "name": t.name,
                    **({"description": t.description} if t.description is not None else {}),
                    "inputSchema": dict(t.input_schema),
                }
                for t in self.catalog
            ],
        }


def _transport(target: ServerTarget) -> AbstractAsyncContextManager[Any]:
    if target.url is not None:
        client = httpx2.AsyncClient(
            headers=dict(target.headers or {}),
            timeout=httpx2.Timeout(30.0, read=300.0),
        )
        return streamable_http_client(target.url, http_client=client)
    assert target.command is not None
    params = StdioServerParameters(
        command=target.command,
        args=list(target.args),
        env=dict(target.env) if target.env is not None else None,
    )
    # The server's stderr goes to the real process stderr. Passing sys.stderr would
    # break when it has been swapped for an object with no file descriptor (as
    # pytest's capture does), because the child process needs a real file.
    return stdio_client(params, errlog=sys.__stderr__ or sys.stderr)


def _tool_to_dict(tool: types.Tool) -> dict[str, Any]:
    data: dict[str, Any] = tool.model_dump(by_alias=True, exclude_none=True, mode="json")
    return data


async def fetch_snapshot(target: ServerTarget, timeout: float = 30.0) -> Snapshot:
    """Connect to ``target``, run ``initialize`` and every page of ``tools/list``."""
    started = time.perf_counter()
    try:
        async with _transport(target) as (read, write):
            client_info = types.Implementation(name="mcp-lens", version=__version__)
            async with ClientSession(
                read, write, read_timeout_seconds=timeout, client_info=client_info
            ) as session:
                init = await session.initialize()
                connected = time.perf_counter()

                raw: list[dict[str, Any]] = []
                cursor: str | None = None
                pages = 0
                while True:
                    params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
                    result = await session.list_tools(params=params)
                    pages += 1
                    raw.extend(_tool_to_dict(t) for t in result.tools)
                    cursor = result.next_cursor
                    if not cursor:
                        break
                    if pages >= MAX_PAGES:
                        raise ConnectionFailed(f"tools/list did not finish after {MAX_PAGES} pages")
                listed = time.perf_counter()
    except ConnectionFailed:
        raise
    except Exception as exc:
        raise ConnectionFailed(f"could not list tools from {target.label}: {exc}") from exc

    server_info = init.server_info
    return Snapshot(
        catalog=ToolCatalog.from_obj(raw, server=server_info.name if server_info else None),
        server_name=server_info.name if server_info else None,
        server_version=server_info.version if server_info else None,
        protocol_version=str(init.protocol_version) if init.protocol_version else None,
        connect_ms=(connected - started) * 1000,
        list_ms=(listed - connected) * 1000,
        pages=pages,
    )
