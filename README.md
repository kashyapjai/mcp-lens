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

### Lint tool definitions

```bash
mcp-lens lint --cmd "python tests/servers/notes_server.py"
```

```
error    ML010  delete_note: no description; the model only has the name to go on
warning  ML023  add_note.body: no description; say what goes here and in what format
warning  ML023  add_note.title: no description; say what goes here and in what format
warning  ML023  delete_note.title: no description; say what goes here and in what format
warning  ML023  search_notes.limit: no description; say what goes here and in what format
warning  ML023  search_notes.query: no description; say what goes here and in what format

3 tools checked: 1 error, 5 warnings, 0 info
```

`lint` takes a saved catalog, `--cmd` or `--url`. It exits 1 when any finding is an error, so it can gate a CI job; change that with `--fail-on warning` or `--fail-on never`. Skip a rule with `--ignore ML023`, and add `--json` for machine-readable output. All 13 rules are listed in [docs/rules.md](docs/rules.md).

## How it works

When an agent uses an MCP server, the model never sees the server's code. It sees one thing: the catalog that `tools/list` returns, with a name, a description and a JSON Schema for each tool. Every tool call the model makes is a guess based on that text. So mcp-lens treats the catalog as the thing to test.

1. **Get the catalog.** `list` and `lint` start a stdio server or connect to a Streamable HTTP URL with the official MCP Python SDK, run the `initialize` handshake, and page through `tools/list`. The result is a typed `ToolCatalog`, which is the same object whether it came from a live server or a saved JSON file.
2. **Lint it.** Each rule is a small pure function from catalog to findings. Some check the spec (names must match the SEP-986 pattern, `inputSchema` must be an object, `required` fields must exist). Others check what makes a model choose badly: missing or one-word descriptions, arguments with no description, and pairs of tools whose names or descriptions are near-duplicates. Name similarity uses `difflib`'s ratio; description overlap uses word-set Jaccard with stop words removed. Thresholds are constants at the top of `lint.py`.
3. **Report.** Findings are sorted by severity and printed as text or JSON, and the exit code says whether the catalog passes.

The linter is static and free to run. It finds the problems you can see by reading the catalog. The next step (days 4-5) is the dynamic part: sending real prompts to real models and scoring whether they pick the right tool with the right arguments, because some confusions only show up when a model actually tries.

## Roadmap

| Day | Milestone | Status |
| --- | --- | --- |
| 1 | Package, typed tool model, `inspect` command, tests and CI | done |
| 2 | Connect to a live MCP server over stdio and HTTP and list its tools | done |
| 3 | Lint rules for tool names, descriptions and schemas | done |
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
