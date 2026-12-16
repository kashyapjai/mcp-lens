# mcp-lens

[![CI](https://github.com/kashyapjai/mcp-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/kashyapjai/mcp-lens/actions/workflows/ci.yml)

**Test and benchmark MCP servers.** mcp-lens checks how well a [Model Context Protocol](https://modelcontextprotocol.io) server's tools are defined, and measures whether models actually pick the right tool, with the right arguments, for a given prompt.

> Status: pre-alpha. Built in the open, one shippable piece a day. See the roadmap below.

## Why

An MCP server with dozens of tools can look fine in a unit test and still fail in production: the model picks the wrong tool, fills arguments from a vague description, or two tools overlap so much that selection becomes a coin toss. These failures are invisible until users hit them. mcp-lens makes them measurable:

- **Lint** tool names, descriptions and input schemas for problems that confuse models.
- **Test** tool selection with prompt → expected tool → expected arguments cases.
- **Score** accuracy per model, with latency and token cost.
- **Gate** changes in CI, so a renamed tool or an edited description can't silently break selection.

## Quickstart

```bash
pip install -e .
```

### List the tools of a live server

Over stdio, mcp-lens starts the server for you:

```bash
mcp-lens list --cmd "python tests/servers/notes_server.py" --save notes.json
```

```
notes-test 1.2.3 (protocol 2025-11-25)
connected in 748 ms, listed 3 tools in 5 ms over 1 page(s)

TOOL          PARAMS  REQUIRED  DESC CHARS
add_note      2       1         46
search_notes  2       1         42
delete_note   1       1         0

3 tools

saved to notes.json
```

Over Streamable HTTP, point it at a running server. Pass auth or other headers with `--header`:

```bash
mcp-lens list --url http://localhost:8000/mcp --header "Authorization: Bearer $TOKEN"
```

Use `--env KEY=VALUE` to pass environment variables to a stdio server, and `--json` for machine-readable output. Pagination is followed automatically.

### Inspect a saved catalog

```bash
mcp-lens inspect tests/fixtures/weather_server.json
```

```
TOOL          PARAMS  REQUIRED  DESC CHARS
get_forecast  2       1         61
get_alerts    1       0         40
ping          0       0         0

3 tools
```

`inspect` reads a file saved by `list --save`, or any JSON saved from a `tools/list` response (a bare list, a `{"tools": [...]}` object or the full JSON-RPC response). Add `--json` for machine-readable output.

## Roadmap

| Day | Milestone | Status |
| --- | --- | --- |
| 1 | Package, typed tool model, `inspect` command, tests and CI | done |
| 2 | Connect to a live MCP server over stdio and HTTP and list its tools | done |
| 3 | Lint rules for tool names, descriptions and schemas | |
| 4 | Test-case format: prompt, expected tool, expected arguments | |
| 5 | Runner that scores tool selection on Gemini and Claude | |
| 6 | Latency and token-cost report | |
| 7 | Benchmark three open-source MCP servers and publish results | |
| 8 | GitHub Action for CI | |
| 9 | Docs, demo and v0.1 release | |
| 10 | Write-up of findings | |

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
ruff check . && ruff format --check . && mypy && pytest
```

## License

MIT
