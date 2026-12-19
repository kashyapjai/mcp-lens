# mcp-lens

[![CI](https://github.com/kashyapjai/mcp-lens/actions/workflows/ci.yml/badge.svg)](https://github.com/kashyapjai/mcp-lens/actions/workflows/ci.yml)

**Test and benchmark MCP servers.** mcp-lens checks how well a [Model Context Protocol](https://modelcontextprotocol.io) server's tools are defined, and measures whether models actually pick the right tool, with the right arguments, for a given prompt.

> Status: pre-alpha. Built in the open, one shippable piece a day. See the roadmap below.

## Why

An MCP server with dozens of tools can look fine in a unit test and still fail in production: the model picks the wrong tool, fills arguments from a vague description, or two tools overlap so much that selection becomes a coin toss. These failures are invisible until users hit them. mcp-lens makes them measurable:

- **Lint** tool names, descriptions and input schemas for problems that confuse models.
- **Test** tool selection with prompt → expected tool → expected arguments cases.
- **Score** accuracy per model, with latency and token cost.
- **Diff** two versions of a server and flag changes that break existing callers.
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

### Write test cases

A suite says, for each prompt, which tool a good model should call and with what arguments. Values can be exact or use a matcher like `{$contains: milk}` or `{$regex: "(?i)goa"}`, and `tool: null` marks prompts that need no tool:

```yaml
cases:
  - id: save-groceries
    prompt: "Save a note called groceries: milk, eggs and bread"
    expect:
      tool: add_note
      args:
        title: groceries
        body: {$contains: milk}
```

Before spending money on a model run, `cases` checks the suite against the server's real tools:

```bash
mcp-lens cases examples/notes.cases.yaml --cmd "python tests/servers/notes_server.py"
```

```
6 cases cover 3 of 3 tools: 0 errors
```

It catches cases that could never pass, such as a renamed tool, an argument the schema doesn't have, or an expected value of the wrong type:

```
error    CS002  save-groceries: 'add_note' has no argument 'tags'
error    CS003  search-top-three: expected limit='3' breaks its schema: '3' is not of type 'integer'
error    CS001  delete-it: tool 'remove_note' is not on the server
info     CS010  no case calls 'delete_note'

3 cases cover 2 of 3 tools: 3 errors
```

The format, matchers and checks are in [docs/cases.md](docs/cases.md).

### Score what models actually did

`score` grades recorded tool calls against a suite. The records can come from your own agent's logs or any eval harness, one JSON line per case and model:

```bash
mcp-lens score examples/notes.cases.yaml examples/notes.sample-results.jsonl
```

```
MODEL           PASSED  ACCURACY  RIGHT TOOL  RIGHT ARGS  MEDIAN   TOKENS IN / OUT
sample-model-a  4/6     67%       83%         80%         800 ms   2,399 / 121
sample-model-b  3/6     50%       67%         75%         1250 ms  -

sample-model-a
  FAIL  search-top-three: argument 'limit' is 5; expected 3
  FAIL  no-tool-for-thanks: called 'search_notes'; expected no tool
  wrong tool: 1 prompt that needed no tool went to search_notes

sample-model-b
  FAIL  save-title-only: called 'search_notes'; expected 'add_note'
  FAIL  delete-groceries: unexpected argument 'confirm'
  MISS  no-tool-for-thanks: no result
  wrong tool: 1 prompt for add_note went to search_notes
```

The sample results file is hand-written to show the format, not a real model run. A missing result counts as a failure, so skipping hard cases can't raise a score. Add `--min-accuracy 0.9` to fail CI below 90%. The format and every column are explained in [docs/scoring.md](docs/scoring.md).

Add `--prices` with each model's price per million tokens to see what a correct answer costs, not only how often it's right:

```bash
mcp-lens score examples/notes.cases.yaml examples/notes.sample-results.jsonl --prices examples/notes.prices.yaml
```

```
MODEL           PASSED  ACCURACY  RIGHT TOOL  RIGHT ARGS  MEDIAN   TOKENS IN / OUT  COST     PER PASS
sample-model-a  4/6     67%       83%         80%         800 ms   2,399 / 121      $0.0010  $0.0003
sample-model-b  3/6     50%       67%         75%         1250 ms  -                -        -
note: sample-model-b has results without token counts, so no cost
```

### Catch breaking changes before you ship

Renaming a tool, adding a required argument or narrowing a type breaks every agent and prompt already built on your server, and nothing in a unit test notices. `diff` compares a saved catalog (the baseline) with a new one or with a live server, and sorts each change into breaking, risky or safe:

```bash
mcp-lens diff examples/notes.tools.json tests/fixtures/notes_v2.json
```

```text
breaking  MD011  add_note.folder     new required argument; existing calls lack it
breaking  MD003  delete_note         looks renamed to 'remove_note' (same input schema); callers using the old name fail
risky     MD020  search_notes        description changed; models may pick this tool differently, so re-run your test cases
safe      MD016  search_notes.limit  type integer -> number; old values still accepted
safe      MD012  search_notes.sort   new optional argument

5 changes: 2 breaking, 1 risky, 2 safe.
```

`notes_v2.json` is a hand-edited copy of the example catalog with five changes made on purpose. Against the live example server, the same command prints `No changes` and exits 0:

```bash
mcp-lens diff examples/notes.tools.json --cmd "python tests/servers/notes_server.py"
```

By default the exit code is 1 when anything is breaking. Use `--fail-on risky` to also fail on edited descriptions, or `--fail-on never` to only report. `--json` and `--github` (annotations) work as they do for `lint`. A rename is reported when a removed tool and an added tool have the same input schema; otherwise they show as one removal and one addition. Every code is listed in [docs/diff.md](docs/diff.md).

### Run it in GitHub Actions

Add mcp-lens to the CI of any repo that has an MCP server, so a renamed tool, a deleted description or a stale test case fails the pull request instead of reaching users:

```yaml
# .github/workflows/mcp-lens.yml
name: mcp-lens
on: [push, pull_request]
jobs:
  mcp-lens:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install -r requirements.txt   # whatever your server needs
      - uses: kashyapjai/mcp-lens@main
        with:
          cmd: python server.py                 # or url: / catalog:
          cases: tests/tools.cases.yaml         # optional
          fail-on: warning                      # default: error
```

Findings show up as annotations on the run (on the exact line of a failing test case), and the job summary gets a table of every finding. For an HTTP server, use `url:` and pass auth with `headers:`, taking the token from a secret. The full list of inputs is in [action.yml](action.yml). mcp-lens installs into its own virtualenv, so it never changes the Python your server runs on.

This repo runs its own action in CI on every push, against the example server and against a catalog that is meant to fail.

## How it works

When an agent uses an MCP server, the model never sees the server's code. It sees one thing: the catalog that `tools/list` returns, with a name, a description and a JSON Schema for each tool. Every tool call the model makes is a guess based on that text. So mcp-lens treats the catalog as the thing to test.

1. **Get the catalog.** `list` and `lint` start a stdio server or connect to a Streamable HTTP URL with the official MCP Python SDK, run the `initialize` handshake, and page through `tools/list`. The result is a typed `ToolCatalog`, which is the same object whether it came from a live server or a saved JSON file.
2. **Lint it.** Each rule is a small pure function from catalog to findings. Some check the spec (names must match the SEP-986 pattern, `inputSchema` must be an object, `required` fields must exist). Others check what makes a model choose badly: missing or one-word descriptions, arguments with no description, and pairs of tools whose names or descriptions are near-duplicates. Name similarity uses `difflib`'s ratio; description overlap uses word-set Jaccard with stop words removed. Thresholds are constants at the top of `lint.py`.
3. **Report.** Findings are sorted by severity and printed as text or JSON, and the exit code says whether the catalog passes.
4. **Define what "correct" means.** A test suite pairs prompts with the tool and arguments a good model should produce. Scoring keeps two results per case, right tool and right arguments, because "picked the wrong tool" and "picked the right tool but got the date format wrong" need different fixes (rename or split tools versus better argument descriptions). Before any model is called, the suite is checked against the live catalog, and literal expected values are validated with `jsonschema` against each argument's own schema, so a stale suite fails fast and for free.

5. **Score real behaviour.** Recorded calls are graded case by case and rolled up per model into accuracy, right-tool rate and right-arguments rate, plus a list of wrong-tool picks (prompts meant for tool A that went to tool B). Those pairs point straight at the tools whose names or descriptions overlap. A missing result counts as a failure, so the score can't be gamed by skipping cases.

The linter and the suite check are static and free to run. Scoring works on calls recorded anywhere. The next step is the runner that produces those records itself: sending each prompt to Gemini and Claude with the server's tools attached.

## Roadmap

| Day | Milestone | Status |
| --- | --- | --- |
| 1 | Package, typed tool model, `inspect` command, tests and CI | done |
| 2 | Connect to a live MCP server over stdio and HTTP and list its tools | done |
| 3 | Lint rules for tool names, descriptions and schemas | done |
| 4 | Test-case format: prompt, expected tool, expected arguments | done |
| 5 | Runner that scores tool selection on Gemini and Claude | scoring done; model runner next |
| 6 | Latency and token-cost report | |
| 7 | Benchmark three open-source MCP servers and publish results | |
| 8 | GitHub Action for CI | done (built early) |
| extra | `diff` command for breaking changes between versions | done |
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
