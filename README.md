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
mcp-lens inspect tests/fixtures/weather_server.json
```

```
TOOL          PARAMS  REQUIRED  DESC CHARS
get_forecast  2       1         61
get_alerts    1       0         40
ping          0       0         0

3 tools
```

`inspect` reads a JSON file saved from a server's `tools/list` response (a bare list, a `{"tools": [...]}` object or the full JSON-RPC response). Add `--json` for machine-readable output.

## Roadmap

| Day | Milestone | Status |
| --- | --- | --- |
| 1 | Package, typed tool model, `inspect` command, tests and CI | done |
| 2 | Connect to a live MCP server over stdio and HTTP and list its tools | |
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
