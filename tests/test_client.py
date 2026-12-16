"""End-to-end tests against a real MCP server over stdio and Streamable HTTP."""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from mcp_lens.cli import main
from mcp_lens.client import ConnectionFailed, ServerTarget, fetch_snapshot
from mcp_lens.models import load_catalog

SERVER = str(Path(__file__).parent / "servers" / "notes_server.py")


def test_target_needs_exactly_one_location() -> None:
    with pytest.raises(ValueError):
        ServerTarget()
    with pytest.raises(ValueError):
        ServerTarget(command="x", url="http://y")
    assert ServerTarget.stdio("python", ["s.py"]).label == "python s.py"
    assert ServerTarget.http("http://h/mcp").label == "http://h/mcp"


def test_stdio_snapshot() -> None:
    snap = asyncio.run(fetch_snapshot(ServerTarget.stdio(sys.executable, [SERVER])))
    assert snap.server_name == "notes-test"
    assert snap.server_version == "1.2.3"
    assert snap.pages == 1
    assert [t.name for t in snap.catalog] == ["add_note", "search_notes", "delete_note"]
    add = snap.catalog.get("add_note")
    assert add is not None
    assert {p.name: p.required for p in add.parameters} == {"title": True, "body": False}
    assert snap.connect_ms > 0
    assert snap.list_ms >= 0


def test_bad_command_raises() -> None:
    target = ServerTarget.stdio(sys.executable, ["-c", "import sys; sys.exit(3)"])
    with pytest.raises(ConnectionFailed):
        asyncio.run(fetch_snapshot(target, timeout=5))


def test_cli_list_saves_a_catalog_inspect_can_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "notes.json"
    cmd = f'"{sys.executable}" "{SERVER}"'
    assert main(["list", "--cmd", cmd, "--save", str(out)]) == 0
    printed = capsys.readouterr().out
    assert "notes-test 1.2.3" in printed
    assert "3 tools" in printed
    assert len(load_catalog(out)) == 3


def test_cli_list_json(capsys: pytest.CaptureFixture[str]) -> None:
    cmd = f'"{sys.executable}" "{SERVER}"'
    assert main(["list", "--cmd", cmd, "--json", "--env", "MCP_LENS_TEST=1"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["server"]["name"] == "notes-test"
    assert [t["name"] for t in data["tools"]] == ["add_note", "search_notes", "delete_note"]


def test_cli_list_bad_env(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list", "--cmd", "python x.py", "--env", "NOEQUALS"]) == 2
    assert "expected KEY=VALUE" in capsys.readouterr().err


def test_cli_list_empty_cmd(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list", "--cmd", "   "]) == 2
    assert "empty" in capsys.readouterr().err


def test_cli_list_connection_error(capsys: pytest.CaptureFixture[str]) -> None:
    cmd = f'"{sys.executable}" -c "import sys; sys.exit(3)"'
    assert main(["list", "--cmd", cmd, "--timeout", "5"]) == 1
    assert "could not list tools" in capsys.readouterr().err


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@pytest.fixture
def http_server() -> Iterator[str]:
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, SERVER, "--http", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        else:
            pytest.fail("HTTP test server did not start")
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_http_snapshot(http_server: str) -> None:
    snap = asyncio.run(fetch_snapshot(ServerTarget.http(http_server)))
    assert snap.server_name == "notes-test"
    assert len(snap.catalog) == 3


def test_cli_list_http_with_header(http_server: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list", "--url", http_server, "--header", "X-Test: 1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["server"]["name"] == "notes-test"


def test_cli_list_bad_header(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list", "--url", "http://127.0.0.1:1/mcp", "--header", "nocolon"]) == 2
    assert "expected KEY:VALUE" in capsys.readouterr().err
