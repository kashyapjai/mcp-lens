# Scoring recorded tool calls

`mcp-lens score SUITE RESULTS` grades what models actually did against a test-case
suite (see [cases.md](cases.md)) and prints one row per model.

The results come from anywhere: the mcp-lens runner (next on the roadmap), your own
agent's logs, or an eval harness you already have. So you can score a model without
handing mcp-lens an API key.

## Results file

JSON Lines, one record per case and model:

```json
{"case": "save-groceries", "model": "gemini-2.5-flash", "tool": "add_note", "args": {"title": "groceries", "body": "milk, eggs"}, "latency_ms": 840, "input_tokens": 512, "output_tokens": 31}
```

| Field | Required | Meaning |
| --- | --- | --- |
| `case` | yes | A case `id` from the suite. Unknown ids are an error. |
| `model` | yes | Any label. Records are grouped by it. |
| `tool` | yes | The first tool the model called, or `null` if it called none. |
| `args` | no | The arguments it passed. |
| `latency_ms` | no | Time to the model's response. |
| `input_tokens`, `output_tokens` | no | Token counts from the provider's usage data. |

Each model may have at most one record per case. A case with no record for a model
counts as failed for that model and is listed as `MISS`, so skipping the hard cases
can't raise a score.

[examples/notes.sample-results.jsonl](../examples/notes.sample-results.jsonl) is a
**hand-written sample** that shows the format. It is not a real model run.

## What the columns mean

| Column | Meaning |
| --- | --- |
| PASSED | Cases where the tool and every listed argument matched, out of all cases in the suite. |
| ACCURACY | PASSED as a percentage. |
| RIGHT TOOL | Cases where the model called the expected tool (or correctly called none). |
| RIGHT ARGS | Of the right-tool cases, how many also had the right arguments. |
| MEDIAN | Median `latency_ms`, if recorded. |
| TOKENS IN / OUT | Token totals, if recorded. |

RIGHT TOOL and RIGHT ARGS are kept apart on purpose. A low RIGHT TOOL score means
models can't tell your tools apart: rename them, merge overlapping ones or sharpen
their descriptions (`mcp-lens lint` flags many of these). A low RIGHT ARGS score means
the model picks the right tool but fills it in wrong: describe each argument's format.

Below the table, each failing case is listed with its reason, followed by the
**wrong-tool picks**: which tool each misrouted prompt was meant for and where it went.
A pair that keeps showing up is usually two tools whose names or descriptions overlap.

## In CI

`--min-accuracy 0.9` exits 1 if any model scores below 90%. `--github` adds an
annotation per failing case and writes the table and the wrong-tool picks to the job
summary. `--json` prints everything above, including each failure's arguments.
